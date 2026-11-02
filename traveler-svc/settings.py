"""traveler-svc 配置（v1.5.0 P1，R1.2）。

独立于 PLW 的 src/config.py：数据根默认 ~/.traveler/（TRAVELER_SVC_HOME 可覆盖），
端口默认 8091（TRAVELER_SVC_PORT 可覆盖）。除 tools/import_from_plw.py 一次性导入外，
本服务不读写 ~/.personllmwiki/。
"""
import os

# 版本独立（D9）：traveler-svc 从 0.1.0 起，与 PLW 的 1.4.x 互不绑架
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_APP_DIR, 'VERSION'), 'r', encoding='utf-8') as _f:
    # lstrip('\ufeff')：版本文件若被带 BOM 的编辑器/Shell 重写，双保险去 BOM
    APP_VERSION = _f.read().lstrip('\ufeff').strip()

APP_NAME = 'traveler-svc'

# 种子数据（首次播种：4 角色 + 3 路线）
SEED_DIR = os.path.join(_APP_DIR, 'seed')


class Config:
    SECRET_KEY = os.getenv('SECRET_KEY', 'traveler-svc-dev-key')
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # 数据根：~/.traveler/（D1）。roles/ routes/ demands/ tickets/ locks/ 与
    # traveler.db 都落在这里（PRD §3.1 真源划分沿用：文件=角色/路线/需求/工单）。
    TRAVELER_SVC_HOME = os.path.expanduser(
        os.getenv('TRAVELER_SVC_HOME', os.path.join('~', '.traveler')))
    TRAVELER_PATH = TRAVELER_SVC_HOME
    INSTANCE_PATH = TRAVELER_SVC_HOME

    # 端口：默认 8091，可配；启动占用时明确报错，不静默换端口（§6 风险表）
    TRAVELER_SVC_PORT = int(os.getenv('TRAVELER_SVC_PORT', '8091'))
    TRAVELER_SVC_HOST = os.getenv('TRAVELER_SVC_HOST', '127.0.0.1')

    # DSH：headless profile（D2 执行面走 CLI）
    DSH_PROFILE = os.getenv('DSH_PROFILE', 'headless')

    SEED_DIR = SEED_DIR
    SQLALCHEMY_DATABASE_URI = 'sqlite:///' + os.path.join(
        TRAVELER_SVC_HOME, 'traveler.db')
