"""traveler-svc 测试 fixtures（v1.5.0 P1 R1.5，蓝本 PLW tests/web/conftest.py）。

app_full：只注册 traveler_bp 的隔离 Flask app，Config 数据根指向 tmp_path
（不碰真实 ~/.traveler），模板/静态目录指向本服务 web/。
"""
import os

import pytest

_SVC_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def app_full(tmp_path, monkeypatch):
    """traveler-svc 的隔离 Flask app。"""
    from flask import Flask
    from extensions import db as _db
    from settings import Config
    from web.routes import traveler_bp

    home = tmp_path / 'traveler'
    home.mkdir()
    instance_dir = tmp_path / 'instance'
    instance_dir.mkdir()

    home_path = str(home)
    monkeypatch.setattr(Config, 'TRAVELER_PATH', home_path)
    monkeypatch.setattr(Config, 'TRAVELER_SVC_HOME', home_path)
    monkeypatch.setattr(Config, 'INSTANCE_PATH', str(instance_dir))

    app = Flask(
        __name__,
        template_folder=os.path.join(_SVC_DIR, 'web', 'templates'),
        static_folder=os.path.join(_SVC_DIR, 'web', 'static'),
    )
    app.config.update(
        TESTING=True,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_DATABASE_URI='sqlite:///:memory:',
        TRAVELER_PATH=home_path,
    )

    _db.init_app(app)
    app.register_blueprint(traveler_bp)

    # MCP 工具面（v1.5.0 P2）：与 app.py 生产接线一致
    from mcp_server import mcp_bp
    app.register_blueprint(mcp_bp)

    with app.app_context():
        # blueprint 模块 import 时已注册各自 model，create_all 建全量表
        # （含 traveler_run / automation_task 遗留表，保历史测试兼容）
        _db.create_all()

    yield app

    # R2.6②（§10 观察项 5）：等 dispatch 后台线程收尾（≤5s），避免线程活过
    # monkeypatch 还原点后按默认 Config 把测试数据写进真实 ~/.traveler。
    # 套件级保证见 tests/check_no_leak.py（前后快照 sha256 比对）。
    import threading

    from runtime import dispatch as _dispatch

    _bg_targets = (_dispatch._execute, _dispatch._execute_sub_session,
                   _dispatch._dispatch_loop)
    for t in threading.enumerate():
        if t is threading.current_thread():
            continue
        if getattr(t, '_target', None) in _bg_targets:
            t.join(timeout=5)


@pytest.fixture
def client_full(app_full):
    """app_full 的 test client。"""
    return app_full.test_client()
