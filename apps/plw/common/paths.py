"""仓库根 / app 代码目录的锚点定位（v1.7.0 R5d）。

取代"按固定层数 os.path.dirname 连写"的旧写法：后端目录改名（原目录移到 apps/plw）后，
固定层数会静默指错地方。这里改成按标记文件向上查找，两个锚点各司其职：
- repo_root(start)：向上找含 VERSION 的目录 → 仓库根（PersonLLMWiki/）
- app_dir(start)：向上找同时含 app.py 与 config.py 的目录 → app 代码目录（apps/plw/）
"""
import os


def repo_root(start):
    """从 start 向上找含 VERSION 的目录，作为仓库根。"""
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
