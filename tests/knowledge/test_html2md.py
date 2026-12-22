"""HTML → Markdown 转换器的定点用例。"""
from domains.knowledge.artifact.html2md import html_to_markdown


def test_blocks_headings_and_inline():
    md = html_to_markdown(
        '<h2>标题</h2><p>段落含 <strong>粗</strong> 与 <em>斜</em> 还有 <code>code</code></p>')
    assert '## 标题' in md
    assert '**粗**' in md
    assert '*斜*' in md
    assert '`code`' in md


def test_lists_ordered_and_blockquote():
    md = html_to_markdown('<ul><li>甲</li><li>乙</li></ul><ol><li>一</li></ol><blockquote>引</blockquote>')
    assert '- 甲' in md
    assert '- 乙' in md
    assert '1. 一' in md
    assert '引' in md


def test_links_images_and_script_stripped():
    md = html_to_markdown(
        '<p><a href="https://e.com">链接</a></p><img src="img/001.png" alt="图">'
        '<script>alert(1)</script><style>.x{}</style>')
    assert '[链接](https://e.com)' in md
    assert '![图](img/001.png)' in md
    assert 'alert(1)' not in md
    assert '.x{}' not in md


def test_pre_keeps_fenced_block():
    md = html_to_markdown('<pre>a = 1\nb = 2</pre>')
    assert '```' in md
    assert 'a = 1' in md


def test_empty_input():
    assert html_to_markdown('') == ''
    assert html_to_markdown(None) == ''
