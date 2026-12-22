"""文档产物 adapter（v1.13.0）：PDF / Word / Excel / PowerPoint → 快照 + 派生 Markdown。

设计要点（与 v1.12.0 的 `_shared` 一脉相承）：

- **原件永远是字节**：`original.<ext>` + mime + sha256，不可变；
- **Markdown 是派生物**：能重算就用 `extractor_ver` 记住算法版本；解析失败标 `failed` 并给原因；
- **保真度分档**（见任务书 §3）：
  - PDF：逐页纯文本（PyMuPDF），丢排版/表格结构；扫描件**不做 OCR**，显式 failed；
  - Word：标题级别 + 段落 + 表格 + 内嵌图片（按文档顺序插入），丢样式/批注/修订；
  - Excel：每张工作表一张 Markdown 表，多表=多个 section，只取值不取公式；
  - PPT：每页一个 section，文本按段落拼接，图片抽到 img/ 并在页末列出。

不引入第三方包（除已有的 PyMuPDF）：docx/xlsx/pptx 都是 zip + XML，标准库足够。
"""
import os
import re
import zipfile
from datetime import datetime
from io import BytesIO
from xml.etree import ElementTree as ET

from config import Config

from .. import store
from ._shared import IngestError, materialize_article, sync_one

ADAPTER = 'doc'
ADAPTER_VER = '1'
EXTRACTOR_VER = '1'

FOLDER_NAME = '文档'
FOLDER_LABEL = '文档'
FOLDER_ICON = 'description'

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
P = 'http://schemas.openxmlformats.org/presentationml/2006/main'

MIME = {
    'pdf': 'application/pdf',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
}

# 每种格式最多抽多少：防一个 200 页 PPT 把 Markdown 撑爆
MAX_ROWS_PER_SHEET = 400
MAX_SLIDES = 200
MAX_PDF_PAGES = 300


def detect(raw, filename=''):
    """按魔数 + 扩展名判断格式；返回 (ext, mime) 或抛 IngestError。"""
    head = raw[:8]
    if head.startswith(b'%PDF'):
        return 'pdf', MIME['pdf']

    name = (filename or '').lower()
    ext = os.path.splitext(name)[1].lstrip('.')
    if ext in ('docx', 'xlsx', 'pptx'):
        return ext, MIME[ext]

    # 没扩展名时：zip 里看目录判断
    try:
        with zipfile.ZipFile(BytesIO(raw)) as zf:
            names = set(zf.namelist())
    except zipfile.BadZipFile:
        raise IngestError('无法识别格式：既不是 PDF，也不是 Office（docx/xlsx/pptx）文件')
    if 'word/document.xml' in names:
        return 'docx', MIME['docx']
    if 'xl/workbook.xml' in names:
        return 'xlsx', MIME['xlsx']
    if 'ppt/presentation.xml' in names:
        return 'pptx', MIME['pptx']
    raise IngestError('无法识别的压缩包：不是 docx/xlsx/pptx')


# ── 小工具 ──────────────────────────────────────────────────────────────

def _text_of(el, tag):
    return ''.join(t.text or '' for t in el.iter(tag)).strip()


def _xml(zf, name):
    try:
        return ET.fromstring(zf.read(name))
    except KeyError:
        raise IngestError(f'文件损坏：缺少 {name}')
    except ET.ParseError:
        raise IngestError(f'文件损坏：{name} 不是合法 XML')


def _rels(zf, path):
    """读 `<dir>/_rels/<name>.rels` → {rId: target}。"""
    root, base = os.path.split(path)
    rel_path = f'{root}/_rels/{base}.rels' if root else f'_rels/{base}.rels'
    if rel_path not in zf.namelist():
        return {}
    out = {}
    for rel in _xml(zf, rel_path):
        out[rel.get('Id')] = rel.get('Target')
    return out


def _md_escape(cell):
    return str(cell).replace('|', '\\|').replace('\n', '<br>')


def _table_md(rows):
    if not rows:
        return ''
    width = max(len(r) for r in rows)
    padded = [[_md_escape(c) for c in (r + [''] * (width - len(r)))] for r in rows]
    lines = ['| ' + ' | '.join(padded[0]) + ' |',
             '| ' + ' | '.join('---' for _ in range(width)) + ' |']
    for r in padded[1:]:
        lines.append('| ' + ' | '.join(r) + ' |')
    return '\n'.join(lines)


def _save_media(zf, part, directory, counter):
    """把 zip 里的 media 落到 img/，返回 Markdown 引用（失败返回空串）。"""
    try:
        data = zf.read(part)
    except KeyError:
        return ''
    ext = os.path.splitext(part)[1].lstrip('.').lower() or 'bin'
    counter['n'] += 1
    name = f'{counter["n"]:03d}.{ext}'
    path = os.path.join(directory, 'img', name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    return f'![](img/{name})'


# ── PDF ─────────────────────────────────────────────────────────────────

def parse_pdf(raw):
    try:
        import fitz
    except ImportError:
        raise IngestError('环境缺少 PyMuPDF，无法解析 PDF')

    try:
        doc = fitz.open(stream=raw, filetype='pdf')
    except Exception as exc:  # noqa: BLE001 - 损坏的 PDF 统一报这一句
        raise IngestError(f'PDF 打不开：{exc}')

    parts, text_chars = [], 0
    for i, page in enumerate(doc, 1):
        if i > MAX_PDF_PAGES:
            parts.append(f'> 超过 {MAX_PDF_PAGES} 页，其余页未抽取')
            break
        text = (page.get_text('text') or '').strip()
        if not text:
            continue
        text_chars += len(text)
        parts.append(f'## 第 {i} 页\n\n{text}')
    doc.close()

    body = '\n\n'.join(parts).strip()
    if not body:
        raise IngestError('PDF 没有可抽取的文本（可能是扫描件；本版不做 OCR）')
    return body, text_chars


# ── Word ────────────────────────────────────────────────────────────────

def parse_docx(raw, directory):
    zf = zipfile.ZipFile(BytesIO(raw))
    root = _xml(zf, 'word/document.xml')
    rels = _rels(zf, 'word/document.xml')
    body = root.find(f'{{{W}}}body')
    if body is None:
        raise IngestError('Word 文档没有 body')

    counter = {'n': 0}
    lines = []

    def para_md(p):
        style = p.find(f'{{{W}}}pPr/{{{W}}}pStyle')
        sid = style.get(f'{{{W}}}val', '') if style is not None else ''
        level = 0
        m = re.match(r'(?i)heading\s*(\d)', sid or '')
        if m:
            level = min(int(m.group(1)), 6)
        if not level and (sid or '').lower() in ('title', 'subtitle'):
            level = 1

        bits = []
        for node in p.iter():
            tag = node.tag.split('}')[-1]
            if tag == 't':
                bits.append(node.text or '')
            elif tag == 'tab':
                bits.append(' ')
            elif tag == 'br':
                bits.append('\n')
            elif tag == 'blip':
                rid = node.get(f'{{{R}}}embed') or node.get(f'{{{R}}}link')
                target = rels.get(rid, '')
                if target:
                    ref = _save_media(zf, 'word/' + target.replace('\\', '/').lstrip('/'),
                                      directory, counter)
                    if ref:
                        bits.append('\n\n' + ref + '\n\n')
        text = ''.join(bits).strip()
        if not text:
            return ''
        if level:
            return '#' * level + ' ' + text
        return text

    for child in body:
        tag = child.tag.split('}')[-1]
        if tag == 'p':
            out = para_md(child)
            if out:
                lines.append(out)
        elif tag == 'tbl':
            rows = []
            for tr in child.findall(f'{{{W}}}tr'):
                cells = []
                for tc in tr.findall(f'{{{W}}}tc'):
                    cells.append(' '.join(
                        (t.text or '') for t in tc.iter(f'{{{W}}}t')).strip())
                rows.append(cells)
            table = _table_md(rows)
            if table:
                lines.append(table)

    zf.close()
    md = '\n\n'.join(lines).strip()
    if not md:
        raise IngestError('Word 文档里没有可抽取的文本')
    return md, len(re.sub(r'[#|\-\s]', '', md))


# ── Excel ───────────────────────────────────────────────────────────────

def _shared_strings(zf):
    if 'xl/sharedStrings.xml' not in zf.namelist():
        return []
    root = _xml(zf, 'xl/sharedStrings.xml')
    out = []
    for si in root.findall(f'{{{S}}}si'):
        out.append(''.join(t.text or '' for t in si.iter(f'{{{S}}}t')))
    return out


def _col_index(ref):
    letters = re.match(r'([A-Z]+)', ref or '')
    if not letters:
        return 0
    n = 0
    for ch in letters.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def parse_xlsx(raw, directory=None):
    zf = zipfile.ZipFile(BytesIO(raw))
    workbook = _xml(zf, 'xl/workbook.xml')
    rels = _rels(zf, 'xl/workbook.xml')
    shared = _shared_strings(zf)

    sections = []
    for sheet in workbook.iter(f'{{{S}}}sheet'):
        name = sheet.get('name', 'Sheet')
        rid = sheet.get(f'{{{R}}}id')
        target = rels.get(rid, '')
        part = 'xl/' + target.replace('\\', '/').lstrip('/') if target else ''
        if part not in zf.namelist():
            continue
        root = _xml(zf, part)
        rows = []
        for row in root.iter(f'{{{S}}}row'):
            if len(rows) >= MAX_ROWS_PER_SHEET:
                break
            cells = {}
            for c in row.findall(f'{{{S}}}c'):
                idx = _col_index(c.get('r'))
                t = c.get('t', '')
                v = c.find(f'{{{S}}}v')
                if t == 's':
                    val = shared[int(v.text)] if v is not None and v.text else ''
                elif t == 'inlineStr':
                    val = _text_of(c, f'{{{S}}}t')
                elif t == 'str':
                    val = v.text if v is not None else ''
                else:
                    val = v.text if v is not None else ''
                if val not in ('', None):
                    cells[idx] = val
            if cells:
                width = max(cells) + 1
                rows.append([cells.get(i, '') for i in range(width)])
        if not rows:
            continue
        table = _table_md(rows)
        if table:
            sections.append(f'## {name}\n\n{table}')

    zf.close()
    if not sections:
        raise IngestError('Excel 里没有可抽取的单元格文本')
    md = '\n\n'.join(sections).strip()
    return md, len(re.sub(r'[#|\-\s]', '', md))


# ── PowerPoint ──────────────────────────────────────────────────────────

def parse_pptx(raw, directory):
    zf = zipfile.ZipFile(BytesIO(raw))
    pres = _xml(zf, 'ppt/presentation.xml')
    rels = _rels(zf, 'ppt/presentation.xml')
    counter = {'n': 0}

    order = []
    for sld in pres.iter(f'{{{P}}}sldId'):
        rid = sld.get(f'{{{R}}}id')
        target = rels.get(rid, '')
        if target:
            order.append('ppt/' + target.replace('\\', '/').lstrip('/'))
    if not order:
        order = sorted(n for n in zf.namelist()
                       if re.match(r'ppt/slides/slide\d+\.xml$', n))

    sections = []
    for i, part in enumerate(order[:MAX_SLIDES], 1):
        if part not in zf.namelist():
            continue
        root = _xml(zf, part)
        paragraphs = []
        for p in root.iter(f'{{{A}}}p'):
            text = ''.join(t.text or '' for t in p.iter(f'{{{A}}}t')).strip()
            if text:
                paragraphs.append(text)
        imgs = []
        slide_rels = _rels(zf, part)
        for rid, target in slide_rels.items():
            if 'media/' in target:
                ref = _save_media(zf, 'ppt/' + target.replace('\\', '/').lstrip('/'),
                                  directory, counter)
                if ref:
                    imgs.append(ref)
        if not paragraphs and not imgs:
            continue
        block = [f'## 第 {i} 页']
        if paragraphs:
            block.append('\n\n'.join(paragraphs))
        if imgs:
            block.append('\n'.join(imgs))
        sections.append('\n\n'.join(block))

    zf.close()
    if not sections:
        raise IngestError('PPT 里没有可抽取的文本或图片')
    md = '\n\n'.join(sections).strip()
    return md, len(re.sub(r'[#|\-\s]', '', md))


# ── 入口 ────────────────────────────────────────────────────────────────

def ingest(raw, filename='', title=None, now=None, source=None):
    """导入一个文档产物。

    - 原始件按真实扩展名落盘（`original.pdf` 等），sha256 记录
    - 抽取失败 → 抛 IngestError 吗？不：**原件已保存**，派生标 failed 并返回，
      因为"文档坏了"也是一条关于这份文件的事实（与公众号 D17 一致）
    - `source`：插件通道附加的来源信息（channel/uri/fileid），合并进 meta.source
    """
    now = now or datetime.now()
    if not raw:
        raise IngestError('空文件')

    ext, mime = detect(raw, filename)
    artifact_id = store.unique_id(f'file:{filename}:{len(raw)}', now)
    directory = store.ensure_artifact_dir(artifact_id)

    part = f'original.{ext}'
    store.write_bytes(directory, part, raw)
    original_rel = store.to_resource_rel(os.path.join(directory, part))

    display_title = (title or '').strip() or os.path.splitext(filename or '')[0] or f'文档 {artifact_id}'

    errors = []
    md = ''
    try:
        if ext == 'pdf':
            md, _ = parse_pdf(raw)
        elif ext == 'docx':
            md, _ = parse_docx(raw, directory)
        elif ext == 'xlsx':
            md, _ = parse_xlsx(raw, directory)
        else:
            md, _ = parse_pptx(raw, directory)
    except IngestError as exc:
        errors.append(str(exc))

    text_status = 'ready' if md.strip() else 'failed'
    text_rel = store.to_resource_rel(
        store.write_text(directory, 'text.md', md + ('\n' if md else '')))

    meta = {
        'schema': store.SCHEMA_VERSION,
        'id': artifact_id,
        'kind': 'doc',
        'doc_type': ext,
        'title': display_title,
        'author': '',
        'published_at': '',
        'captured_at': now.strftime('%Y-%m-%dT%H:%M:%S'),
        'source': {
            'uri': '',
            'method': 'file-upload',
            'adapter': ADAPTER,
            'adapter_ver': ADAPTER_VER,
            'status': '',
            'last_check': '',
            'filename': filename or '',
        },
        'original': {
            'path': original_rel,
            'sha256': store.sha256_bytes(raw),
            'bytes': len(raw),
            'mime': mime,
        },
        'derived': [{
            'role': 'text',
            'path': text_rel,
            'status': text_status,
            'extractor_ver': EXTRACTOR_VER,
            'error': '; '.join(errors),
        }],
    }
    if source:
        meta['source'].update({k: v for k, v in source.items() if v is not None})

    article_rel = ''
    full_md = ''
    if text_status == 'ready':
        article_md = md.replace('](img/', f'](/api/artifact/{artifact_id}/img/')
        try:
            full_md = materialize_article(
                artifact_id, display_title, article_md, meta,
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
        'title': display_title,
        'doc_type': ext,
        'article_path': full_md,
        'article_rel': article_rel,
        'status': text_status,
        'errors': errors,
        'dir': directory,
    }


def ingest_markdown(markdown, title='', source=None, now=None):
    """把一段 Markdown 当作"导出的原始件"入库（v1.14.0，在线文档通道）。

    在线协作文档没有文件字节，能留下的证据就是**导出那一刻的 Markdown**：
    `original.md` + `text.md` + 派生文章，三列语义不变。
    """
    now = now or datetime.now()
    body = (markdown or '').strip()
    if not body:
        raise IngestError('空文档')

    artifact_id = store.unique_id(f'md:{title}:{len(body)}', now)
    directory = store.ensure_artifact_dir(artifact_id)
    raw = body.encode('utf-8')
    store.write_bytes(directory, 'original.md', raw)
    original_rel = store.to_resource_rel(os.path.join(directory, 'original.md'))

    display_title = (title or '').strip() or f'文档 {artifact_id}'
    text_rel = store.to_resource_rel(store.write_text(directory, 'text.md', body + '\n'))

    meta = {
        'schema': store.SCHEMA_VERSION,
        'id': artifact_id,
        'kind': 'doc',
        'doc_type': 'md',
        'title': display_title,
        'author': '',
        'published_at': '',
        'captured_at': now.strftime('%Y-%m-%dT%H:%M:%S'),
        'source': {
            'uri': '',
            'method': 'export-markdown',
            'adapter': ADAPTER,
            'adapter_ver': ADAPTER_VER,
            'status': '',
            'last_check': '',
            'filename': f'{display_title}.md',
        },
        'original': {
            'path': original_rel,
            'sha256': store.sha256_bytes(raw),
            'bytes': len(raw),
            'mime': 'text/markdown',
        },
        'derived': [{
            'role': 'text',
            'path': text_rel,
            'status': 'ready',
            'extractor_ver': EXTRACTOR_VER,
            'error': '',
        }],
    }
    if source:
        meta['source'].update({k: v for k, v in source.items() if v is not None})

    full_md = materialize_article(
        artifact_id, display_title, body, meta,
        FOLDER_NAME, FOLDER_LABEL, FOLDER_ICON)
    article_rel = store.to_resource_rel(full_md)
    meta['derived'].append({
        'role': 'markdown',
        'path': article_rel,
        'status': 'ready',
        'extractor_ver': EXTRACTOR_VER,
        'error': '',
    })

    store.write_meta(directory, meta)
    sync_one(artifact_id)

    return {
        'id': artifact_id,
        'title': display_title,
        'doc_type': 'md',
        'article_path': full_md,
        'article_rel': article_rel,
        'status': 'ready',
        'errors': [],
        'dir': directory,
    }
