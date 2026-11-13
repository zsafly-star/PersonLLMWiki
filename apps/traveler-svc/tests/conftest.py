"""traveler-svc 测试 fixtures（v1.5.0 P1 R1.5，蓝本 PLW tests/web/conftest.py）。

app_full：只注册 traveler_bp 的隔离 Flask app，Config 数据根指向 tmp_path
（不碰真实 ~/.traveler），模板/静态目录指向本服务 web/。
"""
import os
import sys
import tempfile

import pytest
import yaml

# O58（v1.8.1 E0）：svc 测试必须用临时 HOME，否则会污染真实 ~/.traveler。
# settings.py 在 import 时就把 TRAVELER_SVC_HOME 解析成真实路径，故必须在收集用例前拦截。
# 守卫提示含中文，GBK 控制台会乱码（E0.1）。
# 关键：sys.exit(msg) 把 msg 打印到 stderr（不是 stdout），两条流都要转，且逐条独立容错。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8')
    except (AttributeError, ValueError):
        pass

_HOME = os.environ.get('TRAVELER_SVC_HOME')
_TMP = os.path.realpath(tempfile.gettempdir()).casefold()
if not _HOME:
    sys.exit(
        '[svc 测试] 必须设置临时 TRAVELER_SVC_HOME，否则会污染真实 ~/.traveler。\n'
        'Windows: $env:TRAVELER_SVC_HOME = Join-Path $env:TEMP ("svc_" + [guid]::NewGuid().ToString(\'N\').Substring(0,6))\n'
        'POSIX  : TRAVELER_SVC_HOME=$(mktemp -d) python -m pytest tests -q'
    )
if not os.path.realpath(_HOME).casefold().startswith(_TMP):
    sys.exit(
        f'[svc 测试] TRAVELER_SVC_HOME={_HOME!r} 不在系统临时目录（{tempfile.gettempdir()}）下，'
        '拒绝运行以免污染真实 ~/.traveler。\n'
        'Windows: $env:TRAVELER_SVC_HOME = Join-Path $env:TEMP ("svc_" + [guid]::NewGuid().ToString(\'N\').Substring(0,6))\n'
        'POSIX  : TRAVELER_SVC_HOME=$(mktemp -d) python -m pytest tests -q'
    )

_SVC_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 与 seed/ 一致的最小角色集 + bugfix 路线（P4：test_stage_observe/test_message 共用）
_SEED_ROLES = {
    'proposer': '提出方', 'developer': '开发方',
    'inspector': '专检方', 'system': '系统',
}
BUGFIX_STEPS = [
    {'id': '提出', 'type': '开卡', 'role': 'proposer',
     'exit': '齐全', 'on': {'pass': '制作', 'fail': '提出', 'need_human': 'pause'}},
    {'id': '制作', 'type': '制作', 'role': 'developer', 'gate': ['pytest'],
     'on': {'pass': '自检', 'fail': '提出'}},
    {'id': '自检', 'type': '自检', 'role': 'developer',
     'on': {'pass': '专检', 'fail': '制作'}},
    {'id': '专检', 'type': '检验', 'role': 'inspector',
     'on': {'pass': '收口', 'fail': '制作', 'rework': '制作', 'need_human': 'pause'}},
    {'id': '收口', 'type': '收口', 'role': 'system',
     'on': {'pass': 'done', 'fail': '专检'}},
]


def seed_bugfix(home):
    """往数据根写 4 角色 + bugfix 路线（隔离 app 无 seed 播种，测试自播）。"""
    rd = os.path.join(home, 'roles')
    os.makedirs(rd, exist_ok=True)
    for rid, name in _SEED_ROLES.items():
        with open(os.path.join(rd, rid + '.yaml'), 'w', encoding='utf-8') as f:
            yaml.safe_dump({'id': rid, 'name': name, 'prompt': '角色规范-%s' % rid,
                            'can_read': [], 'can_write': [], 'forbidden': [],
                            'skills_allowed': []}, f, allow_unicode=True,
                           sort_keys=False)
    td = os.path.join(home, 'routes')
    os.makedirs(td, exist_ok=True)
    with open(os.path.join(td, 'bugfix.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({'route': 'bugfix', 'version': 3, 'title': 'bugfix',
                        'workspace_required': True, 'steps': BUGFIX_STEPS},
                       f, allow_unicode=True, sort_keys=False)


# v1.5.1 P1：bugfix_v5（plan 5 步 + allowed 3 可选工艺），与 seed/routes/bugfix_v5.yaml 同构
BUGFIX_V5_OPTIONAL = [
    {'id': '补测', 'type': '制作', 'role': 'developer', 'optional': True,
     'exit': '补齐缺失测试并自跑绿', 'on': {'pass': '自检', 'fail': '制作'}},
    {'id': '写文档', 'type': '制作', 'role': 'developer', 'optional': True,
     'exit': '更新变更文档', 'on': {'pass': '专检', 'fail': '制作'}},
    {'id': '复查', 'type': '检验', 'role': 'inspector', 'optional': True,
     'exit': '独立复查一次改动', 'on': {'pass': '收口', 'fail': '制作',
                                        'need_human': 'pause'}},
]


def seed_bugfix_v5(home):
    """在 seed_bugfix 之上加 bugfix_v5 路线（v5：plan/allowed）。"""
    from settings import Config
    if not os.path.isdir(os.path.join(home, 'routes')):
        seed_bugfix(home)
    with open(os.path.join(home, 'routes', 'bugfix_v5.yaml'), 'w',
              encoding='utf-8') as f:
        yaml.safe_dump({
            'route': 'bugfix_v5', 'version': 5, 'title': 'bugfix_v5',
            'workspace_required': True,
            'plan': ['提出', '制作', '自检', '专检', '收口'],
            'allowed': ['补测', '写文档', '复查'],
            'steps': BUGFIX_STEPS + BUGFIX_V5_OPTIONAL,
        }, f, allow_unicode=True, sort_keys=False)
    return Config.TRAVELER_PATH


@pytest.fixture
def seeded(app_full):
    """app_full 基础上播种 4 角色 + bugfix 路线（P4：需要建票的用例用）。"""
    from settings import Config
    seed_bugfix(Config.TRAVELER_PATH)
    return app_full


@pytest.fixture
def seeded_paused(seeded):
    """seeded 基础上停掉后台消费者（v1.8.1 E3：消 runner 抢跑，断言入队即 pending）。"""
    seeded.extensions['job_runner'].stop(timeout=5)
    return seeded


@pytest.fixture
def seeded_v5(seeded):
    """seeded 基础上再加 bugfix_v5 路线（v1.5.1 P1 计划漂移用例共用）。"""
    from settings import Config
    seed_bugfix_v5(Config.TRAVELER_PATH)
    return seeded


@pytest.fixture
def client_seeded(seeded):
    """播种后的 test client。"""
    return seeded.test_client()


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
