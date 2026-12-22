"""页面层测试 fixtures（v1.3.0 R1.5 新增；v2.1 裁撤 todo/plan/automation/agent 蓝图）。

app_full：注册全量 blueprint（与 apps/plw/app.py 同序），Config 路径全部指向
tmp_path，模板/静态目录指向仓库内的 apps/plw/templates 与 apps/plw/static。
本版覆盖：路由可达、/home 处置、/ 仍 302 到 /app、侧栏分治（A3）。
"""
import os

import pytest

_SRC_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'apps', 'plw')


@pytest.fixture
def app_full(tmp_path, monkeypatch):
    """全量 blueprint 的隔离 Flask app。"""
    from flask import Flask
    from extensions import db as _db
    from config import Config
    from domains.knowledge.folder.models import Folder  # noqa: F401  # 建表：article.folder_id 外键
    from domains.shell.settings import settings_bp
    from domains.shell.shared import shared_bp
    from domains.shell.spa import spa_bp
    from domains.knowledge.article import article_bp
    from domains.knowledge.artifact import artifact_bp
    from domains.knowledge.artifact.plugins import plugin_bp
    from domains.knowledge.memory import memory_bp
    from domains.knowledge.wiki import wiki_bp
    from domains.ops.picture import picture_bp
    from domains.tools.mcp import mcp_bp
    from domains.shell.hub import hub_bp

    resource_dir = tmp_path / 'resource'
    resource_dir.mkdir()
    article_dir = resource_dir / 'article'
    article_dir.mkdir()
    wiki_dir = resource_dir / 'wiki'
    wiki_dir.mkdir()
    (wiki_dir / 'concepts').mkdir()
    instance_dir = resource_dir / 'instance'
    instance_dir.mkdir()

    resource_path = str(resource_dir)
    monkeypatch.setattr(Config, 'RESOURCE_BASE_PATH', resource_path)
    monkeypatch.setattr(Config, 'ARTICLE_PATH', str(article_dir))
    monkeypatch.setattr(Config, 'WIKI_PATH', str(wiki_dir))
    monkeypatch.setattr(Config, 'INSTANCE_PATH', str(instance_dir))
    monkeypatch.setattr(Config, 'IMAGE_PATH', str(resource_dir / 'img'))
    monkeypatch.setattr(Config, 'ATTACHMENT_PATH', str(resource_dir / 'attachments'))
    # 数据子目录均在 RESOURCE_BASE_PATH 下，测试同样指向 tmp_path，避免触碰真实数据
    for _attr, _sub in (
        ('CONFIG_DIR', 'config'),
        ('MCP_DIR', os.path.join('shared', 'mcp')),
        ('SKILLS_DIR', os.path.join('shared', 'skills')),
        ('SHARED_DIR', 'shared'),
        ('ARTIFACTS_PATH', 'artifacts'),
        ('PLUGIN_PATH', 'plugins'),
    ):
        monkeypatch.setattr(Config, _attr, str(resource_dir / _sub))

    app = Flask(
        __name__,
        template_folder=os.path.join(_SRC_DIR, 'templates'),
        static_folder=os.path.join(_SRC_DIR, 'static'),
    )
    app.config.update(
        TESTING=True,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_DATABASE_URI='sqlite:///:memory:',
        RESOURCE_BASE_PATH=resource_path,
        ARTICLE_PATH=str(article_dir),
        IMAGE_PATH=str(resource_dir / 'img'),
        ATTACHMENT_PATH=str(resource_dir / 'attachments'),
        WIKI_PATH=str(wiki_dir),
        INSTANCE_PATH=str(instance_dir),
    )

    _db.init_app(app)
    # 与 apps/plw/app.py 同序注册全量 blueprint
    app.register_blueprint(article_bp)
    app.register_blueprint(artifact_bp)
    app.register_blueprint(plugin_bp)
    app.register_blueprint(picture_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(wiki_bp)
    app.register_blueprint(mcp_bp)
    app.register_blueprint(shared_bp)
    app.register_blueprint(memory_bp)
    app.register_blueprint(hub_bp)
    app.register_blueprint(spa_bp)

    # `/` → `/app` 的 302 住在 app 层（apps/plw/app.py，v1.7.0 R5b），
    # 不属于任何 blueprint；此处镜像注册同一行为
    from flask import redirect

    @app.route('/')
    def index():  # noqa: D401 - 与 apps/plw/app.py 的 index 同构
        return redirect('/app', code=302)

    # `/home` → `/app/wiki` 的 302 同样住在 app 层（v1.3.0 R2.5 退役，R5b 改目标），
    # 同样用变量拼接注册（与 apps/plw/app.py 同一写法，见 A4 注释）
    _legacy_home = 'home'

    @app.route('/' + _legacy_home)
    def legacy_home():  # noqa: D401 - 与 apps/plw/app.py 的 legacy_home 同构
        return redirect('/app/wiki', code=302)

    with app.app_context():
        # blueprint 模块 import 时已注册各自 model，create_all 建全量表
        _db.create_all()

    yield app


@pytest.fixture
def client_full(app_full):
    """app_full 的 test client。"""
    return app_full.test_client()
