"""插件状态：启用开关 + 配置值 + 密钥（Fernet 加密落盘）。

文件：`<resource>/plugins/<id>/state.json`
密钥：`<resource>/plugins/.secret_key`（0600；丢了要重新填密钥，不静默重置）

约定：schema 里字段带 `"x-secret": true` 的走加密存储；GET 只回 `***`，
PUT 时收到 `***` 表示"不修改"，只有显式新值才覆盖。
"""
import json
import os
import stat

from cryptography.fernet import Fernet, InvalidToken

from .manifest import plugin_root

SECRET_MASK = '***'


def _state_path(plugin_id):
    return os.path.join(plugin_root(), plugin_id, 'state.json')


def _key_path():
    return os.path.join(plugin_root(), '.secret_key')


def _fernet():
    path = _key_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.isfile(path):
        key = Fernet.generate_key()
        with open(path, 'wb') as f:
            f.write(key)
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    with open(path, 'rb') as f:
        return Fernet(f.read().strip())


def secret_fields(manifest):
    schema = (manifest.get('config_schema') or {}).get('properties') or {}
    return {name for name, spec in schema.items() if isinstance(spec, dict) and spec.get('x-secret')}


def load_state(plugin_id):
    path = _state_path(plugin_id)
    state = {'enabled': True, 'values': {}, 'secrets': {}}
    if not os.path.isfile(path):
        return state
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return state
    state['enabled'] = bool(data.get('enabled', True))
    state['values'] = data.get('values') or {}
    state['secrets'] = data.get('secrets') or {}
    return state


def save_state(plugin_id, state):
    path = _state_path(plugin_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def reveal_secrets(manifest, state):
    """把加密的密钥解出来，只给执行层用，绝不出接口。"""
    out = {}
    secrets = state.get('secrets') or {}
    if not secrets:
        return out
    fernet = _fernet()
    for name in secret_fields(manifest):
        token = secrets.get(name)
        if not token:
            continue
        try:
            out[name] = fernet.decrypt(token.encode()).decode()
        except (InvalidToken, ValueError):
            out[name] = ''
    return out


def public_config(manifest, state):
    values = dict(state.get('values') or {})
    for name in secret_fields(manifest):
        values[name] = SECRET_MASK if state.get('secrets', {}).get(name) else ''
    return values


def configured(manifest, state):
    """必填项是否齐（密钥看是否有密文，不看明文）。"""
    schema = (manifest.get('config_schema') or {})
    required = schema.get('required') or []
    values = state.get('values') or {}
    secrets = state.get('secrets') or {}
    for name in required:
        if name in secret_fields(manifest):
            if not secrets.get(name):
                return False
        elif values.get(name) in (None, ''):
            return False
    return True


def update_config(manifest, incoming):
    """合并一次 PUT 的配置；`***` 表示保留旧密钥。"""
    state = load_state(manifest['id'])
    secrets = dict(state.get('secrets') or {})
    values = dict(state.get('values') or {})
    fernet = None
    for name in secret_fields(manifest):
        if name not in incoming:
            continue
        raw = incoming[name]
        if raw == SECRET_MASK:
            continue
        if raw in (None, ''):
            secrets.pop(name, None)
            continue
        fernet = fernet or _fernet()
        secrets[name] = fernet.encrypt(str(raw).encode()).decode()
        values.pop(name, None)
    for name, raw in incoming.items():
        if name in secret_fields(manifest) or name == 'enabled':
            continue
        values[name] = raw
    state['values'] = values
    state['secrets'] = secrets
    if 'enabled' in incoming:
        state['enabled'] = bool(incoming['enabled'])
    save_state(manifest['id'], state)
    return state
