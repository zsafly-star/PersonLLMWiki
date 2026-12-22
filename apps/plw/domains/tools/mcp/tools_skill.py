"""MCP 技能工具：读取全局共享技能 + 生成技能候选（人工审批，LLM 不可自审批）。"""
import base64
import mimetypes
from urllib.parse import unquote

from .errors import INVALID_PARAMS, MCPError, RESOURCE_NOT_FOUND
from .tools_common import text_content, error_content

_SKILL_URI_PREFIX = 'skill://'

# 可选 front matter 元数据参数名（创建 / 更新 / 候选共用）
_SKILL_META_ARGS = (
    'when_to_use',
    'enabled',
    'author',
    'maintainer',
    'license',
    'tags',
    'category',
    'allowed_tools',
)


def _skill_meta_args(args: dict) -> dict:
    return {key: args.get(key) for key in _SKILL_META_ARGS if key in args}


def handle_list_skills(args: dict) -> dict:
    """列出全局共享技能（名称、描述、类型）。"""
    from common.skill_loader import list_skills

    skills = [
        {
            'name': s['name'],
            'description': s.get('description', ''),
            'version': s.get('version', '1.0.0'),
            'updated_at': s.get('updated_at', ''),
            'when_to_use': s.get('when_to_use', ''),
            'enabled': s.get('enabled', True),
            'author': s.get('author', ''),
            'maintainer': s.get('maintainer', ''),
            'license': s.get('license', ''),
            'category': s.get('category', ''),
            'tags': s.get('tags', []),
            'allowed_tools': s.get('allowed_tools', []),
            'kind': s.get('kind', 'dir'),
        }
        for s in list_skills()
    ]
    return text_content({'skills': skills})


def handle_get_skill(args: dict) -> dict:
    """按名称读取技能完整 SKILL.md 与随附文件列表。"""
    name = (args.get('name') or '').strip()
    if not name:
        raise MCPError(INVALID_PARAMS, 'name 为必填')

    from common.skill_loader import list_skill_files, load_skill

    skill = load_skill(name)
    if skill is None:
        return error_content(f'技能不存在: {name}')

    files = list_skill_files(skill['name']) or []
    return text_content({
        'name': skill['name'],
        'description': skill.get('description', ''),
        'version': skill.get('version', '1.0.0'),
        'updated_at': skill.get('updated_at', ''),
        'when_to_use': skill.get('when_to_use', ''),
        'enabled': skill.get('enabled', True),
        'author': skill.get('author', ''),
        'maintainer': skill.get('maintainer', ''),
        'license': skill.get('license', ''),
        'category': skill.get('category', ''),
        'tags': skill.get('tags', []),
        'allowed_tools': skill.get('allowed_tools', []),
        'kind': skill.get('kind', 'dir'),
        'files': files,
        'content': skill['content'],
    })


def list_skill_resources() -> list:
    """构造 MCP resources/list：每个技能文件一条 resource。"""
    from common.skill_loader import list_skills, list_skill_files

    resources = []
    for skill in list_skills():
        name = skill['name']
        files = list_skill_files(name) or ['SKILL.md']
        for rel in files:
            if rel == 'SKILL.md':
                resources.append({
                    'uri': f'{_SKILL_URI_PREFIX}{name}/SKILL.md',
                    'name': name,
                    'description': skill.get('description', ''),
                    'mimeType': 'text/markdown',
                })
            else:
                mime = mimetypes.guess_type(rel)[0] or 'application/octet-stream'
                resources.append({
                    'uri': f'{_SKILL_URI_PREFIX}{name}/{rel}',
                    'name': f'{name}/{rel}',
                    'description': f'{name} 技能随附文件',
                    'mimeType': mime,
                })
    return resources


def read_skill_resource(uri: str) -> dict:
    """处理 MCP resources/read，读取 skill://<name>/<rel_path>。"""
    from common.skill_loader import load_skill, read_skill_file

    if not isinstance(uri, str) or not uri.startswith(_SKILL_URI_PREFIX):
        raise MCPError(RESOURCE_NOT_FOUND, f'未知资源: {uri}')

    rest = uri[len(_SKILL_URI_PREFIX):].split('?', 1)[0].split('#', 1)[0]
    if '/' in rest:
        raw_name, rel = rest.split('/', 1)
    else:
        raw_name, rel = rest, 'SKILL.md'
    name = unquote(raw_name)
    rel = unquote(rel) or 'SKILL.md'
    if not name:
        raise MCPError(RESOURCE_NOT_FOUND, f'未知资源: {uri}')

    # 已停用技能对 MCP 资源通道隐藏（仍可通过 get_skill/update_skill 查看和重新启用）
    skill = load_skill(name)
    if skill is None or not skill.get('enabled', True):
        raise MCPError(RESOURCE_NOT_FOUND, f'未知资源: {uri}')

    try:
        data = read_skill_file(name, rel)
    except FileNotFoundError as e:
        raise MCPError(RESOURCE_NOT_FOUND, str(e))
    except ValueError as e:
        raise MCPError(INVALID_PARAMS, str(e))

    content = {'uri': uri, 'mimeType': data['mime_type']}
    if data['is_text']:
        content['text'] = data['text']
    else:
        content['blob'] = base64.b64encode(data['data']).decode('ascii')
    return {'contents': [content]}


def handle_suggest_skill(args: dict) -> dict:
    """生成技能候选草案。{name, description, body} 均必填。"""
    name = args.get('name')
    description = args.get('description')
    body = args.get('body')

    if not name or not description or not body:
        raise MCPError(INVALID_PARAMS, 'name、description、body 均为必填')

    if '\n' in description or '\r' in description:
        raise MCPError(INVALID_PARAMS, 'description 必须为单行文本（不能包含换行）')

    from common.skill_loader import save_skill_candidate

    try:
        path = save_skill_candidate(
            name, description, body, version=args.get('version'), **_skill_meta_args(args)
        )
    except ValueError as e:
        raise MCPError(INVALID_PARAMS, str(e))

    return text_content({'name': name, 'path': path, 'status': 'candidate'})


def handle_create_skill(args: dict) -> dict:
    """新增全局共享技能（写入正式技能目录，立即生效）。"""
    name = (args.get('name') or '').strip()
    description = args.get('description')
    body = args.get('body')
    files = args.get('files')
    version = args.get('version')

    if not name or not description or not body:
        raise MCPError(INVALID_PARAMS, 'name、description、body 均为必填')

    from common.skill_loader import create_skill

    try:
        result = create_skill(
            name, description, body, files=files, version=version,
            **_skill_meta_args(args)
        )
    except FileExistsError as e:
        return error_content(str(e))
    except ValueError as e:
        raise MCPError(INVALID_PARAMS, str(e))

    return text_content(result)


def handle_update_skill(args: dict) -> dict:
    """更新已有全局共享技能（保留未修改字段与 front matter 其他字段）。"""
    name = (args.get('name') or '').strip()
    if not name:
        raise MCPError(INVALID_PARAMS, 'name 为必填')

    description = args.get('description')
    body = args.get('body')
    files = args.get('files')
    version = args.get('version')
    meta_args = _skill_meta_args(args)
    if (
        description is None
        and body is None
        and files is None
        and version is None
        and not meta_args
    ):
        raise MCPError(
            INVALID_PARAMS,
            '至少提供 description、body、version、files 或任一可选元数据字段',
        )

    from common.skill_loader import update_skill

    try:
        result = update_skill(
            name, description=description, body=body, files=files, version=version,
            **meta_args
        )
    except FileNotFoundError:
        return error_content(f'技能不存在: {name}')
    except ValueError as e:
        raise MCPError(INVALID_PARAMS, str(e))

    return text_content(result)
