"""SPA 托管（v1.7.0 R0.2）。

/app 与 /app/<path> → 返回前端构建产物 index.html（history fallback，不做 302）。
前端静态资源走 Flask 默认静态挂载 /static/dist/*（src/static/dist/，见 src/app.py
的 Flask(__name__) 默认 static_folder=src/static）。
"""
import os

from flask import Blueprint, send_from_directory

spa_bp = Blueprint('spa', __name__)

# src/modules/spa/routes.py → 上溯 3 级到 src/，再拼 static/dist
_DIST_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'static', 'dist'))


@spa_bp.route('/app')
@spa_bp.route('/app/<path:path>')
def spa_index(path=None):
    """SPA history fallback：任何 /app 子路径都回 index.html，交给前端路由处理。"""
    resp = send_from_directory(_DIST_DIR, 'index.html')
    # /app 不落在 /static/ 前缀上，_no_cache_static 钩子管不到，这里显式禁用缓存
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp
