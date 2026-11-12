"""traveler-svc 入口（v1.5.0 P1）。

独立 Flask 进程，默认 127.0.0.1:8091（v1.5.0 D1）。
启动序列：建目录 → 播种（首启补 4 角色 + 3 路线）→ 建表 → 迁移 → 僵死收口。
"""
import os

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

    # MCP 工具面（v1.5.0 P2 · R2.1）：POST/GET/DELETE /mcp
    from mcp_server import mcp_bp
    app.register_blueprint(mcp_bp)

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


def run_startup(app):
    """启动序列（建表/迁移/收口/消费者/播种），对应 PLW 的 common/bootstrap.py。

    P3（R3.4/D21）顺序：migrate → 收口遗留 → running job 回 pending →
    消费者 → seed（§13.4：migrate → 消费者 → seed）。
    """
    from domain.seed import ensure_dirs, seed_if_empty
    ensure_dirs(app.config['TRAVELER_PATH'])

    # 建表：全部 model（含 v1.3.0 遗留 traveler_run / automation_task）
    db.create_all()

    # 增量迁移：traveler_chat / traveler_event / traveler_job + schema_version
    from domain import migrate
    migrate.run_migrations(
        app.config['SQLALCHEMY_DATABASE_URI'].replace('sqlite:///', ''))

    # MCP 注册文件（R2.1）：幂等写 ~/.traveler/mcp/service.json
    from mcp_server import write_service_json
    write_service_json(app)

    # 僵死收口（v1.3.0 R3.5/A17 + v1.4.0 A16）：进程重启时把 running 收口
    # （含 assignment → ended(interrupted) + report blocked，R3.2）
    try:
        from runtime import dispatch
        dispatch.reap_interrupted()
        dispatch.reap_chats()
    except Exception as e:  # 非致命：不阻断启动
        print(f'[Traveler] 僵死收口失败（非致命）: {e}')

    # R3.4（A9）：上次进程被杀遗留的 running job 放回 pending，
    # 由下方消费者继续跑到终态（同 kind 保序）
    try:
        from domain import jobs
        n = jobs.requeue_running()
        if n:
            print(f'[Traveler] 重启收口：{n} 条遗留 running job 放回 pending')
    except Exception as e:  # 非致命
        print(f'[Traveler] job 收口失败（非致命）: {e}')

    # 单线程消费者（R3.4/D21）：dispatch/deliver/reply 三 kind 保序消费
    from runtime.job_runner import JobRunner
    runner = JobRunner(app)
    runner.start()
    app.extensions['job_runner'] = runner

    # 播种（首启补角色/路线；§13.4 顺序：消费者之后）
    seed_if_empty(app.config['TRAVELER_PATH'], app.config['SEED_DIR'])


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
