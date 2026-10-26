"""应用启动序列（v1.3.0 R1.3 自 src/app.py 外置）。

src/app.py 只保留应用装配与路由；加播种源/启动步骤改这里，不再改启动流程主体。
顺序：self-update → 播种 → 目录 → 建表 → 迁移 → Phase2 → 调度器 → 内置服务 → DSH。

必须在 Flask app_context 内调用。
"""
import os
import threading

from config import Config
from extensions import db


def _seed_smart_sync(seed_dir, target_dir, label):
    """智能同步：seed 中有变化的文件覆盖更新，seed 中新增的直接追加，用户自建的保留不动。"""
    if not os.path.isdir(seed_dir):
        print(f"[Seed] {label} 播种源不存在，跳过: {seed_dir}")
        return

    os.makedirs(target_dir, exist_ok=True)
    import shutil
    import filecmp

    updated = 0
    added = 0

    for item in os.listdir(seed_dir):
        src = os.path.join(seed_dir, item)
        dst = os.path.join(target_dir, item)

        if os.path.isdir(src):
            # 目录：递归同步所有文件
            os.makedirs(dst, exist_ok=True)
            for root, _dirs, files in os.walk(src):
                rel = os.path.relpath(root, src)
                dst_root = os.path.join(dst, rel) if rel != '.' else dst
                os.makedirs(dst_root, exist_ok=True)
                for f in files:
                    sf = os.path.join(root, f)
                    df = os.path.join(dst_root, f)
                    if not os.path.exists(df):
                        shutil.copy2(sf, df)
                        added += 1
                    elif not filecmp.cmp(sf, df, shallow=False):
                        shutil.copy2(sf, df)
                        updated += 1
        else:
            # 文件
            if not os.path.exists(dst):
                shutil.copy2(src, dst)
                added += 1
            elif not filecmp.cmp(src, dst, shallow=False):
                shutil.copy2(src, dst)
                updated += 1

    if updated or added:
        print(f"[Seed] {label} 同步: +{added} 新增, ~{updated} 更新")
    else:
        print(f"[Seed] {label} 已是最新")


def run_startup(app):
    """执行完整启动序列（播种/目录/建表/迁移/后台服务）。"""
    # Self-update：启动时异步检查代码更新和依赖变化（不阻塞启动）
    def _async_self_update():
        try:
            from common.self_update import self_update
            update_logs = self_update()
            for log in update_logs:
                print(f'[SelfUpdate] {log}')
        except Exception as e:
            print(f'[SelfUpdate] 自更新失败（非致命）: {e}')
    threading.Thread(target=_async_self_update, name="self-update", daemon=True).start()

    # ===== 播种逻辑：智能同步 seed/ 到用户目录 =====
    # seed 有变化/新增 → 覆盖/追加；用户自建文件不删除
    _seed_smart_sync(
        os.path.join(Config.SEED_DIR, 'mcp'),
        Config.MCP_DIR,
        'MCP 服务')
    _seed_smart_sync(
        os.path.join(Config.SEED_DIR, 'skills'),
        Config.SKILLS_DIR,
        'Skills 技能')
    _seed_smart_sync(
        os.path.join(Config.SEED_DIR, 'traveler'),
        Config.TRAVELER_PATH,
        '随工单(路线/角色)')

    # ===== 创建目录 =====
    # 用户数据目录
    os.makedirs(Config.INSTANCE_PATH, exist_ok=True)

    # 用户内容目录
    _content_dirs = [
        app.config['ARTICLE_PATH'],
        app.config['IMAGE_PATH'],
        app.config['ATTACHMENT_PATH'],
        app.config['WIKI_PATH'],
    ]
    for d in _content_dirs:
        os.makedirs(d, exist_ok=True)

    # 子目录
    _subdirs = [
        os.path.join(app.config['ATTACHMENT_PATH'], 'file_exports'),
    ]
    for d in _subdirs:
        os.makedirs(d, exist_ok=True)

    # ===== 建表与迁移 =====
    # 导入全部 model，让 db.create_all() 能建全量表（自 app.py 迁入）
    from modules.wiki.models import WikiPage  # noqa: F401
    from modules.automation.models import AutomationTask, TaskRun  # noqa: F401
    from modules.traveler.models import TravelerRun  # noqa: F401
    from modules.weather.models import WeatherConfig  # noqa: F401
    from common.llm_config import LLMProviderConfig  # noqa: F401
    from common.embedding_config import EmbeddingConfig  # noqa: F401
    db.create_all()
    from common.migrate import run_migrations
    run_migrations(
        app.config['SQLALCHEMY_DATABASE_URI'].replace('sqlite:///', ''))

    # 僵死收口（v1.3.0 R3.5/A17）：进程重启时，把所有仍为 running 的
    # traveler run 置 interrupted 并释放租约，否则「卡住」永远是 1。
    try:
        from common.dispatch import reap_interrupted
        reap_interrupted()
    except Exception as e:
        print(f"[Traveler] 僵死收口失败（非致命）: {e}")

    # Phase 2: personal 模式下启动时尝试同步公共库
    if Config.INSTANCE_MODE == 'personal' and Config.COMMON_RESOURCE_PATH:
        try:
            from common.sync_service import sync_common_library_async
            sync_common_library_async()
            print(f"[Phase2] 公共库同步已启动 (mode={Config.INSTANCE_MODE})")
        except Exception as e:
            print(f"[Phase2] 公共库同步启动失败: {e}")

    # 定时任务调度器（SAP 物料同步等）
    try:
        from common.scheduler import init_scheduler
        init_scheduler(app)
        print("[Scheduler] 定时任务调度器已启动")
    except Exception as e:
        print(f"[Scheduler] 调度器启动失败（非致命）: {e}")

    # 内置服务（pdf-mcp 等，子进程拉起，异步不阻塞启动）
    # debug 模式下只在 werkzeug 的实际 worker 进程启动，避免 reloader 双开
    is_main_worker = (
        not app.debug or os.environ.get('WERKZEUG_RUN_MAIN') == 'true'
    )
    try:
        if is_main_worker:
            from common.builtin_mcp_manager import init_all_async
            init_all_async()
    except Exception as e:
        print(f"[Builtin] 启动失败（非致命）: {e}")

    # DeepSeek Harness 自动拉起（auto_start）：后台线程启动，不阻塞应用启动
    try:
        if is_main_worker:
            from common import dsh_bridge
            if dsh_bridge.get_config().get('auto_start'):
                def _auto_start_dsh():
                    try:
                        result = dsh_bridge.start()
                        if not result.get('started'):
                            print(f"[DSH] 自动启动未成功: {result.get('error')}")
                    except Exception as _e:
                        print(f"[DSH] 自动启动失败（非致命）: {_e}")

                threading.Thread(target=_auto_start_dsh, name='dsh-auto-start', daemon=True).start()
                print("[DSH] auto_start 已开启，正在后台拉起")
    except Exception as e:
        print(f"[DSH] auto_start 检查失败（非致命）: {e}")
