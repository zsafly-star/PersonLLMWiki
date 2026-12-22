"""插件宿主：列出、配置、执行、把插件取回的东西入库（唯一入库点）。"""
import base64
import os

from .. import store
from ..models import Artifact
from . import builtins, runner
from . import manifest as manifest_mod
from . import state as state_mod


class PluginNotFound(Exception):
    pass


def _describe(manifest, st):
    schema = manifest.get('config_schema') or {'type': 'object', 'properties': {}}
    secrets = state_mod.secret_fields(manifest)
    props = {}
    for name, spec in (schema.get('properties') or {}).items():
        spec = dict(spec or {})
        if name in secrets:
            spec['x-secret'] = True
            spec['x-has-value'] = bool((st.get('secrets') or {}).get(name))
        props[name] = spec
    return {
        'id': manifest['id'],
        'name': manifest['name'],
        'version': manifest.get('version', ''),
        'description': manifest.get('description', ''),
        'icon': manifest.get('icon', 'package'),
        'capabilities': manifest.get('capabilities') or [],
        'builtin': bool(manifest.get('builtin')),
        'entry_type': (manifest.get('entry') or {}).get('type'),
        'enabled': st.get('enabled', True),
        'configured': state_mod.configured(manifest, st),
        'config': state_mod.public_config(manifest, st),
        'config_schema': {'type': 'object', 'properties': props,
                          'required': schema.get('required') or []},
    }


def list_plugins():
    manifests = manifest_mod.all_manifests(builtins.manifests())
    return [_describe(m, state_mod.load_state(m['id'])) for m in manifests]


def _find(plugin_id):
    manifest = manifest_mod.find(plugin_id, builtins.manifests())
    if manifest is None:
        raise PluginNotFound(f'插件不存在: {plugin_id}')
    return manifest


def get_plugin(plugin_id):
    manifest = _find(plugin_id)
    return _describe(manifest, state_mod.load_state(plugin_id))


def save_config(plugin_id, payload):
    manifest = _find(plugin_id)
    payload = payload or {}
    st = state_mod.update_config(manifest, payload)
    return _describe(manifest, st)


def invoke(plugin_id, action, payload, allow_disabled=False):
    manifest = _find(plugin_id)
    st = state_mod.load_state(plugin_id)
    if not st.get('enabled', True) and not allow_disabled:
        raise ValueError('插件未启用')
    if action != 'test' and not state_mod.configured(manifest, st):
        raise ValueError('插件尚未配置完成（请先在接入页填配置）')

    if (manifest.get('entry') or {}).get('type') == 'builtin':
        return builtins.invoke(manifest, action, payload)
    return runner.run(manifest, action, payload)


def ingest_items(items):
    """把插件返回的条目统一入库：path / bytes_b64 / markdown 三种形态。"""
    from ..ingest import doc as doc_ingest

    results = []
    for item in items or []:
        filename = item.get('filename') or item.get('title') or 'item'
        try:
            if item.get('markdown'):
                raw = item['markdown'].encode('utf-8')
                sha = store.sha256_bytes(raw)
                existing = Artifact.query.filter_by(sha256=sha).first()
                if existing is not None:
                    results.append({'ok': True, 'skipped': 'duplicate',
                                    'id': existing.id, 'filename': filename})
                    continue
                res = doc_ingest.ingest_markdown(
                    item['markdown'], title=item.get('title') or filename,
                    source=item.get('source'))
                results.append({'ok': True, 'status': res['status'], 'id': res['id'],
                                'title': res['title'], 'filename': filename})
                continue

            if item.get('path'):
                path = item['path']
                with open(path, 'rb') as f:
                    raw = f.read()
            elif item.get('bytes_b64'):
                raw = base64.b64decode(item['bytes_b64'])
            else:
                raise ValueError('条目既没有 path，也没有 bytes_b64 / markdown')

            sha = store.sha256_bytes(raw)
            existing = Artifact.query.filter_by(sha256=sha).first()
            if existing is not None:
                results.append({'ok': True, 'skipped': 'duplicate',
                                'id': existing.id, 'filename': filename})
            else:
                res = doc_ingest.ingest(
                    raw, filename=filename,
                    title=item.get('title') or None, source=item.get('source'))
                results.append({'ok': True, 'status': res['status'], 'id': res['id'],
                                'title': res['title'], 'filename': filename})
        except Exception as exc:  # noqa: BLE001 - 单条失败不影响其它条目
            results.append({'ok': False, 'error': str(exc), 'filename': filename})
        finally:
            if item.get('temp') and item.get('path'):
                try:
                    os.remove(item['path'])
                except OSError:
                    pass
    return results
