"""traveler-svc 数据库迁移（v1.5.0 P1，R1.3）。

只管 traveler_chat / traveler_event 两张表 + schema_version（不含 traveler_run：
v1.3.0 遗留，新库由 db.create_all() 建，导入脚本跳过）。

设计沿用 PLW common/migrate.py 的 probe + id 判重：
- 单一 MIGRATIONS 列表，每项 {id, probe, sql}
- 老库没有 schema_version → 逐项 probe，已具备的打基线，只跑缺的增量
- 幂等：连续跑两次，第二次 applied = 0（A11）
- 全部直连 sqlite3，不依赖 ORM
"""
import os
import sqlite3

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


_TRAVELER_CHAT_DDL = """
    CREATE TABLE traveler_chat (
        id              TEXT PRIMARY KEY,
        ticket_id       TEXT NOT NULL,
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
    )
"""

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


def run_migrations(db_path):
    """对 sqlite 库执行增量迁移，返回 (applied, baseline) 计数。

    - 库文件不存在：直接返回 (0, 0)（新装由 db.create_all() 建表）
    - 幂等：probe 命中的项打基线（记 schema_version 但不执行 SQL）
    """
    if not db_path or not os.path.isfile(db_path):
        return 0, 0

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(_SCHEMA_VERSION_DDL)
        conn.commit()
        done = {row[0] for row in conn.execute('SELECT id FROM schema_version')}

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
                conn.execute(m['sql'])
                conn.execute('INSERT INTO schema_version (id) VALUES (?)', (mid,))
                applied += 1
                print(f'Migration: applied {mid}')
        conn.commit()

        skipped = len(MIGRATIONS) - applied - baseline
        print(f'Migration: applied = {applied}, baseline = {baseline}, skipped = {skipped}')
        return applied, baseline
    finally:
        conn.close()
