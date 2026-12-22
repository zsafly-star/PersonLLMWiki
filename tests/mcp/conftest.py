"""MCP 协议层测试 fixtures（自 tests/conftest.py 收窄迁入，v1.3.0 R1.5）。

只注册 mcp_bp；页面层测试见 tests/web/conftest.py 的 app_full。
"""
import pytest


@pytest.fixture
def app(tmp_path, monkeypatch):
    """构造一个隔离的 Flask app，resource 指向 tmp_path。

    每个 MCP 测试都拿到一个干净的应用 + 干净的文件系统。
    自动注册 mcp_bp，避免每个测试样板代码。

    同时 monkeypatch Config 的路径常量，让 wiki_service 等硬编码
    读 Config 的模块也指向 tmp_path。
    """
    from flask import Flask
    from extensions import db as _db
    from domains.tools.mcp import mcp_bp
    from config import Config

    resource_dir = tmp_path / 'resource'
    resource_dir.mkdir()
    article_dir = resource_dir / 'article'
    article_dir.mkdir()
    wiki_dir = resource_dir / 'wiki'
    wiki_dir.mkdir()
    (wiki_dir / 'concepts').mkdir()
    (resource_dir / 'instance').mkdir()

    resource_path = str(resource_dir)
    # 关键：让所有读 Config 的模块（含 wiki_service）都指向 tmp_path
    monkeypatch.setattr(Config, 'RESOURCE_BASE_PATH', resource_path)
    monkeypatch.setattr(Config, 'ARTICLE_PATH', str(article_dir))
    monkeypatch.setattr(Config, 'WIKI_PATH', str(wiki_dir))
    monkeypatch.setattr(Config, 'INSTANCE_PATH', str(resource_dir / 'instance'))
    # 数据子目录均在 RESOURCE_BASE_PATH 下，测试同样指向 tmp_path，避免触碰真实数据
    for _attr, _sub in (
        ('CONFIG_DIR', 'config'),
        ('MCP_DIR', 'shared/mcp'),
        ('SKILLS_DIR', 'shared/skills'),
        ('SHARED_DIR', 'shared'),
    ):
        monkeypatch.setattr(Config, _attr, str(resource_dir / _sub))

    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_DATABASE_URI='sqlite:///:memory:',
        RESOURCE_BASE_PATH=resource_path,
        ARTICLE_PATH=str(article_dir),
        IMAGE_PATH=str(resource_dir / 'img'),
        ATTACHMENT_PATH=str(resource_dir / 'attachments'),
        WIKI_PATH=str(wiki_dir),
        INSTANCE_PATH=str(resource_dir / 'instance'),
    )

    _db.init_app(app)
    if 'mcp' not in {bp.name for bp in app.blueprints.values()}:
        app.register_blueprint(mcp_bp)

    with app.app_context():
        # 导入所有 model 让 create_all 能创建对应表
        from domains.knowledge.wiki.models import WikiPage  # noqa: F401
        _db.create_all()

    yield app


@pytest.fixture
def client(app):
    """Flask test client。"""
    return app.test_client()


@pytest.fixture
def db(app):
    """已初始化的 SQLAlchemy 实例。"""
    from extensions import db as _db
    with app.app_context():
        yield _db
