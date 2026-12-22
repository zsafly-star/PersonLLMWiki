"""外部命令型插件的执行器（stdin JSON → stdout JSON）。

约定（写进 task/v1.14.0.md，插件作者只看这一段就够）：

请求（stdin）:
    {"action": "test|import|sync", "config": {...}, "input": {...}}

响应（stdout）:
    {"ok": true, "data": ...}            成功
    {"ok": false, "error": "可读原因"}     失败（宿主转成业务错误，不 500）

- 占位符：command 数组里可用 `{plugin_dir}`、`{action}`、`{config.<key>}`；
- 环境：`PYTHONPATH` 补上 `apps/plw`，`PLW_PLUGIN_DIR` 指向插件目录；
- 超时默认 180s，stdout 超过 8MB 视为异常（避免插件刷爆内存）。
"""
import json
import os
import subprocess

from .manifest import plugin_dir as resolve_dir
from .state import load_state, reveal_secrets

MAX_OUTPUT = 8 * 1024 * 1024


class PluginError(Exception):
    pass


def _expand(value, action, config, plugin_dir):
    def sub(text):
        text = text.replace('{plugin_dir}', plugin_dir).replace('{action}', action)
        for key, val in (config or {}).items():
            text = text.replace('{config.%s}' % key, str(val))
        return text

    if isinstance(value, list):
        return [sub(v) for v in value]
    return sub(str(value))


def _plw_root():
    # plugins/ → artifact/ → knowledge/ → domains/ → plw/
    return os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))


def run(manifest, action, payload, timeout=180):
    entry = manifest.get('entry') or {}
    if entry.get('type') != 'command':
        raise PluginError('不是外部命令插件')

    plugin_dir = resolve_dir(manifest['id'])
    state = load_state(manifest['id'])
    config = dict(state.get('values') or {})
    config.update(reveal_secrets(manifest, state))

    command = _expand(entry['command'], action, config, plugin_dir)

    env = dict(os.environ)
    env['PYTHONPATH'] = _plw_root() + os.pathsep + env.get('PYTHONPATH', '')
    env['PLW_PLUGIN_DIR'] = plugin_dir
    env['PYTHONIOENCODING'] = 'utf-8'

    body = json.dumps({'action': action, 'config': config, 'input': payload or {}},
                      ensure_ascii=False)
    try:
        proc = subprocess.run(
            command,
            input=body.encode('utf-8'),
            capture_output=True,
            timeout=timeout,
            cwd=plugin_dir,
            env=env,
        )
    except FileNotFoundError:
        name = command[0] if isinstance(command, list) and command else str(command)
        raise PluginError(f'插件命令不存在：{name}')
    except subprocess.TimeoutExpired:
        raise PluginError(f'插件执行超时（>{timeout}s）')

    if len(proc.stdout) > MAX_OUTPUT:
        raise PluginError('插件输出过大（>8MB）')

    stderr = proc.stderr.decode('utf-8', 'replace').strip()
    if proc.returncode != 0:
        raise PluginError((stderr or f'插件退出码 {proc.returncode}')[-600:])

    text = proc.stdout.decode('utf-8', 'replace').strip()
    if not text:
        raise PluginError('插件没有输出（约定必须回 JSON）')
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise PluginError(f'插件输出不是 JSON：{text[:200]}')

    if not isinstance(data, dict) or not data.get('ok', False):
        raise PluginError((data or {}).get('error') or '插件报告失败')
    return data.get('data')
