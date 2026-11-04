"""项目 → 本地文件夹映射（v1.5.2 P4 · D22 例外）。

只做一件事：把 `projects.yaml`（`~/.traveler/projects.yaml`）当成本地映射文件读写，
用于「需求池/工单卡片墙」的项目树关联本地文件夹 + 排程预填 workspace。

- 不碰任何既有实体（demand/ticket/chat/role/route 语义不变）；
- 校验只做 `os.path.isabs / os.path.exists / os.path.isdir / os.access / .git`，
  不执行 shell、不读目录内容（§14.4.3）；
- 路径长度上限 260（Windows MAX_PATH 近似保护）。

真源：`<TRAVELER_PATH>/projects.yaml`，结构为 list：
  [{name, path, created_at, updated_at}]
"""
import os
import tempfile

import yaml

from settings import Config

PROJECTS_FILE = 'projects.yaml'
MAX_PATH_LEN = 260


def _projects_path():
    return os.path.join(Config.TRAVELER_PATH, PROJECTS_FILE)


def _read():
    path = _projects_path()
    if not os.path.isfile(path):
        return []
    with open(path, 'r', encoding='utf-8') as f:
        data = yaml.safe_load(f)
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    return []


def _write(items):
    path = _projects_path()
    dir_path = Config.TRAVELER_PATH
    os.makedirs(dir_path, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dir_path, prefix='.projects.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            yaml.safe_dump(items, f, allow_unicode=True, sort_keys=False)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def list_projects():
    return _read()


def load_project(name):
    for p in _read():
        if p.get('name') == name:
            return p
    return None


def check_path(path):
    """校验本地文件夹路径（只读，不写文件，§14.4.3）。

    返回 dict：{ok, exists, is_dir, writable, is_git, branch, code, error}
    code ∈ {'' , PATH_NOT_ABSOLUTE, PATH_TOO_LONG, PATH_NOT_FOUND, PATH_NOT_DIR}。
    """
    path = (path or '').strip()
    base = {'ok': False, 'exists': False, 'is_dir': False, 'writable': False,
            'is_git': False, 'branch': '', 'code': '', 'error': ''}
    if not path:
        base.update(code='PATH_NOT_ABSOLUTE', error='路径不能为空')
        return base
    if len(path) > MAX_PATH_LEN:
        base.update(code='PATH_TOO_LONG', error='路径过长（上限 %d 字符）' % MAX_PATH_LEN)
        return base
    if not os.path.isabs(path):
        base.update(code='PATH_NOT_ABSOLUTE', error='必须是绝对路径')
        return base
    if not os.path.exists(path):
        base.update(code='PATH_NOT_FOUND', error='路径不存在')
        return base
    if not os.path.isdir(path):
        base.update(code='PATH_NOT_DIR', error='不是目录')
        return base

    writable = os.access(path, os.W_OK)
    git_dir = os.path.join(path, '.git')
    is_git = os.path.isdir(git_dir)
    branch = ''
    if is_git:
        head = os.path.join(git_dir, 'HEAD')
        if os.path.isfile(head):
            try:
                with open(head, 'r', encoding='utf-8') as f:
                    ref = (f.read() or '').strip()
                if ref.startswith('ref: refs/heads/'):
                    branch = ref[len('ref: refs/heads/'):]
            except (OSError, IOError):  # noqa: BLE001
                branch = ''
    return {'ok': True, 'exists': True, 'is_dir': True, 'writable': writable,
            'is_git': is_git, 'branch': branch, 'code': '', 'error': ''}


def save_project(name, path):
    """upsert by name（先校验后写）。返回 (ok, item_or_err, code)。"""
    name = (name or '').strip()
    path = (path or '').strip()
    if not name:
        return False, '项目名不能为空', 'PROJECT_NAME_REQUIRED'
    check = check_path(path)
    if not check['ok']:
        return False, check['error'], check['code']

    from datetime import datetime
    now = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
    items = _read()
    for p in items:
        if p.get('name') == name:
            p['path'] = path
            p['updated_at'] = now
            _write(items)
            return True, p, ''
    item = {'name': name, 'path': path, 'created_at': now, 'updated_at': now}
    items.append(item)
    _write(items)
    return True, item, ''


def delete_project(name):
    """解除关联（只删映射）。返回是否删到。"""
    items = _read()
    kept = [p for p in items if p.get('name') != name]
    if len(kept) == len(items):
        return False
    _write(kept)
    return True
