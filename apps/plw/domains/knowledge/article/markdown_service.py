import re
import html as html_lib
import markdown as md_lib

MARKDOWN_EXTENSIONS = [
    'markdown.extensions.extra',
    'markdown.extensions.codehilite',
    'markdown.extensions.tables',
    # v1.10.1 回归修复：没有 sane_lists 时，相邻的 `-` 列表与 `1.` 列表会被合并成
    # 第一个列表的类型（有序列表变圆点）。加上它，切换标记类型即新起一个列表。
    'markdown.extensions.sane_lists',
]


def render_markdown(content):
    # 压缩 3 个及以上连续换行为 2 个，避免复制粘贴时出现多余空行
    content = re.sub(r'\n{3,}', '\n\n', content)
    content = content.strip()
    html_content = md_lib.markdown(content, extensions=MARKDOWN_EXTENSIONS)
    html_content = _convert_task_lists(html_content)
    html_content = _convert_wiki_links(html_content)
    html_content = _convert_provenance(html_content)
    return html_content


def _convert_task_lists(html_content):
    """将 `[ ]` / `[x]` 列表项转成禁用复选框。

    两种形态都要认（v1.10.1 修）：
      - 紧凑列表：`<li>[x] 文本</li>`
      - 松散列表：`<li><p>[x] 文本</p></li>`（列表项之间有空行时 Python-Markdown 会包一层 <p>）
    """
    checkbox = ('<input type="checkbox" disabled{0} class="task-list-checkbox">')

    def replace_tight(match):
        prefix, mark, rest = match.group(1), match.group(2), match.group(3)
        box = checkbox.format(' checked' if mark.lower() == 'x' else '')
        return '{0}{1} {2}</li>'.format(prefix, box, rest)

    def replace_loose(match):
        prefix, mark, rest = match.group(1), match.group(2), match.group(3)
        box = checkbox.format(' checked' if mark.lower() == 'x' else '')
        return '{0}<p>{1} {2}</p></li>'.format(prefix, box, rest)

    loose = re.compile(
        r'(<li[^>]*>)\s*<p>\s*\[([ xX])\]\s*(.*?)</p>\s*</li>',
        re.DOTALL,
    )
    tight = re.compile(
        r'(<li[^>]*>)\s*\[([ xX])\]\s*(.*?)</li>',
        re.DOTALL,
    )
    return tight.sub(replace_tight, loose.sub(replace_loose, html_content))


def _convert_wiki_links(html_content):
    """将 [[标题]] 或 [[标题|显示文本]] 转换为站内 wiki 链接。"""
    def replace_link(match):
        target = match.group(1).strip()
        text = match.group(2).strip() if match.group(2) else target
        target_attr = html_lib.escape(target, quote=True)
        text_html = html_lib.escape(text)
        return '<a class="wiki-link" data-target="{0}" title="跳转到：{0}">{1}</a>'.format(
            target_attr, text_html
        )

    pattern = re.compile(r'\[\[([^\]|]+)(?:\|([^\]]+))?\]\]')
    return pattern.sub(replace_link, html_content)


def _convert_provenance(html_content):
    """将 ^[来源文件] 转换为来源标注样式 span。"""
    def replace(match):
        source = html_lib.escape(match.group(1), quote=True)
        return '<span class="wk-provenance" title="来源: {0}">^[{0}]</span>'.format(source)

    pattern = re.compile(r'\^\[([^\]]+)\]')
    return pattern.sub(replace, html_content)


def rewrite_image_links(content, api_prefix):
    # Escape backslashes in api_prefix for regex replacement
    safe_prefix = api_prefix.replace('\\', '\\\\')
    # Pattern 1: relative img/ paths → absolute API paths
    content = re.sub(
        r'(!\[[^\]]*\]\()\s*\.?/?img/',
        r'\1' + safe_prefix,
        content
    )
    # Pattern 2: bare relative image paths (not http://, https://, or /api/)
    content = re.sub(
        r'(!\[[^\]]*\]\()\s*(?!(?:https?://|/api/))([^\s\)]+\.(?:png|jpe?g|gif|bmp|webp|svg))',
        r'\1' + safe_prefix + r'\2',
        content
    )
    # Pattern 3: already-rewritten /api/article/image URLs with outdated image_path
    content = re.sub(
        r'(!\[[^\]]*\]\()/api/article/image\?image_path=[^&]+&img=([^\s\)]+)',
        r'\1' + safe_prefix + r'\2',
        content
    )
    return content


def build_image_api_prefix(image_path):
    return '/api/article/image?image_path=' + image_path + '&img='
