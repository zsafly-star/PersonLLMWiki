"""数据库迁移测试（v1.3.0 R1.3 / A8；v1.8.0 D0 更新）。

覆盖：
1. 老库基线：无 schema_version 的 1.2.3 形态库 → 首启 probe 打基线，只补缺项
2. 幂等：二连启第二次 applied = 0、无异常
3. 现代库：全量具备 → 全部打基线，applied = 0
4. 库文件不存在 → (0, 0) 不炸
5. schema_version 表由裸 SQL 自建
6. v1.8.0 D0：traveler_* 残留表清理（备份 / 干跑 / 幂等 / 数据无损）
"""
import os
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


def _row_count(path, table):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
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

# v1.8.0 D0：traveler 拆分前残留的三张旧表（业务代码已不再读写）
_TRAVELER_LEGACY = [
    """CREATE TABLE traveler_chat (
        id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL, parent_id TEXT,
        step TEXT NOT NULL DEFAULT '', role_id TEXT NOT NULL DEFAULT '',
        dsh_session_id TEXT, status TEXT NOT NULL DEFAULT 'pending',
        verdict TEXT, verdict_raw TEXT, code TEXT,
        started_at TEXT, finished_at TEXT,
        tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0
    )""",
    """CREATE TABLE traveler_event (
        chat_id TEXT NOT NULL, seq INTEGER NOT NULL, type TEXT NOT NULL,
        payload TEXT NOT NULL DEFAULT '{}', ts TEXT NOT NULL,
        PRIMARY KEY (chat_id, seq)
    )""",
    """CREATE TABLE traveler_run (
        id INTEGER PRIMARY KEY AUTOINCREMENT, card_id VARCHAR(20) NOT NULL,
        step VARCHAR(50) NOT NULL, trigger VARCHAR(20) DEFAULT 'manual',
        status VARCHAR(20) DEFAULT 'running', result TEXT DEFAULT '',
        started_at DATETIME, finished_at DATETIME
    )""",
]

_TRAVELER_LEGACY_ROWS = [
    "INSERT INTO traveler_chat (id, ticket_id, step, role_id, status) "
    "VALUES ('c1', 't1', '', '', 'done')",
    "INSERT INTO traveler_event (chat_id, seq, type, ts) VALUES ('c1', 1, 'text', 't')",
    "INSERT INTO traveler_event (chat_id, seq, type, ts) VALUES ('c1', 2, 'final', 't')",
    "INSERT INTO traveler_run (card_id, step, status) VALUES ('C1', '制作', 'running')",
]


def _bak_files(path):
    """目录下所有 sseditor.db.bak-* 备份文件。"""
    d = os.path.dirname(str(path))
    return sorted(f for f in os.listdir(d) if f.startswith('sseditor.db.bak-'))


class TestOldDbBaseline:
    def test_first_run_baselines_and_applies_missing(self, tmp_path):
        db = tmp_path / 'old.db'
        _make_db(db, OLD_DB)

        applied, baseline = migrate.run_migrations(str(db))

        # 缺的 4 列 + v1.10.0 产物两表 + v1.12.0 来源状态两列被补上；其余已具备的项（automation 两表 + 9 列）打基线
        assert applied == 8
        assert baseline == len(migrate.MIGRATIONS) - 8
        assert 'provenance_refs' in _cols(db, 'wiki_page')
        assert 'status' in _cols(db, 'todo_item')
        assert 'automation_task' in _tables(db)
        assert 'schema_version' in _tables(db)
        # v1.8.0 D0：traveler 三表不再创建
        assert 'traveler_chat' not in _tables(db)
        assert 'traveler_event' not in _tables(db)
        assert 'traveler_run' not in _tables(db)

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
        _make_db(db, OLD_DB + WIKI_TODO_MISSING)

        applied, baseline = migrate.run_migrations(str(db))
        # 现代库已具备历史全部项 → 打基线；产物两表/两列在旧 fixture 里没有，属正常增量
        assert applied == 4
        assert baseline == len(migrate.MIGRATIONS) - 4

        applied2, baseline2 = migrate.run_migrations(str(db))
        assert (applied2, baseline2) == (0, 0)


class TestTravelerCleanup:
    """v1.8.0 D0：traveler_* 残留表删除（备份 / 干跑 / 幂等 / 数据无损）。"""

    def test_drop_legacy_tables_with_backup(self, tmp_path):
        db = tmp_path / 'sseditor.db'
        _make_db(db, OLD_DB + WIKI_TODO_MISSING + _TRAVELER_LEGACY + _TRAVELER_LEGACY_ROWS)

        removed, total, backup = migrate.cleanup_traveler_tables(str(db))

        assert removed == list(migrate._TRAVELER_LEGACY_TABLES)
        assert total == 4  # traveler_chat 1 + traveler_event 2 + traveler_run 1
        assert backup is not None and os.path.isfile(backup)
        # 备份落同目录（instance/）且命名符合 sseditor.db.bak-<ts>
        assert os.path.basename(backup).startswith('sseditor.db.bak-')
        assert os.path.dirname(backup) == os.path.dirname(str(db))
        # 三表已删，其余表无损
        tables = _tables(db)
        assert not set(migrate._TRAVELER_LEGACY_TABLES) & tables
        assert {'wiki_page', 'todo_item', 'automation_task',
                'automation_task_run'} <= tables
        # 备份文件内容 = 迁移前完整库（含 traveler 表）
        assert set(migrate._TRAVELER_LEGACY_TABLES) <= _tables(backup)

    def test_cleanup_idempotent_noop(self, tmp_path):
        db = tmp_path / 'sseditor.db'
        _make_db(db, OLD_DB + _TRAVELER_LEGACY + _TRAVELER_LEGACY_ROWS)

        migrate.cleanup_traveler_tables(str(db))
        baks_after_first = _bak_files(db)

        removed, total, backup = migrate.cleanup_traveler_tables(str(db))
        assert (removed, total, backup) == ([], 0, None)
        # 第二次不重复备份
        assert _bak_files(db) == baks_after_first

    def test_cleanup_check_is_dry_run(self, tmp_path):
        db = tmp_path / 'sseditor.db'
        _make_db(db, OLD_DB + _TRAVELER_LEGACY + _TRAVELER_LEGACY_ROWS)
        mtime_before = os.path.getmtime(str(db))

        removed, total, backup = migrate.cleanup_traveler_tables(
            str(db), check=True)

        assert removed == list(migrate._TRAVELER_LEGACY_TABLES)
        assert total == 4
        assert backup is None
        # 不改库：表仍在、mtime 不变、无备份文件
        assert set(migrate._TRAVELER_LEGACY_TABLES) <= _tables(db)
        assert os.path.getmtime(str(db)) == mtime_before
        assert _bak_files(db) == []

    def test_run_migrations_triggers_cleanup(self, tmp_path):
        db = tmp_path / 'sseditor.db'
        _make_db(db, OLD_DB + WIKI_TODO_MISSING + _TRAVELER_LEGACY + _TRAVELER_LEGACY_ROWS)

        migrate.run_migrations(str(db))

        assert not set(migrate._TRAVELER_LEGACY_TABLES) & _tables(db)
        # 备份已生成
        assert len(_bak_files(db)) == 1


class TestEdgeCases:
    def test_missing_db_file_returns_zero(self, tmp_path):
        assert migrate.run_migrations(str(tmp_path / 'nope.db')) == (0, 0)

    def test_empty_db_creates_tables(self, tmp_path):
        # 空库（无任何表）：列迁移按"表不存在视为满足"打基线，建表迁移执行
        db = tmp_path / 'empty.db'
        _make_db(db, ["CREATE TABLE keepme (id INTEGER PRIMARY KEY)"])

        applied, baseline = migrate.run_migrations(str(db))
        # automation_task/run 建表 + schedule_config 补列 + 产物两表/两列
        assert applied == 7
        assert 'automation_task' in _tables(db)
        assert 'schedule_config' in _cols(db, 'automation_task')
        # 已有的无关表不受影响
        assert 'keepme' in _tables(db)
        assert 'traveler_chat' not in _tables(db)

    def test_partial_columns_only_missing_ones_applied(self, tmp_path):
        # 半迁移库：wiki_page 只有部分新列 → 只补缺的
        db = tmp_path / 'partial.db'
        _make_db(db, OLD_DB + [
            "ALTER TABLE wiki_page ADD COLUMN provenance_refs TEXT DEFAULT '[]'",
        ])

        applied, _ = migrate.run_migrations(str(db))
        # review_status / author / todo_item.status + 产物两表/两列
        assert applied == 7
        cols = _cols(db, 'wiki_page')
        assert {'provenance_refs', 'review_status', 'author'} <= cols


class TestDeadMigrationsDropped:
    def test_no_scenario_node_or_task_state_entries(self):
        ids = {m['id'] for m in migrate.MIGRATIONS}
        assert not any('scenario_node' in i for i in ids)
        assert not any('task_state' in i for i in ids)

    def test_no_traveler_migrations_left(self):
        """A4：traveler 三表的建表/索引/收口迁移项全部移除。"""
        ids = {m['id'] for m in migrate.MIGRATIONS}
        assert not any(i.startswith('traveler_') for i in ids)

