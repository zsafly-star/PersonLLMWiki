"""traveler-svc 版本一致性测试（v1.5.3 · P1）。

对应任务 §5 判据 A1–A5 的自动化形态：monkeypatch 版本来源/归属/运行数，
直接调 svc._check_version_once()，断言 classify/action 与提示文案，
以及日志行（classify=… action=…）。

不碰真实 ~/.traveler、不做真实 HTTP/重启：全部通过 monkeypatch 隔离。
"""
import os

from domains.shell.traveler import svc  # noqa: E402


def _reset_state(monkeypatch):
    """D5 模块级状态归零（monkeypatch 自动还原，避免跨用例泄漏）。"""
    monkeypatch.setattr(svc, '_version_checked', False)
    monkeypatch.setattr(svc, '_pending_hint', None)


def _setup(monkeypatch, started_by, local, version, running):
    """注入版本核对所需的全部外部依赖，返回日志捕获列表。"""
    monkeypatch.setattr(svc, 'read_pid', lambda: {
        'pid': 4321, 'port': 8091, 'started_by': started_by})
    monkeypatch.setattr(svc, '_local_version', lambda: local)
    monkeypatch.setattr(svc, '_svc_version', lambda: version)
    monkeypatch.setattr(svc, '_svc_running_count', lambda: running)
    logs = []
    monkeypatch.setattr(svc, '_log', lambda msg: logs.append(msg))
    _reset_state(monkeypatch)
    return logs


def _assert_logged(logs, classify, action):
    assert any('classify=%s' % classify in l and 'action=%s' % action in l
               for l in logs), '日志缺 classify=%s action=%s：%r' % (
                   classify, action, logs)


class TestSame:
    """A1：版本一致 → 无动作、无提示。"""

    def test_same_version_keeps(self, tmp_path, monkeypatch):
        logs = _setup(monkeypatch, 'plw', '0.5.0', '0.5.0', 0)
        hint = svc._check_version_once()
        assert hint is None
        assert svc.pending_hint() is None
        _assert_logged(logs, 'same', 'keep')


class TestStalePlw:
    """A2/A3：旧版本 + 自属（started_by=plw）→ 按 running 决定重启或提示。"""

    def test_stale_plw_no_running_restarts(self, tmp_path, monkeypatch):
        logs = _setup(monkeypatch, 'plw', '0.5.0', '0.4.0', 0)
        restarted = []
        monkeypatch.setattr(
            svc, '_restart', lambda v, l, pid: restarted.append((v, l, pid)) or None)
        hint = svc._check_version_once()
        assert hint is None
        assert restarted == [('0.4.0', '0.5.0', 4321)]
        _assert_logged(logs, 'stale_plw', 'restart')

    def test_stale_plw_with_running_hints(self, tmp_path, monkeypatch):
        logs = _setup(monkeypatch, 'plw', '0.5.0', '0.4.0', 2)
        hint = svc._check_version_once()
        assert hint and '2 个正在执行' in hint
        _assert_logged(logs, 'stale_plw', 'hint')


class TestStaleManual:
    """A5：旧版本 + 手工起（started_by=manual）→ 不杀、提示。"""

    def test_stale_manual_hints_without_restart(self, tmp_path, monkeypatch):
        logs = _setup(monkeypatch, 'manual', '0.5.0', '0.4.0', 0)
        restarted = []
        monkeypatch.setattr(
            svc, '_restart', lambda v, l, pid: restarted.append((v, l, pid)) or None)
        hint = svc._check_version_once()
        assert hint and '手动重启' in hint
        assert restarted == []
        _assert_logged(logs, 'stale_manual', 'hint')


class TestUnknown:
    """A4：无版本接口（version=None）→ unknown，按归属处置。"""

    def test_unknown_manual_hints(self, tmp_path, monkeypatch):
        logs = _setup(monkeypatch, 'manual', '0.5.0', None, None)
        hint = svc._check_version_once()
        assert hint and '手动重启' in hint and '旧版本' in hint
        _assert_logged(logs, 'unknown', 'hint')

    def test_unknown_plw_no_running_restarts(self, tmp_path, monkeypatch):
        logs = _setup(monkeypatch, 'plw', '0.5.0', None, 0)
        restarted = []
        monkeypatch.setattr(
            svc, '_restart', lambda v, l, pid: restarted.append((v, l, pid)) or None)
        hint = svc._check_version_once()
        assert hint is None
        assert restarted == [(None, '0.5.0', 4321)]
        _assert_logged(logs, 'unknown', 'restart')

    def test_unknown_plw_running_unknown_hints(self, tmp_path, monkeypatch):
        # running 接口不可用（None）→ 视为非零，不重启只提示
        logs = _setup(monkeypatch, 'plw', '0.5.0', None, None)
        hint = svc._check_version_once()
        assert hint and '旧版本' in hint
        _assert_logged(logs, 'unknown', 'hint')


class TestCheckOnce:
    """D5：同一 PLW 进程内只判断一次（版本来源只探一次）。"""

    def test_version_source_probed_once(self, tmp_path, monkeypatch):
        _setup(monkeypatch, 'plw', '0.5.0', '0.5.0', 0)
        calls = {'n': 0}

        def counting():
            calls['n'] += 1
            return '0.5.0'

        monkeypatch.setattr(svc, '_svc_version', counting)
        svc._check_version_once()
        svc._check_version_once()
        assert calls['n'] == 1


class TestRestart:
    """A2 的底层动作：terminate → 等端口释放 → _spawn → 再探活并确认版本。"""

    def test_restart_success_logs_restarted(self, tmp_path, monkeypatch):
        killed, spawned = [], []
        monkeypatch.setattr(svc, 'pid_running', lambda pid: True)
        monkeypatch.setattr(svc, '_terminate', lambda pid: killed.append(pid))
        monkeypatch.setattr(svc, '_svc_port', lambda: 8091)
        monkeypatch.setattr(svc, 'port_reachable', lambda port, timeout=0.3: False)
        monkeypatch.setattr(svc, '_spawn', lambda: spawned.append(1))
        monkeypatch.setattr(svc, 'spawn_wait', lambda: 1.0)
        monkeypatch.setattr(svc, 'svc_alive', lambda timeout=0.5: True)
        monkeypatch.setattr(svc, '_svc_version', lambda: '0.5.0')
        logs = []
        monkeypatch.setattr(svc, '_log', lambda msg: logs.append(msg))

        hint = svc._restart('0.4.0', '0.5.0', 4321)
        assert hint is None
        assert killed == [4321]
        assert spawned == [1]
        assert any('restarted 0.4.0→0.5.0' in l for l in logs)

    def test_restart_not_converged_hints(self, tmp_path, monkeypatch):
        killed, spawned = [], []
        monkeypatch.setattr(svc, 'pid_running', lambda pid: True)
        monkeypatch.setattr(svc, '_terminate', lambda pid: killed.append(pid))
        monkeypatch.setattr(svc, '_svc_port', lambda: 8091)
        monkeypatch.setattr(svc, 'port_reachable', lambda port, timeout=0.3: False)
        monkeypatch.setattr(svc, '_spawn', lambda: spawned.append(1))
        monkeypatch.setattr(svc, 'spawn_wait', lambda: 1.0)
        monkeypatch.setattr(svc, 'svc_alive', lambda timeout=0.5: True)
        monkeypatch.setattr(svc, '_svc_version', lambda: '0.4.0')  # 仍旧版本
        logs = []
        monkeypatch.setattr(svc, '_log', lambda msg: logs.append(msg))

        hint = svc._restart('0.4.0', '0.5.0', 4321)
        assert hint and '仍不一致' in hint
        assert killed == [4321]
        assert spawned == [1]  # 只拉起一次（D4：最多 1 次）
        assert any('restart did not converge' in l for l in logs)


class TestHintEndpoint:
    """v1.5.3 提示条只读端点：不触发拉起，返回当前 pending_hint。"""

    def test_svc_hint_returns_pending_hint(self, client_full, monkeypatch):
        monkeypatch.setattr(svc, '_pending_hint', '需要手动重启')
        resp = client_full.get('/api/traveler/svc_hint')
        assert resp.status_code == 200
        assert resp.get_json()['data']['hint'] == '需要手动重启'

    def test_svc_hint_none_by_default(self, client_full, monkeypatch):
        monkeypatch.setattr(svc, '_pending_hint', None)
        resp = client_full.get('/api/traveler/svc_hint')
        assert resp.status_code == 200
        assert resp.get_json()['data']['hint'] is None


class _FakeChildProc:
    pid = 777


class TestLogSeparation:
    """R1.1：子进程 stdout 独立到 svc.out.log，不覆盖 svc.log 的 PLW 结构化行。"""

    def test_child_stdout_does_not_overwrite_svc_log(self, tmp_path, monkeypatch):
        monkeypatch.setenv('TRAVELER_SVC_HOME', str(tmp_path))
        monkeypatch.setattr(svc, 'SVC_DIR', str(tmp_path / 'svcdir'))
        os.makedirs(str(tmp_path / 'svcdir'), exist_ok=True)

        def fake_popen(argv, stdout=None, stderr=None, **kwargs):
            # 模拟子进程往自己的 stdout 反复写日志（等价真实轮询覆盖场景）
            if stdout is not None:
                stdout.write('[svc-child] poll log 1\n')
                stdout.flush()
            return _FakeChildProc()

        monkeypatch.setattr(svc, 'Popen', fake_popen)

        # 父进程先落一条结构化日志，再 spawn（子进程随后写自己的 stdout）
        svc._log('[svc] classify=stale_plw version=0.4.0 local=0.5.0 action=restart')
        svc._spawn()

        with open(svc.log_file(), 'r', encoding='utf-8') as f:
            svc_log = f.read()
        assert 'classify=stale_plw' in svc_log
        assert 'spawn by PLW' in svc_log
        assert '[svc-child]' not in svc_log  # 子进程输出不落 svc.log

        with open(svc.svc_out_log(), 'r', encoding='utf-8') as f:
            out_log = f.read()
        assert '[svc-child]' in out_log
