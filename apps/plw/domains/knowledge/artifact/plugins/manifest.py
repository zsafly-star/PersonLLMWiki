"""插件清单：读 `plugin.json`、校验、与内置描述合并。"""
import json
import os
import re

from config import Config

ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]{1,31}$')
REQUIRED = ('id', 'name', 'version', 'description')
BUILTIN_IDS = ('wechat', 'web', 'doc')


class ManifestError(Exception):
    pass


def plugin_root():
    return Config.PLUGIN_PATH


def plugin_dir(plugin_id):
    return os.path.join(plugin_root(), plugin_id)


def load_dir_manifest(plugin_id):
    path = os.path.join(plugin_dir(plugin_id), 'plugin.json')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestError(f'{plugin_id}: plugin.json 解析失败（{exc}）')


def validate(manifest):
    if not isinstance(manifest, dict):
        raise ManifestError('plugin.json 必须是对象')
    for key in REQUIRED:
        if not manifest.get(key):
            raise ManifestError(f'plugin.json 缺字段: {key}')
    pid = manifest['id']
    if not ID_RE.match(pid):
        raise ManifestError(f'id 非法（小写字母/数字/连字符）: {pid}')
    entry = manifest.get('entry') or {}
    if entry.get('type') not in ('builtin', 'command'):
        raise ManifestError(f'{pid}: entry.type 必须是 builtin 或 command')
    if entry['type'] == 'builtin' and not entry.get('handler'):
        raise ManifestError(f'{pid}: builtin 入口缺 handler')
    if entry['type'] == 'command' and not entry.get('command'):
        raise ManifestError(f'{pid}: command 入口缺 command')
    schema = manifest.get('config_schema')
    if schema is not None and schema.get('type') != 'object':
        raise ManifestError(f'{pid}: config_schema.type 必须是 object')
    return manifest


def dir_manifests():
    """扫描插件目录；坏插件跳过并记录原因（不因一个坏插件炸掉整页）。"""
    root = plugin_root()
    out = []
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if not os.path.isdir(path) or name.startswith('.'):
            continue
        try:
            manifest = load_dir_manifest(name)
            if manifest is None:
                continue
            out.append(validate(manifest))
        except ManifestError:
            continue
    return out


def all_manifests(builtins):
    """内置在前、目录插件在后；同 id 时目录版覆盖内置版（便于就地改造）。"""
    merged = {m['id']: m for m in builtins}
    for manifest in dir_manifests():
        merged[manifest['id']] = manifest
    return [merged[k] for k in sorted(merged)]


def find(plugin_id, builtins):
    for manifest in all_manifests(builtins):
        if manifest['id'] == plugin_id:
            return manifest
    return None
