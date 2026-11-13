"""traveler-svc 按需拉起测试（v1.5.0 P1 R1.7 / A15）。

对应 §11.8.5 自测 1–6 的自动化形态：monkeypatch svc_alive / Popen，
断言**调用次数与 pid 文件内容**（不只断言字符串）。
所有用例用 tmp_path 做数据根（TRAVELER_SVC_HOME），不碰真实 ~/.traveler。
"""
import json
import os
import sys

from domains.shell.traveler import svc  # noqa: E402


class _FakeProc:
    pid = 4321
    terminated = 0

    def terminate(self):
        self.terminated += 1


class _Spawner:
    """测试替身：记录 svc_alive / Popen 调用次数与探活节奏。"""

    def __init__(self, alive_after=3):
        self.alive_after = alive_after  # 第 N 次探活起返回 True
        self.alive_calls = 0
        self.popen_calls = 0
        self.proc = _FakeProc()
        self.Popen_args = None

    def alive(self, timeout=0.5):
        self.alive_calls += 1
        return self.alive_calls >= self.alive_after

    def popen(self, *args, **kwargs):
        self.popen_calls += 1
        self.Popen_args = (args, kwargs)
        return self.proc


def _setup(tmp_path, monkeypatch, spawner, svc_dir=None, create_dir=True):
    monkeypatch.setenv('TRAVELER_SVC_HOME', str(tmp_path))
    monkeypatch.delenv('TRAVELER_SVC_AUTOSTART', raising=False)
    monkeypatch.delenv('TRAVELER_SVC_AUTOSTOP', raising=False)
    monkeypatch.setattr(svc, 'svc_alive', spawner.alive)
    monkeypatch.setattr(svc, 'Popen', spawner.popen)
    monkeypatch.setattr(svc, 'spawn_wait', lambda: 8.0)
    # v1.5.3：本文件只测拉起/复用机制，版本核对由 test_svc_version.py 覆盖
    monkeypatch.setattr(svc, '_check_version_once', lambda: None)
    d = svc_dir or str(tmp_path / 'svcdir')
    if create_dir:
        os.makedirs(d, exist_ok=True)
    monkeypatch.setattr(svc, 'SVC_DIR', d)
    return d


def _read_pid(tmp_path):
    with open(os.path.join(str(tmp_path), 'svc.pid'), 'r', encoding='utf-8') as f:
        return json.load(f)


class TestScenarioSpawn:
    """场景 1/2：探活失败 → 拉起一次；再访问不重复 spawn。"""

    def test_spawn_writes_pid_file_and_log_header(self, tmp_path, monkeypatch):
        sp = _Spawner(alive_after=3)  # 锁外 False、锁内 False、spawn 后 True
        _setup(tmp_path, monkeypatch, sp)
        alive, started, detail = svc.ensure_svc()
        assert (alive, started) == (True, True)
        assert 'spawned in' in detail
        assert sp.popen_calls == 1
        # pid 文件内容（不是只看存在）
        p = _read_pid(tmp_path)
        assert p['pid'] == 4321
        assert p['port'] == 8091
        assert p['started_by'] == 'plw'
        assert p['started_at']
        # 日志头行
        log = os.path.join(str(tmp_path), 'logs', 'svc.log')
        with open(log, 'r', encoding='utf-8') as f:
            first = f.readline()
        assert 'spawn by PLW, port=8091' in first
        # spawn 参数：固定本仓目录、CREATE_NO_WINDOW、UTF-8
        _args, kwargs = sp.Popen_args
        assert kwargs['cwd'] == str(tmp_path / 'svcdir')
        assert kwargs['env']['PYTHONIOENCODING'] == 'utf-8'
        assert 'TRAVELER_SVC_HOME' in kwargs['env']

    def test_second_visit_does_not_respawn(self, tmp_path, monkeypatch):
        sp = _Spawner(alive_after=3)
        _setup(tmp_path, monkeypatch, sp)
        svc.ensure_svc()
        pid_before = _read_pid(tmp_path)
        # 第二次访问：探活直接成功 → 不再 spawn，pid 不变，无新日志头行
        alive, started, detail = svc.ensure_svc()
        assert (alive, started, detail) == (True, False, 'already running')
        assert sp.popen_calls == 1
        assert _read_pid(tmp_path) == pid_before
        with open(os.path.join(str(tmp_path), 'logs', 'svc.log'),
                  'r', encoding='utf-8') as f:
            assert f.read().count('spawn by PLW') == 1


class TestScenarioReuse:
    """场景 3：pid 文件在、进程活、端口通 → 复用，不覆盖 pid 文件。"""

    def test_reuse_existing_pid_without_overwrite(self, tmp_path, monkeypatch):
        sp = _Spawner(alive_after=10 ** 9)  # 探活恒失败
        _setup(tmp_path, monkeypatch, sp)
        monkeypatch.setattr(svc, 'port_reachable', lambda port, timeout=0.3: True)
        manual = {'pid': os.getpid(), 'port': 18092,
                  'started_at': '2026-11-01T10:00:00', 'started_by': 'manual'}
        with open(os.path.join(str(tmp_path), 'svc.pid'), 'w',
                  encoding='utf-8') as f:
            json.dump(manual, f)
        alive, started, detail = svc.ensure_svc()
        assert (alive, started, detail) == (True, False, 'reused existing pid')
        assert sp.popen_calls == 0
        assert _read_pid(tmp_path) == manual  # 未被覆盖

    def test_stale_pid_not_reused_and_respawns(self, tmp_path, monkeypatch):
        """pid 文件在但进程已死 → 不复用，走正常 spawn。"""
        sp = _Spawner(alive_after=3)
        _setup(tmp_path, monkeypatch, sp)
        monkeypatch.setattr(svc, 'port_reachable', lambda port, timeout=0.3: False)
        stale = {'pid': 999999, 'port': 8091,
                 'started_at': '2026-10-01T10:00:00', 'started_by': 'plw'}
        with open(os.path.join(str(tmp_path), 'svc.pid'), 'w',
                  encoding='utf-8') as f:
            json.dump(stale, f)
        alive, started, _ = svc.ensure_svc()
        assert (alive, started) == (True, True)
        assert sp.popen_calls == 1
        assert _read_pid(tmp_path)['pid'] == 4321  # 覆盖为本次 spawn


class TestScenarioDisabled:
    """场景 4：AUTOSTART=0 → 不拉起，走提示页语义。"""

    def test_autostart_disabled_skips_spawn(self, tmp_path, monkeypatch):
        sp = _Spawner(alive_after=10 ** 9)
        _setup(tmp_path, monkeypatch, sp)
        monkeypatch.setenv('TRAVELER_SVC_AUTOSTART', '0')
        alive, started, detail = svc.ensure_svc()
        assert (alive, started, detail) == (False, False, 'autostart disabled')
        assert sp.popen_calls == 0
        assert not os.path.exists(os.path.join(str(tmp_path), 'svc.pid'))


class TestScenarioMissingDir:
    """场景 5：traveler-svc/ 目录缺失 → 200 提示页语义，不 500、无僵尸 pid。"""

    def test_svc_dir_missing_returns_reason(self, tmp_path, monkeypatch):
        sp = _Spawner(alive_after=10 ** 9)
        _setup(tmp_path, monkeypatch, sp, svc_dir=str(tmp_path / 'nope'),
               create_dir=False)
        alive, started, detail = svc.ensure_svc()
        assert alive is False and started is False
        assert detail.startswith('svc dir missing:')
        assert sp.popen_calls == 0
        # 无僵尸 pid：失败路径不写 pid 文件
        assert not os.path.exists(os.path.join(str(tmp_path), 'svc.pid'))

    def test_frozen_build_never_spawns(self, tmp_path, monkeypatch):
        sp = _Spawner(alive_after=10 ** 9)
        _setup(tmp_path, monkeypatch, sp)
        monkeypatch.setattr(sys, 'frozen', True, raising=False)
        alive, started, detail = svc.ensure_svc()
        assert (alive, started, detail) == (False, False, 'frozen build: cannot spawn')
        assert sp.popen_calls == 0


class TestScenarioTimeout:
    """spawn 超时：不 kill（进程可能还在起）。"""

    def test_spawn_timeout_keeps_process_alive(self, tmp_path, monkeypatch):
        sp = _Spawner(alive_after=10 ** 9)  # 探活始终失败 → 超时
        _setup(tmp_path, monkeypatch, sp)
        monkeypatch.setattr(svc, 'spawn_wait', lambda: 0.4)
        alive, started, detail = svc.ensure_svc()
        assert (alive, started) == (False, True)
        assert 'spawn timeout' in detail
        assert sp.popen_calls == 1
        assert sp.proc.terminated == 0  # 不 kill


class TestLockDoubleCheck:
    """锁内二次检查：锁外探活失败、锁内成功 → 不 spawn。"""

    def test_second_check_inside_lock_prevents_spawn(self, tmp_path, monkeypatch):
        sp = _Spawner(alive_after=2)  # 第 1 次（锁外）False、第 2 次（锁内）True
        _setup(tmp_path, monkeypatch, sp)
        alive, started, detail = svc.ensure_svc()
        assert (alive, started, detail) == (True, False, 'already running')
        assert sp.popen_calls == 0


class TestSvcDirPath:
    """SVC_DIR 默认指向 apps/traveler-svc/（防上溯层级回归）。"""

    def test_svc_dir_points_to_repo_traveler_svc(self):
        assert svc.SVC_DIR.endswith(os.path.join('apps', 'traveler-svc'))
        assert os.path.isfile(os.path.join(svc.SVC_DIR, 'app.py'))
        assert not svc.SVC_DIR.endswith(os.path.join('apps', 'plw', 'traveler-svc'))


class TestAutostop:
    """场景 6：AUTOSTOP 只收 started_by='plw' 的 pid。"""

    def test_autostop_kills_plw_spawned_only(self, tmp_path, monkeypatch):
        monkeypatch.setenv('TRAVELER_SVC_HOME', str(tmp_path))
        kills = []
        monkeypatch.setattr(svc, 'pid_running', lambda pid: True)
        monkeypatch.setattr(svc, '_terminate', lambda pid: kills.append(pid))

        def _write(by):
            with open(os.path.join(str(tmp_path), 'svc.pid'), 'w',
                      encoding='utf-8') as f:
                json.dump({'pid': 4321, 'port': 8091,
                           'started_at': 't', 'started_by': by}, f)

        _write('plw')
        svc._autostop()
        assert kills == [4321]
        assert not os.path.exists(os.path.join(str(tmp_path), 'svc.pid'))

        # 手工起的实例一律不动
        _write('manual')
        svc._autostop()
        assert kills == [4321]
        assert _read_pid(tmp_path)['started_by'] == 'manual'

    def test_pid_running_detects_self_and_not_fabricated(self):
        assert svc.pid_running(os.getpid()) is True
        assert svc.pid_running(999999) is False
        assert svc.pid_running(0) is False
