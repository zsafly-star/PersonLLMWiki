"""traveler-svc 数据库迁移测试（v1.5.0 P1 R1.3，蓝本 PLW tests/common/test_migrate.py）。

domain/migrate 只管 traveler_chat / traveler_event 两表 + 2 索引 + schema_version
（不含 traveler_run：遗留表由 db.create_all() 建，导入脚本跳过）。
"""
import sqlite3

from domain import migrate


def _make_db(path, stmts):
    conn = sqlite3.connect(str(path))
    try:
        for s in stmts:
            conn.execute(s)
        conn.commit()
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


class TestFreshDb:
    def test_empty_db_applies_all_six(self, tmp_path):
        # 空库（仅无关表）：6 项全 applied（P3 前两表两索引 + traveler_job 两项）
        db = tmp_path / 'empty.db'
        _make_db(db, ["CREATE TABLE keepme (id INTEGER PRIMARY KEY)"])

        applied, baseline = migrate.run_migrations(str(db))
        assert applied == 6
        assert baseline == 0
        assert {'traveler_chat', 'traveler_event',
                'traveler_job', 'schema_version'} <= _tables(db)
        assert {'idx_chat_ticket', 'idx_chat_session', 'idx_job_due'} <= _indexes(db)
        assert 'keepme' in _tables(db)  # 无关表不受影响

    def test_second_run_is_noop(self, tmp_path):
        db = tmp_path / 'empty.db'
        _make_db(db, ["CREATE TABLE keepme (id INTEGER PRIMARY KEY)"])
        migrate.run_migrations(str(db))

        assert migrate.run_migrations(str(db)) == (0, 0)


class TestPartialDb:
    def test_chat_table_baselines_event_applies(self, tmp_path):
        # 半迁移库：已有 traveler_chat（无索引）→ chat 表打基线，其余 applied
        db = tmp_path / 'partial.db'
        _make_db(db, ["""CREATE TABLE traveler_chat (
            id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL,
            started_at TEXT, dsh_session_id TEXT)"""])

        applied, baseline = migrate.run_migrations(str(db))
        assert applied == 5  # 两索引 + traveler_event + traveler_job 两项
        assert baseline == 1  # traveler_chat.table
        assert 'traveler_event' in _tables(db)

    def test_schema_version_rows_match_migrations(self, tmp_path):
        db = tmp_path / 'empty.db'
        _make_db(db, [])
        migrate.run_migrations(str(db))

        conn = sqlite3.connect(str(db))
        try:
            ids = {row[0] for row in conn.execute('SELECT id FROM schema_version')}
        finally:
            conn.close()
        assert ids == {m['id'] for m in migrate.MIGRATIONS}


class TestEdgeCases:
    def test_missing_db_file_returns_zero(self, tmp_path):
        assert migrate.run_migrations(str(tmp_path / 'nope.db')) == (0, 0)

    def test_migration_ids_are_traveler_only(self):
        # traveler_run 不在迁移清单（遗留表不归 migrate 管）
        ids = {m['id'] for m in migrate.MIGRATIONS}
        assert ids == {'traveler_chat.table', 'traveler_chat.idx_ticket',
                       'traveler_chat.idx_session', 'traveler_event.table',
                       'traveler_job.table', 'traveler_job.idx_due'}
