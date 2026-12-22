"""接入插件的 HTTP 面（v1.14.0）。

约定同仓库其它域：HTTP 恒 200，成败看 `data.code`。
"""
from flask import Blueprint, request

from common.response import error_response, success_response

from . import host, runner
from .manifest import ManifestError

plugin_bp = Blueprint('plugin', __name__)


def _fail(exc):
    if isinstance(exc, host.PluginNotFound):
        return error_response(str(exc), 404)
    if isinstance(exc, (ValueError, ManifestError, runner.PluginError)):
        return error_response(str(exc), 400)
    return error_response(f'插件执行失败：{exc}', 500)


@plugin_bp.route('/api/plugin/list')
def list_plugins():
    return success_response({'items': host.list_plugins()})


@plugin_bp.route('/api/plugin/<plugin_id>')
def get_plugin(plugin_id):
    try:
        return success_response(host.get_plugin(plugin_id))
    except host.PluginNotFound as exc:
        return _fail(exc)


@plugin_bp.route('/api/plugin/<plugin_id>/config', methods=['PUT'])
def put_config(plugin_id):
    try:
        return success_response(host.save_config(plugin_id, request.get_json(silent=True) or {}),
                                '配置已保存')
    except host.PluginNotFound as exc:
        return _fail(exc)


@plugin_bp.route('/api/plugin/<plugin_id>/test', methods=['POST'])
def test_plugin(plugin_id):
    try:
        data = host.invoke(plugin_id, 'test', {}, allow_disabled=True)
        return success_response({'detail': data}, '插件可用')
    except Exception as exc:  # noqa: BLE001 - 统一转业务错误
        return _fail(exc)


@plugin_bp.route('/api/plugin/<plugin_id>/import', methods=['POST'])
def import_plugin(plugin_id):
    """插件取回一条（或几条）东西，宿主统一入库。"""
    payload = request.get_json(silent=True) or {}
    try:
        data = host.invoke(plugin_id, 'import', payload)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    # 内置插件直接返回一个产物结果；命令插件返回 {"items": [...]}
    if isinstance(data, dict) and 'items' in data:
        results = host.ingest_items(data['items'])
        ok = sum(1 for r in results if r.get('ok'))
        return success_response({'items': results, 'imported': ok,
                                 'total': len(results)}, '导入完成')
    return success_response({'result': data}, '导入完成')


@plugin_bp.route('/api/plugin/<plugin_id>/sync', methods=['POST'])
def sync_plugin(plugin_id):
    """全量/批量拉取（命令插件实现 sync），宿主逐条入库并按 sha 去重。"""
    payload = request.get_json(silent=True) or {}
    try:
        data = host.invoke(plugin_id, 'sync', payload)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    items = (data or {}).get('items') or []
    results = host.ingest_items(items)
    imported = sum(1 for r in results if r.get('ok') and not r.get('skipped'))
    skipped = sum(1 for r in results if r.get('skipped'))
    failed = sum(1 for r in results if not r.get('ok'))
    return success_response({
        'items': results,
        'imported': imported,
        'skipped': skipped,
        'failed': failed,
        'total': len(results),
    }, '同步完成')
