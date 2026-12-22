"""内置插件描述与执行（现有三个 adapter 的插件化外壳）。

内置插件不是占位符：它们就是公众号/网页/文档三条真实链路，只是用 manifest 描述，
好让「接入」页和外部插件长一个样。capabilities 决定页面给哪些按钮。
"""


def manifests():
    return [
        {
            'id': 'wechat',
            'name': '公众号',
            'version': '1.0.0',
            'description': '导入一篇公众号文章：存原始 HTML 快照，正文转 Markdown 并生成文章',
            'builtin': True,
            'icon': 'message-circle',
            'capabilities': ['import'],
            'entry': {'type': 'builtin', 'handler': 'wechat'},
            'config_schema': {'type': 'object', 'properties': {}, 'required': []},
        },
        {
            'id': 'web',
            'name': '网页',
            'version': '1.0.0',
            'description': '抓一个网页快照：存原始 HTML，正文转 Markdown，可复查来源是否失效',
            'builtin': True,
            'icon': 'globe',
            'capabilities': ['import', 'recheck'],
            'entry': {'type': 'builtin', 'handler': 'web'},
            'config_schema': {'type': 'object', 'properties': {}, 'required': []},
        },
        {
            'id': 'doc',
            'name': '文档',
            'version': '1.0.0',
            'description': '导入 PDF / Word / Excel / PPT 文件：原件入库，正文转 Markdown',
            'builtin': True,
            'icon': 'file-text',
            'capabilities': ['import'],
            'entry': {'type': 'builtin', 'handler': 'doc'},
            'config_schema': {'type': 'object', 'properties': {}, 'required': []},
        },
    ]


def invoke(manifest, action, payload):
    handler = (manifest.get('entry') or {}).get('handler')
    payload = payload or {}

    if action == 'test':
        return {'ok': True, 'detail': f'内置接入器 {handler} 就绪'}

    if action != 'import':
        raise ValueError(f'内置插件只支持 test/import，收到 {action}')

    from ..ingest import (IngestError, ingest_document, ingest_web,
                          ingest_wechat)

    try:
        if handler == 'wechat':
            html = payload.get('html')
            url = (payload.get('url') or '').strip()
            if not url and not html:
                raise ValueError('缺少 url')
            return ingest_wechat(url=url or None, html=html)
        if handler == 'web':
            html = payload.get('html')
            url = (payload.get('url') or '').strip()
            if not url and not html:
                raise ValueError('缺少 url')
            return ingest_web(url=url or None, html=html)
        if handler == 'doc':
            path = payload.get('path')
            if path:
                with open(path, 'rb') as f:
                    raw = f.read()
                return ingest_document(raw, filename=payload.get('filename') or path)
            raise ValueError('内置文档插件只接受 path（页面走上传口）')
    except IngestError as exc:
        raise ValueError(str(exc))
    raise ValueError(f'未知内置 handler: {handler}')
