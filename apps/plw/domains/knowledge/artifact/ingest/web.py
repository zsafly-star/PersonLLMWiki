"""网页快照 adapter（v1.12.0）。

与公众号的差别只有三处：
  1. 正文不能靠某个固定 id，只能"去噪 + 取 body"；
  2. 元数据走 Open Graph（`og:title` / `article:published_time`），没有就退到 `<title>`；
  3. 来源会失效 —— meta 里记 `source.status`（alive/dead/unknown）与 `last_check`，
     由 `POST /api/artifact/<id>/recheck` 更新（快照本身永远留着）。

其余（原始件不可变、派生件可重算、失败不阻塞、文章 materialize）全部复用 `_shared`。
"""
import re
from datetime import datetime
from html import unescape

from .. import store
from ..html2md import html_to_markdown
from ._shared import (
    IngestError, METHOD, UA, element_text, fetch_html, localize_images,
    materialize_article, meta_content, strip_blocks, strip_scripts, sync_one,
    write_original,
)

ADAPTER = 'web'
ADAPTER_VER = '1'
EXTRACTOR_VER = '1'

FOLDER_NAME = '网页'
FOLDER_LABEL = '网页'
FOLDER_ICON = 'public'

_KEEP_TAGS = ('p', 'div', 'section', 'article', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
              'li', 'ul', 'ol', 'blockquote', 'pre', 'table', 'hr', 'br', 'img')


def _title_tag(html):
    m = re.search(r'<title[^>]*>(.*?)</title>', html, re.I | re.S)
    return unescape(re.sub(r'<[^>]+>', '', m.group(1))).strip() if m else ''


def _slice_body(html):
    m = re.search(r'<body[^>]*>(.*?)</body\s*>', html, re.I | re.S)
    return m.group(1) if m else html


def _article_slice(html):
    """有 <article> 就用它（语义标签是正文最强的信号）。"""
    i = html.find('<article')
    if i < 0:
        return ''
    start = i
    depth = 0
    for m in re.finditer(r'<\s*(/?)\s*article\b', html[start:], re.I):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            open_end = html.find('>', start)
            return html[open_end + 1:start + m.start()]
    return ''


def parse(html):
    """返回 {title, author, published_at, content_html, content_ok}。"""
    title = (meta_content(html, 'og:title') or _title_tag(html)
             or element_text(html, 'id="activity-name"'))
    author = (meta_content(html, 'og:site_name') or meta_content(html, 'author')
              or meta_content(html, 'og:article:author'))
    published_at = (meta_content(html, 'article:published_time')
                    or meta_content(html, 'og:published_time'))

    body = strip_blocks(strip_scripts(_article_slice(html) or _slice_body(html)))
    # 顺手把 <a> 里的 javascript: / mailto: 空链接保留文字即可（html_to_markdown 会处理成普通文本）
    body = re.sub(r'<(script|style)\b[^>]*>.*?</\1\s*>', '', body, flags=re.I | re.S)

    text_len = len(re.sub(r'<[^>]+>', '', body).strip())
    content_ok = text_len >= 80 or '<img' in body.lower()
    return {
        'title': title,
        'author': author,
        'published_at': published_at,
        'content_html': body,
        'content_ok': content_ok,
    }


def ingest(url=None, html=None, now=None, fetch=None, downloader=None):
    """导入一个网页快照。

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
    title = parsed['title'] or url or f'网页 {artifact_id}'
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
        errors.append('正文抽取失败：页面可用文本不足 80 字')
        text_rel = store.to_resource_rel(store.write_text(directory, 'text.md', ''))

    meta = {
        'schema': store.SCHEMA_VERSION,
        'id': artifact_id,
        'kind': 'web',
        'title': title,
        'author': parsed['author'],
        'published_at': parsed['published_at'],
        'captured_at': now.strftime('%Y-%m-%dT%H:%M:%S'),
        'source': {
            'uri': url,
            'method': METHOD if html is not None else 'inline-html',
            'adapter': ADAPTER,
            'adapter_ver': ADAPTER_VER,
            # 抓取成功即认为当次存活；后续由 recheck 更新
            'status': 'alive' if url else '',
            'last_check': now.strftime('%Y-%m-%dT%H:%M:%S') if url else '',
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
