"""架构守卫测试（v1.8.1 E1）：域间 import 方向规则。

用 `ast` 静态扫描（不 import 被测模块，避免副作用），立规则：

- R1：`domains/**`（所有域）禁止 import `modules.*`、`domains.<其它域>.*` 或 `app`；
  允许 stdlib/三方、`common.*`、`domains.<自身域>.*`，以及壳层顶层
  `config` / `extensions`（`app` 会暴露全部蓝图与其它域，故禁止）。
  自身域按文件路径推导（`domains/<域>/…` → `<域>`），不写死具体域名。
  例外（v1.8.1 E1）：`tools` 域是对外工具门面（§5.1「跨域只读知识库」），
  允许 tools → 其他域；其他域 → tools 仍禁止（单向）。
- R2：`common/**` 禁止新增 `from modules.` / `import modules.`。v1.8.1 E1 起
  `modules/` 已归域删除，`modules.*` 反向依赖应归零，`ARCH_ALLOW_WHITELIST`
  置空（若出现即为回潮）。
- R2b：`common/**` 禁止 `from domains.<域>.` / `import domains.<域>.`（knowledge 域
  除外——`common → domains.knowledge` 属 D2 已定稿，不设守卫）。现有 8 处
  orchestrator 例外（`bootstrap:171/172` + `scheduler:203/208/244/269` +
  `mcp_client:278/334`）必须在 `DOMAINS_ORCHESTRATOR_WHITELIST` 逐行登记，
  且每处带 `# ARCH-ALLOW: orchestrator` 注释。
- R3：负例自测——构造非法 import 源码，断言检查函数能报违规（防止写成永远通过）。
- R4：`apps/plw/modules/` 目录必须不存在（防回潮）。
"""
import ast
import os

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DOMAINS_DIR = os.path.join(_REPO_ROOT, 'apps', 'plw', 'domains')
_COMMON_DIR = os.path.join(_REPO_ROOT, 'apps', 'plw', 'common')
_MODULES_DIR = os.path.join(_REPO_ROOT, 'apps', 'plw', 'modules')

# R1 门面域（v1.8.1 E1）：这些域允许 import 其他域（tools 是对外工具门面）。
_FACADE_DOMAINS = {'tools'}

# R2 白名单：common/** 里 modules.* 反向依赖。v1.8.1 E1 起 modules/ 归域删除，
# 应归零；若出现 modules.* 反向依赖即为回潮（不登记任何条目）。
ARCH_ALLOW_WHITELIST = {}

# R2b 白名单：common/** 里已裁定的 orchestrator 例外（common → domains.<非 knowledge 域>）。
# 键 = (相对路径, 行号)，值 = 完整模块名。逐行登记（v1.8.1 E1 实测 8 处）。
DOMAINS_ORCHESTRATOR_WHITELIST = {
    ('apps/plw/common/bootstrap.py', 171): 'domains.ops.automation.models',
    ('apps/plw/common/bootstrap.py', 172): 'domains.shell.weather.models',
    ('apps/plw/common/scheduler.py', 203): 'domains.ops.automation.models',
    ('apps/plw/common/scheduler.py', 208): 'domains.ops.automation.runner',
    ('apps/plw/common/scheduler.py', 244): 'domains.ops.automation.models',
    ('apps/plw/common/scheduler.py', 269): 'domains.ops.automation.models',
    ('apps/plw/common/mcp_client.py', 278): 'domains.tools.mcp.registry',
    ('apps/plw/common/mcp_client.py', 334): 'domains.tools.mcp.registry',
}

# R2b 未设守卫的域：common → domains.knowledge 属 D2 已定稿，本批不设守卫。
_R2B_UNGUARDED_DOMAINS = {'knowledge'}


def _relpath(path):
    return os.path.relpath(path, _REPO_ROOT).replace(os.sep, '/')


def _own_domain(rel):
    """从相对路径推导自身域：`…/domains/<域>/…` → `<域>`；无法推导返回 None。"""
    parts = rel.split('/')
    if 'domains' in parts:
        idx = parts.index('domains')
        if idx + 1 < len(parts):
            return parts[idx + 1]
    return None


def _iter_py_files(root):
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            if fn.endswith('.py'):
                yield os.path.join(dirpath, fn)


def _r1_violations_in_source(rel, source):
    """对单段源码执行 R1 规则，返回违规信息列表（`文件:行 → 非法 import: xxx`）。"""
    own = _own_domain(rel)
    violations = []
    tree = ast.parse(source, filename=rel)
    for node in ast.walk(tree):
        refs = []
        if isinstance(node, ast.ImportFrom):
            # 相对导入（level > 0）是包内导入，不检查
            if node.level == 0 and node.module:
                refs.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                refs.append((node.lineno, alias.name))

        for lineno, mod in refs:
            parts = mod.split('.')
            top = parts[0]
            # 各域允许依赖的壳层顶层：common / config / extensions / domains.<自身域>；
            # 其余项目内顶层（modules、app、domains.<其它域>）一律禁止。
            illegal = top in ('modules', 'app')
            if top == 'domains' and (len(parts) < 2 or parts[1] != own):
                # tools 是对外门面（v1.8.1 E1），允许跨域；其余域仍禁止。
                illegal = own not in _FACADE_DOMAINS
            if illegal:
                violations.append(f'{rel}:{lineno} → 非法 import: {mod}')
    return violations


def _r2_violations_in_source(rel, source):
    """对单段源码执行 R2 规则，返回 (违规列表, 命中的白名单键->模块)。"""
    lines = source.splitlines()
    tree = ast.parse(source, filename=rel)
    violations = []
    found = {}
    for node in ast.walk(tree):
        refs = []
        if isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module and (
                node.module == 'modules' or node.module.startswith('modules.')
            ):
                refs.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'modules' or alias.name.startswith('modules.'):
                    refs.append((node.lineno, alias.name))

        for lineno, mod in refs:
            line = lines[lineno - 1] if lineno - 1 < len(lines) else ''
            if '# ARCH-ALLOW:' not in line:
                violations.append(
                    f'{rel}:{lineno} → 非法 import: {mod}（缺 # ARCH-ALLOW 注释）'
                )
            key = (rel, lineno)
            if key not in ARCH_ALLOW_WHITELIST:
                violations.append(
                    f'{rel}:{lineno} → 非法 import: {mod}（未在白名单登记）'
                )
            elif ARCH_ALLOW_WHITELIST[key] != mod:
                violations.append(
                    f'{rel}:{lineno} → 非法 import: {mod}（白名单模块不匹配）'
                )
            found[key] = mod
    return violations, found


def _r2b_violations_in_source(rel, source):
    """对单段源码执行 R2b 规则（common → domains.<非 knowledge 域>），
    返回 (违规列表, 命中键->模块)。"""
    lines = source.splitlines()
    tree = ast.parse(source, filename=rel)
    violations = []
    found = {}
    for node in ast.walk(tree):
        refs = []
        if isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                parts = node.module.split('.')
                if (parts[0] == 'domains' and len(parts) >= 2
                        and parts[1] not in _R2B_UNGUARDED_DOMAINS):
                    refs.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split('.')
                if (parts[0] == 'domains' and len(parts) >= 2
                        and parts[1] not in _R2B_UNGUARDED_DOMAINS):
                    refs.append((node.lineno, alias.name))

        for lineno, mod in refs:
            line = lines[lineno - 1] if lineno - 1 < len(lines) else ''
            if '# ARCH-ALLOW: orchestrator' not in line:
                violations.append(
                    f'{rel}:{lineno} → 非法 import: {mod}（缺 # ARCH-ALLOW: orchestrator 例外）'
                )
            key = (rel, lineno)
            if key not in DOMAINS_ORCHESTRATOR_WHITELIST:
                violations.append(
                    f'{rel}:{lineno} → 非法 import: {mod}（未在 orchestrator 白名单登记）'
                )
            elif DOMAINS_ORCHESTRATOR_WHITELIST[key] != mod:
                violations.append(
                    f'{rel}:{lineno} → 非法 import: {mod}（orchestrator 白名单模块不匹配）'
                )
            found[key] = mod
    return violations, found


def test_r1_domains_no_cross_domain_imports():
    """R1：所有域不得 import modules.* 或其他域（tools 门面域除外）。"""
    violations = []
    for path in _iter_py_files(_DOMAINS_DIR):
        rel = _relpath(path)
        with open(path, encoding='utf-8') as f:
            source = f.read()
        violations.extend(_r1_violations_in_source(rel, source))
    assert violations == [], '\n'.join(violations)


def test_r2_common_no_new_reverse_dependencies():
    """R2：common/** 的 modules.* 反向依赖归零（v1.8.1 E1 起 modules/ 已删除）。"""
    violations = []
    found = {}
    for path in _iter_py_files(_COMMON_DIR):
        rel = _relpath(path)
        with open(path, encoding='utf-8') as f:
            source = f.read()
        v, fnd = _r2_violations_in_source(rel, source)
        violations.extend(v)
        found.update(fnd)

    # 白名单条目必须仍然存在于代码中（防白名单漂移）；E1 起应为空。
    for key, mod in ARCH_ALLOW_WHITELIST.items():
        if key not in found:
            violations.append(f'{key[0]}:{key[1]} → 白名单条目已失效: {mod}')

    assert violations == [], '\n'.join(violations)


def test_r2b_common_no_new_domains_dependencies():
    """R2b：common/** 的 domains.<非 knowledge 域> 依赖全为 orchestrator 例外且逐行登记。"""
    violations = []
    found = {}
    for path in _iter_py_files(_COMMON_DIR):
        rel = _relpath(path)
        with open(path, encoding='utf-8') as f:
            source = f.read()
        v, fnd = _r2b_violations_in_source(rel, source)
        violations.extend(v)
        found.update(fnd)

    # orchestrator 白名单条目必须仍然存在于代码中（防白名单漂移）
    for key, mod in DOMAINS_ORCHESTRATOR_WHITELIST.items():
        if key not in found:
            violations.append(f'{key[0]}:{key[1]} → orchestrator 白名单条目已失效: {mod}')

    assert violations == [], '\n'.join(violations)


def test_r3_negative_case_detects_illegal_import():
    """R3：负例自测——非法 import 必须被检查函数报出。"""
    rel = 'apps/plw/domains/knowledge/memory/routes.py'

    v_modules = _r1_violations_in_source(
        rel, 'from modules.mcp.security import resolve_article_path\n'
    )
    assert v_modules, '守卫应当报出 modules.* 违规'
    assert 'modules.mcp' in v_modules[0]

    v_other_domain = _r1_violations_in_source(
        rel, 'import domains.ops.todo\n'
    )
    assert v_other_domain, '守卫应当报出 domains.<其它域> 违规'
    assert 'domains.ops' in v_other_domain[0]

    v_app = _r1_violations_in_source(
        rel, 'from app import app\n'
    )
    assert v_app, '守卫应当报出 app 违规'
    assert 'app' in v_app[0]

    # ops 域同样受 R1 管辖：import modules.* 或 knowledge 域均报错
    ops_rel = 'apps/plw/domains/ops/todo/routes.py'

    v_ops_modules = _r1_violations_in_source(
        ops_rel, 'from modules.todo import x\n'
    )
    assert v_ops_modules, '守卫应当报出 ops 域的 modules.* 违规'
    assert 'modules.todo' in v_ops_modules[0]

    v_ops_knowledge = _r1_violations_in_source(
        ops_rel, 'import domains.knowledge.wiki\n'
    )
    assert v_ops_knowledge, '守卫应当报出 ops 域的 knowledge 跨域违规'
    assert 'domains.knowledge' in v_ops_knowledge[0]

    # 合法 import 不应被误报（防止守卫过度敏感）
    v_ok = _r1_violations_in_source(
        rel,
        'from domains.knowledge.memory import storage\n'
        'from common.paths import resolve_article_path\n'
        'from config import Config\n'
        'from extensions import db\n',
    )
    assert v_ok == [], f'合法 import 被误报: {v_ok}'

    # ops 域内互引不应被误报
    v_ok_ops = _r1_violations_in_source(
        ops_rel,
        'from domains.ops.todo.models import TodoItem\n'
        'from common.response import success_response\n',
    )
    assert v_ok_ops == [], f'ops 域内合法 import 被误报: {v_ok_ops}'


def test_r3_tools_facade_exception():
    """R3 补充：tools 门面域可跨域读/写，其他域不得反向依赖 tools。"""
    tools_rel = 'apps/plw/domains/tools/mcp/tools_read.py'

    # tools → knowledge / ops 允许（门面例外）
    v_ok_tools = _r1_violations_in_source(
        tools_rel,
        'from domains.knowledge.wiki.models import WikiPage\n'
        'from domains.ops.todo.models import TodoItem\n'
        'from domains.tools.mcp.registry import register_tool\n',
    )
    assert v_ok_tools == [], f'tools 门面跨域合法 import 被误报: {v_ok_tools}'

    # tools → app 仍禁止（门面只放宽跨域，不放宽 app）
    v_tools_app = _r1_violations_in_source(tools_rel, 'from app import app\n')
    assert v_tools_app, 'tools 域 import app 应报违规'
    assert 'app' in v_tools_app[0]

    # 其他域 → tools 仍禁止（门面是单向的）
    v_knowledge_tools = _r1_violations_in_source(
        'apps/plw/domains/knowledge/wiki/routes.py',
        'import domains.tools.mcp\n',
    )
    assert v_knowledge_tools, 'knowledge 域反向依赖 tools 应报违规'
    assert 'domains.tools' in v_knowledge_tools[0]


def test_r3_r2b_matches_shell_and_tools():
    """R3 补充：R2b 扩范围后，common 里 domains.shell / domains.tools 也会被扫到。"""
    common_rel = 'apps/plw/common/some_module.py'

    v_shell = _r2b_violations_in_source(
        common_rel, 'from domains.shell.weather.models import WeatherConfig\n'
    )[0]
    assert v_shell, 'R2b 应报出 common → domains.shell 违规'
    assert 'domains.shell' in v_shell[0]

    v_tools = _r2b_violations_in_source(
        common_rel, 'from domains.tools.mcp.registry import list_tools\n'
    )[0]
    assert v_tools, 'R2b 应报出 common → domains.tools 违规'
    assert 'domains.tools' in v_tools[0]

    # knowledge 仍不设守卫（D2 已定稿）
    v_knowledge = _r2b_violations_in_source(
        common_rel, 'from domains.knowledge.wiki.models import WikiPage\n'
    )[0]
    assert v_knowledge == [], f'common → domains.knowledge 应不设守卫，却报出: {v_knowledge}'


def test_r4_modules_directory_must_not_exist():
    """R4：apps/plw/modules/ 必须不存在（v1.8.1 E1 起归域删除，防回潮）。"""
    assert not os.path.exists(_MODULES_DIR), (
        f'apps/plw/modules/ 不应存在（v1.8.1 E1 已归域删除），但检测到: {_MODULES_DIR}'
    )
