"""traveler-svc 数据库迁移（v1.5.0 P1 R1.3 → v1.6.0 P2 D13/D14）。

只管 traveler_chat / traveler_event 两张表 + 索引 + schema_version
（不含 traveler_run：v1.3.0 遗留，新库由 db.create_all() 建，导入脚本跳过）。

设计沿用 PLW common/migrate.py 的 probe + id 判重：
- 单一 MIGRATIONS 列表，每项 {id, probe, sql, script?}
- 老库没有 schema_version → 逐项 probe，已具备的打基线，只跑缺的增量
- 幂等：连续跑两次，第二次 applied = 0（A15）
- 全部直连 sqlite3，不依赖 ORM

P2 新增（D13/D14）：
- `traveler_chat.manual`：SQLite 不支持改 NOT NULL → 12-step 重建表
  （CREATE new → INSERT SELECT → DROP old → RENAME），多语句走 `executescript`
- 真跑迁移前自动备份 `traveler.db.bak-<ts>`
- `--check` 干跑：只打印将执行的迁移，不改库
- `python -m domain.migrate [db] [--check]` CLI 入口
"""
import os
import shutil
import sqlite3
import time

_SCHEMA_VERSION_DDL = (
    "CREATE TABLE IF NOT EXISTS schema_version ("
    " id TEXT PRIMARY KEY,"
    " applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)"
)


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def _index_created(name):
    def probe(conn):
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name=?",
            (name,),
        ).fetchone()
        return row is not None
    return probe


# v1.6.0 P2（D10）：ticket_id 可空（手工会话）+ 新增 project 列。单一目标结构，
# 供新库建表与 12-step 重建共用，避免列清单漂移。
def _chat_ddl(table):
    return f"""
    CREATE TABLE {table} (
        id              TEXT PRIMARY KEY,
        ticket_id       TEXT,
        project         TEXT,
        parent_id       TEXT,
        step            TEXT NOT NULL DEFAULT '',
        role_id         TEXT NOT NULL DEFAULT '',
        dsh_session_id  TEXT,
        status          TEXT NOT NULL DEFAULT 'pending',
        verdict         TEXT,
        verdict_raw     TEXT,
        code            TEXT,
        started_at      TEXT,
        finished_at     TEXT,
        tokens_in       INTEGER DEFAULT 0,
        tokens_out      INTEGER DEFAULT 0
    );
"""


_TRAVELER_CHAT_DDL = _chat_ddl('traveler_chat')

# 12-step 重建表（D13）：老库 ticket_id NOT NULL / 无 project → 建新表搬数据。
# project 列回填 NULL（老库只有工单会话，project 由读时反查填充，D11）。
# 脚本自带事务（BEGIN...COMMIT），由 run_migrations 用 executescript 执行，
# 失败时 conn.rollback() 回滚，绝不留半搬状态。
_CHAT_MANUAL_SQL = (
    "BEGIN;\n"
    + _chat_ddl('traveler_chat_new')
    + """
    INSERT INTO traveler_chat_new
        (id, ticket_id, project, parent_id, step, role_id, dsh_session_id, status,
         verdict, verdict_raw, code, started_at, finished_at, tokens_in, tokens_out)
        SELECT id, ticket_id, NULL, parent_id, step, role_id, dsh_session_id, status,
         verdict, verdict_raw, code, started_at, finished_at, tokens_in, tokens_out
        FROM traveler_chat;
    DROP TABLE traveler_chat;
    ALTER TABLE traveler_chat_new RENAME TO traveler_chat;
    CREATE INDEX idx_chat_ticket ON traveler_chat(ticket_id, started_at);
    CREATE INDEX idx_chat_session ON traveler_chat(dsh_session_id);
    COMMIT;
"""
)


def _chat_manual_ok(conn):
    """traveler_chat 已是目标结构（ticket_id 可空 + 有 project 列）→ 打基线。"""
    if not _table_exists(conn, 'traveler_chat'):
        return True  # 表还没建：由 traveler_chat.table 用新 DDL 建，本项视为已满足
    cols = conn.execute("PRAGMA table_info(traveler_chat)").fetchall()
    info = {c[1]: c for c in cols}  # c[1]=name, c[3]=notnull
    if 'ticket_id' not in info:
        return True  # 异常表不碰（缺 ticket_id 列）
    ticket_notnull = bool(info['ticket_id'][3])
    has_project = 'project' in info
    return (not ticket_notnull) and has_project


_TRAVELER_EVENT_DDL = """
    CREATE TABLE traveler_event (
        chat_id  TEXT NOT NULL,
        seq      INTEGER NOT NULL,
        type     TEXT NOT NULL,
        payload  TEXT NOT NULL DEFAULT '{}',
        ts       TEXT NOT NULL,
        PRIMARY KEY (chat_id, seq)
    )
"""

# v1.5.0 P3 · R3.4（D21）：存储先行的作业表。§4.3 DDL 基础上增加 step 列——
# §13.4 的幂等键是 (kind, ticket_id, step)，列化后幂等查询无需 LIKE payload
_TRAVELER_JOB_DDL = """
    CREATE TABLE traveler_job (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        ticket_id TEXT NOT NULL,
        step TEXT NOT NULL DEFAULT '',
        payload TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER DEFAULT 0,
        next_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
"""

MIGRATIONS = [
    {
        'id': 'traveler_chat.table',
        'probe': lambda conn: _table_exists(conn, 'traveler_chat'),
        'sql': _TRAVELER_CHAT_DDL,
    },
    {
        'id': 'traveler_chat.idx_ticket',
        'probe': _index_created('idx_chat_ticket'),
        'sql': 'CREATE INDEX idx_chat_ticket ON traveler_chat(ticket_id, started_at)',
    },
    {
        'id': 'traveler_chat.idx_session',
        'probe': _index_created('idx_chat_session'),
        'sql': 'CREATE INDEX idx_chat_session ON traveler_chat(dsh_session_id)',
    },
    {
        # P2（D13）：老库 ticket_id NOT NULL / 无 project → 12-step 重建。
        # 位置在 traveler_chat.table 之后：新库由 table 项建出目标结构，本项打基线。
        'id': 'traveler_chat.manual',
        'probe': _chat_manual_ok,
        'sql': _CHAT_MANUAL_SQL,
        'script': True,
    },
    {
        'id': 'traveler_event.table',
        'probe': lambda conn: _table_exists(conn, 'traveler_event'),
        'sql': _TRAVELER_EVENT_DDL,
    },
    {
        'id': 'traveler_job.table',
        'probe': lambda conn: _table_exists(conn, 'traveler_job'),
        'sql': _TRAVELER_JOB_DDL,
    },
    {
        'id': 'traveler_job.idx_due',
        'probe': _index_created('idx_job_due'),
        'sql': 'CREATE INDEX idx_job_due ON traveler_job(state, next_at)',
    },
]


def _backup(db_path):
    """真跑迁移前备份（D13）。返回备份路径；失败仅告警不阻断。"""
    ts = time.strftime('%Y%m%d%H%M%S')
    bak = f'{db_path}.bak-{ts}'
    try:
        shutil.copy2(db_path, bak)
        print(f'Migration: backup -> {bak}')
        return bak
    except OSError as e:
        print(f'Migration: 备份失败（继续迁移，风险自担）: {e}')
        return None


def _apply(conn, m):
    """执行单个迁移项；script=True 走 executescript（多语句 + 显式事务）。"""
    if m.get('script'):
        conn.commit()  # 提交前面 pending，避免 executescript 的隐式 commit 干扰
        try:
            conn.executescript(m['sql'])
        except Exception:
            conn.rollback()  # 12-step 半搬回滚，绝不留中间态（D13）
            raise
        conn.commit()
    else:
        conn.execute(m['sql'])


def _check(db_path):
    """--check 干跑（D14）：只读探测，打印将执行的迁移，不改库（A17）。"""
    conn = sqlite3.connect(db_path)
    try:
        try:
            done = {row[0] for row in conn.execute('SELECT id FROM schema_version')}
        except sqlite3.OperationalError:
            done = set()
        pending = []
        for m in MIGRATIONS:
            if m['id'] in done:
                continue
            if m['probe'](conn):
                print(f'Migration: (check) baseline {m["id"]}')
            else:
                pending.append(m['id'])
                print(f'Migration: (check) will apply {m["id"]}')
        print(f'Migration: (check) 共 {len(pending)} 项待迁移，数据库未修改')
        return 0, 0
    finally:
        conn.close()


def run_migrations(db_path, check_only=False):
    """对 sqlite 库执行增量迁移，返回 (applied, baseline) 计数。

    - 库文件不存在：直接返回 (0, 0)（新装由 db.create_all() 建表）
    - check_only=True：干跑，只打印计划，不备份不改库（D14）
    - 真跑：有增量迁移时先自动备份（D13），再逐项应用（幂等，A15）
    """
    if not db_path or not os.path.isfile(db_path):
        print('Migration: 数据库文件不存在，跳过')
        return 0, 0

    if check_only:
        return _check(db_path)

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(_SCHEMA_VERSION_DDL)
        conn.commit()
        done = {row[0] for row in conn.execute('SELECT id FROM schema_version')}

        # 先算要执行的项：有真迁移才备份（避免无迁移也产生 .bak 垃圾）
        has_pending = any(
            m['id'] not in done and not m['probe'](conn) for m in MIGRATIONS)
        if has_pending:
            _backup(db_path)

        applied = baseline = 0
        for m in MIGRATIONS:
            mid = m['id']
            if mid in done:
                continue
            if m['probe'](conn):
                conn.execute('INSERT INTO schema_version (id) VALUES (?)', (mid,))
                baseline += 1
                print(f'Migration: baseline {mid}')
            else:
                _apply(conn, m)
                conn.execute('INSERT INTO schema_version (id) VALUES (?)', (mid,))
                applied += 1
                print(f'Migration: applied {mid}')
        conn.commit()

        skipped = len(MIGRATIONS) - applied - baseline
        print(f'Migration: applied = {applied}, baseline = {baseline}, skipped = {skipped}')
        return applied, baseline
    finally:
        conn.close()


def _default_db_path():
    from settings import Config
    return Config.SQLALCHEMY_DATABASE_URI.replace('sqlite:///', '')


if __name__ == '__main__':
    import argparse
    import sys
    # O14：Windows 默认 GBK 控制台下 print 中文会乱码，统一按 UTF-8 输出
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, ValueError):
        pass

    p = argparse.ArgumentParser(description='traveler-svc 数据库迁移')
    p.add_argument('db', nargs='?', default=None,
                   help='数据库文件路径（默认 ~/.traveler/traveler.db）')
    p.add_argument('--check', action='store_true',
                   help='干跑：只打印将执行的迁移，不改库')
    args = p.parse_args()

    run_migrations(args.db or _default_db_path(), check_only=args.check)
