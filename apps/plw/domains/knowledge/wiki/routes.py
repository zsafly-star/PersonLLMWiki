import json
import os

from flask import Blueprint, request, current_app, redirect
from config import Config
from common.response import success_response, error_response
from common.paths import repo_root
from extensions import db
from .models import WikiPage
from .graph_builder import normalize_link
from . import wiki_service
from .compiler import pipeline as wiki_compiler

wiki_bp = Blueprint('wiki', __name__)


@wiki_bp.route('/wiki')
def wiki_page():
    return redirect('/app/wiki', code=302)


@wiki_bp.route('/api/wiki/stats', methods=['GET'])
def wiki_stats():
    """知识库统计（v1.3.0 R2.5：原 /api/dashboard 的 knowledge 块迁入，A16 数据一致）。

    db_pages：已入库概念页（approved + chat）；pending_candidates：待审批候选；
    local_concepts / common_concepts：文件系统概念页数（本地 / 公共库）。
    """
    total_pages = WikiPage.query.filter(
        WikiPage.review_status.in_(['approved', 'chat'])
    ).count()
    pending_candidates = WikiPage.query.filter_by(review_status='pending').count()

    local_concepts = 0
    common_concepts = 0
    try:
        local_concepts = len(wiki_service.list_concept_pages())
        if Config.INSTANCE_MODE == 'personal' and Config.COMMON_RESOURCE_PATH:
            common_concepts = len(wiki_service.list_common_concept_pages())
    except Exception:
        pass

    return success_response({
        'db_pages': total_pages,
        'pending_candidates': pending_candidates,
        'local_concepts': local_concepts,
        'common_concepts': common_concepts,
    })


@wiki_bp.route('/api/wiki/sources', methods=['GET'])
def wiki_sources():
    """知识库的两类来源（v1.9.0 P3d）。

    概念不是凭空来的：
      - **文章** → 编译 → 候选 → 审核 → 概念
      - **记忆** → 晋升（写成 `_promoted/<slug>.md` 一篇"文章"）→ 再走编译 → 候选 → 审核 → 概念

    所以"来源"必须可见：哪篇文章编过了、哪篇改了还没编、哪些记忆可晋升。
    """
    # ── 文章源：编译状态由 source_hashes 记录判定 ──
    articles = []
    try:
        articles = wiki_service.scan_article_files()
    except Exception:
        articles = []
    try:
        hashes = wiki_service.load_source_hashes() or {}
    except Exception:
        hashes = {}

    art_items = []
    counts = {'compiled': 0, 'stale': 0, 'new': 0}
    for f in articles:
        title = f.get('title', '')
        state = 'new'
        if title in hashes:
            state = 'compiled' if hashes[title] == f.get('hash') else 'stale'
        counts[state] += 1
        rel = f.get('path', '')
        try:
            rel = os.path.relpath(rel, Config.ARTICLE_PATH).replace('\\', '/')
        except Exception:
            pass
        art_items.append({
            'title': title,
            'path': f.get('path', ''),  # 绝对路径：/api/article/content 需要
            'rel': rel,  # 展示用相对路径
            'state': state,
            'modified': f.get('modified', 0),
            'promoted': rel.startswith('_promoted/'),
        })
    # 待编译的排前面
    order = {'stale': 0, 'new': 1, 'compiled': 2}
    art_items.sort(key=lambda a: (order.get(a['state'], 3), a['title']))

    # ── 记忆不在这里列（知识库只认文章）；只给个数，供"去 Memory 页挑记忆"入口用 ──
    memory_count = 0
    try:
        from domains.knowledge.memory import storage as mem_storage

        memory_count = sum(
            1
            for m in mem_storage.list_memories(include_body=False)
            if m.get('status') != 'promoted'
        )
    except Exception:
        memory_count = 0

    return success_response({
        'articles': art_items,
        'article_counts': counts,
        'memory_count': memory_count,
    })


@wiki_bp.route('/api/wiki/reconcile', methods=['GET'])
def wiki_reconcile():
    """库内概念（DB）与磁盘概念页（wiki/concepts/*.md）的对账。

    两条写入路径历史上没有一致性守卫：可能"库里有、盘上没有"（旧 dev 库），
    也可能"盘上有、库里没有"（编译只写文件）。这里把差集显式暴露出来，
    供界面"点开数字看列表"用，避免同一屏两个概念数互不相认。
    """
    try:
        db_map = {
            slug: title
            for slug, title in WikiPage.query.with_entities(WikiPage.slug, WikiPage.title)
        }
    except Exception:
        db_map = {}
    try:
        file_map = {
            fm.get('slug', ''): fm.get('title', fm.get('slug', ''))
            for fm in wiki_service.list_concept_pages()
            if fm.get('slug')
        }
    except Exception:
        file_map = {}

    db_only = [{'slug': s, 'title': t} for s, t in db_map.items() if s not in file_map]
    file_only = [{'slug': s, 'title': t} for s, t in file_map.items() if s not in db_map]

    return success_response({
        'db_count': len(db_map),
        'file_count': len(file_map),
        'db_only': db_only,
        'file_only': file_only,
    })


@wiki_bp.route('/graph')
def graph_page():
    """旧版 /graph 星链页：星链已合并入 Wiki 页 tab，直跳 SPA。"""
    return redirect('/app/wiki', code=301)


@wiki_bp.route('/api/wiki/compile', methods=['POST'])
def api_compile_wiki():
    from flask import current_app
    app = current_app._get_current_object()
    data = request.get_json() or {}
    incremental = data.get('incremental', True)
    init = data.get('init', False)
    result = wiki_compiler.compile_wiki(app, incremental=incremental, init=init)
    return success_response(result)


@wiki_bp.route('/api/wiki/status', methods=['GET'])
def get_compile_status():
    status = wiki_compiler.get_compile_status()
    return success_response(status)


@wiki_bp.route('/api/wiki/embeddings/status', methods=['GET'])
def get_embeddings_status():
    """获取向量索引状态"""
    from .compiler.retrieval import _embeddings_path, _load_embeddings
    from common.embedding_config import EmbeddingConfigService

    path = _embeddings_path()
    embeddings = _load_embeddings()
    emb_config = EmbeddingConfigService.get_dict()

    return success_response({
        'indexed_count': len(embeddings),
        'index_exists': os.path.isfile(path),
        'configured': emb_config is not None and (emb_config.get('is_active') if emb_config else False),
        'model': emb_config.get('model') if emb_config else None,
        'engine': 'api' if (emb_config and emb_config.get('is_active')) else 'none',
    })


@wiki_bp.route('/api/wiki/embeddings/build', methods=['POST'])
def build_embeddings():
    """手动触发向量索引构建（后台异步执行）"""
    import threading
    from flask import current_app
    from .compiler.retrieval import update_page_embeddings

    app = current_app._get_current_object()

    def _build_task(flask_app):
        with flask_app.app_context():
            try:
                total, stale = update_page_embeddings()
                print(f'[embedding] 索引构建完成: {total} 页面, {stale} 已清理')
            except Exception as e:
                print(f'[embedding] 索引构建失败: {e}')

    thread = threading.Thread(target=_build_task, args=(app,), daemon=True)
    thread.start()

    return success_response({'message': '向量索引构建已启动（后台执行）'})


@wiki_bp.route('/api/wiki/pages', methods=['GET'])
def get_pages():
    pages = WikiPage.query.filter(
        WikiPage.review_status.in_(['approved', 'chat'])
    ).order_by(WikiPage.updated_at.desc()).all()
    result = []

    if pages:
        for p in pages:
            d = p.to_dict()
            d['source'] = 'local'
            result.append(d)
    else:
        file_pages = wiki_service.list_concept_pages()
        for fm in file_pages:
            result.append({
                'id': 0,
                'title': fm.get('title', fm.get('slug', '')),
                'slug': fm.get('slug', ''),
                'kind': fm.get('kind', 'concept'),
                'summary': fm.get('summary', ''),
                'body': '',
                'sources': fm.get('sources', []),
                'confidence': fm.get('confidence', 0.0),
                'links': [],
                'created_at': None,
                'updated_at': None,
                'source': 'local',
            })

    # 合并公共库页面（只读）
    if Config.INSTANCE_MODE == 'personal' and Config.COMMON_RESOURCE_PATH:
        common_pages = wiki_service.list_common_concept_pages()
        local_slugs = {p['slug'] for p in result}
        for fm in common_pages:
            if fm.get('slug', '') not in local_slugs:
                result.append({
                    'id': 0,
                    'title': fm.get('title', fm.get('slug', '')),
                    'slug': fm.get('slug', ''),
                    'kind': fm.get('kind', 'concept'),
                    'summary': fm.get('summary', ''),
                    'body': '',
                    'sources': fm.get('sources', []),
                    'confidence': fm.get('confidence', 0.0),
                    'links': [],
                    'created_at': None,
                    'updated_at': None,
                    'source': 'common',
                })

    return success_response(result)


@wiki_bp.route('/api/wiki/pages/<slug>', methods=['GET'])
def get_page(slug):
    page = WikiPage.query.filter_by(slug=slug).first()
    page_dict = None

    if page:
        page_dict = page.to_dict()
        page_dict['source'] = 'local'

    file_data = wiki_service.read_concept_page(slug)
    if file_data:
        if page_dict is None:
            fm = file_data['frontmatter']
            page_dict = {
                'id': 0,
                'title': fm.get('title', slug),
                'slug': slug,
                'kind': fm.get('kind', 'concept'),
                'summary': fm.get('summary', ''),
                'body': file_data['body'],
                'sources': fm.get('sources', []),
                'confidence': fm.get('confidence', 0.0),
                'links': [],
                'created_at': None,
                'updated_at': None,
                'source': 'local',
            }
        else:
            page_dict['body'] = file_data['body']
    elif page_dict is None:
        # 本地没有则回退公共库（只读）
        common = wiki_service.read_common_concept_page(slug)
        if common:
            fm = common['frontmatter']
            page_dict = {
                'id': 0,
                'title': fm.get('title', slug),
                'slug': slug,
                'kind': fm.get('kind', 'concept'),
                'summary': fm.get('summary', ''),
                'body': common['body'],
                'sources': fm.get('sources', []),
                'confidence': fm.get('confidence', 0.0),
                'links': [],
                'created_at': None,
                'updated_at': None,
                'source': 'common',
            }
        else:
            return error_response('页面不存在', 404)

    return success_response(page_dict)


@wiki_bp.route('/api/wiki/pages/<slug>', methods=['PUT'])
def update_page(slug):
    """编辑本地概念页（标题 / 摘要 / 正文），同步 DB 与磁盘并重建索引。"""
    data = request.get_json(silent=True) or {}
    if not any(k in data for k in ('title', 'summary', 'body')):
        return error_response('至少提供 title、summary 或 body', 400)

    page = WikiPage.query.filter_by(slug=slug).first()
    file_data = wiki_service.read_concept_page(slug)
    if not page and not file_data:
        if wiki_service.read_common_concept_page(slug):
            return error_response('公共库概念只读，不能修改', 403)
        return error_response('页面不存在', 404)

    fm = (file_data or {}).get('frontmatter') or {}
    title = page.title if page else fm.get('title', slug)
    summary = page.summary if page else fm.get('summary', '')
    body = page.body if page else (file_data or {}).get('body', '')
    kind = page.kind if page else fm.get('kind', 'concept')
    try:
        sources = json.loads(page.sources) if page and page.sources else fm.get('sources', [])
    except (TypeError, ValueError):
        sources = fm.get('sources', [])
    confidence = page.confidence if page else fm.get('confidence', 0.0)

    if 'title' in data:
        if not isinstance(data['title'], str) or not data['title'].strip():
            return error_response('标题不能为空', 400)
        title = data['title'].strip()[:200]
    if 'summary' in data:
        if not isinstance(data['summary'], str):
            return error_response('摘要必须是字符串', 400)
        summary = data['summary'].strip()
    if 'body' in data:
        if not isinstance(data['body'], str):
            return error_response('正文必须是字符串', 400)
        body = data['body']

    wiki_service.save_concept_page(
        slug, title, body, summary=summary, sources=sources, kind=kind, confidence=confidence
    )
    if page:
        page.title = title
        page.summary = summary
        page.body = body
        page.content_hash = wiki_service.compute_hash(body)
        db.session.commit()
    else:
        # 仅磁盘存在：若已有同 slug 记录则不会走到这里；返回文件态
        pass

    wiki_service.generate_index()
    from .compiler.retrieval import invalidate_bm25
    invalidate_bm25()

    import threading
    app_ref = current_app._get_current_object()

    def _bg():
        with app_ref.app_context():
            try:
                from .compiler.retrieval import update_page_embeddings
                update_page_embeddings()
            except Exception:
                pass

    threading.Thread(target=_bg, daemon=True).start()

    if page:
        result = page.to_dict()
    else:
        result = {
            'id': 0,
            'title': title,
            'slug': slug,
            'kind': kind,
            'summary': summary,
            'body': body,
            'sources': sources,
            'confidence': confidence,
            'links': [],
            'provenance_refs': [],
            'review_status': 'approved',
            'author': '',
            'created_at': None,
            'updated_at': None,
        }
    result['source'] = 'local'
    return success_response(result, '已保存')


@wiki_bp.route('/api/wiki/pages/<slug>', methods=['DELETE'])
def delete_page(slug):
    page = WikiPage.query.filter_by(slug=slug).first()
    file_data = wiki_service.read_concept_page(slug)
    if not page and not file_data:
        if wiki_service.read_common_concept_page(slug):
            return error_response('公共库概念只读，不能删除', 403)
        return error_response('页面不存在', 404)

    wiki_service.delete_concept_page(slug)
    if page:
        db.session.delete(page)
        db.session.commit()
    wiki_service.generate_index()
    from .compiler.retrieval import invalidate_bm25
    invalidate_bm25()
    return success_response(None, '删除成功')


@wiki_bp.route('/api/wiki/index', methods=['GET'])
def get_index():
    index_path = os.path.join(wiki_service.get_wiki_root(), 'index.md')
    if not os.path.isfile(index_path):
        wiki_service.generate_index()

    if os.path.isfile(index_path):
        with open(index_path, 'r', encoding='utf-8') as f:
            content = f.read()
        return success_response({'content': content})

    return success_response({'content': ''})


@wiki_bp.route('/api/wiki/query', methods=['POST'])
def query_wiki():
    data = request.get_json()
    question = data.get('question', '').strip()
    save = data.get('save', False)

    if not question:
        return error_response('请输入问题')

    try:
        result = wiki_compiler.query_wiki(question, save=save)
        return success_response(result)
    except RuntimeError as e:
        return error_response(str(e))
    except Exception as e:
        return error_response(f'查询失败: {str(e)}')


@wiki_bp.route('/api/wiki/queries', methods=['GET'])
def get_queries():
    queries = wiki_service.list_query_pages()
    return success_response(queries)


@wiki_bp.route('/api/wiki/queries/<slug>', methods=['GET'])
def get_query_detail(slug):
    """读取一条已保存的问答记录（queries/<slug>.md）。"""
    from common.slug_utils import safe_slug as _safe_slug_fn

    safe = _safe_slug_fn(slug)
    filepath = os.path.join(wiki_service.get_queries_dir(), safe + '.md')
    if not os.path.isfile(filepath):
        return error_response('查询记录不存在', 404)
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()
    return success_response({'slug': safe, 'content': content})


@wiki_bp.route('/api/wiki/graph', methods=['GET'])
def get_graph():
    def _merge_memory(nodes, edges, slug_set):
        from domains.knowledge.memory.graph import collect_memory_nodes, build_memory_edges
        mem_nodes = collect_memory_nodes()
        for n in mem_nodes:
            nodes.append({'id': n['id'], 'label': n['title'], 'kind': 'memory', 'size': n['size'], 'source': 'local'})
        edges.extend(build_memory_edges(mem_nodes, slug_set))

    pages = WikiPage.query.filter(
        WikiPage.review_status.in_(['approved', 'chat'])
    ).all()

    if not pages:
        file_pages = wiki_service.list_concept_pages()
        nodes = []
        edges = []
        slug_set = set()
        slug_title_map = {}

        for fm in file_pages:
            slug = fm.get('slug', '')
            title = fm.get('title', slug)
            slug_set.add(slug)
            slug_title_map[slug] = title
            nodes.append({
                'id': slug,
                'label': title,
                'kind': fm.get('kind', 'concept'),
                'size': 1,
                'source': 'local',
            })

        # 合并公共库节点（只读，source='common'）
        if Config.INSTANCE_MODE == 'personal' and Config.COMMON_RESOURCE_PATH:
            common_pages = wiki_service.list_common_concept_pages()
            for fm in common_pages:
                slug = fm.get('slug', '')
                if slug in slug_set:
                    continue
                title = fm.get('title', slug)
                slug_set.add(slug)
                slug_title_map[slug] = title
                nodes.append({
                    'id': slug,
                    'label': title,
                    'kind': fm.get('kind', 'concept'),
                    'size': 1,
                    'source': 'common',
                })

        _merge_memory(nodes, edges, slug_set)
        return success_response({'nodes': nodes, 'edges': edges})

    nodes = []
    edges = []
    slug_set = set()
    slug_title_map = {}

    # 每页只解析一次 links，避免 to_dict() 重复做 JSON 反序列化
    page_links = []
    for p in pages:
        links = json.loads(p.links) if p.links else []
        page_links.append((p, links))
        slug_set.add(p.slug)
        slug_title_map[p.slug] = p.title
        nodes.append({
            'id': p.slug,
            'label': p.title,
            'kind': p.kind or 'concept',
            'size': len(links) + 1,
            'source': 'local',
        })

    added_edges = set()
    for p, links in page_links:
        for link in links:
            matched_slug = normalize_link(link, slug_set, slug_title_map)

            if matched_slug:
                edge_key = f"{p.slug}->{matched_slug}"
                if edge_key not in added_edges:
                    added_edges.add(edge_key)
                    edges.append({
                        'source': p.slug,
                        'target': matched_slug,
                    })

    _merge_memory(nodes, edges, slug_set)
    return success_response({'nodes': nodes, 'edges': edges})


@wiki_bp.route('/api/wiki/candidates', methods=['GET'])
def get_candidates():
    candidates = WikiPage.query.filter_by(review_status='pending').order_by(WikiPage.created_at.desc()).all()
    out = []
    for c in candidates:
        d = c.to_dict()
        srcs = d.get('sources') or []
        # 来源判定：晋升出来的记忆会落成 _promoted/*.md 一篇"文章"
        d['origin'] = 'memory' if any('_promoted/' in str(s) for s in srcs) else 'article'
        out.append(d)
    return success_response(out)


@wiki_bp.route('/api/wiki/candidates/<int:page_id>/approve', methods=['POST'])
def approve_candidate(page_id):
    page = WikiPage.query.get(page_id)
    if not page or page.review_status != 'pending':
        return error_response('候选页面不存在', 404)

    page.review_status = 'approved'
    db.session.commit()
    wiki_service.generate_index()
    from .compiler.retrieval import invalidate_bm25
    invalidate_bm25()

    import threading
    app_ref = current_app._get_current_object()
    def _bg():
        with app_ref.app_context():
            try:
                from .compiler.retrieval import update_page_embeddings
                update_page_embeddings()
            except Exception:
                pass
    t = threading.Thread(target=_bg, daemon=True)
    t.start()

    return success_response(page.to_dict(), '审批通过')


@wiki_bp.route('/api/wiki/candidates/<int:page_id>/reject', methods=['DELETE'])
def reject_candidate(page_id):
    page = WikiPage.query.get(page_id)
    if not page or page.review_status != 'pending':
        return error_response('候选页面不存在', 404)

    slug = page.slug
    wiki_service.delete_concept_page(slug)
    db.session.delete(page)
    db.session.commit()
    from .compiler.retrieval import invalidate_bm25
    invalidate_bm25()

    return success_response(None, '已拒绝')


# ────────────────── Phase 2: 公共库同步 ──────────────────

@wiki_bp.route('/api/wiki/sync/status', methods=['GET'])
def get_sync_status():
    from common.sync_service import get_sync_status as _get_status, is_common_enabled
    return success_response({
        **_get_status(),
        'enabled': is_common_enabled(),
        'instance_mode': Config.INSTANCE_MODE,
    })


@wiki_bp.route('/api/wiki/sync', methods=['POST'])
def trigger_sync():
    from common.sync_service import sync_common_library_async
    result = sync_common_library_async()
    if result['success']:
        return success_response(result, result['message'])
    return error_response(result['message'], 400)


# ────────────────── Phase 3: 知识贡献 ──────────────────

@wiki_bp.route('/api/wiki/submit', methods=['POST'])
def submit_to_public():
    """个人实例提交知识到公共库。

    前端传入 slug（本地概念页标识），后端读取本地页面，
    通过 HTTP JSON-RPC 调用公共实例的 submit_to_public MCP 工具。
    """
    data = request.get_json(silent=True) or {}
    slug = data.get('slug')
    if not slug:
        return error_response('slug 必填', 400)

    # 读取本地概念页
    page_data = wiki_service.read_concept_page(slug)
    if not page_data:
        return error_response(f'本地概念页不存在: {slug}', 404)

    fm = page_data['frontmatter']
    body = page_data['body']

    # 构造提交参数
    submit_args = {
        'title': fm.get('title', slug),
        'body': body,
        'summary': fm.get('summary', ''),
        'sources': fm.get('sources', []),
        'kind': fm.get('kind', 'concept'),
    }

    # 调用公共实例 MCP
    import requests as req
    public_url = Config.COMMON_GIT_REPO  # 暂用 Git repo URL 做标识，实际需配置公共实例 API 地址
    public_api = os.environ.get('PUBLIC_MCP_URL', '')
    submitter_token = Config.MCP_SUBMITTER_TOKEN

    if not public_api:
        return error_response('未配置 PUBLIC_MCP_URL（公共实例 MCP 端点）', 400)

    headers = {'Content-Type': 'application/json'}
    if submitter_token:
        headers['Authorization'] = f'Bearer {submitter_token}'

    rpc_payload = {
        'jsonrpc': '2.0',
        'method': 'tools/call',
        'params': {
            'name': 'submit_to_public',
            'arguments': submit_args,
        },
        'id': 1,
    }

    try:
        resp = req.post(public_api, json=rpc_payload, headers=headers, timeout=30)
        result = resp.json()

        if 'error' in result:
            return error_response(f'公共实例拒绝: {result["error"].get("message", "")}', 400)

        return success_response(result.get('result'), '已提交到公共库审批队列')

    except req.exceptions.ConnectionError:
        return error_response('无法连接公共实例', 503)
    except Exception as e:
        return error_response(f'提交失败: {str(e)}', 500)


# ────────────────── SAP 物料批量导入 ──────────────────

@wiki_bp.route('/api/wiki/import-sap', methods=['POST'])
def import_sap_materials():
    """从 SAP MCP 的 SQLite 导入物料数据到 Wiki。

    Body:
        {db_path: str, batch: int (optional), dry_run: bool (optional)}
    """
    data = request.get_json(silent=True) or {}
    db_path = data.get('db_path', '')

    # 默认路径：尝试 SAP MCP 的标准位置
    if not db_path:
        default = os.path.normpath(os.path.join(repo_root(__file__), '..', 'MCP', 'sap', 'data', 'materials.db'))
        if os.path.isfile(default):
            db_path = default

    if not db_path or not os.path.isfile(db_path):
        return error_response('未找到 SAP MCP 数据库，请指定 db_path', 400)

    from common.import_sap_materials import import_materials_from_sap_db
    result = import_materials_from_sap_db(
        db_path,
        batch_size=data.get('batch'),
        dry_run=data.get('dry_run', False),
    )

    if 'error' in result:
        return error_response(result['error'], 400)

    return success_response(result, f"导入完成：{result.get('imported', 0)} 新增，{result.get('skipped', 0)} 跳过")
