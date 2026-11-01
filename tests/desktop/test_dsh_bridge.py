"""dsh_bridge 桥接层测试。

覆盖：
1. 版本号解析（_parse_version）
2. 版本门禁判断（version_ok）
3. 配置读写（set_config / get_config）
4. 状态机（无 DSH → not_installed；版本过低 → version_low）
"""

import os

import pytest

from common import dsh_bridge


class TestParseVersion:
    def test_parse_plain_version(self):
        assert dsh_bridge._parse_version('0.1.0-rc.6') == '0.1.0-rc.6'

    def test_parse_with_prefix(self):
        assert dsh_bridge._parse_version('@deepseek-ai/dsh/0.2.0') == '0.2.0'
        assert dsh_bridge._parse_version('dsh 0.1.0-rc.6') == '0.1.0-rc.6'

    def test_parse_empty(self):
        assert dsh_bridge._parse_version('') is None
        assert dsh_bridge._parse_version(None) is None

    def test_parse_no_version(self):
        # 匹配不到 x.y.z 时必须返回 None，绝不能把命令报错/非版本文本当版本号
        assert dsh_bridge._parse_version('unknown') is None

    def test_parse_error_text_returns_none(self):
        # 复现 DSH 误判根因：node 不在 PATH 时 dsh.cmd --version 输出报错文本
        error_text = '"node" 不是内部或外部命令，也不是可运行的程序或批处理文件。'
        assert dsh_bridge._parse_version(error_text) is None
        assert dsh_bridge._parse_version('dsfdsf 0.1.0') == '0.1.0'


class TestVersionGate:
    def test_rc6_meets_min(self):
        assert dsh_bridge.version_ok('0.1.0-rc.6') is True

    def test_rc5_below_min(self):
        assert dsh_bridge.version_ok('0.1.0-rc.5') is False

    def test_release_higher_than_prerelease(self):
        assert dsh_bridge.version_ok('0.1.0') is True

    def test_higher_versions_ok(self):
        assert dsh_bridge.version_ok('0.2.0') is True
        assert dsh_bridge.version_ok('1.0.0') is True

    def test_lower_release_not_ok(self):
        assert dsh_bridge.version_ok('0.0.9') is False

    def test_none_not_ok(self):
        assert dsh_bridge.version_ok(None) is False


class TestConfig:
    def test_config_roundtrip(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            dsh_bridge, '_config_path',
            lambda: str(tmp_path / 'dsh_config.json'),
        )
        dsh_bridge.set_config(
            dsh_cmd='C:/dsh/dsh.cmd',
            dsh_url='http://127.0.0.1:3080',
            auto_start=True,
        )
        cfg = dsh_bridge.get_config()
        assert cfg['dsh_cmd'] == 'C:/dsh/dsh.cmd'
        assert cfg['dsh_url'] == 'http://127.0.0.1:3080'
        assert cfg['auto_start'] is True

    def test_config_defaults(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            dsh_bridge, '_config_path',
            lambda: str(tmp_path / 'dsh_config.json'),
        )
        cfg = dsh_bridge.get_config()
        assert cfg['dsh_cmd'] == ''
        assert cfg['dsh_url'] == dsh_bridge.DEFAULT_DSH_URL
        assert cfg['auto_start'] is False

    def test_set_config_partial_update(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            dsh_bridge, '_config_path',
            lambda: str(tmp_path / 'dsh_config.json'),
        )
        dsh_bridge.set_config(dsh_cmd='cmd')
        dsh_bridge.set_config(dsh_url='http://127.0.0.1:3080')
        cfg = dsh_bridge.get_config()
        assert cfg['dsh_cmd'] == 'cmd'
        assert cfg['dsh_url'] == 'http://127.0.0.1:3080'
        # 未设置字段保持默认
        assert cfg['auto_start'] is False


class TestStatus:
    def test_not_installed(self, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_resolve_dsh_cmd', lambda: None)
        st = dsh_bridge.get_status()
        assert st['status'] == dsh_bridge.STATUS_NOT_INSTALLED
        assert st['installed'] is False
        assert st['running'] is False
        assert st['version'] is None
        assert st['version_ok'] is False

    def test_version_low(self, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_resolve_dsh_cmd', lambda: 'C:/dsh/dsh.cmd')
        monkeypatch.setattr(dsh_bridge, 'get_version', lambda: '0.1.0-rc.5')
        st = dsh_bridge.get_status()
        assert st['status'] == dsh_bridge.STATUS_VERSION_LOW
        assert st['installed'] is True
        assert st['version_ok'] is False
        assert st['running'] is False

    def test_running_when_healthy(self, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_resolve_dsh_cmd', lambda: 'C:/dsh/dsh.cmd')
        monkeypatch.setattr(dsh_bridge, 'get_version', lambda: '0.2.0')
        monkeypatch.setattr(dsh_bridge, 'check_health', lambda *a, **k: True)
        st = dsh_bridge.get_status()
        assert st['status'] == dsh_bridge.STATUS_RUNNING
        assert st['running'] is True
        assert st['version_ok'] is True

    def test_not_running_when_unhealthy(self, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_resolve_dsh_cmd', lambda: 'C:/dsh/dsh.cmd')
        monkeypatch.setattr(dsh_bridge, 'get_version', lambda: '0.2.0')
        monkeypatch.setattr(dsh_bridge, 'check_health', lambda *a, **k: False)
        st = dsh_bridge.get_status()
        assert st['status'] == dsh_bridge.STATUS_NOT_RUNNING
        assert st['running'] is False


class TestValidHttpUrl:
    def test_http_https_ok(self):
        assert dsh_bridge._valid_http_url('http://127.0.0.1:3080') is True
        assert dsh_bridge._valid_http_url('https://example.com:3080') is True

    def test_non_http_rejected(self):
        assert dsh_bridge._valid_http_url('file:///etc/passwd') is False
        assert dsh_bridge._valid_http_url('javascript:alert(1)') is False
        assert dsh_bridge._valid_http_url('') is False
        assert dsh_bridge._valid_http_url(None) is False


class TestSetConfigValidation:
    def test_invalid_url_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_config_path', lambda: str(tmp_path / 'dsh_config.json'))
        with pytest.raises(ValueError):
            dsh_bridge.set_config(dsh_url='file:///etc/passwd')

    def test_empty_url_falls_back_to_default(self, tmp_path, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_config_path', lambda: str(tmp_path / 'dsh_config.json'))
        dsh_bridge.set_config(dsh_url='')
        assert dsh_bridge.get_config()['dsh_url'] == dsh_bridge.DEFAULT_DSH_URL

    def test_non_loopback_url_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_config_path', lambda: str(tmp_path / 'dsh_config.json'))
        with pytest.raises(ValueError):
            dsh_bridge.set_config(dsh_url='http://example.com:3080')

    def test_wrong_executable_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_config_path', lambda: str(tmp_path / 'dsh_config.json'))
        evil = tmp_path / 'evil.exe'
        evil.write_text('')
        with pytest.raises(ValueError):
            dsh_bridge.set_config(dsh_cmd=str(evil))

    def test_non_string_dsh_cmd_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_config_path', lambda: str(tmp_path / 'dsh_config.json'))
        with pytest.raises(ValueError):
            dsh_bridge.set_config(dsh_cmd=12345)

    def test_non_string_dsh_url_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr(dsh_bridge, '_config_path', lambda: str(tmp_path / 'dsh_config.json'))
        with pytest.raises(ValueError):
            dsh_bridge.set_config(dsh_url=['http://127.0.0.1:3080'])


class TestLoopbackUrl:
    def test_loopback_ok(self):
        assert dsh_bridge._is_loopback_url('http://127.0.0.1:3080') is True
        assert dsh_bridge._is_loopback_url('http://localhost:3080') is True

    def test_non_loopback_rejected(self):
        assert dsh_bridge._is_loopback_url('http://example.com:3080') is False
        assert dsh_bridge._is_loopback_url('http://169.254.169.254/latest/meta-data') is False


class TestVersionGateFailClosed:
    def test_unparseable_or_empty(self):
        assert dsh_bridge.version_ok('unknown') is False
        assert dsh_bridge.version_ok('') is False


class TestCheckHealth:
    def test_invalid_url_returns_false(self):
        assert dsh_bridge.check_health('file:///etc/passwd') is False
        assert dsh_bridge.check_health('not-a-url') is False

    def test_redirect_3xx_counts_as_alive(self, monkeypatch):
        # 根路径 302 重定向（被禁跟随）仍说明服务存活，不应误判为未运行
        import urllib.error

        class _FakeOpener:
            def open(self, req, timeout=None):
                raise urllib.error.HTTPError(
                    req.full_url, 302, 'Found', {}, None,
                )

        monkeypatch.setattr(dsh_bridge.urllib.request, 'build_opener', lambda *a, **k: _FakeOpener())
        assert dsh_bridge.check_health('http://127.0.0.1:3080') is True

    def test_401_unauthorized_counts_as_alive(self, monkeypatch):
        # DSH 0.1.5 起根路径返回 401（需认证），仍说明服务在运行，不应误判为未运行
        import urllib.error

        class _FakeOpener:
            def open(self, req, timeout=None):
                raise urllib.error.HTTPError(
                    req.full_url, 401, 'Unauthorized', {}, None,
                )

        monkeypatch.setattr(dsh_bridge.urllib.request, 'build_opener', lambda *a, **k: _FakeOpener())
        assert dsh_bridge.check_health('http://127.0.0.1:3080') is True


class TestExtractAuthenticatedUrl:
    def test_extract_token_url(self):
        line = 'dsh web: http://127.0.0.1:3080/?token=abc_123-xyz'
        assert dsh_bridge._extract_authenticated_url(line) == 'http://127.0.0.1:3080/?token=abc_123-xyz'

    def test_extract_ignores_lan(self):
        line = 'dsh web: http://127.0.0.1:3080/?token=abc (LAN: http://192.168.1.5:3080/?token=abc)'
        assert dsh_bridge._extract_authenticated_url(line) == 'http://127.0.0.1:3080/?token=abc'

    def test_no_token_returns_none(self):
        assert dsh_bridge._extract_authenticated_url('dsh web: http://127.0.0.1:3080') is None
        assert dsh_bridge._extract_authenticated_url('some random text') is None
        assert dsh_bridge._extract_authenticated_url('') is None
        assert dsh_bridge._extract_authenticated_url(None) is None


class TestResolveDshCmd:
    def test_path_fallback(self, monkeypatch):
        monkeypatch.setattr(dsh_bridge, 'get_config', lambda: {
            'dsh_cmd': '', 'dsh_url': 'http://127.0.0.1:3080', 'auto_start': False,
        })
        monkeypatch.setattr(dsh_bridge.shutil, 'which', lambda name: 'C:/node/dsh.cmd' if name == 'dsh' else None)
        assert dsh_bridge._resolve_dsh_cmd() == 'C:/node/dsh.cmd'

    def test_directory_localization(self, tmp_path, monkeypatch):
        d = tmp_path / 'dsh'
        d.mkdir()
        (d / 'dsh.cmd').write_text('')
        monkeypatch.setattr(dsh_bridge, 'get_config', lambda: {
            'dsh_cmd': str(d), 'dsh_url': 'http://x', 'auto_start': False,
        })
        assert dsh_bridge._resolve_dsh_cmd() == str(d / 'dsh.cmd')

    def test_npm_node_modules_bin_localization(self, tmp_path, monkeypatch):
        # npm 安装的 dsh：可执行文件在 <dir>/node_modules/.bin/dsh.cmd
        d = tmp_path / 'harness'
        (d / 'node_modules' / '.bin').mkdir(parents=True)
        (d / 'node_modules' / '.bin' / 'dsh.cmd').write_text('')
        monkeypatch.setattr(dsh_bridge, 'get_config', lambda: {
            'dsh_cmd': str(d), 'dsh_url': 'http://x', 'auto_start': False,
        })
        assert dsh_bridge._resolve_dsh_cmd() == str(d / 'node_modules' / '.bin' / 'dsh.cmd')


class TestResolveNodeArgv:
    """Windows 下绕过 npm .cmd shim，避免多行/特殊字符 prompt 被 cmd.exe 截断。"""

    def test_non_cmd_returns_unchanged(self):
        assert dsh_bridge._resolve_node_argv('C:/dsh/dsh') == ('C:/dsh/dsh', None)
        assert dsh_bridge._resolve_node_argv(None) == (None, None)
        assert dsh_bridge._resolve_node_argv('') == ('', None)

    def test_cmd_shim_resolves_node_and_binjs(self, tmp_path, monkeypatch):
        d = tmp_path / 'harness'
        (d / 'node_modules' / '.bin').mkdir(parents=True)
        (d / 'node_modules' / '@deepseek-ai' / 'dsh' / 'lib').mkdir(parents=True)
        bin_js = d / 'node_modules' / '@deepseek-ai' / 'dsh' / 'lib' / 'bin.js'
        bin_js.write_text('// bin', encoding='utf-8')
        shim = d / 'node_modules' / '.bin' / 'dsh.cmd'
        shim.write_text(
            '@ECHO off\r\n"%_prog%" "%dp0%\\..\\@deepseek-ai\\dsh\\lib\\bin.js" %*\r\n',
            encoding='utf-8',
        )
        monkeypatch.setattr(dsh_bridge, '_find_node', lambda: 'C:/node/node.exe')
        node, js = dsh_bridge._resolve_node_argv(str(shim))
        assert node == 'C:/node/node.exe'
        assert os.path.normpath(js) == os.path.normpath(str(bin_js))

    def test_cmd_shim_without_js_reference_falls_back(self, tmp_path, monkeypatch):
        shim = tmp_path / 'dsh.cmd'
        shim.write_text('@ECHO off\r\necho hi\r\n', encoding='utf-8')
        monkeypatch.setattr(dsh_bridge, '_find_node', lambda: 'C:/node/node.exe')
        assert dsh_bridge._resolve_node_argv(str(shim)) == (str(shim), None)

    def test_cmd_shim_binjs_nonexistent_falls_back(self, tmp_path, monkeypatch):
        d = tmp_path / 'harness'
        (d / 'node_modules' / '.bin').mkdir(parents=True)
        shim = d / 'node_modules' / '.bin' / 'dsh.cmd'
        shim.write_text(
            '@ECHO off\r\n"%_prog%" "%dp0%\\..\\@deepseek-ai\\dsh\\lib\\bin.js" %*\r\n',
            encoding='utf-8',
        )
        monkeypatch.setattr(dsh_bridge, '_find_node', lambda: 'C:/node/node.exe')
        # bin.js 不存在 → 回退原命令，避免 node 启动失败
        assert dsh_bridge._resolve_node_argv(str(shim)) == (str(shim), None)

    def test_cmd_shim_no_node_falls_back(self, tmp_path, monkeypatch):
        d = tmp_path / 'harness'
        (d / 'node_modules' / '.bin').mkdir(parents=True)
        (d / 'node_modules' / '@deepseek-ai' / 'dsh' / 'lib').mkdir(parents=True)
        bin_js = d / 'node_modules' / '@deepseek-ai' / 'dsh' / 'lib' / 'bin.js'
        bin_js.write_text('// bin', encoding='utf-8')
        shim = d / 'node_modules' / '.bin' / 'dsh.cmd'
        shim.write_text(
            '@ECHO off\r\n"%_prog%" "%dp0%\\..\\@deepseek-ai\\dsh\\lib\\bin.js" %*\r\n',
            encoding='utf-8',
        )
        monkeypatch.setattr(dsh_bridge, '_find_node', lambda: None)
        assert dsh_bridge._resolve_node_argv(str(shim)) == (str(shim), None)


class TestRunHeadless:
    def test_not_installed_returns_error(self, monkeypatch):
        monkeypatch.setattr(dsh_bridge, 'get_status', lambda: {'status': dsh_bridge.STATUS_NOT_INSTALLED})
        r = dsh_bridge.run_headless('hello')
        assert r['success'] is False
        assert 'DSH 不可用' in r['error']

    def _mock_ok(self, monkeypatch):
        """让 run_headless 走到 subprocess.run：状态可用 + 可解析命令。"""
        monkeypatch.setattr(
            dsh_bridge, 'get_status',
            lambda: {'status': dsh_bridge.STATUS_RUNNING},
        )
        monkeypatch.setattr(dsh_bridge, '_resolve_dsh_cmd', lambda: 'C:/dsh/dsh.cmd')

        class _Proc:
            returncode = 0
            stdout = 'done'
            stderr = ''

        recorded = {}

        def _fake_run(args, **kwargs):
            recorded['kwargs'] = kwargs
            return _Proc()

        monkeypatch.setattr(dsh_bridge.subprocess, 'run', _fake_run)
        return recorded

    def test_cwd_passed_to_subprocess(self, monkeypatch, tmp_path):
        # A9：显式 cwd 必须原样传给 DSH 进程（作业段针对目标仓库干活）
        recorded = self._mock_ok(monkeypatch)
        r = dsh_bridge.run_headless('do something', cwd=str(tmp_path))
        assert r['success'] is True
        assert recorded['kwargs']['cwd'] == str(tmp_path)

    def test_cwd_none_keeps_legacy_behavior(self, monkeypatch):
        # A9：cwd=None 时与旧行为完全一致（DSH 命令所在目录）
        recorded = self._mock_ok(monkeypatch)
        r = dsh_bridge.run_headless('do something')
        assert r['success'] is True
        assert recorded['kwargs']['cwd'] == 'C:/dsh'


class TestCheckUpdate:
    def test_registry_unreachable(self, monkeypatch):
        import urllib.error
        monkeypatch.setattr(dsh_bridge, 'get_version', lambda: '0.1.0-rc.6')

        def _boom(*a, **k):
            raise urllib.error.URLError('offline')

        monkeypatch.setattr(dsh_bridge.urllib.request, 'urlopen', _boom)
        r = dsh_bridge.check_update()
        assert r['installed'] == '0.1.0-rc.6'
        assert r['latest'] is None
        assert r['has_update'] is False
        assert r['error']


class TestStop:
    def test_stop_kills_managed_proc(self, monkeypatch):
        """_managed_proc 存活时 stop() 以 taskkill /PID /T /F 终止之。"""
        class _FakeProc:
            pid = 3080

            def poll(self):
                return None

        monkeypatch.setattr(dsh_bridge, '_managed_proc', _FakeProc())
        monkeypatch.setattr(dsh_bridge, 'check_health', lambda *a, **k: False)
        monkeypatch.setattr(dsh_bridge.os, 'name', 'nt')

        calls = []

        def _fake_run(args, **kwargs):
            calls.append(args)

        monkeypatch.setattr(dsh_bridge.subprocess, 'run', _fake_run)

        r = dsh_bridge.stop()

        assert calls, '应调用 taskkill'
        assert calls[0][:4] == ['taskkill', '/PID', '3080', '/T']
        assert '/F' in calls[0]
        # 句柄被清理
        assert dsh_bridge._managed_proc is None
        # 已停止（健康检查返回 False）
        assert r['stopped'] is True

    def test_stop_noop_when_not_managed(self, monkeypatch):
        """_managed_proc 为 None（用户自启 DSH）时 stop() 不执行 taskkill、不误杀。"""
        monkeypatch.setattr(dsh_bridge, '_managed_proc', None)
        monkeypatch.setattr(dsh_bridge, 'check_health', lambda *a, **k: True)
        monkeypatch.setattr(dsh_bridge.os, 'name', 'nt')

        calls = []

        def _fake_run(args, **kwargs):
            calls.append(args)

        monkeypatch.setattr(dsh_bridge.subprocess, 'run', _fake_run)

        r = dsh_bridge.stop()

        assert calls == [], '用户自启 DSH 不应被 taskkill'
        assert dsh_bridge._managed_proc is None
        # 仍在健康运行（未被杀），stopped=False
        assert r['stopped'] is False
