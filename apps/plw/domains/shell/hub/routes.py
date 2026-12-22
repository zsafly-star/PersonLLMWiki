"""能力清单（只读）：Skill 与 MCP 列表。

清单数据源全部在本机文件系统上：

- **Skill**：全局共享技能目录 `Config.SKILLS_DIR`（`resource/shared/skills`）
  + 随包 `seed/skills`（未安装）。支持从链接下载导入到共享目录。
- **MCP**：PLW 进程内已连接的内置 MCP（`common.builtin_mcp_manager`）
  + 随包 `seed/mcp/*/service.json`（未安装）。
"""
import json
import os
import re
from datetime import datetime, timezone

from flask import Blueprint, request

from common.response import error_response, success_response
from common.skill_import import SkillImportError, import_skill_from_url
from config import Config

hub_bp = Blueprint('hub', __name__)

# ── 路径 ───────────────────────────────────────────────

_HERE = os.path.dirname(os.path.abspath(__file__))
# apps/plw/domains/shell/hub -> apps/plw -> apps -> 仓库根
_REPO_ROOT = os.path.abspath(os.path.join(_HERE, '..', '..', '..', '..', '..'))
_SEED_SKILLS = os.path.join(_REPO_ROOT, 'seed', 'skills')
_SEED_MCP = os.path.join(_REPO_ROOT, 'seed', 'mcp')


def _skill_roots():
    return [
        (Config.SKILLS_DIR, '全局共享技能', True),
        (_SEED_SKILLS, '随包 seed', False),
    ]


# ── Skill ──────────────────────────────────────────────


def _parse_frontmatter(text):
    """解析 SKILL.md 顶部 `---` 包起来的 YAML；失败返回 {}。"""
    if not text.startswith('---'):
        return {}
    end = text.find('\n---', 3)
    if end < 0:
        return {}
    block = text[3:end].strip()
    try:
        import yaml  # 延迟导入：没装 pyyaml 也不致命

        data = yaml.safe_load(block)
        return data if isinstance(data, dict) else {}
    except Exception:
        # 兜底：复用 skill_loader 的 front matter 解析（支持列表字段）
        try:
            from common.skill_loader import parse_skill_front_matter
            return parse_skill_front_matter(text)
        except Exception:
            out = {}
            for key in (
                'name', 'description', 'version', 'whenToUse', 'when_to_use',
                'enabled', 'author', 'maintainer', 'license', 'category',
                'tags', 'allowed-tools', 'allowed_tools',
            ):
                m = re.search(r'^%s:\s*(.+)$' % re.escape(key), block, re.MULTILINE)
                if m:
                    out[key] = m.group(1).strip().strip('"\'')
            return out


def _read_skill(path):
    """path 是 `<name>/SKILL.md` 或 `<name>.md`。"""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            text = f.read(4000)
    except OSError:
        return None
    meta = _parse_frontmatter(text)
    try:
        from common.skill_loader import parse_skill_meta
        parsed = parse_skill_meta(meta)
    except Exception:
        parsed = {
            'name': str(meta.get('name') or ''),
            'description': str(meta.get('description') or ''),
            'version': str(meta.get('version') or '1.0.0').strip() or '1.0.0',
            'when_to_use': str(meta.get('whenToUse') or meta.get('when_to_use') or ''),
            'enabled': str(meta.get('enabled', 'true')).strip().lower()
            not in ('false', '0', 'no', 'off'),
            'author': str(meta.get('author') or meta.get('maintainer') or ''),
            'maintainer': str(meta.get('maintainer') or meta.get('author') or ''),
            'license': str(meta.get('license') or ''),
            'category': str(meta.get('category') or ''),
            'tags': [],
            'allowed_tools': [],
        }
    base = os.path.basename(os.path.dirname(path)) if os.path.basename(path) == 'SKILL.md' \
        else os.path.basename(path)[:-3]
    try:
        updated_at = datetime.fromtimestamp(
            os.path.getmtime(path), tz=timezone.utc
        ).isoformat(timespec='seconds')
    except OSError:
        updated_at = ''
    return {
        'name': parsed.get('name') or base,
        'description': parsed.get('description') or '',
        'version': parsed.get('version') or '1.0.0',
        'updated_at': updated_at,
        'when_to_use': parsed.get('when_to_use') or '',
        'enabled': parsed.get('enabled', True),
        'author': parsed.get('author') or '',
        'maintainer': parsed.get('maintainer') or '',
        'license': parsed.get('license') or '',
        'category': parsed.get('category') or '',
        'tags': parsed.get('tags') or [],
        'allowed_tools': parsed.get('allowed_tools') or [],
        'path': path,
    }


def _scan_skills():
    found = {}
    for root, label, installed in _skill_roots():
        if not os.path.isdir(root):
            continue
        try:
            entries = os.listdir(root)
        except OSError:
            continue
        for entry in entries:
            full = os.path.join(root, entry)
            skill_file = None
            if os.path.isdir(full):
                cand = os.path.join(full, 'SKILL.md')
                if os.path.isfile(cand):
                    skill_file = cand
            elif entry.endswith('.md') and os.path.isfile(full):
                skill_file = full
            if not skill_file:
                continue
            info = _read_skill(skill_file)
            if not info:
                continue
            key = info['name']
            item = {
                'name': key,
                'description': info['description'],
                'version': info['version'],
                'updated_at': info['updated_at'],
                'when_to_use': info['when_to_use'],
                'enabled': info['enabled'],
                'author': info['author'],
                'maintainer': info['maintainer'],
                'license': info['license'],
                'category': info['category'],
                'tags': info['tags'],
                'allowed_tools': info['allowed_tools'],
                'path': info['path'],
                'root': root,
                'root_label': label,
                'installed': installed,
            }
            # 先扫到的（已安装根）优先，随包只用于补"未安装"
            if key not in found or (installed and not found[key]['installed']):
                found[key] = item
    items = sorted(found.values(), key=lambda x: (not x['installed'], x['name'].lower()))
    return items


@hub_bp.route('/api/hub/skills', methods=['GET'])
def list_skills():
    items = _scan_skills()
    return success_response({
        'items': items,
        'installed': sum(1 for i in items if i['installed']),
        'available': sum(1 for i in items if not i['installed']),
        'roots': [
            {'path': p, 'label': label, 'installed': installed}
            for p, label, installed in _skill_roots()
        ],
    })


@hub_bp.route('/api/hub/skills/import', methods=['POST'])
def import_skill():
    data = request.get_json(silent=True) or {}
    url = data.get('url')
    if not isinstance(url, str) or not url.strip():
        return error_response('请输入技能链接', 400)
    try:
        result = import_skill_from_url(url)
    except FileExistsError as exc:
        return error_response(str(exc), 409)
    except SkillImportError as exc:
        return error_response(str(exc), 400)
    return success_response(result, '技能导入成功')


# ── MCP ────────────────────────────────────────────────


def _seed_servers():
    """随包 `seed/mcp/*/service.json` 描述的 MCP 服务（展示为未安装）。"""
    if not os.path.isdir(_SEED_MCP):
        return []
    out = []
    for entry in sorted(os.listdir(_SEED_MCP)):
        svc_file = os.path.join(_SEED_MCP, entry, 'service.json')
        if not os.path.isfile(svc_file):
            continue
        try:
            with open(svc_file, 'r', encoding='utf-8') as f:
                s = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(s, dict):
            continue
        out.append({
            'name': s.get('name') or entry,
            'transport': s.get('type') or 'embedded',
            'endpoint': s.get('url') or '',
            'source': '随包 seed',
            'tools': None,
            'tool_names': [],
            'note': s.get('description') or '',
            'installed': False,
        })
    return out


def _plw_bus_servers():
    """PLW 自己进程内已经连上的 MCP（pdf-mcp / personllmwiki 等内置 + 自定义）。"""
    try:
        from common.builtin_mcp_manager import get_status
    except Exception:
        return []
    try:
        statuses = get_status() or {}
    except Exception:
        return []
    out = []
    for name, st in statuses.items():
        if not isinstance(st, dict):
            continue
        tool_names = [n for n in (st.get('tool_names') or []) if isinstance(n, str)]
        out.append({
            'name': name,
            'transport': st.get('type') or 'embedded',
            'endpoint': st.get('url') or '',
            'source': 'PLW 内置',
            'tools': st.get('tool_count') if st.get('tool_count') is not None else (len(tool_names) or None),
            'tool_names': tool_names,
            'note': '随 PLW 启动' if st.get('running') else '未运行',
            'installed': bool(st.get('running')),
        })
    return out


@hub_bp.route('/api/hub/mcp-servers', methods=['GET'])
def list_mcp_servers():
    items = []
    seen = set()

    for item in _plw_bus_servers():
        if item['name'] in seen:
            continue
        seen.add(item['name'])
        items.append(item)

    for item in _seed_servers():
        if item['name'] in seen:
            continue
        seen.add(item['name'])
        items.append(item)

    items.sort(key=lambda x: (not x['installed'], x['name'].lower()))
    return success_response({
        'items': items,
        'installed': sum(1 for i in items if i['installed']),
        'available': sum(1 for i in items if not i['installed']),
    })
