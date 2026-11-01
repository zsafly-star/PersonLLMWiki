"""数据库迁移测试（v1.3.0 R1.3 / A8）。

覆盖：
1. 老库基线：无 schema_version 的 1.2.3 形态库 → 首启 probe 打基线，只补缺项
2. 幂等：二连启第二次 applied = 0、无异常
3. 现代库：全量具备 → 全部打基线，applied = 0
4. 库文件不存在 → (0, 0) 不炸
5. schema_version 表由裸 SQL 自建
"""
import sqlite3

from common import migrate


def _make_db(path, stmts):
    conn = sqlite3.connect(str(path))
    try:
        for s in stmts:
            conn.execute(s)
        conn.commit()
    finally:
        conn.close()


def _cols(path, table):
    conn = sqlite3.connect(str(path))
    try:
        return {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}
    finally:
        conn.close()


def _tables(path):
    conn = sqlite3.connect(str(path))
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def _indexes(path):
    conn = sqlite3.connect(str(path))
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
    finally:
        conn.close()


# 1.2.3 形态老库：automation 两表已是最新，wiki_page 缺溯源三列、todo_item 缺 status
_AUTOMATION_MODERN = [
    """CREATE TABLE automation_task (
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
        updated_at DATETIME,
        schedule_config TEXT DEFAULT ''
    )""",
    """CREATE TABLE automation_task_run (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES automation_task(id) ON DELETE CASCADE,
        started_at DATETIME,
        finished_at DATETIME,
        status VARCHAR(20) DEFAULT 'running',
        result TEXT DEFAULT '',
        trigger VARCHAR(20) DEFAULT 'manual'
    )""",
]

OLD_DB = [
    "CREATE TABLE wiki_page (id INTEGER PRIMARY KEY, title TEXT)",
    "CREATE TABLE todo_item (id INTEGER PRIMARY KEY, content TEXT)",
] + _AUTOMATION_MODERN

WIKI_TODO_MISSING = [
    "ALTER TABLE wiki_page ADD COLUMN provenance_refs TEXT DEFAULT '[]'",
    "ALTER TABLE wiki_page ADD COLUMN review_status VARCHAR(20) DEFAULT 'approved'",
    "ALTER TABLE wiki_page ADD COLUMN author VARCHAR(100) DEFAULT ''",
    "ALTER TABLE todo_item ADD COLUMN status TEXT DEFAULT 'todo'",
]

# traveler_run 表（v1.3.0 P3）：不属于 1.2.3 老库形态，仅出现在"现代库"形态里
_TRAVELER_RUN = [
    """CREATE TABLE traveler_run (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        card_id VARCHAR(20) NOT NULL,
        step VARCHAR(50) NOT NULL,
        trigger VARCHAR(20) DEFAULT 'manual',
        status VARCHAR(20) DEFAULT 'running',
        result TEXT DEFAULT '',
        started_at DATETIME,
        finished_at DATETIME
    )""",
]


class TestOldDbBaseline:
    def test_first_run_baselines_and_applies_missing(self, tmp_path):
        db = tmp_path / 'old.db'
        _make_db(db, OLD_DB)

        applied, baseline = migrate.run_migrations(str(db))

        # 缺的 4 列 + traveler_run 表 + traveler_chat/event 表 + 2 索引 被补上
        assert applied == 9
        # 其余已具备的项 → 打基线
        assert baseline == len(migrate.MIGRATIONS) - 9
        assert 'provenance_refs' in _cols(db, 'wiki_page')
        assert 'status' in _cols(db, 'todo_item')
        assert 'automation_task' in _tables(db)
        assert 'schema_version' in _tables(db)
        # v1.4.0 新增的会话真源表与索引
        assert 'traveler_chat' in _tables(db)
        assert 'traveler_event' in _tables(db)
        assert 'idx_chat_ticket' in _indexes(db)
        assert 'idx_chat_session' in _indexes(db)

    def test_second_run_is_noop(self, tmp_path):
        db = tmp_path / 'old.db'
        _make_db(db, OLD_DB)
        migrate.run_migrations(str(db))

        applied, baseline = migrate.run_migrations(str(db))
        assert applied == 0
        assert baseline == 0

    def test_schema_version_rows_match_migrations(self, tmp_path):
        db = tmp_path / 'old.db'
        _make_db(db, OLD_DB)
        migrate.run_migrations(str(db))

        conn = sqlite3.connect(str(db))
        try:
            ids = {row[0] for row in conn.execute('SELECT id FROM schema_version')}
        finally:
            conn.close()
        assert ids == {m['id'] for m in migrate.MIGRATIONS}


class TestModernDb:
    def test_up_to_date_db_all_baseline(self, tmp_path):
        db = tmp_path / 'modern.db'
        _make_db(db, OLD_DB + WIKI_TODO_MISSING + _TRAVELER_RUN)

        applied, baseline = migrate.run_migrations(str(db))
        # 现代库已具备历史全部项；仅新增的 traveler_chat/event 表 + 2 索引缺失
        assert applied == 4
        assert baseline == len(migrate.MIGRATIONS) - 4

        applied2, baseline2 = migrate.run_migrations(str(db))
        assert (applied2, baseline2) == (0, 0)


class TestTravelerRunReap:
    def test_running_rows_reaped_to_interrupted(self, tmp_path):
        # 现代库但 traveler_run 残留 running 行 → traveler_run.migrate 收口为 interrupted
        db = tmp_path / 'reap.db'
        _make_db(db, OLD_DB + WIKI_TODO_MISSING + _TRAVELER_RUN + [
            "INSERT INTO traveler_run (card_id, step, status) VALUES ('C1', '制作', 'running')",
        ])

        migrate.run_migrations(str(db))

        conn = sqlite3.connect(str(db))
        try:
            rows = list(conn.execute(
                "SELECT status FROM traveler_run WHERE card_id='C1'"))
        finally:
            conn.close()
        assert rows == [('interrupted',)]


class TestEdgeCases:
    def test_missing_db_file_returns_zero(self, tmp_path):
        assert migrate.run_migrations(str(tmp_path / 'nope.db')) == (0, 0)

    def test_empty_db_creates_tables(self, tmp_path):
        # 空库（无任何表）：列迁移按"表不存在视为满足"打基线，建表迁移执行
        db = tmp_path / 'empty.db'
        _make_db(db, ["CREATE TABLE keepme (id INTEGER PRIMARY KEY)"])

        applied, baseline = migrate.run_migrations(str(db))
        # 5 个建表（automation_task/run、traveler_run/chat/event）
        # + schedule_config 补列（建表 DDL 不含该列，保持与历史 ALTER 一致）
        # + traveler_chat 的 2 个索引
        assert applied == 8
        assert 'automation_task' in _tables(db)
        assert 'schedule_config' in _cols(db, 'automation_task')
        # 已有的无关表不受影响
        assert 'keepme' in _tables(db)

    def test_partial_columns_only_missing_ones_applied(self, tmp_path):
        # 半迁移库：wiki_page 只有部分新列 → 只补缺的
        db = tmp_path / 'partial.db'
        _make_db(db, OLD_DB + [
            "ALTER TABLE wiki_page ADD COLUMN provenance_refs TEXT DEFAULT '[]'",
        ])

        applied, _ = migrate.run_migrations(str(db))
        # review_status / author / todo_item.status / traveler_run.table
        # / traveler_chat.table / 2 索引 / traveler_event.table
        assert applied == 8
        cols = _cols(db, 'wiki_page')
        assert {'provenance_refs', 'review_status', 'author'} <= cols


class TestDeadMigrationsDropped:
    def test_no_scenario_node_or_task_state_entries(self):
        ids = {m['id'] for m in migrate.MIGRATIONS}
        assert not any('scenario_node' in i for i in ids)
        assert not any('task_state' in i for i in ids)
