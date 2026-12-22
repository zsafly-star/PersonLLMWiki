"""产物域测试夹具：临时 resource 根 + 独立 sqlite。

不碰真实用户目录：Config 的路径属性在 fixture 里就地替换，
`plw reindex` 的"文件是真源"这条被这里反复验证。
"""
import pytest
from flask import Flask


@pytest.fixture()
def resource_root(tmp_path, monkeypatch):
    from config import Config

    res = tmp_path / 'resource'
    for sub in ('article', 'artifacts', 'img', 'wiki', 'plugins'):
        (res / sub).mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(Config, 'RESOURCE_BASE_PATH', str(res))
    monkeypatch.setattr(Config, 'ARTICLE_PATH', str(res / 'article'))
    monkeypatch.setattr(Config, 'IMAGE_PATH', str(res / 'img'))
    monkeypatch.setattr(Config, 'WIKI_PATH', str(res / 'wiki'))
    monkeypatch.setattr(Config, 'ARTIFACTS_PATH', str(res / 'artifacts'))
    monkeypatch.setattr(Config, 'PLUGIN_PATH', str(res / 'plugins'))
    return res


@pytest.fixture()
def app(resource_root, tmp_path):
    from config import Config
    from extensions import db

    app = Flask('artifact-tests')
    app.config.from_object(Config)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + str(tmp_path / 't.db')
    db.init_app(app)

    from domains.knowledge.artifact import artifact_bp
    from domains.knowledge.artifact.plugins import plugin_bp
    app.register_blueprint(artifact_bp)
    app.register_blueprint(plugin_bp)

    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()


@pytest.fixture()
def client(app):
    return app.test_client()
