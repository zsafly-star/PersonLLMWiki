"""产物接入器的公共零件（v1.12.0）。

只放**与具体站点无关**的东西：取页、抽 meta、图片本地化、落原始件、materialize 文章。
公众号 / 网页两个 adapter 都从这里取，避免第二份实现漂移（v1.10.0 的教训）。
"""
import base64
import json
import os
import re
from html import unescape
from urllib.parse import urlparse

import requests

from config import Config

from .. import store

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
METHOD = 'http-get'

MIME_EXT = {
    'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif',
    'image/webp': 'webp', 'image/bmp': 'bmp', 'image/svg+xml': 'svg',
}


class IngestError(Exception):
    """抓取阶段失败：没有原始件，就不该留下半个产物。"""


# ── 元数据 ──────────────────────────────────────────────────────────────

def element_text(html, id_marker):
    """取 `id_marker` 所在元素里的**全部**文本（标题常套着 `<span>`，不能只看第一个 `<`）。"""
    i = html.find(id_marker)
    if i < 0:
        return ''
    start = html.rfind('<', 0, i)
    if start < 0:
        return ''
    tag_match = re.match(r'<\s*([a-zA-Z0-9]+)', html[start:start + 32])
    if not tag_match:
        return ''
    tag = tag_match.group(1).lower()
    open_end = html.find('>', start)
    if open_end < 0:
        return ''
    depth = 0
    for m in re.finditer(r'<\s*(/?)\s*' + tag + r'\b', html[start:], re.I):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            inner = html[open_end + 1:start + m.start()]
            return unescape(re.sub(r'<[^>]+>', '', inner)).strip()
    return ''


def meta_content(html, prop):
    m = re.search(
        r'<meta[^>]+(?:property|name)\s*=\s*["\']' + re.escape(prop)
        + r'["\'][^>]*content\s*=\s*["\']([^"\']*)',
        html, re.I)
    return unescape(m.group(1)).strip() if m else ''


def strip_scripts(html):
    html = re.sub(r'<script\b.*?</script>', '', html, flags=re.I | re.S)
    html = re.sub(r'<style\b.*?</style>', '', html, flags=re.I | re.S)
    html = re.sub(r'<noscript\b.*?</noscript>', '', html, flags=re.I | re.S)
    html = re.sub(r'<!--.*?-->', '', html, flags=re.S)
    return html.strip()


def strip_blocks(html, tags=('nav', 'header', 'footer', 'aside', 'form', 'iframe')):
    """按标签配对删掉整块（导航/页脚这类噪音）。逐标签做，避免误删嵌套正文。"""
    for tag in tags:
        pattern = re.compile(r'<' + tag + r'\b[^>]*>.*?</' + tag + r'\s*>', re.I | re.S)
        prev = None
        while prev != html:
            prev = html
            html = pattern.sub('', html)
    return html


# ── 抓取 ────────────────────────────────────────────────────────────────

def _solve_js_cookie_challenge(html):
    """还原简单 JS Cookie 挑战（如 CSDN 521）里的 document.cookie 字符串。

    只按固定模板做数值还原，不执行任何 JS；格式不符时返回 None。
    """
    try:
        arr_match = re.search(r'oo\s*=\s*\[([^\]]+)\]', html)
        fn_match = re.search(r'function\s+(\w+)\s*\(\s*(\w+)\s*\)', html)
        if not arr_match or not fn_match:
            return None
        arr = [int(x.strip(), 0) for x in arr_match.group(1).split(',')]
        fn_name = fn_match.group(1)
        call = re.search(
            r'setTimeout\("' + re.escape(fn_name) + r'\((\d+)\)"', html)
        if not call:
            return None
        key = int(call.group(1))

        first = re.search(
            r'qo\s*=\s*"qo=(\d+);\s*do\{oo\[qo\]=\(-oo\[qo\]\)&0xff;\s*'
            r'oo\[qo\]=\(\(\(oo\[qo\]>>(\d+)\)\|\(\(oo\[qo\]<<(\d+)\)&0xff\)\)-(\d+)\)&0xff;\}\s*'
            r'while\(--qo>=(\d+)\);"',
            html)
        second = re.search(
            r'qo\s*=\s*(\d+);\s*do\s*\{\s*oo\[qo\]\s*=\s*\(oo\[qo\]\s*-\s*oo\[qo\s*-\s*1\]\)\s*&\s*0xff;\s*\}\s*'
            r'while\s*\(--\s*qo\s*>=\s*(\d+)\s*\)',
            html)
        third = re.search(
            r'if\s*\(qo\s*>\s*(\d+)\)\s*break;\s*'
            r'oo\[qo\]\s*=\s*\(\(\(\(\(\(oo\[qo\]\s*\+\s*(\d+)\)\s*&\s*0xff\)\s*\+\s*(\d+)\)\s*&\s*0xff\)\s*<<\s*(\d+)\)\s*&\s*0xff\)\s*\|\s*'
            r'\(\(\(\(\(oo\[qo\]\s*\+\s*(\d+)\)\s*&\s*0xff\)\s*\+\s*(\d+)\)\s*&\s*0xff\)\s*>>\s*(\d+)\)',
            html)
        skip_match = re.search(r'if\s*\(qo\s*%\s*(\d+)\)\s*po\s*\+=', html)
        if not first or not second or not third or not skip_match:
            return None

        start, rshift, lshift, sub_const, lower = map(int, first.groups())
        second_start, second_lower = map(int, second.groups())
        third_end, add1, add2, shl, add1b, add2b, shr = map(int, third.groups())
        skip = int(skip_match.group(1))

        qo = start
        while qo >= lower:
            v = (-arr[qo]) & 0xff
            arr[qo] = (((v >> rshift) | ((v << lshift) & 0xff)) - sub_const) & 0xff
            qo -= 1
        qo = second_start
        while qo >= second_lower:
            arr[qo] = (arr[qo] - arr[qo - 1]) & 0xff
            qo -= 1
        for qo in range(1, third_end + 1):
            v = ((((arr[qo] + add1) & 0xff) + add2) & 0xff)
            arr[qo] = ((v << shl) & 0xff) | (v >> shr)

        payload = ''.join(
            chr(arr[qo] ^ key) for qo in range(1, len(arr) - 1) if qo % skip)
        m = re.search(r'document\.cookie\s*=\s*[\'"]([^\'"]+)', payload)
        return m.group(1) if m else None
    except (ValueError, IndexError, re.error):
        return None


def _apply_cookie_header(session, cookie_header, url):
    parts = [p.strip() for p in cookie_header.split(';') if p.strip()]
    if not parts or '=' not in parts[0]:
        return False
    name, value = (s.strip() for s in parts[0].split('=', 1))
    attrs = {}
    for part in parts[1:]:
        if '=' in part:
            k, v = part.split('=', 1)
            attrs[k.strip().lower()] = v.strip()
    domain = attrs.get('domain') or (urlparse(url).hostname or '')
    try:
        session.cookies.set(name, value, domain=domain, path=attrs.get('path') or '/')
    except requests.RequestException:
        return False
    return True


def fetch_html(url, timeout=25):
    if not re.match(r'^https?://', url or '', re.I):
        raise IngestError('只支持 http/https 链接')
    try:
        resp = requests.get(url, headers={'User-Agent': UA}, timeout=timeout)
    except requests.RequestException as exc:
        raise IngestError(f'抓取失败：{type(exc).__name__}: {exc}') from exc
    if resp.status_code == 521:
        cookie_header = _solve_js_cookie_challenge(resp.text)
        if cookie_header:
            try:
                with requests.Session() as session:
                    session.cookies.update(resp.cookies)
                    if _apply_cookie_header(session, cookie_header, url):
                        resp = session.get(url, headers={'User-Agent': UA}, timeout=timeout)
            except requests.RequestException as exc:
                raise IngestError(f'抓取失败：{type(exc).__name__}: {exc}') from exc
    if resp.status_code != 200:
        raise IngestError(f'抓取失败：HTTP {resp.status_code}')
    resp.encoding = resp.encoding or 'utf-8'
    return resp.text


def probe_url(url, timeout=10):
    """只问"还活着吗"：返回 alive / dead / unknown。不抓正文。"""
    if not re.match(r'^https?://', url or '', re.I):
        return 'unknown'
    try:
        resp = requests.head(url, headers={'User-Agent': UA},
                             timeout=timeout, allow_redirects=True)
        if resp.status_code in (405, 403):
            resp = requests.get(url, headers={'User-Agent': UA},
                                timeout=timeout, allow_redirects=True, stream=True)
    except requests.RequestException:
        return 'unknown'
    if resp.status_code in (404, 410):
        return 'dead'
    if resp.status_code < 400:
        return 'alive'
    return 'unknown'


# ── 图片 ────────────────────────────────────────────────────────────────

def img_attr(tag, name):
    m = re.search(name + r'\s*=\s*"([^"]*)"', tag, re.I) or \
        re.search(name + r"\s*=\s*'([^']*)'", tag, re.I)
    return m.group(1).strip() if m else ''


def decode_data_uri(src):
    m = re.match(r'^data:(image/[\w.+-]+);base64,(.+)$', src, re.I | re.S)
    if not m:
        return None, None
    return base64.b64decode(m.group(2)), MIME_EXT.get(m.group(1).lower(), 'bin')


def download_image(src, timeout=20):
    resp = requests.get(src, headers={'User-Agent': UA}, timeout=timeout)
    if resp.status_code != 200 or not resp.content:
        raise IngestError(f'HTTP {resp.status_code}')
    mime = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
    ext = MIME_EXT.get(mime)
    if not ext:
        ext = os.path.splitext(src.split('?')[0])[1].lstrip('.').lower() or 'bin'
    return resp.content, ext


def localize_images(content_html, directory, downloader=None):
    """把 <img> 全部本地化；返回 (改写后的 HTML, 图片列表, 失败列表)。

    下载失败**不阻断**正文：只记一条 error，图片从正文里去掉。
    """
    downloader = downloader or download_image
    images, errors = [], []
    counter = {'n': 0}

    def repl(match):
        tag = match.group(0)
        src = img_attr(tag, 'data-src') or img_attr(tag, 'src')
        alt = img_attr(tag, 'alt')
        if not src:
            return ''
        if src.startswith('data:'):
            data, ext = decode_data_uri(src)
            if not data:
                errors.append(f'图片解码失败({src[:40]})')
                return ''
        elif src.startswith(('http://', 'https://')):
            try:
                data, ext = downloader(src)
            except Exception as exc:  # noqa: BLE001 - 单张图失败不影响正文
                errors.append(f'图片下载失败({src[:80]}): {exc}')
                return ''
        else:
            return f'<img src="{src}" alt="{alt}">'

        counter['n'] += 1
        name = f'{counter["n"]:03d}.{ext}'
        path = os.path.join(directory, 'img', name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
        images.append({'name': name, 'bytes': len(data), 'src': src[:200]})
        return f'<img src="img/{name}" alt="{alt}">'

    rewritten = re.sub(r'<img\b[^>]*>', repl, content_html, flags=re.I)
    return rewritten, images, errors


# ── 落盘 ────────────────────────────────────────────────────────────────

def write_original(directory, html):
    raw = html.encode('utf-8')
    store.write_bytes(directory, 'original.html', raw)
    return raw, store.to_resource_rel(os.path.join(directory, 'original.html'))


def free_article_name(folder, base):
    name = f'{base}.md'
    if not os.path.exists(os.path.join(folder, name)):
        return name
    n = 2
    while os.path.exists(os.path.join(folder, f'{base} ({n}).md')):
        n += 1
    return f'{base} ({n}).md'


def ensure_article_folder(folder, label, icon):
    """建文章目录（index.md + .zsnote.json），语义与 article 域一致，但**不 import 那个域**：
    跨域引用会把 article 的 ORM 一起拖进来（v1.8.0 的域化守卫也不允许这个方向）。"""
    os.makedirs(folder, exist_ok=True)
    index_path = os.path.join(folder, 'index.md')
    if not os.path.isfile(index_path):
        with open(index_path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(f'# {label}\n')
    meta_path = os.path.join(folder, '.zsnote.json')
    if not os.path.isfile(meta_path):
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump({'icon': icon, 'name': label}, f, ensure_ascii=False, indent=2)


def materialize_article(artifact_id, title, body_md, meta, folder_name, folder_label, icon):
    """把正文落成文章页可读的 .md（D18：属派生物，不是第二真源）。"""
    folder = os.path.join(Config.ARTICLE_PATH, folder_name)
    ensure_article_folder(folder, folder_label, icon)

    name = free_article_name(folder, store.safe_filename(title))
    full = os.path.join(folder, name)
    source = (meta.get('source') or {})
    header = [
        f'# {title}',
        '',
        f'> 来源：[{source.get("uri", "")}]({source.get("uri", "")})',
        f'> 作者：{meta.get("author") or "—"} · 发布：{meta.get("published_at") or "—"} · '
        f'抓取：{meta.get("captured_at") or "—"}',
        f'> 快照：产物 `{artifact_id}`（原始件 sha256 `{(meta.get("original") or {}).get("sha256", "")[:12]}`）',
        '',
        body_md,
        '',
    ]
    with open(full, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(header))
    return full


def sync_one(artifact_id):
    from .. import index as artifact_index
    artifact_index.sync_one(artifact_id)
