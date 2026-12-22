"""企业微信接入（外部命令插件，v1.14.0）。

宿主通过 stdin/stdout JSON 跟本脚本对话：
    请求  {"action": "test|import|sync", "config": {...}, "input": {...}}
    响应  {"ok": true, "data": {...}} / {"ok": false, "error": "..."}

本脚本只做"取回来"：下载到的文件以 path 交回宿主，**不入库**（入库语义在宿主，
避免三列模型出现第二份实现）。在线协作文档不走下载，直接报可读原因。

依赖：企业微信官方 CLI `wecom-cli`（npm i -g @wecom/cli，再 wecom-cli auth init）。
"""
import json
import os
import subprocess
import sys
import tempfile

DOC_EXTS = ('.pdf', '.docx', '.xlsx', '.pptx')
DEFAULT_LIMIT = 20


class Fail(Exception):
    pass


def _cli(config):
    return (config.get('cli_path') or 'wecom-cli').strip()


def _run(binary, args, timeout=180):
    try:
        proc = subprocess.run([binary] + args, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise Fail(f'找不到命令 {binary}：请先 npm i -g @wecom/cli')
    except subprocess.TimeoutExpired:
        raise Fail('wecom-cli 执行超时')
    out = proc.stdout.decode('utf-8', 'replace').strip()
    err = proc.stderr.decode('utf-8', 'replace').strip()
    if proc.returncode != 0:
        raise Fail((err or out or f'wecom-cli 退出码 {proc.returncode}')[:600])
    return out


def _run_json(binary, args, timeout=180):
    out = _run(binary, args, timeout)
    if not out:
        return {}
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise Fail(f'wecom-cli 输出不是 JSON：{out[:200]}')
    if isinstance(data, dict) and data.get('error'):
        raise Fail(str(data['error'].get('message') or data['error']))
    return data


def _download(binary, selector, workdir):
    args = ['disk', 'files', 'download', '--json', json.dumps(selector, ensure_ascii=False)]
    if workdir:
        args += ['--output-dir', workdir]
    data = _run_json(binary, args)
    path = data.get('file_path') or data.get('filePath')
    if not path or not os.path.isfile(path):
        raise Fail('wecom-cli 没有返回可用的本地文件路径')
    return path, int(data.get('size') or os.path.getsize(path))


def _info(binary, selector):
    data = _run_json(binary, ['disk', 'files', 'get', '--json',
                              json.dumps(selector, ensure_ascii=False)])
    return data.get('file') or data


def _item(path, filename, source, temp=True):
    return {
        'path': path,
        'filename': filename,
        'temp': temp,
        'source': dict(source, channel='wecom'),
    }


def action_test(config):
    binary = _cli(config)
    version = _run(binary, ['--version'])
    status = _run(binary, ['auth', 'show', '--status']) or 'unauthorized'
    authorized = status.strip().splitlines()[-1].strip() == 'authorized'
    return {
        'ok': authorized,
        'detail': f'{version}；授权状态：{status.strip()}',
        'error': '' if authorized else 'wecom-cli 未授权：请先执行 wecom-cli auth init',
    }


def action_import(config, payload):
    binary = _cli(config)
    selector = {}
    if payload.get('file_id'):
        selector['file_id'] = payload['file_id']
    elif payload.get('url'):
        selector['url'] = payload['url']
    else:
        raise Fail('需要 file_id 或微盘分享链接 url')

    info = _info(binary, selector)
    ftype = (info.get('type') or '').lower()
    name = info.get('file_name') or info.get('fileName') or 'wecom-file'
    if ftype and ftype != 'file':
        raise Fail(f'这是在线文档（type={ftype}），微盘下载不适用；'
                   f'请在客户端导出为 PDF/Word 后再导入，或等在线文档通道接入')
    ext = os.path.splitext(name)[1].lower()
    if ext and ext not in DOC_EXTS:
        raise Fail(f'暂不支持 {ext}：可导入 {" ".join(DOC_EXTS)}')

    workdir = tempfile.mkdtemp(prefix='plw-wecom-')
    path, _size = _download(binary, selector, workdir)
    source = {
        'uri': payload.get('url') or '',
        'method': 'wecom-cli',
        'adapter': 'wecom',
        'adapter_ver': '1',
        'fileid': info.get('id') or payload.get('file_id') or '',
        'space': info.get('space_name') or '',
        'folder': info.get('folder_name') or '',
    }
    return {'items': [_item(path, name, source)]}


def action_sync(config, payload):
    binary = _cli(config)
    limit = payload.get('limit') or config.get('sync_limit') or DEFAULT_LIMIT
    try:
        limit = max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT

    listed = _run_json(binary, ['disk', 'files', 'list', '--json',
                                json.dumps({'limit': min(limit, 100)})])
    files = listed.get('files') or []
    picked = []
    for f in files:
        if (f.get('type') or '').lower() != 'file':
            continue
        ext = os.path.splitext(f.get('file_name') or '')[1].lower()
        if ext in DOC_EXTS:
            picked.append(f)
        if len(picked) >= limit:
            break

    workdir = tempfile.mkdtemp(prefix='plw-wecom-sync-')
    items = []
    for f in picked:
        path, _size = _download(binary, {'file_id': f['id']}, workdir)
        source = {
            'uri': f.get('doc_url') or '',
            'method': 'wecom-cli',
            'adapter': 'wecom',
            'adapter_ver': '1',
            'fileid': f.get('id') or '',
            'space': f.get('space_name') or '',
            'folder': f.get('folder_name') or '',
        }
        items.append(_item(path, f.get('file_name') or 'wecom-file', source))
    return {'items': items, 'listed': len(files), 'picked': len(items)}


ACTIONS = {'test': action_test, 'import': action_import, 'sync': action_sync}


def main():
    raw = sys.stdin.read()
    try:
        request = json.loads(raw or '{}')
    except json.JSONDecodeError:
        print(json.dumps({'ok': False, 'error': 'stdin 不是 JSON'}, ensure_ascii=False))
        return 0

    action = request.get('action') or ''
    config = request.get('config') or {}
    payload = request.get('input') or {}

    try:
        fn = ACTIONS.get(action)
        if fn is None:
            raise Fail(f'未知 action: {action}')
        data = fn(config, payload) if action != 'test' else fn(config)
        print(json.dumps({'ok': True, 'data': data}, ensure_ascii=False))
    except Fail as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 - 回给宿主，不吞掉
        print(json.dumps({'ok': False, 'error': f'{type(exc).__name__}: {exc}'},
                         ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
