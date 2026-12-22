"""公众号快照 adapter（v1.10.0 P5；v1.12.0 把公共零件抽到 `_shared`）。

分层：`fetch_html`（取页）→ `parse`（标题/作者/时间/正文）→ `ingest`（落盘 + 登记）。
公众号特有的只有两件：`#js_content` 的平衡括号切片、`var ct` 的时间回退。
"""
import re
from datetime import datetime

from .. import store
from ..html2md import html_to_markdown
from ._shared import (
    IngestError, METHOD, element_text, fetch_html, localize_images,
    materialize_article, meta_content, strip_scripts, sync_one, write_original,
)

ADAPTER = 'wechat'
ADAPTER_VER = '1'
EXTRACTOR_VER = '1'

FOLDER_NAME = '公众号'
FOLDER_LABEL = '公众号'
FOLDER_ICON = 'chat_bubble'


def _published_from_js(html):
    """真实页面的 `#publish_time` 是空标签，时间由 JS 填；静态页里只有 `var ct = "<epoch>"`。"""
    m = re.search(r'var\s+ct\s*=\s*["\'](\d{9,12})["\']', html)
    if not m:
        return ''
    try:
        return datetime.fromtimestamp(int(m.group(1))).strftime('%Y-%m-%d %H:%M')
    except (ValueError, OSError):
        return ''


def _slice_div(html, id_marker='id="js_content"'):
    """按 div 配对取出 js_content 内部 HTML（不能只用非贪婪正则：正文里 div 是嵌套的）。"""
    i = html.find(id_marker)
    if i < 0:
        return ''
    start = html.rfind('<div', 0, i)
    if start < 0:
        return ''
    depth = 0
    for m in re.compile(r'</?div\b', re.I).finditer(html, start):
        depth += -1 if m.group(0).startswith('</') else 1
        if depth == 0:
            inner_start = html.find('>', start) + 1
            return html[inner_start:m.start()]
    return ''


def parse(html):
    """返回 {title, author, published_at, content_html, content_ok}。"""
    title = element_text(html, 'id="activity-name"') or meta_content(html, 'og:title')
    author = element_text(html, 'id="js_name"') or meta_content(html, 'og:article:author')
    published_at = element_text(html, 'id="publish_time"') or _published_from_js(html)
    content_html = strip_scripts(_slice_div(html))
    return {
        'title': title,
        'author': author,
        'published_at': published_at,
        'content_html': content_html,
        # 没有正文就当抽取失败：产物留下但派生件标 failed（D17）
        'content_ok': bool(re.sub(r'<[^>]+>', '', content_html).strip()
                            or '<img' in content_html.lower()),
    }


def ingest(url=None, html=None, now=None, fetch=None, downloader=None):
    """导入一篇公众号文章。

    - `html` 给了就跳过抓取（离线测试/粘贴导入走这条）
    - 抓取失败 → 抛 IngestError（不留产物）
    - 抽取失败 → 产物照留，`derived.status = failed`
    """
    now = now or datetime.now()
    fetch = fetch or fetch_html

    if html is None:
        if not url:
            raise IngestError('缺少 url 或 html')
        html = fetch(url)
    if not html:
        raise IngestError('空 HTML')
    url = url or ''

    artifact_id = store.unique_id(url or f'inline-{now.timestamp()}', now)
    directory = store.ensure_artifact_dir(artifact_id)
    raw, original_rel = write_original(directory, html)

    parsed = parse(html)
    title = parsed['title'] or f'公众号 {artifact_id}'
    errors = []

    body_md = ''
    text_status = 'failed'
    if parsed['content_ok']:
        localized, _images, img_errors = localize_images(
            parsed['content_html'], directory, downloader=downloader)
        errors.extend(img_errors)
        body_md = html_to_markdown(localized)
        text_status = 'ready' if body_md.strip() else 'failed'
        if text_status == 'failed':
            errors.append('正文转换后为空')
        text_rel = store.to_resource_rel(
            store.write_text(directory, 'text.md', body_md + ('\n' if body_md else '')))
    else:
        # D17：抽取失败也要留下"读过但没有"的证据，而不是什么都不建
        errors.append('正文抽取失败：页面里没有 js_content 内容')
        text_rel = store.to_resource_rel(store.write_text(directory, 'text.md', ''))

    meta = {
        'schema': store.SCHEMA_VERSION,
        'id': artifact_id,
        'kind': 'wechat',
        'title': title,
        'author': parsed['author'],
        'published_at': parsed['published_at'],
        'captured_at': now.strftime('%Y-%m-%dT%H:%M:%S'),
        'source': {
            'uri': url,
            'method': METHOD if html is not None else 'inline-html',
            'adapter': ADAPTER,
            'adapter_ver': ADAPTER_VER,
        },
        'original': {
            'path': original_rel,
            'sha256': store.sha256_bytes(raw),
            'bytes': len(raw),
            'mime': 'text/html',
        },
        'derived': [],
    }

    if text_rel:
        meta['derived'].append({
            'role': 'text',
            'path': text_rel,
            'status': text_status,
            'extractor_ver': EXTRACTOR_VER,
            'error': '; '.join(errors),
        })

    article_rel = ''
    full_md = ''
    if text_status == 'ready':
        article_md = body_md.replace('](img/', f'](/api/artifact/{artifact_id}/img/')
        try:
            full_md = materialize_article(
                artifact_id, title, article_md, meta,
                FOLDER_NAME, FOLDER_LABEL, FOLDER_ICON)
            article_rel = store.to_resource_rel(full_md)
            meta['derived'].append({
                'role': 'markdown',
                'path': article_rel,
                'status': 'ready',
                'extractor_ver': EXTRACTOR_VER,
                'error': '',
            })
        except OSError as exc:
            errors.append(f'生成文章失败: {exc}')

    store.write_meta(directory, meta)
    sync_one(artifact_id)

    return {
        'id': artifact_id,
        'title': title,
        'article_path': full_md,
        'article_rel': article_rel,
        'status': text_status,
        'errors': errors,
        'dir': directory,
    }
