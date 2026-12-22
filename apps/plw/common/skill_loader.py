"""Skills 加载器。

扫描全局共享技能目录（Config.SKILLS_DIR，即 <resource>/shared/skills）下的
`<name>/SKILL.md` 目录技能与 `<name>.md` 单文件技能，解析 front matter
（name + description），供 Agent 提示词与 MCP 工具/资源使用。

目录结构：
  <resource>/shared/skills/
  ├── bom-picking/
  │   ├── SKILL.md          ← YAML front matter + Markdown 工作流
  │   └── scripts/
  │       └── check_bom.py
  ├── officecli.md          ← 单文件技能（front matter + Markdown）
  └── candidates/           ← 待审候选技能（不参与扫描）
"""
import json
import mimetypes
import os
import re
import shutil
from datetime import datetime, timezone

# SKILLS_DIR（<resource>/shared/skills，全局共享单一真源）
def _get_skills_dir():
    """获取 Skills 目录，统一从 Config.SKILLS_DIR 读取。"""
    try:
        from config import Config
        return Config.SKILLS_DIR
    except Exception:
        pass
    _SRC_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(_SRC_ROOT, 'bin', 'skills')


def _parse_front_matter(content):
    """解析 SKILL.md 的 YAML front matter。

    返回 (metadata_dict, body_str)。
    """
    # 匹配 --- 包裹的 front matter
    match = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)', content, re.DOTALL)
    if not match:
        return {}, content

    yaml_text = match.group(1)
    body = match.group(2)

    # 简单 YAML 解析（不依赖 PyYAML，支持顶层 key: value 与 - item 列表）
    meta = {}
    last_key = None
    for raw_line in yaml_text.split('\n'):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if raw_line[:1] in (' ', '\t') and stripped.startswith('- ') and last_key:
            item = stripped[2:].strip().strip('"').strip("'")
            current = meta.get(last_key)
            if isinstance(current, list):
                current.append(item)
            elif current:
                meta[last_key] = [str(current), item]
            else:
                meta[last_key] = [item]
            continue
        if ':' in stripped:
            key, _, val = stripped.partition(':')
            key = key.strip()
            meta[key] = val.strip().strip('"').strip("'")
            last_key = key
            continue
        last_key = None

    return meta, body


def parse_skill_front_matter(content):
    """公开的 front matter 解析入口（供 Hub 等模块复用同一套规则）。"""
    meta, _ = _parse_front_matter(content)
    return meta


def _entry_parts(entry):
    """解析技能条目，返回 (entry_path, skill_file, kind) 或 None。

    kind 为 'dir'（要求 <entry>/SKILL.md）或 'file'（<entry>.md）。
    """
    root = _get_skills_dir()
    entry_path = os.path.join(root, entry)
    if os.path.isdir(entry_path):
        skill_file = os.path.join(entry_path, 'SKILL.md')
        if os.path.isfile(skill_file):
            return entry_path, skill_file, 'dir'
        return None
    if os.path.isfile(entry_path) and entry.lower().endswith('.md'):
        return entry_path, entry_path, 'file'
    return None


def _iter_skill_entries():
    """遍历技能根目录，产出 (entry, entry_path, skill_file, kind)。"""
    root = _get_skills_dir()
    if not os.path.isdir(root):
        return
    for entry in sorted(os.listdir(root)):
        if entry.startswith('.'):
            continue
        parts = _entry_parts(entry)
        if parts is None:
            continue
        entry_path, skill_file, kind = parts
        yield entry, entry_path, skill_file, kind


# 用户在 SKILL.md front matter 写 enabled: false 可停用技能（seed 升级不会覆盖）
_DISABLED_VALUES = {'false', '0', 'no', 'off'}

_SEMVER_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?$')
DEFAULT_SKILL_VERSION = '1.0.0'


def _normalize_skill_version(meta_or_value):
    """读取版本号：front matter 缺失时回退 1.0.0。"""
    if isinstance(meta_or_value, dict):
        raw = meta_or_value.get('version')
    else:
        raw = meta_or_value
    value = str(raw).strip() if raw is not None else ''
    return value or DEFAULT_SKILL_VERSION


def _validate_skill_version(version):
    """校验语义化版本号（x.y.z，可带预发布/构建后缀）。"""
    if not isinstance(version, str) or not version.strip():
        raise ValueError('version 不能为空')
    value = version.strip()
    if not _SEMVER_RE.match(value):
        raise ValueError('version 必须为语义化版本（如 1.0.0）')
    return value


def _bump_skill_version(version):
    """递增 patch 版本；非 semver 旧值尽量归一（1 → 1.0.1，1.2 → 1.2.1）。"""
    raw = str(version or '').strip()
    match = re.match(r'^(\d+)(?:\.(\d+))?(?:\.(\d+))?', raw)
    if not match:
        return DEFAULT_SKILL_VERSION
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    patch = int(match.group(3) or 0)
    return f'{major}.{minor}.{patch + 1}'


def _skill_updated_at(skill_file):
    """以 SKILL.md 的修改时间作为最后更新日期（UTC ISO8601）。"""
    try:
        mtime = os.path.getmtime(skill_file)
    except OSError:
        return ''
    return datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(timespec='seconds')


def _meta_pick(meta, *keys):
    """按顺序取第一个非空的 front matter 字段值（兼容别名）。"""
    for key in keys:
        value = meta.get(key)
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            if value:
                return value
            continue
        if str(value).strip():
            return value
    return ''


def _clean_scalar(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value).strip()


def _coerce_enabled(value):
    """enabled 默认 true；false / 0 / no / off 视为停用。"""
    if value is None or value == '':
        return True
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in _DISABLED_VALUES


def _normalize_str_list(value):
    """把 tags / allowed-tools 归一为字符串列表（支持 YAML 列表、[a, b]、逗号分隔）。"""
    if value is None or value == '':
        return []
    if isinstance(value, (list, tuple)):
        items = list(value)
    else:
        text = str(value).strip()
        if not text:
            return []
        if text.startswith('[') and text.endswith(']'):
            text = text[1:-1]
        items = re.split(r'[,，]', text)
    out = []
    for item in items:
        if isinstance(item, (list, tuple, dict)) or item is None:
            raise ValueError('列表字段元素必须是字符串')
        text = str(item).strip().strip('"').strip("'")
        if text:
            out.append(text)
    return out


def parse_skill_meta(meta):
    """把 front matter 原始字典归一为技能标准元数据。"""
    raw = meta if isinstance(meta, dict) else {}
    author = _clean_scalar(raw.get('author'))
    maintainer = _clean_scalar(raw.get('maintainer'))
    return {
        'name': _clean_scalar(raw.get('name')),
        'description': _clean_scalar(raw.get('description')),
        'version': _normalize_skill_version(raw),
        'when_to_use': _clean_scalar(_meta_pick(raw, 'when_to_use', 'whenToUse', 'when-to-use')),
        'enabled': _coerce_enabled(raw.get('enabled')),
        'author': author or maintainer,
        'maintainer': maintainer or author,
        'license': _clean_scalar(raw.get('license')),
        'category': _clean_scalar(_meta_pick(raw, 'category')),
        'tags': _normalize_str_list(raw.get('tags')),
        'allowed_tools': _normalize_str_list(_meta_pick(raw, 'allowed-tools', 'allowed_tools')),
    }


def _read_skill_meta(entry, skill_file, kind):
    """读取技能摘要；单文件技能必须带 front matter name 才视为技能。"""
    with open(skill_file, 'r', encoding='utf-8') as f:
        content = f.read()
    raw_meta, _ = _parse_front_matter(content)
    if kind == 'file' and not raw_meta.get('name'):
        return None
    meta = parse_skill_meta(raw_meta)
    if not meta['name']:
        meta['name'] = entry
    meta.update({
        'updated_at': _skill_updated_at(skill_file),
        'kind': kind,
        'skill_file': skill_file,
    })
    return meta


def get_skill_entry(name):
    """按目录名/front matter name 查找技能条目，返回元信息或 None。"""
    try:
        _validate_skill_name(name)
    except ValueError:
        return None

    parts = _entry_parts(name)
    candidates = []
    if parts is not None:
        candidates.append((name, *parts))
    else:
        candidates.extend(_iter_skill_entries())

    for entry, entry_path, skill_file, kind in candidates:
        try:
            meta = _read_skill_meta(entry, skill_file, kind)
        except Exception:
            meta = None
        if meta is None:
            continue
        if entry == name or meta['name'] == name:
            return {
                **meta,
                'entry': entry,
                'path': entry_path,
            }
    return None


def load_skill(name):
    """加载单个 skill 的完整内容。

    返回 dict: {name, description, path, kind, skill_file, content, body} 或 None。
    """
    entry = get_skill_entry(name)
    if entry is None:
        return None

    with open(entry['skill_file'], 'r', encoding='utf-8') as f:
        content = f.read()

    raw_meta, body = _parse_front_matter(content)
    meta = parse_skill_meta(raw_meta)
    if not meta['name']:
        meta['name'] = entry['entry']
    return {
        **meta,
        'updated_at': _skill_updated_at(entry['skill_file']),
        'path': entry['path'],
        'kind': entry['kind'],
        'skill_file': entry['skill_file'],
        'content': content,
        'body': body,
    }


def list_skills():
    """扫描全局共享技能目录，返回摘要列表（已停用技能不参与列表与匹配）。"""
    skills = []
    for entry, entry_path, skill_file, kind in _iter_skill_entries():
        try:
            meta = _read_skill_meta(entry, skill_file, kind)
            if meta is None or not meta['enabled']:
                continue
            skills.append({
                **meta,
                'path': entry_path,
                'kind': kind,
            })
        except Exception:
            pass

    return skills


def list_skill_files(name):
    """列出技能包含的文件（相对路径，POSIX 分隔），不存在返回 None。"""
    entry = get_skill_entry(name)
    if entry is None:
        return None
    if entry['kind'] == 'file':
        return ['SKILL.md']

    base = os.path.realpath(entry['path'])
    files = []
    for current, dirs, names in os.walk(entry['path']):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
        for filename in sorted(names):
            if filename.startswith('.'):
                continue
            full = os.path.realpath(os.path.join(current, filename))
            if os.path.commonpath([base, full]) != base or not os.path.isfile(full):
                continue
            rel = os.path.relpath(full, base).replace('\\', '/')
            files.append(rel)
    files.sort(key=lambda p: (p != 'SKILL.md', p))
    return files


def read_skill_file(name, rel_path='SKILL.md'):
    """读取技能内文件（默认 SKILL.md），校验路径穿越。

    返回 dict: {name, path, file_path, mime_type, data, text, size, is_text}。
    技能或文件不存在抛 FileNotFoundError，非法路径抛 ValueError。
    """
    entry = get_skill_entry(name)
    if entry is None:
        raise FileNotFoundError(f'技能不存在: {name}')

    rel = (rel_path or 'SKILL.md').replace('\\', '/').strip('/')
    parts = rel.split('/') if rel else []
    if not parts or any(part in ('', '.', '..') for part in parts):
        raise ValueError('非法技能文件路径')

    if entry['kind'] == 'file':
        if rel != 'SKILL.md':
            raise FileNotFoundError(f'技能文件不存在: {name}/{rel}')
        target = entry['skill_file']
    else:
        base = os.path.realpath(entry['path'])
        target = os.path.realpath(os.path.join(entry['path'], *parts))
        if os.path.commonpath([base, target]) != base:
            raise ValueError('非法技能文件路径')
        if not os.path.isfile(target):
            raise FileNotFoundError(f'技能文件不存在: {name}/{rel}')

    with open(target, 'rb') as f:
        data = f.read()
    try:
        text = data.decode('utf-8')
        is_text = True
    except UnicodeDecodeError:
        text = None
        is_text = False

    mime_type = mimetypes.guess_type(target)[0] or 'application/octet-stream'
    if target.lower().endswith('.md'):
        mime_type = 'text/markdown'
    return {
        'name': entry['name'],
        'path': rel,
        'file_path': target,
        'mime_type': mime_type,
        'data': data,
        'text': text,
        'size': len(data),
        'is_text': is_text,
    }


def get_skills_prompt():
    """生成注入 Agent 系统提示词的技能列表文本。

    如果没有 skill，返回空字符串。
    """
    skills = list_skills()
    if not skills:
        return ''

    lines = ['\n## 可用技能（Skills）', '']
    for s in skills:
        lines.append(f'- **{s["name"]}**: {s["description"]}')
    lines.append('')
    lines.append('当用户意图匹配某个技能时，系统会自动加载该技能的详细工作流指令。')
    return '\n'.join(lines)


def match_skill(user_message):
    """简单关键词匹配：返回用户消息可能匹配的 skill name。

    基于 skill description 中的关键词与用户消息做模糊匹配。
    匹配到返回 skill name，否则返回 None。
    """
    skills = list_skills()
    if not skills:
        return None

    msg_lower = user_message.lower()
    best_match = None
    best_score = 0

    for s in skills:
        desc = s['description'].lower()
        name = s['name'].lower()
        # 从 description 提取关键词
        keywords = set()
        for word in re.split(r'[\s,;/.|()]+', desc):
            word = word.strip()
            if len(word) > 2 and word not in ('the', 'for', 'and', 'when', 'with', 'from'):
                keywords.add(word)
        keywords.add(name)
        # 何时用 / 标签 / 分类也作为匹配依据
        extra_text = ' '.join([
            s.get('when_to_use') or '',
            s.get('category') or '',
            ' '.join(s.get('tags') or []),
        ]).lower()
        for word in re.split(r'[\s,;/.|()，。、；：！？]+', extra_text):
            word = word.strip()
            if len(word) > 1:
                keywords.add(word)

        score = sum(1 for kw in keywords if kw in msg_lower)
        if score > best_score:
            best_score = score
            best_match = s['name']

    return best_match if best_score > 0 else None


def get_skill_dir(name):
    """返回 skill 目录的绝对路径。"""
    return os.path.join(_get_skills_dir(), name)


# ═══ 技能候选（T12） ═══

def _get_candidates_dir():
    return os.path.join(_get_skills_dir(), 'candidates')


def _validate_skill_name(name):
    r"""校验技能名：拒绝空、含 / \ ..、以 . 开头（防目录穿越）。"""
    if not isinstance(name, str) or not name.strip():
        raise ValueError('技能名不能为空')
    if '/' in name or '\\' in name:
        raise ValueError('技能名不能包含路径分隔符')
    if '..' in name:
        raise ValueError('技能名不能包含 ..')
    if name.startswith('.'):
        raise ValueError('技能名不能以 . 开头')
    if name == 'candidates':
        raise ValueError('candidates 为保留名称')


# ═══ 技能新增与更新（MCP 写入） ═══

def _validate_skill_description(description):
    if not isinstance(description, str) or not description.strip():
        raise ValueError('description 不能为空')
    if '\n' in description or '\r' in description:
        raise ValueError('description 必须为单行文本（不能包含换行）')
    return description.strip()


def _validate_skill_body(body):
    if not isinstance(body, str) or not body.strip():
        raise ValueError('body 不能为空')
    return body


def _normalize_skill_files(files):
    """校验附件文件列表，返回 [(rel_path, content)]；路径必须是技能内相对路径。"""
    if files is None:
        return []
    if not isinstance(files, list):
        raise ValueError('files 必须是数组')
    normalized = []
    seen = set()
    for item in files:
        if not isinstance(item, dict):
            raise ValueError('files 元素必须是 {path, content} 对象')
        raw_path = item.get('path')
        content = item.get('content')
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError('附件 path 不能为空')
        if not isinstance(content, str):
            raise ValueError('附件 content 必须是字符串')
        rel = raw_path.replace('\\', '/').strip()
        if rel.startswith('/') or os.path.isabs(raw_path):
            raise ValueError(f'非法技能文件路径: {raw_path}')
        parts = rel.split('/')
        if (
            not rel
            or any(p in ('', '.', '..') or p.startswith('.') for p in parts)
            or ':' in rel
            or '\x00' in rel
        ):
            raise ValueError(f'非法技能文件路径: {raw_path}')
        if rel.lower() == 'skill.md':
            raise ValueError('附件路径不能为 SKILL.md')
        if rel in seen:
            raise ValueError(f'附件路径重复: {rel}')
        seen.add(rel)
        normalized.append((rel, content))
    return normalized


def _write_skill_files(skill_dir, files):
    """把文本文件写入技能目录；路径已由调用方校验，并再做一次真实路径兜底。"""
    if not files:
        return
    base = os.path.realpath(skill_dir)
    for rel, content in files:
        target = os.path.realpath(os.path.join(skill_dir, *rel.split('/')))
        if os.path.commonpath([base, target]) != base or target == base:
            raise ValueError(f'非法技能文件路径: {rel}')
        if os.path.isdir(target):
            raise ValueError(f'技能文件路径与目录冲突: {rel}')
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, 'w', encoding='utf-8', newline='\n') as f:
            f.write(content)


_TRUE_VALUES = {'true', '1', 'yes', 'on'}
_YAML_SAFE_SCALAR_RE = re.compile(r'^[^:#\n\r"\'\[\]\{\},&*!|>%@`]+$')


def _format_yaml_scalar(value):
    """把标量格式化为 front matter 可安全回读的值（必要时加引号）。"""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    text = str(value)
    if (
        text
        and text == text.strip()
        and _YAML_SAFE_SCALAR_RE.match(text)
        and text[0] not in '-?'
    ):
        return text
    return json.dumps(text, ensure_ascii=False)


def _format_yaml_list(items):
    return '[' + ', '.join(_format_yaml_scalar(item) for item in items) + ']'


def _validate_optional_text(value, field):
    if not isinstance(value, str):
        raise ValueError(f'{field} 必须是字符串')
    if '\n' in value or '\r' in value:
        raise ValueError(f'{field} 必须为单行文本（不能包含换行）')
    return value.strip()


def _validate_optional_list(value, field):
    if isinstance(value, str):
        return _normalize_str_list(value)
    if isinstance(value, (list, tuple)):
        if any(not isinstance(item, str) for item in value):
            raise ValueError(f'{field} 元素必须是字符串')
        return _normalize_str_list(value)
    raise ValueError(f'{field} 必须是字符串数组或逗号分隔字符串')


def _validate_optional_enabled(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUE_VALUES:
            return True
        if text in _DISABLED_VALUES:
            return False
    raise ValueError('enabled 必须是布尔值')


def _normalize_optional_skill_fields(
    when_to_use=None,
    enabled=None,
    author=None,
    maintainer=None,
    license=None,
    tags=None,
    category=None,
    allowed_tools=None,
):
    """校验并格式化可选 front matter 字段；None 表示不改动。"""
    fields = {}

    def put_scalar(key, value, field):
        if value is None:
            return
        text = _validate_optional_text(value, field)
        fields[key] = _format_yaml_scalar(text) if text else ''

    put_scalar('when_to_use', when_to_use, 'when_to_use')
    if enabled is not None:
        fields['enabled'] = 'true' if _validate_optional_enabled(enabled) else 'false'
    put_scalar('author', author, 'author')
    put_scalar('maintainer', maintainer, 'maintainer')
    put_scalar('license', license, 'license')
    if category is not None:
        text = _validate_optional_text(category, 'category')
        fields['category'] = _format_yaml_scalar(text) if text else ''
    if tags is not None:
        fields['tags'] = _format_yaml_list(_validate_optional_list(tags, 'tags'))
    if allowed_tools is not None:
        fields['allowed-tools'] = _format_yaml_list(
            _validate_optional_list(allowed_tools, 'allowed_tools')
        )
    return fields


_FIELD_ALIASES = {
    'when_to_use': ('whenToUse', 'when-to-use'),
    'allowed-tools': ('allowed_tools',),
}


def _compose_skill_content(
    name, description, body, base_content=None, version=None, fields=None
):
    """组合 SKILL.md，尽量保留原 front matter 的其他字段（如 enabled）。"""
    version = _normalize_skill_version(version)
    fields = {k: v for k, v in (fields or {}).items() if v is not None}
    if base_content is not None:
        match = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)', base_content, re.DOTALL)
        if match:
            lines = match.group(1).splitlines()

            def remove_key(key):
                nonlocal lines
                keys = (key,) + _FIELD_ALIASES.get(key, ())
                lines = [
                    line for line in lines
                    if not any(
                        not line[:1].isspace()
                        and re.match(rf'^{re.escape(k)}\s*:', line)
                        for k in keys
                    )
                ]

            def upsert(key, value):
                nonlocal lines
                if value is None:
                    return
                if value == '':
                    remove_key(key)
                    return
                for alias in _FIELD_ALIASES.get(key, ()):
                    remove_key(alias)
                for i, line in enumerate(lines):
                    if not line[:1].isspace() and re.match(rf'^{re.escape(key)}\s*:', line):
                        lines[i] = f'{key}: {value}'
                        return
                lines.append(f'{key}: {value}')

            upsert('name', name)
            upsert('description', description)
            upsert('version', version)
            for key, value in fields.items():
                upsert(key, value)
            return '---\n' + '\n'.join(lines) + '\n---\n' + (body or '')

    front = f'---\nname: {name}\n'
    if description is not None:
        front += f'description: {description}\n'
    front += f'version: {version}\n'
    for key, value in fields.items():
        if value != '':
            front += f'{key}: {value}\n'
    front += '---\n'
    return front + (body or '')


def create_skill(
    name,
    description,
    body,
    files=None,
    version=None,
    when_to_use=None,
    enabled=None,
    author=None,
    maintainer=None,
    license=None,
    tags=None,
    category=None,
    allowed_tools=None,
):
    """新增共享技能到 SKILLS_DIR/<name>/，可同时写入文本附件文件。"""
    _validate_skill_name(name)
    description = _validate_skill_description(description)
    body = _validate_skill_body(body)
    version = (
        _validate_skill_version(version)
        if version is not None
        else DEFAULT_SKILL_VERSION
    )
    fields = _normalize_optional_skill_fields(
        when_to_use=when_to_use,
        enabled=enabled,
        author=author,
        maintainer=maintainer,
        license=license,
        tags=tags,
        category=category,
        allowed_tools=allowed_tools,
    )
    parsed_files = _normalize_skill_files(files)

    if get_skill_entry(name) is not None:
        raise FileExistsError(f'技能已存在: {name}')
    skills_dir = _get_skills_dir()
    os.makedirs(skills_dir, exist_ok=True)
    target_dir = os.path.join(skills_dir, name)
    target_file = os.path.join(skills_dir, f'{name}.md')
    if os.path.exists(target_dir) or os.path.exists(target_file):
        raise FileExistsError(f'技能已存在: {name}')

    os.makedirs(target_dir, exist_ok=False)
    _write_skill_files(target_dir, [
        ('SKILL.md', _compose_skill_content(
            name, description, body, version=version, fields=fields
        )),
    ])
    _write_skill_files(target_dir, parsed_files)
    return {
        'name': name,
        'entry': name,
        'version': version,
        'path': target_dir,
        'files': list_skill_files(name) or ['SKILL.md'],
        'created': True,
    }


def update_skill(
    name,
    description=None,
    body=None,
    files=None,
    version=None,
    when_to_use=None,
    enabled=None,
    author=None,
    maintainer=None,
    license=None,
    tags=None,
    category=None,
    allowed_tools=None,
):
    """更新已有共享技能；不传的字段保持原值，未传 version 自动递增 patch。"""
    _validate_skill_name(name)
    optional_args = {
        'when_to_use': when_to_use,
        'enabled': enabled,
        'author': author,
        'maintainer': maintainer,
        'license': license,
        'tags': tags,
        'category': category,
        'allowed_tools': allowed_tools,
    }
    if (
        description is None
        and body is None
        and files is None
        and version is None
        and all(value is None for value in optional_args.values())
    ):
        raise ValueError('至少提供 description、body、version、files 或任一可选元数据字段')

    entry = get_skill_entry(name)
    if entry is None:
        raise FileNotFoundError(f'技能不存在: {name}')
    skill = load_skill(name)
    if skill is None:
        raise FileNotFoundError(f'技能不存在: {name}')

    new_description = (
        _validate_skill_description(description)
        if description is not None
        else skill.get('description', '')
    )
    if body is not None:
        body = _validate_skill_body(body)
    new_version = (
        _validate_skill_version(version)
        if version is not None
        else _bump_skill_version(skill.get('version'))
    )
    fields = _normalize_optional_skill_fields(**optional_args)
    parsed_files = _normalize_skill_files(files)
    if entry['kind'] == 'file' and parsed_files:
        raise ValueError('单文件技能不支持附件文件')

    content = _compose_skill_content(
        skill['name'],
        new_description,
        body if body is not None else skill.get('body', ''),
        base_content=skill['content'],
        version=new_version,
        fields=fields,
    )
    with open(entry['skill_file'], 'w', encoding='utf-8', newline='\n') as f:
        f.write(content)
    if entry['kind'] == 'dir' and parsed_files:
        _write_skill_files(entry['path'], parsed_files)

    return {
        'name': skill['name'],
        'entry': entry['entry'],
        'version': new_version,
        'path': entry['path'],
        'files': list_skill_files(skill['name']) or ['SKILL.md'],
        'updated': True,
    }


def save_skill_candidate(
    name,
    description,
    body,
    version=None,
    when_to_use=None,
    enabled=None,
    author=None,
    maintainer=None,
    license=None,
    tags=None,
    category=None,
    allowed_tools=None,
):
    """校验 name → 建 candidates/<name>/ → 写 SKILL.md → 返回路径。"""
    _validate_skill_name(name)
    version = (
        _validate_skill_version(version)
        if version is not None
        else DEFAULT_SKILL_VERSION
    )
    fields = _normalize_optional_skill_fields(
        when_to_use=when_to_use,
        enabled=enabled,
        author=author,
        maintainer=maintainer,
        license=license,
        tags=tags,
        category=category,
        allowed_tools=allowed_tools,
    )
    candidate_dir = os.path.join(_get_candidates_dir(), name)
    os.makedirs(candidate_dir, exist_ok=True)

    skill_file = os.path.join(candidate_dir, 'SKILL.md')
    content = _compose_skill_content(
        name, description, body, version=version, fields=fields
    )
    with open(skill_file, 'w', encoding='utf-8') as f:
        f.write(content)

    return skill_file


def list_skill_candidates():
    """扫描 candidates/*/SKILL.md，返回 [{'name','description','path'}]。"""
    candidates_dir = _get_candidates_dir()
    candidates = []
    if not os.path.isdir(candidates_dir):
        return candidates

    for entry in sorted(os.listdir(candidates_dir)):
        candidate_dir = os.path.join(candidates_dir, entry)
        skill_file = os.path.join(candidate_dir, 'SKILL.md')
        if not os.path.isfile(skill_file):
            continue

        try:
            with open(skill_file, 'r', encoding='utf-8') as f:
                content = f.read()
            meta, _ = _parse_front_matter(content)
            candidates.append({
                'name': meta.get('name', entry),
                'description': meta.get('description', ''),
                'path': candidate_dir,
            })
        except Exception:
            pass

    return candidates


def approve_skill_candidate(name):
    """candidates/<name>/ → SKILLS_DIR/<name>/；候选不存在或目标已存在返回 False。"""
    _validate_skill_name(name)
    src = os.path.join(_get_candidates_dir(), name)
    dst = os.path.join(_get_skills_dir(), name)

    if not os.path.isdir(src):
        return False
    if os.path.exists(dst):
        return False

    shutil.move(src, dst)
    return True


def reject_skill_candidate(name):
    """删除 candidates/<name>/ 整个目录；不存在返回 False。"""
    _validate_skill_name(name)
    src = os.path.join(_get_candidates_dir(), name)

    if not os.path.isdir(src):
        return False

    shutil.rmtree(src)
    return True
