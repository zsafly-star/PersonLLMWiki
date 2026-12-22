"""SPA 托管（v1.7.0 R0.2）。

/app 与 /app/<path> → 返回前端构建产物 index.html（history fallback，不做 302）。
前端静态资源走 Flask 默认静态挂载 /static/dist/*（apps/plw/static/dist/，见 apps/plw/app.py
的 Flask(__name__) 默认 static_folder=apps/plw/static）。
"""
import os

from flask import Blueprint, redirect, send_from_directory

from common.paths import app_dir

spa_bp = Blueprint('spa', __name__)

# app 代码目录按锚点上溯（app_dir 找 app.py+config.py），再拼 static/dist（v1.7.0 R5d）。
_DIST_DIR = os.path.normpath(os.path.join(app_dir(__file__), 'static', 'dist'))


@spa_bp.route('/shell')
def shell_redirect():
    """桌面壳兼容：desktop.pyw 的 webview 初始 URL 是 /shell，302 进 SPA（v2.1 agent 域裁撤后收编）。"""
    return redirect('/app', code=302)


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
