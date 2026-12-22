"""HTML → Markdown（v1.10.0 P5）。

只用标准库 `html.parser`：仓库里没有 bs4/lxml，也不值得为"能读"引入一个新依赖。
刻意不支持：自定义属性、内联样式、SVG、iframe。遇到不认识的结构就当块级文本处理——
公众号正文本身以 p / h2 / img / blockquote / ul 为主，够用。
"""
from html.parser import HTMLParser

_BLOCK = {'p', 'div', 'section', 'article', 'header', 'footer', 'figure', 'figcaption',
          'table', 'tr', 'ul', 'ol', 'li', 'blockquote', 'pre', 'hr', 'h1', 'h2', 'h3',
          'h4', 'h5', 'h6'}
_SKIP = {'script', 'style', 'noscript', 'template', 'svg'}


class _Converter(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self._skip_depth = 0
        self._list_stack = []      # ('ul'|'ol', counter)
        self._in_pre = 0
        self._href = None
        self._link_text = []

    # --- 输出工具 ---
    def _emit(self, text):
        self.out.append(text)

    def _newline(self, count=1):
        self.out.append('\n' * count)

    def _trim_newlines(self):
        while self.out and self.out[-1].strip() == '':
            self.out.pop()

    # --- 标签 ---
    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        a = dict(attrs)
        if tag == 'a':
            self._href = a.get('href') or ''
            self._link_text = []
            return
        if tag in ('strong', 'b'):
            self._emit('**')
        elif tag in ('em', 'i'):
            self._emit('*')
        elif tag == 'code' and not self._in_pre:
            self._emit('`')
        elif tag == 'br':
            self._newline(1)
        elif tag == 'hr':
            self._newline(2)
            self._emit('---')
            self._newline(2)
        elif tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            self._trim_newlines()
            self._newline(2)
            self._emit('#' * int(tag[1]) + ' ')
        elif tag == 'blockquote':
            self._trim_newlines()
            self._newline(2)
        elif tag == 'pre':
            self._in_pre += 1
            self._trim_newlines()
            self._newline(2)
            self._emit('```\n')
        elif tag in ('ul', 'ol'):
            self._list_stack.append([tag, 0])
            self._trim_newlines()
            self._newline(1)
        elif tag == 'li':
            self._trim_newlines()
            self._newline(1)
            if self._list_stack:
                kind, _ = self._list_stack[-1]
                if kind == 'ol':
                    self._list_stack[-1][1] += 1
                    self._emit(f'{self._list_stack[-1][1]}. ')
                else:
                    self._emit('- ')
        elif tag == 'img':
            src = a.get('data-src') or a.get('src') or ''
            alt = a.get('alt') or ''
            if src and not src.startswith('data:'):
                self._emit(f'![{alt}]({src})')
        elif tag in _BLOCK:
            self._trim_newlines()
            self._newline(2)

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag == 'a':
            text = ''.join(self._link_text).strip()
            href = (self._href or '').strip()
            if text:
                self._emit(f'[{text}]({href})' if href else text)
            self._href = None
            self._link_text = []
            return
        if tag in ('strong', 'b'):
            self._emit('**')
        elif tag in ('em', 'i'):
            self._emit('*')
        elif tag == 'code' and not self._in_pre:
            self._emit('`')
        elif tag == 'pre':
            self._in_pre = max(0, self._in_pre - 1)
            self._trim_newlines()
            self._newline(1)
            self._emit('```')
            self._newline(2)
        elif tag in ('ul', 'ol'):
            if self._list_stack:
                self._list_stack.pop()
            self._trim_newlines()
            self._newline(1)
        elif tag == 'blockquote':
            self._trim_newlines()
            self._newline(2)
        elif tag in _BLOCK:
            self._trim_newlines()
            self._newline(2)

    def _needs_space(self):
        """块内相邻文本需要一个空格；但刚吐出行内标记（** ` [ (）时不要。"""
        if not self.out:
            return False
        last = self.out[-1]
        if not last:
            return False
        ch = last[-1]
        return ch not in ' \n*`[('

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._href is not None:
            self._link_text.append(data)
            return
        if self._in_pre:
            self._emit(data)
            return
        text = ' '.join(data.split())
        if not text:
            return
        if self._needs_space():
            self._emit(' ')
        self._emit(text)


def html_to_markdown(html):
    """HTML 片段 → Markdown 文本（块之间空行，列表用 -/1.，代码用围栏）。"""
    parser = _Converter()
    parser.feed(html or '')
    parser.close()
    text = ''.join(parser.out)
    lines = [line.rstrip() for line in text.split('\n')]
    cleaned = []
    for line in lines:
        if line == '' and cleaned and cleaned[-1] == '':
            continue
        cleaned.append(line)
    return '\n'.join(cleaned).strip()
