import os

from flask import Flask, request, redirect, url_for
from flask_cors import CORS
from config import Config, APP_NAME, APP_VERSION
from extensions import db
from domains.knowledge.folder import folder_bp
from domains.ops.plan import plan_bp
from domains.shell.settings import settings_bp
from domains.shell.agent import agent_bp
from domains.shell.shared import shared_bp
from domains.shell.traveler import traveler_bp
from domains.knowledge.article import article_bp
from domains.knowledge.memory import memory_bp
from domains.ops.picture import picture_bp
from domains.ops.todo import todo_bp
app = Flask(__name__)
app.config.from_object(Config)
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0  # 开发环境禁用静态文件缓存

@app.after_request
def _no_cache_static(response):
    """开发环境：静态文件禁用浏览器缓存"""
    if request.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response

from domains.knowledge.wiki import wiki_bp
from domains.shell.weather import weather_bp
from domains.tools.mcp import mcp_bp
from domains.tools.mcp.client_routes import mcp_client_bp
from domains.ops.automation import automation_bp
from domains.shell.spa import spa_bp

CORS(app)

db.init_app(app)

app.register_blueprint(article_bp)
app.register_blueprint(picture_bp)
app.register_blueprint(folder_bp)
app.register_blueprint(todo_bp)
app.register_blueprint(plan_bp)
app.register_blueprint(settings_bp)
app.register_blueprint(wiki_bp)
app.register_blueprint(weather_bp)
app.register_blueprint(mcp_bp)
app.register_blueprint(mcp_client_bp)
app.register_blueprint(automation_bp)
app.register_blueprint(agent_bp)
app.register_blueprint(shared_bp)
app.register_blueprint(memory_bp)
app.register_blueprint(traveler_bp)
app.register_blueprint(spa_bp)

@app.route('/')
def index():
    """浏览器访问 / 统一进入 SPA（v1.7.0 R5b）。"""
    return redirect('/app', code=302)


# v1.3.0 R2.5：原工作台页（modules 下的 home 模块）退役，302 到 /wiki 兼容外部书签。
@app.route('/home')
def legacy_home():
    return redirect('/app/wiki', code=302)


@app.route('/api')
def api_index():
    return {
        'name': APP_NAME,
        'version': APP_VERSION,
        'description': '个人知识管理系统',
        'api': '/api'
    }

with app.app_context():
    # 启动序列（播种/目录/建表/迁移/后台服务）外置到 common/bootstrap.py
    # （v1.3.0 R1.3）。加播种源/启动步骤改 bootstrap，不再改本文件。
    from common.bootstrap import run_startup
    run_startup(app)

if __name__ == '__main__':
    port = int(os.getenv('PORT', '5000'))
    debug = os.getenv('FLASK_DEBUG', '0') == '1'
    host = os.getenv('FLASK_HOST', '127.0.0.1')
    app.run(host=host, port=port, debug=debug, threaded=True)
