"""从链接导入 Skill 到全局共享技能目录。

支持三类来源：
- SkillHub 技能详情页：https://skillhub.cn/skills/<slug>
- 压缩包直链：.zip / .tar.gz / .tgz（包内需有 SKILL.md）
- SKILL.md / Markdown 直链（需带 front matter name）
"""
import os
import re
import shutil
import stat
import tarfile
import tempfile
import zipfile
from urllib.parse import parse_qs, unquote, urlencode, urlparse

import requests

from common import skill_loader

MAX_DOWNLOAD_BYTES = 30 * 1024 * 1024
MAX_EXTRACT_BYTES = 80 * 1024 * 1024
MAX_EXTRACT_FILES = 500
MAX_MARKDOWN_BYTES = 2 * 1024 * 1024
DOWNLOAD_TIMEOUT = (10, 60)
USER_AGENT = 'PersonLLMWiki-SkillImporter/1.0'

_SKILLHUB_PAGE_HOSTS = {
    'skillhub.cn',
    'www.skillhub.cn',
    'skillhub.tencent.com',
    'www.skillhub.tencent.com',
}
_SKILLHUB_API_BASE = 'https://api.skillhub.cn/api/v1/download'
_SKILLHUB_SLUG_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')
_WINDOWS_INVALID_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MARKDOWN_MIME_TYPES = {'text/markdown', 'text/x-markdown', 'text/plain'}


class SkillImportError(ValueError):
    """用户可读的技能导入错误。"""


def resolve_skill_download_url(url):
    """把用户填入的链接解析成实际下载地址。

    返回 (download_url, meta)，meta 里带 SkillHub 的 slug（若有）。
    """
    if not isinstance(url, str) or not url.strip():
        raise SkillImportError('请输入技能链接')
    raw = url.strip()
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ('http', 'https'):
        raise SkillImportError('只支持 http/https 链接')
    if not parsed.netloc or not parsed.hostname:
        raise SkillImportError('链接格式不正确')
    if parsed.username or parsed.password:
        raise SkillImportError('链接不能包含用户名或密码')

    host = parsed.hostname.lower()
    if host in _SKILLHUB_PAGE_HOSTS:
        path = unquote(parsed.path or '').strip('/')
        match = re.match(r'^skills/(?:([^/]+)/)?([^/]+)$', path)
        if not match:
            raise SkillImportError(
                '无法识别 SkillHub 链接，请填写技能详情页链接（如 https://skillhub.cn/skills/<slug>）'
            )
        path_namespace = (match.group(1) or '').strip()
        slug = match.group(2).strip()
        if not _SKILLHUB_SLUG_RE.match(slug):
            raise SkillImportError(f'SkillHub 技能标识不合法：{slug}')
        namespace = path_namespace or (parse_qs(parsed.query).get('namespace') or [''])[0].strip()
        if namespace:
            ns = namespace.lstrip('@')
            if not _SKILLHUB_SLUG_RE.match(ns):
                raise SkillImportError(f'SkillHub 命名空间不合法：{namespace}')
            if path_namespace:
                # 新格式页面 /skills/<namespace>/<slug> 对应下载参数 slug=@namespace/slug
                params = {'slug': f'@{ns}/{slug}'}
            else:
                params = {'slug': slug, 'namespace': ns}
            return f'{_SKILLHUB_API_BASE}?{urlencode(params)}', {'slug': slug, 'namespace': ns}
        params = {'slug': slug}
        return f'{_SKILLHUB_API_BASE}?{urlencode(params)}', {'slug': slug}

    return raw, {}


def _download(url, dest_path):
    try:
        resp = requests.get(
            url,
            headers={'User-Agent': USER_AGENT, 'Accept': '*/*'},
            timeout=DOWNLOAD_TIMEOUT,
            stream=True,
            allow_redirects=True,
        )
    except requests.RequestException as exc:
        raise SkillImportError(f'下载失败：{type(exc).__name__}: {exc}') from exc

    try:
        if resp.status_code != 200:
            raise SkillImportError(f'下载失败：HTTP {resp.status_code}')
        content_length = resp.headers.get('Content-Length')
        if content_length:
            try:
                if int(content_length) > MAX_DOWNLOAD_BYTES:
                    raise SkillImportError('技能包超过 30MB 大小限制')
            except ValueError:
                pass
        total = 0
        with open(dest_path, 'wb') as f:
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise SkillImportError('技能包超过 30MB 大小限制')
                f.write(chunk)
        if total == 0:
            raise SkillImportError('下载内容为空')
        content_type = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        return content_type
    except requests.RequestException as exc:
        raise SkillImportError(f'下载失败：{type(exc).__name__}: {exc}') from exc
    finally:
        close = getattr(resp, 'close', None)
        if callable(close):
            close()


def _normalize_archive_path(raw):
    """校验压缩包条目路径，返回规范化 POSIX 相对路径；空路径返回 None。"""
    if not isinstance(raw, str) or not raw or '\x00' in raw:
        raise SkillImportError('技能包包含非法文件名')
    norm = raw.replace('\\', '/')
    if norm.startswith('/') or re.match(r'^[A-Za-z]:', norm):
        raise SkillImportError(f'技能包包含绝对路径：{raw}')
    parts = []
    for part in norm.split('/'):
        if part in ('', '.'):
            continue
        if part == '..':
            raise SkillImportError(f'技能包包含越界路径：{raw}')
        if ':' in part:
            raise SkillImportError(f'技能包包含非法文件名：{raw}')
        parts.append(part)
    return '/'.join(parts) if parts else None


def _is_ignored_archive_path(rel_path):
    parts = rel_path.split('/')
    return '__MACOSX' in parts or parts[-1] == '.DS_Store'


def _copy_limited(src, dst_path, total_written):
    written = 0
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    with open(dst_path, 'wb') as out:
        while True:
            chunk = src.read(64 * 1024)
            if not chunk:
                break
            written += len(chunk)
            if total_written + written > MAX_EXTRACT_BYTES:
                raise SkillImportError('技能包解压后超过 80MB 大小限制')
            out.write(chunk)
    return written


def _extract_zip(archive_path, dest_dir):
    with zipfile.ZipFile(archive_path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_EXTRACT_FILES:
            raise SkillImportError(f'技能包文件数超过 {MAX_EXTRACT_FILES} 个限制')
        total_written = 0
        file_count = 0
        for info in infos:
            if info.is_dir():
                continue
            rel = _normalize_archive_path(info.filename)
            if rel is None or _is_ignored_archive_path(rel):
                continue
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise SkillImportError('技能包不允许包含符号链接')
            file_count += 1
            if file_count > MAX_EXTRACT_FILES:
                raise SkillImportError(f'技能包文件数超过 {MAX_EXTRACT_FILES} 个限制')
            if info.file_size > MAX_EXTRACT_BYTES:
                raise SkillImportError('技能包解压后超过 80MB 大小限制')
            target = os.path.join(dest_dir, *rel.split('/'))
            with zf.open(info) as src:
                total_written += _copy_limited(src, target, total_written)


def _extract_tar(archive_path, dest_dir):
    with tarfile.open(archive_path, 'r:*') as tf:
        members = tf.getmembers()
        if len(members) > MAX_EXTRACT_FILES:
            raise SkillImportError(f'技能包文件数超过 {MAX_EXTRACT_FILES} 个限制')
        total_written = 0
        file_count = 0
        for member in members:
            if member.isdir():
                continue
            if member.issym() or member.islnk():
                raise SkillImportError('技能包不允许包含符号链接')
            if not member.isfile():
                raise SkillImportError('技能包包含不支持的文件类型')
            rel = _normalize_archive_path(member.name)
            if rel is None or _is_ignored_archive_path(rel):
                continue
            file_count += 1
            if file_count > MAX_EXTRACT_FILES:
                raise SkillImportError(f'技能包文件数超过 {MAX_EXTRACT_FILES} 个限制')
            if member.size > MAX_EXTRACT_BYTES:
                raise SkillImportError('技能包解压后超过 80MB 大小限制')
            src = tf.extractfile(member)
            if src is None:
                continue
            target = os.path.join(dest_dir, *rel.split('/'))
            with src:
                total_written += _copy_limited(src, target, total_written)


def _find_skill_root(extract_dir):
    """找到包内唯一的 SKILL.md，返回 (技能根目录, SKILL.md 路径)。"""
    candidates = []
    for current, dirs, files in os.walk(extract_dir):
        dirs[:] = sorted(d for d in dirs if d != '__MACOSX')
        if 'SKILL.md' in files:
            rel = os.path.relpath(current, extract_dir)
            depth = 0 if rel == '.' else rel.count(os.sep) + 1
            candidates.append((depth, current))
    if not candidates:
        raise SkillImportError('技能包内未找到 SKILL.md')
    candidates.sort(key=lambda x: x[0])
    min_depth = candidates[0][0]
    top = [path for depth, path in candidates if depth == min_depth]
    if len(top) > 1:
        raise SkillImportError('技能包内包含多个 SKILL.md，无法确定入口')
    root = top[0]
    return root, os.path.join(root, 'SKILL.md')


def _read_skill_markdown_name(skill_md_path, required=False):
    try:
        with open(skill_md_path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read(64 * 1024)
    except OSError as exc:
        raise SkillImportError(f'读取 SKILL.md 失败：{exc}') from exc
    meta, _ = skill_loader._parse_front_matter(content)
    name = (meta.get('name') or '').strip()
    if required and not name:
        raise SkillImportError('SKILL.md 缺少 front matter 中的 name 字段')
    return name


def _normalize_target_name(raw_name, fallback):
    candidate = (raw_name or '').strip() or (fallback or '').strip()
    if not candidate:
        raise SkillImportError('无法确定技能名称')
    if _WINDOWS_INVALID_NAME_RE.search(candidate):
        raise SkillImportError(f'技能名称包含非法字符：{candidate}')
    candidate = candidate.strip().rstrip(' .')
    if not candidate or candidate in ('.', '..'):
        raise SkillImportError(f'技能名称不合法：{raw_name or fallback}')
    try:
        skill_loader._validate_skill_name(candidate)
    except ValueError as exc:
        raise SkillImportError(f'技能名称不合法：{exc}') from exc
    return candidate


def _ensure_install_target_free(name):
    if skill_loader.get_skill_entry(name) is not None:
        raise FileExistsError(f'技能已存在：{name}')
    skills_dir = skill_loader._get_skills_dir()
    target_dir = os.path.join(skills_dir, name)
    target_file = os.path.join(skills_dir, f'{name}.md')
    if os.path.exists(target_dir) or os.path.exists(target_file):
        raise FileExistsError(f'技能已存在：{name}')
    return skills_dir, target_dir, target_file


def _install_directory(package_root, name):
    skills_dir, target_dir, _ = _ensure_install_target_free(name)
    os.makedirs(skills_dir, exist_ok=True)
    stage_dir = tempfile.mkdtemp(prefix='.skill-import-', dir=skills_dir)
    try:
        staged = os.path.join(stage_dir, 'skill')
        shutil.copytree(package_root, staged)
        os.rename(staged, target_dir)
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
    return target_dir, 'dir'


def _install_markdown(text, name):
    skills_dir, _, target_file = _ensure_install_target_free(name)
    os.makedirs(skills_dir, exist_ok=True)
    fd, stage_file = tempfile.mkstemp(prefix='.skill-import-', suffix='.md', dir=skills_dir)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        os.rename(stage_file, target_file)
    except Exception:
        if os.path.exists(stage_file):
            os.remove(stage_file)
        raise
    return target_file, 'file'


def _import_markdown_package(text, fallback_name):
    name = _normalize_target_name(_read_markdown_name(text, required=True), fallback_name)
    path, kind = _install_markdown(text, name)
    return name, path, kind


def _read_markdown_name(text, required=False):
    meta, _ = skill_loader._parse_front_matter(text)
    name = (meta.get('name') or '').strip()
    if required and not name:
        raise SkillImportError('SKILL.md 缺少 front matter 中的 name 字段')
    return name


def _fallback_name_from_url(url):
    path = unquote(urlparse(url).path or '')
    stem = os.path.splitext(os.path.basename(path.rstrip('/')))[0]
    if stem and stem.lower() not in ('skill', 'skill.md'):
        return stem
    return 'imported-skill'


def import_skill_from_url(url):
    """下载并导入一个技能，返回导入结果 dict。

    同名技能已存在时抛 FileExistsError；参数/下载/包结构错误抛 SkillImportError。
    """
    download_url, meta = resolve_skill_download_url(url)
    fallback_name = meta.get('slug') or _fallback_name_from_url(download_url)

    with tempfile.TemporaryDirectory(prefix='plw-skill-import-') as tmp_dir:
        download_path = os.path.join(tmp_dir, 'package.bin')
        content_type = _download(download_url, download_path)

        if zipfile.is_zipfile(download_path):
            extract_dir = os.path.join(tmp_dir, 'extracted')
            os.makedirs(extract_dir, exist_ok=True)
            _extract_zip(download_path, extract_dir)
            root, skill_md = _find_skill_root(extract_dir)
            raw_name = _read_skill_markdown_name(skill_md)
            name = _normalize_target_name(raw_name, os.path.basename(root) or fallback_name)
            path, kind = _install_directory(root, name)
        elif tarfile.is_tarfile(download_path):
            extract_dir = os.path.join(tmp_dir, 'extracted')
            os.makedirs(extract_dir, exist_ok=True)
            _extract_tar(download_path, extract_dir)
            root, skill_md = _find_skill_root(extract_dir)
            raw_name = _read_skill_markdown_name(skill_md)
            name = _normalize_target_name(raw_name, os.path.basename(root) or fallback_name)
            path, kind = _install_directory(root, name)
        else:
            if content_type in ('text/html', 'application/xhtml+xml'):
                raise SkillImportError(
                    '链接返回的是网页，不是技能包；SkillHub 请填写技能详情页链接，或填写 zip/tar.gz/SKILL.md 直链'
                )
            path_ext = os.path.splitext(urlparse(download_url).path)[1].lower()
            if content_type in _MARKDOWN_MIME_TYPES or path_ext == '.md':
                size = os.path.getsize(download_path)
                if size > MAX_MARKDOWN_BYTES:
                    raise SkillImportError('SKILL.md 超过 2MB 大小限制')
                try:
                    with open(download_path, 'r', encoding='utf-8-sig') as f:
                        text = f.read()
                except (OSError, UnicodeDecodeError) as exc:
                    raise SkillImportError(f'Markdown 文件读取失败：{exc}') from exc
                name, path, kind = _import_markdown_package(text, fallback_name)
            else:
                raise SkillImportError(
                    '不支持的技能包格式（支持 SkillHub 技能页、.zip、.tar.gz/.tgz、SKILL.md 直链）'
                )

    return {
        'name': name,
        'entry': name,
        'kind': kind,
        'path': path,
        'files': skill_loader.list_skill_files(name) or ['SKILL.md'],
        'source_url': url.strip(),
        'download_url': download_url,
        'imported': True,
    }
