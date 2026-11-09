"""traveler-svc 数据库迁移测试（v1.5.0 P1 R1.3 → v1.6.0 P2 D13/D14，蓝本 PLW tests/common/test_migrate.py）。

domain/migrate 只管 traveler_chat / traveler_event 两表 + 索引 + traveler_job 两项 +
schema_version（不含 traveler_run：遗留表由 db.create_all() 建，导入脚本跳过）。

P2 新增（D13/D14）：
- traveler_chat.manual：老库 ticket_id NOT NULL / 无 project → 12-step 重建表；
- 真跑迁移前自动备份 traveler.db.bak-<ts>；--check 干跑不改库。
"""
import glob
import os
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


def _chat_columns(path):
    """PRAGMA table_info(traveler_chat) → {col_name: {'notnull': int, 'type': str}}。"""
    conn = sqlite3.connect(str(path))
    try:
        cols = conn.execute("PRAGMA table_info(traveler_chat)").fetchall()
        return {c[1]: {'notnull': c[3], 'type': c[2]} for c in cols}
    finally:
        conn.close()


def _chat_rows(path):
    """SELECT id/ticket_id/dsh_session_id/started_at（A16 逐字段比对用）。"""
    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute(
            "SELECT id, ticket_id, dsh_session_id, started_at "
            "FROM traveler_chat ORDER BY id").fetchall()
        return [{'id': r[0], 'ticket_id': r[1],
                 'dsh_session_id': r[2], 'started_at': r[3]} for r in rows]
    finally:
        conn.close()


# P2 迁移前的旧结构（ticket_id NOT NULL、无 project），供「半迁移库」与
# 数据不丢（A16）用例造数——与 v1.5.x 生产库逐列一致。
_OLD_CHAT_DDL = """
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


class TestFreshDb:
    def test_empty_db_applies_migrations(self, tmp_path):
        # 空库（仅无关表）：7 项全跑，6 applied + 1 baseline（traveler_chat.manual
        # 在 table 项建出目标结构后打基线）
        db = tmp_path / 'empty.db'
        _make_db(db, ["CREATE TABLE keepme (id INTEGER PRIMARY KEY)"])

        applied, baseline = migrate.run_migrations(str(db))
        assert applied == 6
        assert baseline == 1
        assert {'traveler_chat', 'traveler_event',
                'traveler_job', 'schema_version'} <= _tables(db)
        assert {'idx_chat_ticket', 'idx_chat_session', 'idx_job_due'} <= _indexes(db)
        assert 'keepme' in _tables(db)  # 无关表不受影响

        # A15：目标结构已就位（ticket_id 可空 + project 列存在）
        cols = _chat_columns(db)
        assert 'project' in cols
        assert cols['ticket_id']['notnull'] == 0

    def test_second_run_is_noop(self, tmp_path):
        db = tmp_path / 'empty.db'
        _make_db(db, ["CREATE TABLE keepme (id INTEGER PRIMARY KEY)"])
        migrate.run_migrations(str(db))

        assert migrate.run_migrations(str(db)) == (0, 0)


class TestPartialDb:
    def test_chat_table_baselines_manual_rebuilds(self, tmp_path):
        # 半迁移库：已有旧结构 traveler_chat（ticket_id NOT NULL、无 project、无索引）
        # → chat 表打基线，manual 12-step 重建，其余 applied
        db = tmp_path / 'partial.db'
        _make_db(db, [_OLD_CHAT_DDL])

        applied, baseline = migrate.run_migrations(str(db))
        assert applied == 6  # 两索引 + manual 重建 + traveler_event + traveler_job 两项
        assert baseline == 1  # traveler_chat.table
        assert 'traveler_event' in _tables(db)

        # manual 重建后：ticket_id 可空 + project 列存在
        cols = _chat_columns(db)
        assert 'project' in cols
        assert cols['ticket_id']['notnull'] == 0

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
                       'traveler_chat.idx_session', 'traveler_chat.manual',
                       'traveler_event.table',
                       'traveler_job.table', 'traveler_job.idx_due'}


class TestManualMigration:
    def test_idempotent_after_manual(self, tmp_path):
        """A15：连跑两次，第二次 applied=0；重建后 ticket_id 可空且 project 存在。"""
        db = tmp_path / 'old.db'
        _make_db(db, [_OLD_CHAT_DDL])

        applied, _ = migrate.run_migrations(str(db))
        assert applied == 6
        assert migrate.run_migrations(str(db)) == (0, 0)

        cols = _chat_columns(db)
        assert 'project' in cols
        assert cols['ticket_id']['notnull'] == 0

    def test_data_preserved_across_rebuild(self, tmp_path):
        """A16：3 条旧 chat（含 ticket_id='T001'、含 dsh_session_id）迁移后逐字段相等。"""
        db = tmp_path / 'old.db'
        _make_db(db, [
            _OLD_CHAT_DDL,
            """INSERT INTO traveler_chat
               (id, ticket_id, parent_id, step, role_id, dsh_session_id, status,
                verdict, code, started_at, finished_at, tokens_in, tokens_out) VALUES
               ('cs001', 'T001', NULL, '制作', 'developer', 'sess-1', 'done',
                'pass', NULL, '2026-01-01T00:00:00', '2026-01-01T00:01:00', 10, 5),
               ('cs002', 'T002', NULL, '', '', 'sess-2', 'done',
                NULL, NULL, '2026-01-02T00:00:00', NULL, 0, 0),
               ('cs003', 'T003', 'cs001', '制作', 'developer', NULL, 'running',
                NULL, NULL, '2026-01-03T00:00:00', NULL, 0, 0)""",
        ])

        before = _chat_rows(db)
        migrate.run_migrations(str(db))
        after = _chat_rows(db)

        assert after == before
        assert [r['ticket_id'] for r in after] == ['T001', 'T002', 'T003']
        assert after[0]['dsh_session_id'] == 'sess-1'

    def test_check_does_not_modify_db(self, tmp_path):
        """A17：--check 干跑不改库（mtime + 行数不变），也不生成备份。"""
        db = tmp_path / 'old.db'
        _make_db(db, [_OLD_CHAT_DDL,
                      "INSERT INTO traveler_chat (id, ticket_id) VALUES ('cs001', 'T001')"])

        mtime_before = os.stat(db).st_mtime_ns
        rows_before = len(_chat_rows(db))

        migrate.run_migrations(str(db), check_only=True)

        assert os.stat(db).st_mtime_ns == mtime_before
        assert len(_chat_rows(db)) == rows_before
        assert glob.glob(str(db) + '.bak-*') == []  # 干跑不备份

    def test_real_run_creates_backup(self, tmp_path):
        """A17：真跑生成 traveler.db.bak-* 且可打开。"""
        db = tmp_path / 'old.db'
        _make_db(db, [_OLD_CHAT_DDL])

        migrate.run_migrations(str(db))

        baks = glob.glob(str(db) + '.bak-*')
        assert baks, '真跑迁移未生成备份'
        # 备份库可打开且含旧表数据（备份是迁移前的快照）
        conn = sqlite3.connect(baks[0])
        try:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
        assert 'traveler_chat' in tables
