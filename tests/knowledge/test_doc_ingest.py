"""文档产物（v1.13.0）：PDF / Word / Excel / PPT 的解析与导入。

fixture 全部在测试里用 zipfile 现场拼最小 OOXML；PDF 用 PyMuPDF 现生成。
"""
import io
import zipfile

from domains.knowledge.artifact import store
from domains.knowledge.artifact.ingest import IngestError, doc
from domains.knowledge.artifact.models import Artifact


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


W_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
S_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
A_NS = 'http://schemas.openxmlformats.org/drawingml/2006/main'
P_NS = 'http://schemas.openxmlformats.org/presentationml/2006/main'

DOCX = _zip({
    '[Content_Types].xml': '<Types/>',
    'word/document.xml': f'''<?xml version="1.0"?>
<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>
  <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>文档标题</w:t></w:r></w:p>
  <w:p><w:r><w:t>第一段正文</w:t></w:r></w:p>
  <w:p><w:r><w:t>第二段含</w:t></w:r><w:r><w:t>两个 run</w:t></w:r></w:p>
  <w:tbl>
    <w:tr><w:tc><w:p><w:r><w:t>列A</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:r><w:t>列B</w:t></w:r></w:p></w:tc></w:tr>
    <w:tr><w:tc><w:p><w:r><w:t>1</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:r><w:t>2</w:t></w:r></w:p></w:tc></w:tr>
  </w:tbl>
</w:body></w:document>''',
})

XLSX = _zip({
    '[Content_Types].xml': '<Types/>',
    'xl/workbook.xml': f'''<?xml version="1.0"?>
<workbook xmlns="{S_NS}" xmlns:r="{R_NS}">
  <sheets>
    <sheet name="台账" sheetId="1" r:id="rId1"/>
    <sheet name="汇总" sheetId="2" r:id="rId2"/>
  </sheets>
</workbook>''',
    'xl/_rels/workbook.xml.rels': f'''<?xml version="1.0"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Target="worksheets/sheet1.xml"/>
  <Relationship Id="rId2" Target="worksheets/sheet2.xml"/>
</Relationships>''',
    'xl/sharedStrings.xml': f'''<?xml version="1.0"?>
<sst xmlns="{S_NS}"><si><t>名称</t></si><si><t>数量</t></si><si><t>螺丝</t></si></sst>''',
    'xl/worksheets/sheet1.xml': f'''<?xml version="1.0"?>
<worksheet xmlns="{S_NS}"><sheetData>
  <row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>
  <row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>42</v></c></row>
</sheetData></worksheet>''',
    'xl/worksheets/sheet2.xml': f'''<?xml version="1.0"?>
<worksheet xmlns="{S_NS}"><sheetData>
  <row r="1"><c r="A1" t="inlineStr"><is><t>合计</t></is></c><c r="B1"><v>42</v></c></row>
</sheetData></worksheet>''',
})

PPTX = _zip({
    '[Content_Types].xml': '<Types/>',
    'ppt/presentation.xml': f'''<?xml version="1.0"?>
<p:presentation xmlns:p="{P_NS}" xmlns:r="{R_NS}">
  <p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>
</p:presentation>''',
    'ppt/_rels/presentation.xml.rels': f'''<?xml version="1.0"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Target="slides/slide1.xml"/>
</Relationships>''',
    'ppt/slides/slide1.xml': f'''<?xml version="1.0"?>
<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}"><p:cSld><p:spTree>
  <p:sp><p:txBody>
    <a:p><a:r><a:t>第一页标题</a:t></a:r></a:p>
    <a:p><a:r><a:t>要点一</a:t></a:r></a:p>
  </p:txBody></p:sp>
</p:spTree></p:cSld></p:sld>''',
})


def _pdf(text='PDF 正文第一段'):
    import fitz
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), text, fontsize=14)
    raw = pdf.tobytes()
    pdf.close()
    return raw


def test_detect_by_magic_and_extension():
    assert doc.detect(b'%PDF-1.7 x') == ('pdf', doc.MIME['pdf'])
    assert doc.detect(DOCX)[0] == 'docx'
    assert doc.detect(XLSX)[0] == 'xlsx'
    assert doc.detect(PPTX)[0] == 'pptx'
    try:
        doc.detect(b'not a document')
    except IngestError:
        pass
    else:
        raise AssertionError('无法识别的字节必须抛 IngestError')


def test_docx_keeps_heading_paragraphs_and_table(app, resource_root):
    result = doc.ingest(DOCX, filename='报告.docx')
    assert result['status'] == 'ready'
    text = (resource_root / 'artifacts' / result['id'] / 'text.md').read_text(encoding='utf-8')
    assert '# 文档标题' in text          # Heading1 → #
    assert '第一段正文' in text
    assert '第二段含两个 run' in text     # 多个 run 拼接
    assert '| 列A | 列B |' in text        # 表格
    assert '| 1 | 2 |' in text
    assert (resource_root / 'article' / '文档' / '报告.md').is_file()


def test_xlsx_one_section_per_sheet(app, resource_root):
    result = doc.ingest(XLSX, filename='台账.xlsx')
    text = (resource_root / 'artifacts' / result['id'] / 'text.md').read_text(encoding='utf-8')
    assert '## 台账' in text
    assert '| 名称 | 数量 |' in text
    assert '| 螺丝 | 42 |' in text
    assert '## 汇总' in text
    assert '| 合计 | 42 |' in text


def test_pptx_one_section_per_slide(app, resource_root):
    result = doc.ingest(PPTX, filename='汇报.pptx')
    text = (resource_root / 'artifacts' / result['id'] / 'text.md').read_text(encoding='utf-8')
    assert '## 第 1 页' in text
    assert '第一页标题' in text
    assert '要点一' in text


def test_pdf_text_extraction(app, resource_root):
    result = doc.ingest(_pdf('Hello PDF 文本'), filename='说明.pdf')
    assert result['status'] == 'ready'
    text = (resource_root / 'artifacts' / result['id'] / 'text.md').read_text(encoding='utf-8')
    assert '## 第 1 页' in text
    assert 'Hello PDF' in text
    assert (resource_root / 'artifacts' / result['id'] / 'original.pdf').is_file()


def test_pdf_without_text_is_failed_but_original_kept(app, resource_root):
    import fitz
    pdf = fitz.open()
    pdf.new_page()  # 空白页
    raw = pdf.tobytes()
    pdf.close()

    result = doc.ingest(raw, filename='扫描件.pdf')
    assert result['status'] == 'failed'
    assert any('OCR' in e for e in result['errors'])
    directory = resource_root / 'artifacts' / result['id']
    assert (directory / 'original.pdf').is_file()
    meta = store.read_meta(str(directory))
    assert meta['kind'] == 'doc'
    assert meta['doc_type'] == 'pdf'


def test_kind_doc_projects_into_db_and_list(app, resource_root, client):
    doc.ingest(DOCX, filename='报告.docx')
    row = Artifact.query.one()
    assert row.kind == 'doc'
    assert row.mime.endswith('wordprocessingml.document')

    listed = client.get('/api/artifact/list?kind=doc').get_json()['data']
    assert listed['total'] == 1
    assert listed['items'][0]['kind'] == 'doc'


def test_import_document_route_returns_article(client):
    resp = client.post(
        '/api/artifact/import/document',
        data={'file': (io.BytesIO(DOCX), '周报.docx'), 'title': '周报标题'},
        content_type='multipart/form-data',
    )
    body = resp.get_json()
    assert body['code'] == 200
    data = body['data']
    assert data['kind'] == 'doc'
    assert data['doc_type'] == 'docx'
    assert data['title'] == '周报标题'
    assert data['article_rel'].startswith('article/文档/')


def test_original_route_inline_pdf_attachment_docx(client):
    pdf_id = client.post(
        '/api/artifact/import/document',
        data={'file': (io.BytesIO(_pdf('inline')), 'a.pdf')},
        content_type='multipart/form-data',
    ).get_json()['data']['id']
    docx_id = client.post(
        '/api/artifact/import/document',
        data={'file': (io.BytesIO(DOCX), 'b.docx')},
        content_type='multipart/form-data',
    ).get_json()['data']['id']

    pdf = client.get(f'/api/artifact/{pdf_id}/original')
    assert pdf.status_code == 200
    assert pdf.headers['Content-Type'].startswith('application/pdf')
    assert 'attachment' not in pdf.headers.get('Content-Disposition', '')

    docx = client.get(f'/api/artifact/{docx_id}/original')
    assert docx.status_code == 200
    assert 'attachment' in docx.headers.get('Content-Disposition', '')
