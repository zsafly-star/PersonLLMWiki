"""产物目录的读写（v1.10.0 P4）。

铁律：**先写文件，再写 DB**。这里不 import db，也不认识表——它只认磁盘。
所有路径都存"相对 resource 根"的形式，换机器/换盘只改一个配置。
"""
import hashlib
import json
import os
import re
from datetime import datetime

from config import Config

META_NAME = 'meta.json'
SCHEMA_VERSION = 1

# 文件名里不能出现的字符（Windows 最严；这里按最严的来，跨平台一致）
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MAX_TITLE = 80


def resource_root():
    return os.path.normpath(Config.RESOURCE_BASE_PATH)


def artifacts_root():
    return os.path.normpath(Config.ARTIFACTS_PATH)


def artifact_dir(artifact_id):
    return os.path.join(artifacts_root(), artifact_id)


def to_resource_rel(path):
    """绝对路径 → 相对 resource 根（存盘一律用这个形式）。"""
    if not path:
        return ''
    return os.path.relpath(os.path.normpath(path), resource_root()).replace('\\', '/')


def from_resource_rel(rel):
    """相对 resource 根 → 绝对路径（拒绝越界）。"""
    if not rel:
        return ''
    root = resource_root()
    full = os.path.normpath(os.path.join(root, rel.replace('/', os.sep)))
    if not (full == root or full.startswith(root + os.sep)):
        raise ValueError(f'路径越界: {rel}')
    return full


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def new_id(source_uri, when=None):
    """D14：YYYYMMDD-HHMMSS-<源哈希8>。"""
    when = when or datetime.now()
    digest = hashlib.sha1((source_uri or '').encode('utf-8')).hexdigest()[:8]
    return f'{when:%Y%m%d-%H%M%S}-{digest}'


def unique_id(source_uri, when=None):
    """同一秒内重复导入同一来源也不能覆盖上一份快照（D15）——撞了就一直加后缀。"""
    base = new_id(source_uri, when)
    root = artifacts_root()
    candidate, n = base, 2
    while os.path.exists(os.path.join(root, candidate)):
        candidate = f'{base}-{n}'
        n += 1
    return candidate


def safe_filename(title, fallback='untitled'):
    """标题 → 安全文件名（不含扩展名）。"""
    name = (title or '').strip() or fallback
    name = _ILLEGAL.sub('_', name).strip(' .')
    name = re.sub(r'\s+', ' ', name)
    if len(name) > _MAX_TITLE:
        name = name[:_MAX_TITLE].strip()
    return name or fallback


def ensure_artifact_dir(artifact_id):
    d = artifact_dir(artifact_id)
    os.makedirs(d, exist_ok=True)
    os.makedirs(os.path.join(d, 'img'), exist_ok=True)
    return d


def write_bytes(directory, name, data):
    """写原始件/派生件的原始字节，返回绝对路径。"""
    path = os.path.join(directory, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    return path


def write_text(directory, name, text):
    path = os.path.join(directory, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    return path


def meta_path(directory):
    return os.path.join(directory, META_NAME)


def write_meta(directory, meta):
    """meta.json 是重建索引的唯一入口，写完立刻 flush。"""
    meta = dict(meta)
    meta['schema'] = SCHEMA_VERSION
    path = meta_path(directory)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    return path


def read_meta(directory):
    path = meta_path(directory)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def iter_artifacts():
    """遍历产物目录，产出 (id, dir, meta)。坏 meta 跳过而不抛——reindex 不能被一个坏目录打断。"""
    root = artifacts_root()
    if not os.path.isdir(root):
        return
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if not os.path.isdir(d):
            continue
        meta = read_meta(d)
        if meta is None:
            continue
        yield name, d, meta
