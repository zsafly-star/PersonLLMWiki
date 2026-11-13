"""架构守卫测试（v1.8.0 D2）：域间 import 方向规则。

用 `ast` 静态扫描（不 import 被测模块，避免副作用），立三条规则：

- R1：`domains/knowledge/**` 禁止 import `modules.*`、`domains.<其它域>.*` 或 `app`；
  允许 stdlib/三方、`common.*`、`domains.knowledge.*`，以及壳层顶层
  `config` / `extensions`（`app` 会暴露全部蓝图与其它域，故禁止）。
- R2：`common/**` 禁止新增 `from modules.` / `import modules.`。现有 8 处
  （v1.8.0 D2 迁移后，15 处中 7 处已转走 `domains.knowledge.*`）必须在
  `ARCH_ALLOW_WHITELIST` 里逐行登记，且每处带 `# ARCH-ALLOW:` 注释。
- R3：负例自测——构造非法 import 源码，断言检查函数能报违规（防止写成永远通过）。
"""
import ast
import os

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_KNOWLEDGE_DIR = os.path.join(_REPO_ROOT, 'apps', 'plw', 'domains', 'knowledge')
_COMMON_DIR = os.path.join(_REPO_ROOT, 'apps', 'plw', 'common')

# R2 白名单：common/** 里现有（且已冻结）的 modules.* 反向依赖。
# 键 = (相对路径, 行号)，值 = 完整模块名。逐行登记（v1.8.0 D2 实测 8 处）。
ARCH_ALLOW_WHITELIST = {
    ('apps/plw/common/bootstrap.py', 171): 'modules.automation.models',
    ('apps/plw/common/bootstrap.py', 172): 'modules.weather.models',
    ('apps/plw/common/automation_runner.py', 25): 'modules.automation.models',
    ('apps/plw/common/scheduler.py', 203): 'modules.automation.models',
    ('apps/plw/common/scheduler.py', 244): 'modules.automation.models',
    ('apps/plw/common/scheduler.py', 269): 'modules.automation.models',
    ('apps/plw/common/mcp_client.py', 278): 'modules.mcp.registry',
    ('apps/plw/common/mcp_client.py', 334): 'modules.mcp.registry',
}


def _relpath(path):
    return os.path.relpath(path, _REPO_ROOT).replace(os.sep, '/')


def _iter_py_files(root):
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            if fn.endswith('.py'):
                yield os.path.join(dirpath, fn)


def _r1_violations_in_source(rel, source):
    """对单段源码执行 R1 规则，返回违规信息列表（`文件:行 → 非法 import: xxx`）。"""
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
            # knowledge 域允许依赖的壳层顶层：common / config / extensions / domains.knowledge；
            # 其余项目内顶层（modules、app、domains.<其它域>）一律禁止。
            illegal = top in ('modules', 'app')
            if top == 'domains' and (len(parts) < 2 or parts[1] != 'knowledge'):
                illegal = True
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


def test_r1_knowledge_no_cross_domain_imports():
    """R1：knowledge 域不得 import modules.* 或其他域。"""
    violations = []
    for path in _iter_py_files(_KNOWLEDGE_DIR):
        rel = _relpath(path)
        with open(path, encoding='utf-8') as f:
            source = f.read()
        violations.extend(_r1_violations_in_source(rel, source))
    assert violations == [], '\n'.join(violations)


def test_r2_common_no_new_reverse_dependencies():
    """R2：common/** 的 modules.* 反向依赖全部冻结且逐行登记。"""
    violations = []
    found = {}
    for path in _iter_py_files(_COMMON_DIR):
        rel = _relpath(path)
        with open(path, encoding='utf-8') as f:
            source = f.read()
        v, fnd = _r2_violations_in_source(rel, source)
        violations.extend(v)
        found.update(fnd)

    # 白名单条目必须仍然存在于代码中（防白名单漂移）
    for key, mod in ARCH_ALLOW_WHITELIST.items():
        if key not in found:
            violations.append(f'{key[0]}:{key[1]} → 白名单条目已失效: {mod}')

    assert violations == [], '\n'.join(violations)


def test_r3_negative_case_detects_illegal_import():
    """R3：负例自测——非法 import 必须被检查函数报出。"""
    rel = 'domains/knowledge/memory/routes.py'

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

    # 合法 import 不应被误报（防止守卫过度敏感）
    v_ok = _r1_violations_in_source(
        rel,
        'from domains.knowledge.memory import storage\n'
        'from common.paths import resolve_article_path\n'
        'from config import Config\n'
        'from extensions import db\n',
    )
    assert v_ok == [], f'合法 import 被误报: {v_ok}'
