"""traveler-svc 入口（v1.5.0 P1）。

独立 Flask 进程，默认 127.0.0.1:8091（v1.5.0 D1）。
启动序列：建目录 → 播种（首启补 4 角色 + 3 路线）→ 建表 → 迁移 → 僵死收口。
"""
import os
import shutil

from flask import Flask

from settings import Config, APP_NAME, APP_VERSION
from extensions import db

_APP_DIR = os.path.dirname(os.path.abspath(__file__))


def create_app():
    app = Flask(
        __name__,
        template_folder=os.path.join(_APP_DIR, 'web', 'templates'),
        static_folder=os.path.join(_APP_DIR, 'web', 'static'),
    )
    app.config.from_object(Config)

    db.init_app(app)

    from web.routes import traveler_bp
    app.register_blueprint(traveler_bp)

    @app.route('/api')
    def api_index():
        return {
            'name': APP_NAME,
            'version': APP_VERSION,
            'description': '随工单独立服务',
            'api': '/api/traveler',
        }

    with app.app_context():
        run_startup(app)
    return app


def _ensure_dirs(app):
    """数据根目录族（roles/routes/demands/tickets/cards/locks + instance）。"""
    home = app.config['TRAVELER_PATH']
    for sub in ('roles', 'routes', 'demands', 'tickets', 'cards', 'locks'):
        os.makedirs(os.path.join(home, sub), exist_ok=True)


def _seed_if_empty(app):
    """首启播种：roles/ 与 routes/ 为空目录时，从自带 seed/ 复制（A1 的 4 角色）。"""
    home = app.config['TRAVELER_PATH']
    seed = app.config['SEED_DIR']
    for kind in ('roles', 'routes'):
        dst_dir = os.path.join(home, kind)
        src_dir = os.path.join(seed, kind)
        if not os.path.isdir(src_dir):
            continue
        existing = [f for f in os.listdir(dst_dir) if f.endswith('.yaml')] \
            if os.path.isdir(dst_dir) else []
        if existing:
            continue
        for f in os.listdir(src_dir):
            if f.endswith('.yaml'):
                shutil.copy(os.path.join(src_dir, f), os.path.join(dst_dir, f))
                print(f'[Seed] {kind}/{f}')


def run_startup(app):
    """启动序列（播种/建表/迁移/收口），对应 PLW 的 common/bootstrap.py。"""
    _ensure_dirs(app)
    _seed_if_empty(app)

    # 建表：全部 model（含 v1.3.0 遗留 traveler_run / automation_task）
    db.create_all()

    # 增量迁移：traveler_chat / traveler_event + schema_version（幂等，R1.3）
    from domain import migrate
    migrate.run_migrations(
        app.config['SQLALCHEMY_DATABASE_URI'].replace('sqlite:///', ''))

    # 僵死收口（v1.3.0 R3.5/A17 + v1.4.0 A16）：进程重启时把 running 收口
    try:
        from runtime import dispatch
        dispatch.reap_interrupted()
        dispatch.reap_chats()
    except Exception as e:  # 非致命：不阻断启动
        print(f'[Traveler] 僵死收口失败（非致命）: {e}')


app = create_app()

if __name__ == '__main__':
    host = app.config['TRAVELER_SVC_HOST']
    port = app.config['TRAVELER_SVC_PORT']
    # 端口占用时明确报错，不静默换端口（§6 风险表）
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError as e:
            raise SystemExit(
                f'[traveler-svc] 端口 {port} 已被占用（{e}）；'
                f'请用 TRAVELER_SVC_PORT 换端口后重试')
    print(f'[traveler-svc] v{APP_VERSION} listening on http://{host}:{port}')
    app.run(host=host, port=port, threaded=True)
