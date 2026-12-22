"""产物的 HTTP 面（v1.10.0 P4/P5）。

约定与仓库其它域一致：HTTP 恒 200，成败看 `data.code`（见 contract/api.md §0）。
"""
import os
import re
from datetime import datetime

from flask import Blueprint, request, send_file

from common.response import error_response, success_response
from extensions import db

from . import store
from . import index as artifact_index
from .ingest import IngestError, ingest_document, ingest_web, ingest_wechat
from .ingest._shared import probe_url
from .models import Artifact

artifact_bp = Blueprint('artifact', __name__)


def _as_int(value, default, low, high):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, n))


def _article_path(row):
    """派生 markdown 的**绝对路径**（v1.11.0 R1）。

    文章页路由吃绝对路径，而 meta 里存的是 resource 相对路径；页面侧没有资源根，
    为这一个字段多打一次 `/api/paths` 不值，所以在接口层拼好。
    没有可用派生 md 时返回空串，前端据此隐藏「打开文章」。
    """
    derived = next(
        (d for d in row.derived if d.role == 'markdown' and d.status == 'ready' and d.path),
        None)
    if derived is None:
        return ''
    try:
        return store.from_resource_rel(derived.path)
    except ValueError:
        return ''


def _with_article_path(row):
    data = row.to_dict(with_derived=True)
    data['article_path'] = _article_path(row)
    return data


@artifact_bp.route('/api/artifact/list')
def list_artifacts():
    kind = (request.args.get('kind') or '').strip()
    limit = _as_int(request.args.get('limit'), 50, 1, 500)
    query = Artifact.query
    if kind:
        query = query.filter_by(kind=kind)
    rows = query.order_by(Artifact.captured_at.desc(), Artifact.id.desc()).limit(limit).all()
    return success_response({
        'items': [_with_article_path(row) for row in rows],
        'total': query.count(),
    })


@artifact_bp.route('/api/artifact/<artifact_id>')
def get_artifact(artifact_id):
    row = db.session.get(Artifact, artifact_id)
    if row is None:
        return error_response('产物不存在', 404)
    data = row.to_dict(with_derived=True)
    data['article_path'] = _article_path(row)
    return success_response(data)


@artifact_bp.route('/api/artifact/<artifact_id>/text')
def get_artifact_text(artifact_id):
    row = db.session.get(Artifact, artifact_id)
    if row is None:
        return error_response('产物不存在', 404)
    derived = next((d for d in row.derived if d.role == 'text'), None)
    if derived is None or not derived.path:
        return error_response('该产物没有派生文本（可能还在排队或抽取失败）', 404)
    try:
        path = store.from_resource_rel(derived.path)
    except ValueError:
        return error_response('派生文本路径非法', 400)
    if not os.path.isfile(path):
        return error_response('派生文本文件已丢失，跑一次 reindex 或重新导入', 404)
    return send_file(path, mimetype='text/plain', as_attachment=False)


@artifact_bp.route('/api/artifact/<artifact_id>/snapshot')
def get_artifact_snapshot(artifact_id):
    """原始件下载口（D19）：**永远 text/plain + attachment**，绝不 inline 渲染外部 HTML。"""
    row = db.session.get(Artifact, artifact_id)
    if row is None:
        return error_response('产物不存在', 404)
    try:
        path = store.from_resource_rel(row.original_path)
    except ValueError:
        return error_response('原始件路径非法', 400)
    if not path or not os.path.isfile(path):
        return error_response('原始件已丢失', 404)
    return send_file(
        path, mimetype='text/plain', as_attachment=True,
        download_name=f'{row.id}{os.path.splitext(path)[1]}')


@artifact_bp.route('/api/artifact/<artifact_id>/img/<path:name>')
def get_artifact_image(artifact_id, name):
    row = db.session.get(Artifact, artifact_id)
    if row is None:
        return error_response('产物不存在', 404)
    if '..' in name or name.startswith(('/', '\\')):
        return error_response('非法路径', 400)
    img_dir = os.path.join(store.artifact_dir(artifact_id), 'img')
    full = os.path.normpath(os.path.join(img_dir, name.replace('/', os.sep)))
    if not (full == img_dir or full.startswith(img_dir + os.sep)):
        return error_response('非法路径', 400)
    if not os.path.isfile(full):
        return error_response('图片不存在', 404)
    return send_file(full)


@artifact_bp.route('/api/artifact/reindex', methods=['POST'])
def reindex():
    data = request.get_json(silent=True) or {}
    result = artifact_index.reindex(prune=bool(data.get('prune', True)))
    return success_response(result, '重建完成')


@artifact_bp.route('/api/artifact/import/wechat', methods=['POST'])
def import_wechat():
    """导入一篇公众号文章。

    body: `{url}`（线上抓取）或 `{url, html}`（离线/粘贴导入，html 优先）
    """
    return _do_import(ingest_wechat)


@artifact_bp.route('/api/artifact/import/web', methods=['POST'])
def import_web():
    """导入一个网页快照（v1.12.0）。body 同 `import/wechat`。"""
    return _do_import(ingest_web)


def _document_payload(data):
    """v1.13.0：文档导入返回体与网页/公众号同形状，多两个字段。"""
    data = dict(data)
    data['kind'] = 'doc'
    return data


@artifact_bp.route('/api/artifact/import/document', methods=['POST'])
def import_document():
    """导入一个文档（PDF / Word / Excel / PPT，v1.13.0）。

    multipart：`file`（必填）+ `title`（可选）。
    """
    file = request.files.get('file')
    if file is None or not file.filename:
        return error_response('缺少文件（字段名 file）')
    raw = file.read()
    if not raw:
        return error_response('空文件')
    if len(raw) > 40 * 1024 * 1024:
        return error_response('文件超过 40 MB，请压缩后再导入', 413)

    try:
        result = ingest_document(raw, filename=file.filename,
                                 title=(request.form.get('title') or '').strip() or None)
    except IngestError as exc:
        return error_response(str(exc), 400)

    return success_response(_document_payload(result), '导入完成')


@artifact_bp.route('/api/artifact/<artifact_id>/original')
def get_artifact_original(artifact_id):
    """原始件（v1.13.0）：PDF / 图片 / 纯文本**内联**，其余一律 attachment。

    注意与 `/snapshot` 的区别：snapshot 永远 `text/plain + attachment`（防外部 HTML）；
    这个口只服务文档类原件，mime 是文件真实的 mime。
    """
    row = db.session.get(Artifact, artifact_id)
    if row is None:
        return error_response('产物不存在', 404)

    path = store.from_resource_rel(row.original_path)
    if not os.path.isfile(path):
        return error_response('原始件缺失，跑一次 reindex 或重新导入', 404)

    mime = row.mime or 'application/octet-stream'
    inline = mime == 'application/pdf' or mime.startswith('image/') or mime == 'text/plain'
    if request.args.get('download'):
        inline = False
    # 文件名用产物标题 + 原扩展名，避免下载下来叫 original.pdf
    ext = os.path.splitext(row.original_path)[1] or '.bin'
    safe_title = re.sub(r'[\\/:*?"<>|]+', '_', row.title or row.id)
    download_name = f'{safe_title}{ext}'
    return send_file(path, mimetype=mime, as_attachment=not inline,
                     download_name=download_name)


@artifact_bp.route('/api/artifact/<artifact_id>/recheck', methods=['POST'])
def recheck_artifact(artifact_id):
    """检查来源是否还活着（网页会失效）。

    只更新 meta 里的 `source.status` / `source.last_check`，**快照本身永不变**；
    随后 `sync_one` 把状态投影进 DB。
    """
    row = db.session.get(Artifact, artifact_id)
    if row is None:
        return error_response('产物不存在', 404)

    directory = store.artifact_dir(artifact_id)
    meta = store.read_meta(directory)
    if meta is None:
        return error_response('meta.json 缺失，先跑一次 reindex', 404)

    source = meta.get('source') or {}
    uri = source.get('uri') or ''
    if not uri:
        return error_response('该产物没有可检查的来源链接', 400)

    status = probe_url(uri)
    source['status'] = status
    source['last_check'] = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
    meta['source'] = source
    store.write_meta(directory, meta)
    artifact_index.sync_one(artifact_id)

    return success_response(
        {'id': artifact_id, 'status': status, 'last_check': source['last_check']},
        '检查完成')


def _do_import(ingest_fn):
    """两个格式共用的导入校验（v1.12.0）——校验在路由，解析在 adapter。"""
    data = request.get_json(silent=True) or {}
    url = (data.get('url') or '').strip()
    html = data.get('html')

    if not url and not html:
        return error_response('缺少 url')
    if html is None and not url.lower().startswith(('http://', 'https://')):
        return error_response('仅支持 http/https 链接')

    try:
        result = ingest_fn(url=url or None, html=html)
    except IngestError as exc:
        return error_response(str(exc), 502)

    return success_response(result, '导入完成')

