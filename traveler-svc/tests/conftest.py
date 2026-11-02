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
        # P3（R3.4 随修）：文件库，与生产同构。sqlite:///:memory: 在
        # Flask-SQLAlchemy 下为 StaticPool——JobRunner 线程与测试线程
        # 共享同一条连接，连接级事务互踩（偶发 ObjectDeletedError /
        # 跨 context 脏读）；文件库每会话独立连接，隔离正常。
        SQLALCHEMY_DATABASE_URI='sqlite:///' + str(
            instance_dir / 'test.db').replace('\\', '/'),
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

    # P3（R3.4）：job 消费者随 app 启停（短间隔让派发链在测试内收敛）；
    # stop 在 monkeypatch 还原点前执行，消费者不会摸到真实 ~/.traveler
    from runtime.job_runner import JobRunner
    runner = JobRunner(app, interval=0.05)
    runner.start()
    app.extensions['job_runner'] = runner

    yield app

    # R2.6② + P3：先停消费者（dispatch loop 已收进 runner 线程），再等
    # 任何遗留后台线程（≤5s）；套件级保证见 tests/check_no_leak.py
    runner.stop(timeout=5)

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
