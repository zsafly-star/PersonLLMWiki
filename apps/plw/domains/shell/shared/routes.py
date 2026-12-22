"""共享中心模块（§10.10 一期：浏览 / 详情 / 安装）。

浏览共享仓库（shared/）中的 skills / workflows / agents / mcp：
- 复用 INSTANCE_MODE=personal + COMMON_GIT_REPO 的 git 同步管道（共享中心只是其 UI 化）；
- 未启用公共库（single 模式）时回退到本地 ~/.personllmwiki/shared/。

manifest 定稿见《01-架构与集成.md》第二部分 §7.5（v0.5）。
"""
import json
import os
import re
import shutil
import subprocess
import sys

from flask import Blueprint, render_template, request

from common.response import success_response, error_response
from config import Config

shared_bp = Blueprint('shared', __name__, template_folder='templates')

# 共享仓库子目录 → (类型, 描述文件)
_KINDS = (
    ('skills', 'skill', 'SKILL.md'),
    ('workflows', 'workflow', 'workflow.json'),
    ('agents', 'agent', 'agent.json'),
    ('mcp', 'mcp-server', 'service.json'),
)

_DEFAULT_SOURCE_LEVEL = '同事'

# ─── 二期：发布 ────────────────────────────────────────────
_NAME_RE = re.compile(r'^[a-z0-9-]{1,64}$')
_SECRET_RE = re.compile(r'(?i)\b(token|key|secret|password)\b')
_PUBLISH_TYPES = ('skill', 'agent')
_CONTENT_MAX_BYTES = 100 * 1024


# ─── 路径解析 ──────────────────────────────────────────────

def _get_shared_root():
    """共享仓库根目录：优先公共库同步目录，回退本地 RESOURCE_BASE_PATH/shared/。"""
    common = Config.COMMON_RESOURCE_PATH
    if common and os.path.isdir(common):
        return os.path.join(common, 'shared')
    return Config.SHARED_DIR


def _get_dsh_home():
    """DSH 数据目录：优先 ~/.dsh（含 profiles），回退 %LOCALAPPDATA%/DeepSeekHarness。"""
    home = os.path.expanduser('~')
    candidates = [
        os.path.join(home, '.dsh'),
        os.path.join(os.environ.get('LOCALAPPDATA') or home, 'DeepSeekHarness'),
    ]
    for path in candidates:
        if os.path.isdir(os.path.join(path, 'profiles')):
            return path
    return candidates[1]


def _ensure_shared_root():
    """确保共享仓库根存在；不存在则创建 §7.5 示例结构（含 1 个示例 agent.json）。"""
    root = _get_shared_root()
    if os.path.isdir(root):
        return root

    os.makedirs(root, exist_ok=True)
    for sub in ('skills', 'workflows', 'agents', 'mcp'):
        os.makedirs(os.path.join(root, sub), exist_ok=True)

    # 示例 agent（§7.5：annual-report）
    example_dir = os.path.join(root, 'agents', 'annual-report')
    os.makedirs(example_dir, exist_ok=True)
    example = {
        'name': 'annual-report',
        'version': '1.2.0',
        'type': 'agent',
        'description': '年度报告生成智能体示例',
        'requires_dsh': '>=0.1.0',
        'requires_mcp': ['personllmwiki'],
        'install': {'kind': 'copy-to', 'target': 'agents/'},
        'author': 'official',
        'sources': [],
        'source_level': '官方库',
    }
    with open(os.path.join(example_dir, 'agent.json'), 'w', encoding='utf-8') as f:
        json.dump(example, f, ensure_ascii=False, indent=2)

    index = (
        '# 共享中心\n\n'
        '本目录为共享仓库，供「共享中心」页面浏览与安装。\n\n'
        '## 结构\n'
        '- skills/    SKILL.md 技能（目录包：SKILL.md + scripts/）\n'
        '- workflows/ DSH workflow 脚本\n'
        '- agents/    agent 定义（agent.json）\n'
        '- mcp/       MCP 服务定义（service.json，凭证留空）\n\n'
        '## 索引\n'
        '- agents/annual-report（官方库）— 年度报告生成智能体示例\n'
    )
    with open(os.path.join(root, 'INDEX.md'), 'w', encoding='utf-8') as f:
        f.write(index)

    readme = '# 共享仓库\n\n发布（git 提交）与审批流留二期。\n'
    with open(os.path.join(root, 'README.md'), 'w', encoding='utf-8') as f:
        f.write(readme)

    return root


def _resolve_item_dir(root, item_path):
    """把相对 path 解析到共享仓库内的目录，防路径穿越。"""
    if not os.path.isdir(root):
        return None
    norm = (item_path or '').replace('\\', '/').strip('/')
    if not norm:
        return None
    parts = norm.split('/')
    if '..' in parts:
        return None
    item_dir = os.path.join(root, *parts)
    real_root = os.path.realpath(root)
    real_item = os.path.realpath(item_dir)
    if real_item != real_root and not real_item.startswith(real_root + os.sep):
        return None
    return item_dir if os.path.isdir(item_dir) else None


# ─── manifest 解析 ─────────────────────────────────────────

def _parse_front_matter(content):
    """解析 SKILL.md 的 YAML front matter，返回 (meta_dict, body)。"""
    match = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)', content, re.DOTALL)
    if not match:
        return {}, content
    meta = {}
    for line in match.group(1).split('\n'):
        line = line.strip()
        if not line or line.startswith('#') or ':' not in line:
            continue
        key, _, val = line.partition(':')
        meta[key.strip()] = val.strip().strip('"').strip("'")
    return meta, match.group(2)


def _split_list(value):
    if isinstance(value, list):
        return value
    if not value:
        return []
    return [v.strip() for v in str(value).replace('，', ',').split(',') if v.strip()]


def _manifest_file(item_dir, kind):
    for sub, k, desc_file in _KINDS:
        if k == kind:
            return os.path.join(item_dir, desc_file)
    return None


def _detect_kind(item_dir):
    for sub, kind, desc_file in _KINDS:
        if os.path.isfile(os.path.join(item_dir, desc_file)):
            return kind
    return None


def _load_manifest(item_dir, kind):
    """读取并归一化 manifest，返回 dict；失败返回 None。"""
    manifest_path = _manifest_file(item_dir, kind)
    if not manifest_path or not os.path.isfile(manifest_path):
        return None
    try:
        with open(manifest_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except IOError:
        return None

    if kind == 'skill':
        meta, _body = _parse_front_matter(content)
        return {
            'name': meta.get('name', os.path.basename(item_dir)),
            'type': kind,
            'version': meta.get('version', ''),
            'description': meta.get('description', ''),
            'author': meta.get('author', ''),
            'source_level': meta.get('source_level', _DEFAULT_SOURCE_LEVEL),
            'requires_dsh': meta.get('requires_dsh', ''),
            'requires_mcp': _split_list(meta.get('requires_mcp', '')),
            'install': {'kind': 'copy-to', 'target': 'skills/'},
            'manifest': meta,
        }

    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return None

    if kind == 'mcp-server':
        return {
            'name': data.get('name', os.path.basename(item_dir)),
            'type': kind,
            'version': data.get('version', ''),
            'description': data.get('description', ''),
            'author': data.get('author', ''),
            'source_level': data.get('source_level', _DEFAULT_SOURCE_LEVEL),
            'requires_dsh': data.get('requires_dsh', ''),
            'requires_mcp': data.get('requires_mcp', []),
            'install': {'kind': 'mcp-connect', 'target': 'mcp/'},
            'manifest': data,
        }

    install = data.get('install')
    if not isinstance(install, dict):
        target = 'workflows/' if kind == 'workflow' else 'agents/'
        install = {'kind': 'copy-to', 'target': target}
    return {
        'name': data.get('name', os.path.basename(item_dir)),
        'type': kind,
        'version': data.get('version', ''),
        'description': data.get('description', ''),
        'author': data.get('author', ''),
        'source_level': data.get('source_level', _DEFAULT_SOURCE_LEVEL),
        'requires_dsh': data.get('requires_dsh', ''),
        'requires_mcp': data.get('requires_mcp', []),
        'install': install,
        'manifest': data,
    }


def _scan_items(root):
    items = []
    for sub, kind, _desc_file in _KINDS:
        sub_dir = os.path.join(root, sub)
        if not os.path.isdir(sub_dir):
            continue
        for entry in sorted(os.listdir(sub_dir)):
            item_dir = os.path.join(sub_dir, entry)
            if not os.path.isdir(item_dir):
                continue
            info = _load_manifest(item_dir, kind)
            if info is None:
                continue
            info['path'] = (sub + '/' + entry).replace('\\', '/')
            items.append(info)
    return items


# ─── 安装动作 ──────────────────────────────────────────────

def _copy_target_dir(target, kind):
    target = (target or '').strip().rstrip('/')
    if target in ('skills', 'skills/'):
        return Config.SKILLS_DIR
    home = _get_dsh_home()
    if target in ('workflows', 'workflows/'):
        return os.path.join(home, 'workflows')
    if target in ('agents', 'agents/'):
        return os.path.join(home, 'agents')
    # 兜底按类型
    if kind == 'skill':
        return Config.SKILLS_DIR
    if kind == 'workflow':
        return os.path.join(home, 'workflows')
    return os.path.join(home, 'agents')


def _service_url(svc):
    if svc.get('url'):
        return svc['url']
    host = svc.get('host', '127.0.0.1')
    port = svc.get('port')
    if not port:
        return ''
    path = svc.get('path', '/mcp') or '/mcp'
    if not path.startswith('/'):
        path = '/' + path
    return 'http://{host}:{port}{path}'.format(host=host, port=port, path=path)


def _atomic_write(path, content):
    import tempfile
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.cordis-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(content)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _append_cordis_patch(patch_path, name, url):
    """向 DSH cordis.patch.yml 追加 mcp 连接条目（数组 `- insert:` 语法），幂等。

    条目结构对齐 DSH 实际 cordis.patch.yml（数组 `- insert:`）。
    """
    entry_lines = [
        '- insert:',
        '    - id: mcp-' + name,
        "      name: '@deepseek-ai/dsh-mcp-client'",
        '      config:',
        '        serverName: ' + name,
        '        transport: streamable-http',
        '        url: ' + url,
        '        failOnStartupError: false',
    ]
    entry = '\n'.join(entry_lines)

    if os.path.isfile(patch_path):
        with open(patch_path, 'r', encoding='utf-8') as f:
            content = f.read()
        if 'serverName: ' + name in content:
            return False
        new_content = content.rstrip('\n') + '\n' + entry + '\n'
    else:
        new_content = entry + '\n'

    _atomic_write(patch_path, new_content)
    return True


def _do_install(item_dir, kind, info):
    install = info.get('install') or {}
    install_kind = install.get('kind')
    target = install.get('target', '')

    # 兜底：缺省 install 时按类型推导
    if not install_kind:
        if kind == 'skill':
            install_kind, target = 'copy-to', 'skills/'
        elif kind == 'mcp-server':
            install_kind, target = 'mcp-connect', 'mcp/'
        elif kind == 'workflow':
            install_kind, target = 'copy-to', 'workflows/'
        else:
            install_kind, target = 'copy-to', 'agents/'

    if install_kind == 'copy-to':
        dest_root = _copy_target_dir(target, kind)
        name = info.get('name') or os.path.basename(item_dir)
        dest = os.path.join(dest_root, name)
        os.makedirs(dest_root, exist_ok=True)
        # 技能直接维护在全局共享目录时，源与目标为同一目录，无需也不应自复制
        same_source = False
        if kind == 'skill' and os.path.exists(dest):
            try:
                same_source = os.path.samefile(item_dir, dest)
            except OSError:
                same_source = False
        if same_source:
            return success_response({
                'installed': True,
                'dest': dest,
                'already_shared': True,
                'message': '技能已在全局共享目录中，无需安装',
            }, '已就绪')
        shutil.copytree(item_dir, dest, dirs_exist_ok=True)
        ok = os.path.isdir(dest)
        return success_response({
            'installed': ok,
            'dest': dest,
            'message': '已复制到 ' + dest,
        }, '安装成功' if ok else '安装失败')

    if install_kind == 'mcp-connect':
        return _install_mcp_connect(item_dir, info)

    if install_kind == 'import':
        return success_response(
            {'installed': False, 'message': 'import 为预留动作，暂未实现'}, '已记录')

    return error_response('未知安装类型: ' + str(install_kind))


def _install_mcp_connect(item_dir, info):
    svc_path = os.path.join(item_dir, 'service.json')
    try:
        with open(svc_path, 'r', encoding='utf-8') as f:
            svc = json.load(f)
    except (IOError, json.JSONDecodeError):
        return error_response('service.json 解析失败')

    name = svc.get('name') or info.get('name')
    url = _service_url(svc)
    if not url:
        return error_response('service.json 缺少 host/port 或 url，无法生成连接条目')

    dsh_home = _get_dsh_home()
    patch_path = os.path.join(dsh_home, 'profiles', 'web', 'cordis.patch.yml')
    appended = _append_cordis_patch(patch_path, name, url)
    return success_response({
        'installed': appended,
        'patch_path': patch_path,
        'name': name,
        'url': url,
        'message': '已追加 cordis.patch.yml 条目，请重启 DSH 生效' if appended else '该 MCP 已存在，无需重复追加',
    }, '安装成功' if appended else '已存在')


# ─── 二期：发布 ────────────────────────────────────────────

def _run_git(args, cwd):
    """执行 git 命令，返回 (returncode, stdout, stderr)。"""
    try:
        result = subprocess.run(
            ['git'] + args,
            cwd=cwd,
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0,
            timeout=60,
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except Exception as e:
        return -1, '', str(e)


def _find_git_root(path):
    """向上查找包含 .git 的目录，返回仓库根；找不到返回 None。"""
    cur = os.path.abspath(path)
    while True:
        if os.path.isdir(os.path.join(cur, '.git')):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def _scan_secrets(content):
    """扫描 content 中的疑似密钥，返回警告文案；无则返回空串。"""
    found = _SECRET_RE.findall(content or '')
    if not found:
        return ''
    unique = []
    for term in found:
        low = term.lower()
        if low not in unique:
            unique.append(low)
    return '内容疑似包含敏感信息（%s），请确认是否泄露凭证' % '、'.join(unique)


def _safe_publish_dir(root, sub, name):
    """用 sub + name 拼接目标目录并做 realpath 前缀校验（防穿越）。"""
    item_dir = os.path.join(root, sub, name)
    real_root = os.path.realpath(root)
    real_item = os.path.realpath(item_dir)
    if real_item != real_root and not real_item.startswith(real_root + os.sep):
        return None
    return item_dir


def _dump_front_matter(meta):
    """把 dict 序列化为 SKILL.md frontmatter 行（跳过空值）。"""
    lines = []
    for key, val in meta.items():
        if not val:
            continue
        if isinstance(val, list):
            val = ', '.join(str(v) for v in val)
        lines.append('%s: %s' % (key, val))
    return lines


def _write_skill(root, name, description, version, author, source_level, content):
    item_dir = os.path.join(root, 'skills', name)
    os.makedirs(item_dir, exist_ok=True)

    # content 可能已带 frontmatter：保留正文，覆盖/补齐必需字段
    existing_meta, body = _parse_front_matter(content)
    if not existing_meta:
        body = content

    meta = {
        'name': name,
        'description': description,
        'version': version,
        'author': author,
        'source_level': source_level,
    }
    for key in ('requires_dsh', 'requires_mcp'):
        if existing_meta.get(key):
            meta[key] = existing_meta[key]

    fm = _dump_front_matter(meta)
    final = '---\n' + '\n'.join(fm) + '\n---\n\n' + (body or '').strip() + '\n'
    with open(os.path.join(item_dir, 'SKILL.md'), 'w', encoding='utf-8') as f:
        f.write(final)


def _write_agent(root, name, description, version, author, source_level, content, install):
    item_dir = os.path.join(root, 'agents', name)
    os.makedirs(item_dir, exist_ok=True)

    if isinstance(install, dict) and install.get('kind'):
        install_obj = install
    else:
        install_obj = {'kind': 'copy-to', 'target': 'agents/'}

    data = {
        'name': name,
        'version': version,
        'type': 'agent',
        'description': description,
        'author': author,
        'source_level': source_level,
        'install': install_obj,
        'content': content,
    }
    with open(os.path.join(item_dir, 'agent.json'), 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _append_index(root, name, item_type, description, author):
    index_path = os.path.join(root, 'INDEX.md')
    line = '- %s/%s — %s（%s）' % (name, item_type, description, author)
    if not os.path.isfile(index_path):
        line = '# 共享中心\n\n## 索引\n' + line
    with open(index_path, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def _git_publish(root, item_type, name):
    """personal 模式且配置 COMMON_GIT_REPO 时对共享根 git add/commit（push 失败不阻断）。"""
    if Config.INSTANCE_MODE != 'personal':
        return '非 personal 模式，未自动提交，请手动提交共享仓库'
    if not Config.COMMON_GIT_REPO:
        return '未配置 COMMON_GIT_REPO，请手动提交共享仓库'
    repo = _find_git_root(root)
    if not repo:
        return '共享根不在 git 仓库内，请手动提交'
    rel = os.path.relpath(root, repo)
    rc, _out, err = _run_git(['add', '-A', rel], repo)
    if rc != 0:
        return 'git add 失败：%s' % err
    rc, _out, _err = _run_git(['diff', '--cached', '--quiet'], repo)
    if rc == 0:
        return '无变更需提交'
    rc, _out, err = _run_git(['commit', '-m', 'shared: 发布 %s %s' % (item_type, name)], repo)
    if rc != 0:
        return 'git commit 失败：%s' % err
    rc, _out, err = _run_git(['push'], repo)
    if rc != 0:
        return '已提交，push 失败：%s' % (err or _out)
    return '已提交并推送'


# ─── 路由 ──────────────────────────────────────────────────

@shared_bp.route('/shared')
def shared_page():
    return render_template('shared.html', active_view='shared')


@shared_bp.route('/api/shared/items')
def list_items():
    root = _ensure_shared_root()
    return success_response(_scan_items(root))


@shared_bp.route('/api/shared/items/<path:item_path>')
def item_detail(item_path):
    root = _get_shared_root()
    item_dir = _resolve_item_dir(root, item_path)
    if item_dir is None:
        return error_response('条目不存在', 404)
    kind = _detect_kind(item_dir)
    if kind is None:
        return error_response('无法识别条目类型', 400)
    info = _load_manifest(item_dir, kind)
    if info is None:
        return error_response('manifest 解析失败', 400)
    info['path'] = item_path
    return success_response(info)


@shared_bp.route('/api/shared/install', methods=['POST'])
def install_item():
    data = request.get_json(silent=True) or {}
    item_path = (data.get('path') or '').strip()
    if not item_path:
        return error_response('缺少 path 参数')

    root = _get_shared_root()
    item_dir = _resolve_item_dir(root, item_path)
    if item_dir is None:
        return error_response('条目不存在', 404)
    kind = _detect_kind(item_dir)
    if kind is None:
        return error_response('无法识别条目类型', 400)
    info = _load_manifest(item_dir, kind)
    if info is None:
        return error_response('manifest 解析失败', 400)

    return _do_install(item_dir, kind, info)


@shared_bp.route('/api/shared/publish', methods=['POST'])
def publish_item():
    data = request.get_json(silent=True) or {}
    item_type = (data.get('type') or '').strip()
    name = (data.get('name') or '').strip()
    description = (data.get('description') or '').strip()
    version = (data.get('version') or '').strip()
    author = (data.get('author') or '').strip()
    source_level = (data.get('source_level') or '').strip() or _DEFAULT_SOURCE_LEVEL
    content = data.get('content')
    install = data.get('install')

    if item_type not in _PUBLISH_TYPES:
        return error_response('type 仅支持 skill / agent')
    # 穿越尝试：name 含路径分隔符或 .. 一律拒绝（区别于普通非法名称）
    if name and ('..' in name or '/' in name or '\\' in name):
        return error_response('非法路径', 404)
    if not _NAME_RE.match(name):
        return error_response('name 必须为 kebab-case（小写字母/数字/连字符，1-64 位）')
    if content is None or not str(content).strip():
        return error_response('content 不能为空')
    content = str(content)
    if len(content.encode('utf-8')) > _CONTENT_MAX_BYTES:
        return error_response('content 超过 100KB 限制')

    root = _ensure_shared_root()
    sub = 'skills' if item_type == 'skill' else 'agents'

    # 防穿越：路径仅由校验后的 name 拼接，再兜底 realpath 前缀校验
    if _safe_publish_dir(root, sub, name) is None:
        return error_response('非法路径', 404)

    warning = _scan_secrets(content)

    if item_type == 'skill':
        _write_skill(root, name, description, version, author, source_level, content)
    else:
        _write_agent(root, name, description, version, author, source_level, content, install)

    _append_index(root, name, item_type, description, author)

    git_msg = _git_publish(root, item_type, name)

    result = {
        'published': True,
        'type': item_type,
        'name': name,
        'path': sub + '/' + name,
        'git': git_msg,
    }
    if warning:
        result['warning'] = warning

    return success_response(result, '发布成功')


@shared_bp.route('/api/shared/mine')
def my_items():
    root = _ensure_shared_root()
    items = _scan_items(root)
    author = (request.args.get('author') or '').strip() or Config.AUTHOR_NAME
    if author:
        items = [it for it in items if it.get('author') == author]
    return success_response(items)
