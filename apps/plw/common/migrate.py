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


def _index_created(name):
    def probe(conn):
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name=?",
            (name,),
        ).fetchone()
        return row is not None
    return probe


def _traveler_run_reaped(conn):
    """traveler_run.migrate 的 probe：无 running 行即视为已收口（幂等）。"""
    if not _table_exists(conn, 'traveler_run'):
        return True
    row = conn.execute(
        "SELECT COUNT(*) FROM traveler_run WHERE status='running'"
    ).fetchone()
    return row[0] == 0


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

_AUTOMATION_TASK_RUN_DDL = """
    CREATE TABLE automation_task_run (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES automation_task(id) ON DELETE CASCADE,
        started_at DATETIME,
        finished_at DATETIME,
        status VARCHAR(20) DEFAULT 'running',
        result TEXT DEFAULT '',
        trigger VARCHAR(20) DEFAULT 'manual'
    )
"""

_TRAVELER_RUN_DDL = """
    CREATE TABLE traveler_run (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        card_id VARCHAR(20) NOT NULL,
        step VARCHAR(50) NOT NULL,
        trigger VARCHAR(20) DEFAULT 'manual',
        status VARCHAR(20) DEFAULT 'running',
        result TEXT DEFAULT '',
        started_at DATETIME,
        finished_at DATETIME
    )
"""

# v1.4.0：会话元数据 + 会话事件（真源=DB，会话与事件不入文件）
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
    # traveler_run：随工单运行流水（v1.3.0 P3，D8 流水入库）
    {
        'id': 'traveler_run.table',
        'probe': _table_created('traveler_run'),
        'sql': _TRAVELER_RUN_DDL,
    },
    # v1.4.0：会话元数据 + 会话事件（真源=DB，C5/C6）
    {
        'id': 'traveler_chat.table',
        'probe': _table_created('traveler_chat'),
        'sql': _TRAVELER_CHAT_DDL,
    },
    {
        'id': 'traveler_chat.idx_ticket',
        'probe': _index_created('idx_chat_ticket'),
        'sql': "CREATE INDEX idx_chat_ticket ON traveler_chat(ticket_id, started_at)",
    },
    {
        'id': 'traveler_chat.idx_session',
        'probe': _index_created('idx_chat_session'),
        'sql': "CREATE INDEX idx_chat_session ON traveler_chat(dsh_session_id)",
    },
    {
        'id': 'traveler_event.table',
        'probe': _table_created('traveler_event'),
        'sql': _TRAVELER_EVENT_DDL,
    },
    # v1.4.0：旧 traveler_run 的 running 收口为 interrupted（仅作历史，新代码不再写）
    {
        'id': 'traveler_run.migrate',
        'probe': _traveler_run_reaped,
        'sql': "UPDATE traveler_run SET status='interrupted', finished_at=CURRENT_TIMESTAMP WHERE status='running'",
    },
]


def run_migrations(db_path):
    """对 sqlite 库执行增量迁移，返回 (applied, baseline) 计数。

    - 库文件不存在：直接返回 (0, 0)（新装由 db.create_all() 建表）
    - 每项独立提交语义上原子（单连接顺序执行，末尾一次 commit）
    - 老库首启：probe 命中的项打基线（记入 schema_version 但不执行 SQL）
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
