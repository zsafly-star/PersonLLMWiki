"""cards 清理与导入工具测试（v1.5.0 第二批 R1.8 / §11.8.5 场景 7、8）。

覆盖：
- ensure_dirs 不再创建 cards/（v1.3.0 遗留停用）
- 导入工具：源有 cards/ → 报告单列跳过行、目标不出现 cards/
- 导入幂等：连跑两次第二次文件「新增 0」
"""
import os
import sqlite3

from domain.seed import ensure_dirs
from tools import import_from_plw


def _make_src(tmp_path, with_cards=True):
    """造一个最小 PLW 数据根：4 目录各 1 文件 + cards（可选）+ 两表 DB。"""
    traveler = tmp_path / 'plw' / 'traveler'
    for sub, name in (('roles', 'proposer.yaml'), ('routes', 'bugfix.yaml'),
                      ('demands', 'D001.md'), ('tickets', 'T001.md')):
        d = traveler / sub
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text('x: 1\n', encoding='utf-8')
    if with_cards:
        cards = traveler / 'cards'
        cards.mkdir(exist_ok=True)
        (cards / 'T001.md').write_text('# 旧卡\n', encoding='utf-8')

    db_path = tmp_path / 'plw' / 'instance' / 'sseditor.db'
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("""CREATE TABLE traveler_chat (
        id INTEGER PRIMARY KEY, ticket_id TEXT, parent_id INTEGER, step TEXT,
        role_id TEXT, dsh_session_id TEXT, status TEXT, verdict TEXT,
        verdict_raw TEXT, code INTEGER, started_at TEXT, finished_at TEXT,
        tokens_in INTEGER, tokens_out INTEGER)""")
    conn.execute("""CREATE TABLE traveler_event (
        chat_id INTEGER, seq INTEGER, type TEXT, payload TEXT, ts TEXT)""")
    conn.execute("INSERT INTO traveler_chat (id, ticket_id, status) VALUES (1, 'T001', 'done')")
    conn.execute("INSERT INTO traveler_event VALUES (1, 1, 'text', '{}', 't1')")
    conn.commit()
    conn.close()
    return tmp_path / 'plw'


class TestEnsureDirs:
    def test_new_home_has_no_cards_dir(self, tmp_path):
        """R1.8：新数据根不出现 cards/（§11.8.5 场景 8）。"""
        ensure_dirs(str(tmp_path))
        assert os.path.isdir(str(tmp_path / 'roles'))
        assert os.path.isdir(str(tmp_path / 'locks'))
        assert not os.path.exists(str(tmp_path / 'cards'))


class TestImportCardsSkipped:
    def test_cards_not_copied_and_reported(self, tmp_path, capsys):
        """源有 cards/ → 不拷贝、报告单列一行（场景 7/8）。"""
        src = _make_src(tmp_path, with_cards=True)
        dst = tmp_path / 'svc'
        dst.mkdir()
        import_from_plw.import_files(str(src / 'traveler'), str(dst))
        # 跳过行由 main 打印，这里直接调用 main 覆盖完整输出
        import_from_plw.import_db(
            str(src / 'instance' / 'sseditor.db'), str(dst / 'traveler.db'))
        out = capsys.readouterr().out
        assert 'roles: 新增 1' in out
        assert not os.path.exists(str(dst / 'cards'))
        assert os.path.isfile(str(dst / 'tickets' / 'T001.md'))

    def test_main_reports_cards_skip_line(self, tmp_path, capsys, monkeypatch):
        """main() 完整跑：报告含「cards 已跳过」且幂等（场景 7）。"""
        src = _make_src(tmp_path, with_cards=True)
        dst = tmp_path / 'svc'
        monkeypatch.setattr('sys.argv', [
            'import_from_plw.py',
            '--plw-home', str(src), '--svc-home', str(dst)])
        import_from_plw.main()
        out1 = capsys.readouterr().out
        assert 'cards 已跳过（v1.3.0 遗留，不导入）' in out1
        assert not os.path.exists(str(dst / 'cards'))

        import_from_plw.main()
        out2 = capsys.readouterr().out
        assert '新增 0' in out2
        assert 'cards 已跳过' in out2

    def test_no_cards_in_source_no_skip_line(self, tmp_path, capsys, monkeypatch):
        """源无 cards/ → 不打跳过行（避免误导）。"""
        src = _make_src(tmp_path, with_cards=False)
        dst = tmp_path / 'svc'
        monkeypatch.setattr('sys.argv', [
            'import_from_plw.py',
            '--plw-home', str(src), '--svc-home', str(dst)])
        import_from_plw.main()
        assert 'cards 已跳过' not in capsys.readouterr().out


class TestImportIdempotent:
    def test_second_run_adds_zero(self, tmp_path, capsys):
        """连跑两次：第二次 4 目录全部「新增 0」。"""
        src = _make_src(tmp_path, with_cards=False)
        dst = tmp_path / 'svc'
        dst.mkdir()
        import_from_plw.import_files(str(src / 'traveler'), str(dst))
        import_from_plw.import_files(str(src / 'traveler'), str(dst))
        out = capsys.readouterr().out
        assert out.count('新增 0, 已存在跳过 1') == 4


class TestDryRunNoSideEffect:
    def test_dry_run_creates_no_dirs(self, tmp_path, capsys, monkeypatch):
        """R2.6①：--dry-run 不在目标根建任何目录（观察项 1）。"""
        src = _make_src(tmp_path, with_cards=False)
        dst = tmp_path / 'svc'
        monkeypatch.setattr('sys.argv', [
            'import_from_plw.py', '--dry-run',
            '--plw-home', str(src), '--svc-home', str(dst)])
        import_from_plw.main()
        out = capsys.readouterr().out
        assert 'dry-run' in out
        assert not dst.exists()
