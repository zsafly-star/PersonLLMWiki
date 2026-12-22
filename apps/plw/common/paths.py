"""仓库根 / app 代码目录的锚点定位（v1.7.0 R5d）。

取代"按固定层数 os.path.dirname 连写"的旧写法：后端目录改名（原目录移到 apps/plw）后，
固定层数会静默指错地方。这里改成按标记文件向上查找，两个锚点各司其职：
- repo_root(start)：向上找含 VERSION 的目录 → 仓库根（PersonLLMWiki/）
- app_dir(start)：向上找同时含 app.py 与 config.py 的目录 → app 代码目录（apps/plw/）

v1.8.0 D2 追加：`resolve_article_path` 等纯路径安全工具（无业务语义），
自 domains/tools/mcp/security.py 抽取，供 mcp / knowledge 等域共用；本模块不 import 任何
`domains.*`（分层正确性）。
"""
import os
import sys

from flask import current_app


def repo_root(start):
    """从 start 向上找含 VERSION 的目录，作为仓库根。"""
    if getattr(sys, 'frozen', False):
        # frozen 态 VERSION 不进包（desktop.spec），仓库根 = _MEIPASS 上一级，
        # 与 config.py 的 _PROJECT_ROOT 定义一致。
        return os.path.dirname(sys._MEIPASS)
    cur = os.path.abspath(start)
    if os.path.isfile(cur):
        cur = os.path.dirname(cur)
    while True:
        if os.path.isfile(os.path.join(cur, 'VERSION')):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            raise RuntimeError('找不到仓库根（缺 VERSION 标记）')
        cur = parent


def app_dir(start):
    """从 start 向上找同时含 app.py 与 config.py 的目录，作为 app 代码目录。"""
    if getattr(sys, 'frozen', False):
        # frozen 态 app.py/config.py 在 PYZ 里（非磁盘文件，找不到标记），
        # 而 domains/static/templates 等包内数据都在 _MEIPASS 下，app 代码目录即 _MEIPASS。
        return sys._MEIPASS
    cur = os.path.abspath(start)
    if os.path.isfile(cur):
        cur = os.path.dirname(cur)
    while True:
        if os.path.isfile(os.path.join(cur, 'app.py')) and \
                os.path.isfile(os.path.join(cur, 'config.py')):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            raise RuntimeError('找不到 app 代码目录（缺 app.py + config.py 标记）')
        cur = parent


def _get_article_root() -> str:
    """获取 article 根目录的绝对路径。

    优先从 Flask config 读，兼容直接 import config 的场景。
    """
    try:
        root = current_app.config.get('ARTICLE_PATH')
    except RuntimeError:
        # 无 app context 时回退到 Config
        from config import Config
        root = Config.ARTICLE_PATH
    return os.path.abspath(root)


def resolve_article_path(rel_path: str) -> str:
    """把相对路径解析为 article 根目录内的绝对路径。

    校验：
    1. 非空
    2. 规范化后必须仍在 article 根目录内（commonpath 校验）

    Args:
        rel_path: 相对于 article 根目录的路径，例如 '工作/会议.md'

    Returns:
        解析后的绝对路径

    Raises:
        ValueError: 路径越界或非法
    """
    if not rel_path or not isinstance(rel_path, str):
        raise ValueError('path 不能为空')

    article_root = _get_article_root()

    # 把 Windows/Unix 分隔符都规范化
    normalized_rel = rel_path.replace('\\', os.sep).replace('/', os.sep)
    candidate = os.path.normpath(os.path.join(article_root, normalized_rel))
    candidate_abs = os.path.abspath(candidate)

    # commonpath 校验：解析后的路径必须仍在 article_root 内
    try:
        common = os.path.commonpath([article_root, candidate_abs])
    except ValueError:
        # 跨盘符（Windows）或不同根（Unix）→ commonpath 抛 ValueError
        raise ValueError('路径越界')

    if common != article_root:
        raise ValueError('路径越界')

    return candidate_abs
