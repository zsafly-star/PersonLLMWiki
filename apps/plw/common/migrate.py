"""数据库迁移（v1.3.0 R1.3 自 apps/plw/app.py 外置）。

设计：
- 单一 MIGRATIONS 列表，每项 {id, probe, sql}；判重看 schema_version 版本表，
  不再"列是否存在"式反复探测。
- schema_version 表用裸 SQL CREATE TABLE IF NOT EXISTS 自建（先于列表执行），
  不依赖 ORM（约束 C6：新表走 MIGRATIONS，不走 db.create_all）。
- 老库基线：1.2.3 老库没有 schema_version 表 → 首启时逐项跑 probe，
  已具备的项直接记为已执行（打基线），只跑真正缺的增量。
- 全部直连 sqlite3，一种写法（约束：不改 ORM、不引入 alembic）。
- 幂等：连续启动两次，第二次 applied = 0。

不移植的死迁移（v1.3.0 R1.3-3，随 modules/tasks 删除而失效，原实现每次启动
打一行 "table check failed (non-fatal)" 噪音）：
- scenario_node.skills
- task_state.workspace

调用约束：必须在 db.create_all() 之后调用（新装库的表由 ORM 负责建，
本模块只负责补列/补表的历史增量）。
"""
import datetime
import os
import shutil
import sqlite3

# v1.8.0 D0：traveler 拆分前导入 PLW 库的旧表，业务代码已不再读写，
# 由 cleanup_traveler_tables() 兜底删除（先备份、支持 --check 干跑、幂等）。
_TRAVELER_LEGACY_TABLES = ('traveler_chat', 'traveler_event', 'traveler_run')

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


def _columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _column_added(table, column):
    """列迁移的 probe：表不存在视为满足（该表归模型管，模型删了列也无意义）。"""
    def probe(conn):
        return not _table_exists(conn, table) or column in _columns(conn, table)
    return probe


def _table_created(table):
    def probe(conn):
        return _table_exists(conn, table)
    return probe


_AUTOMATION_TASK_DDL = """
    CREATE TABLE automation_task (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name VARCHAR(200) NOT NULL,
        prompt TEXT NOT NULL,
        mcp_servers VARCHAR(500) DEFAULT '',
        cron_expression VARCHAR(100) DEFAULT '0 9 * * *',
        start_date DATE,
        end_date DATE,
        is_active BOOLEAN DEFAULT 1,
        last_run DATETIME,
        last_result TEXT DEFAULT '',
        created_at DATETIME,
        updated_at DATETIME
    )
"""

_AUTOMATION_TASK_RUN_DDL = """    CREATE TABLE automation_task_run (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES automation_task(id) ON DELETE CASCADE,
        started_at DATETIME,
        finished_at DATETIME,
        status VARCHAR(20) DEFAULT 'running',
        result TEXT DEFAULT '',
        trigger VARCHAR(20) DEFAULT 'manual'
    )
"""

_ARTIFACT_DDL = """
    CREATE TABLE IF NOT EXISTS artifact (
        id VARCHAR(40) PRIMARY KEY,
        kind VARCHAR(32) NOT NULL,
        title VARCHAR(300) DEFAULT '',
        author VARCHAR(200) DEFAULT '',
        published_at VARCHAR(40) DEFAULT '',
        source_uri TEXT DEFAULT '',
        method VARCHAR(40) DEFAULT '',
        adapter VARCHAR(40) DEFAULT '',
        adapter_ver VARCHAR(20) DEFAULT '',
        captured_at VARCHAR(40) DEFAULT '',
        original_path TEXT DEFAULT '',
        sha256 VARCHAR(64) DEFAULT '',
        size_bytes INTEGER DEFAULT 0,
        mime VARCHAR(100) DEFAULT '',
        meta_path TEXT DEFAULT '',
        dir_path TEXT DEFAULT '',
        created_at DATETIME,
        updated_at DATETIME
    )
"""

_ARTIFACT_DERIVED_DDL = """
    CREATE TABLE IF NOT EXISTS artifact_derived (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        artifact_id VARCHAR(40) NOT NULL REFERENCES artifact(id) ON DELETE CASCADE,
        role VARCHAR(24) NOT NULL,
        path TEXT DEFAULT '',
        status VARCHAR(16) DEFAULT 'pending',
        error TEXT DEFAULT '',
        extractor_ver VARCHAR(20) DEFAULT '',
        updated_at DATETIME,
        CONSTRAINT uq_artifact_derived_role UNIQUE (artifact_id, role)
    )
"""

MIGRATIONS = [
    # wiki_page：概念溯源三列
    {
        'id': 'wiki_page.provenance_refs',
        'probe': _column_added('wiki_page', 'provenance_refs'),
        'sql': "ALTER TABLE wiki_page ADD COLUMN provenance_refs TEXT DEFAULT '[]'",
    },
    {
        'id': 'wiki_page.review_status',
        'probe': _column_added('wiki_page', 'review_status'),
        'sql': "ALTER TABLE wiki_page ADD COLUMN review_status VARCHAR(20) DEFAULT 'approved'",
    },
    {
        'id': 'wiki_page.author',
        'probe': _column_added('wiki_page', 'author'),
        'sql': "ALTER TABLE wiki_page ADD COLUMN author VARCHAR(100) DEFAULT ''",
    },
    # todo_item：合并 PlanItem 后新增状态列
    {
        'id': 'todo_item.status',
        'probe': _column_added('todo_item', 'status'),
        'sql': "ALTER TABLE todo_item ADD COLUMN status TEXT DEFAULT 'todo'",
    },
    # automation_task：建表 + 增量补列
    {
        'id': 'automation_task.table',
        'probe': _table_created('automation_task'),
        'sql': _AUTOMATION_TASK_DDL,
    },
    {
        'id': 'automation_task.last_run',
        'probe': _column_added('automation_task', 'last_run'),
        'sql': "ALTER TABLE automation_task ADD COLUMN last_run DATETIME",
    },
    {
        'id': 'automation_task.last_result',
        'probe': _column_added('automation_task', 'last_result'),
        'sql': "ALTER TABLE automation_task ADD COLUMN last_result TEXT DEFAULT ''",
    },
    {
        'id': 'automation_task.start_date',
        'probe': _column_added('automation_task', 'start_date'),
        'sql': "ALTER TABLE automation_task ADD COLUMN start_date DATE",
    },
    {
        'id': 'automation_task.end_date',
        'probe': _column_added('automation_task', 'end_date'),
        'sql': "ALTER TABLE automation_task ADD COLUMN end_date DATE",
    },
    {
        'id': 'automation_task.cron_expression',
        'probe': _column_added('automation_task', 'cron_expression'),
        'sql': "ALTER TABLE automation_task ADD COLUMN cron_expression VARCHAR(100) DEFAULT '0 9 * * *'",
    },
    {
        'id': 'automation_task.mcp_servers',
        'probe': _column_added('automation_task', 'mcp_servers'),
        'sql': "ALTER TABLE automation_task ADD COLUMN mcp_servers VARCHAR(500) DEFAULT ''",
    },
    {
        'id': 'automation_task.created_at',
        'probe': _column_added('automation_task', 'created_at'),
        'sql': "ALTER TABLE automation_task ADD COLUMN created_at DATETIME",
    },
    {
        'id': 'automation_task.updated_at',
        'probe': _column_added('automation_task', 'updated_at'),
        'sql': "ALTER TABLE automation_task ADD COLUMN updated_at DATETIME",
    },
    {
        'id': 'automation_task.schedule_config',
        'probe': _column_added('automation_task', 'schedule_config'),
        'sql': "ALTER TABLE automation_task ADD COLUMN schedule_config TEXT DEFAULT ''",
    },
    # automation_task_run：建表
    {
        'id': 'automation_task_run.table',
        'probe': _table_created('automation_task_run'),
        'sql': _AUTOMATION_TASK_RUN_DDL,
    },
    # v1.10.0 P4：产物两表（ORM 也会建，这里给老库补 + 与 create_all 双保险）
    {
        'id': 'artifact.table',
        'probe': _table_created('artifact'),
        'sql': _ARTIFACT_DDL,
    },
    {
        'id': 'artifact_derived.table',
        'probe': _table_created('artifact_derived'),
        'sql': _ARTIFACT_DERIVED_DDL,
    },
    # v1.12.0：来源存活状态（网页会失效）
    {
        'id': 'artifact.source_status',
        'probe': _column_added('artifact', 'source_status'),
        'sql': "ALTER TABLE artifact ADD COLUMN source_status VARCHAR(16) DEFAULT ''",
    },
    {
        'id': 'artifact.source_checked_at',
        'probe': _column_added('artifact', 'source_checked_at'),
        'sql': "ALTER TABLE artifact ADD COLUMN source_checked_at VARCHAR(40) DEFAULT ''",
    },
]


def cleanup_traveler_tables(db_path, check=False):
    """删除 sseditor.db 里 traveler_* 残留表（v1.8.0 D0）。

    安全模式（与 §1.1 一致）：
    - 迁移前先自动备份 sseditor.db.bak-<ts>（落 db_path 同目录，即 instance/）；
    - `check=True` 干跑：只报告「将删除 N 张表 / M 行」，不改库、不备份；
    - 幂等：三表都已不存在时输出「已清理，无操作」。
    返回 (removed_tables, removed_rows, backup_path)。
    """
    if not db_path or not os.path.isfile(db_path):
        return [], 0, None

    conn = sqlite3.connect(db_path)
    try:
        existing = [t for t in _TRAVELER_LEGACY_TABLES if _table_exists(conn, t)]
        counts = {
            t: conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
            for t in existing
        }
    finally:
        conn.close()

    if not existing:
        print('Cleanup: 已清理，无操作')
        return [], 0, None

    total = sum(counts.values())
    if check:
        print(f'Cleanup: 将删除 {len(existing)} 张表 / {total} 行')
        return existing, total, None

    instance_dir = os.path.dirname(os.path.abspath(db_path))
    ts = datetime.datetime.now().strftime('%Y%m%d%H%M%S')
    backup_path = os.path.join(instance_dir, f'sseditor.db.bak-{ts}')
    shutil.copy2(db_path, backup_path)
    print(f'Cleanup: 备份已生成 {backup_path}')

    conn = sqlite3.connect(db_path)
    try:
        for t in existing:
            conn.execute(f'DROP TABLE {t}')
            print(f'Cleanup: 已删除 {t} ({counts[t]} 行)')
        conn.commit()
    finally:
        conn.close()
    return existing, total, backup_path


def run_migrations(db_path):
    """对 sqlite 库执行增量迁移，返回 (applied, baseline) 计数。

    - 库文件不存在：直接返回 (0, 0)（新装由 db.create_all() 建表）
    - 每项独立提交语义上原子（单连接顺序执行，末尾一次 commit）
    - 老库首启：probe 命中的项打基线（记入 schema_version 但不执行 SQL）
    - 末尾兜底清理 traveler_* 残留表（v1.8.0 D0，先备份、幂等）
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
    finally:
        conn.close()

    cleanup_traveler_tables(db_path)
    return applied, baseline


def _default_db_path():
    """默认库路径：~/.personllmwiki/instance/sseditor.db（与 Config 一致）。"""
    return os.path.join(
        os.path.expanduser('~'), '.personllmwiki', 'instance', 'sseditor.db')


if __name__ == '__main__':
    import argparse
    import sys

    # GBK 控制台中文输出乱码加固
    sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(
        description='清理 PLW 库中 traveler_* 残留表（traveler_chat/event/run）')
    parser.add_argument('--check', action='store_true',
                        help='干跑：只报告将删除的表/行数，不改库、不备份')
    parser.add_argument('--db', default=None,
                        help='数据库文件路径（默认 ~/.personllmwiki/instance/sseditor.db）')
    args = parser.parse_args()
    cleanup_traveler_tables(args.db or _default_db_path(), check=args.check)
