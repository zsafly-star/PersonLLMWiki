"""应用启动序列（v1.3.0 R1.3 自 src/app.py 外置）。

src/app.py 只保留应用装配与路由；加播种源/启动步骤改这里，不再改启动流程主体。
顺序：self-update → 播种 → 目录 → 建表 → 迁移 → Phase2 → 调度器 → 内置服务 → DSH。

必须在 Flask app_context 内调用。
"""
import json
import os
import threading

from config import Config
from extensions import db

# 播种清单文件名：记录「上次同步后的用户文件 hash」，用于角色页编辑不被 seed 覆盖（PRD §10.5 R2）
_SEED_MANIFEST_NAME = '.seed_manifest.json'


def _file_sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def _seed_smart_sync(seed_dir, target_dir, label, protect_user_edits=False):
    """智能同步 seed → target。

    - 默认（protect_user_edits=False）：seed 有变化覆盖、新增追加、用户自建保留（旧行为）。
    - protect_user_edits=True（角色/路线等用户可在界面编辑的对象）：
      用 `.seed_manifest.json` 记录上次同步后的用户文件 hash；启动时若用户文件 hash 与
      记录一致（用户没改）→ 允许 seed 覆盖升级；若不一致（用户改过）→ 跳过覆盖并保留用户版本
      （PRD §10.5 R2 修法 a，对应 A19「重启后仍是新内容」）。
    """
    if not os.path.isdir(seed_dir):
        print(f"[Seed] {label} 播种源不存在，跳过: {seed_dir}")
        return

    os.makedirs(target_dir, exist_ok=True)
    import shutil

    manifest = {}
    manifest_path = os.path.join(target_dir, _SEED_MANIFEST_NAME)
    if protect_user_edits and os.path.isfile(manifest_path):
        try:
            with open(manifest_path, 'r', encoding='utf-8') as f:
                manifest = json.load(f) or {}
        except (ValueError, IOError):
            manifest = {}

    # 收集 seed 内全部文件（相对路径 → 绝对路径）
    files = {}
    for root, _dirs, filenames in os.walk(seed_dir):
        for fn in filenames:
            if fn == _SEED_MANIFEST_NAME:
                continue
            abs_path = os.path.join(root, fn)
            files[os.path.relpath(abs_path, seed_dir)] = abs_path

    updated = 0
    added = 0
    skipped = 0

    for rel, src in files.items():
        dst = os.path.join(target_dir, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)

        if not os.path.exists(dst):
            shutil.copy2(src, dst)
            added += 1
            if protect_user_edits:
                manifest[rel] = _file_sha256(dst)
            continue

        if protect_user_edits:
            user_hash = _file_sha256(dst)
            recorded = manifest.get(rel)
            if recorded is None:
                # 用户文件已存在但清单无记录（升级前遗留）：视为用户可能改过，保留不动并记下当前 hash
                manifest[rel] = user_hash
                skipped += 1
                continue
            if user_hash != recorded:
                # 用户改过 → 跳过覆盖，保留用户版本（A19 关键：页面保存后重启不还原）
                manifest[rel] = user_hash
                skipped += 1
                print(f"[Seed] {rel} 已被用户修改，保留用户版本")
                continue
            # 用户未改（与上次同步后一致）→ 允许 seed 覆盖升级
            if _file_sha256(src) != user_hash:
                shutil.copy2(src, dst)
                manifest[rel] = _file_sha256(dst)
                updated += 1
            continue

        # 旧逻辑：filecmp 逐文件比对，内容不同就覆盖
        import filecmp
        if not filecmp.cmp(src, dst, shallow=False):
            shutil.copy2(src, dst)
            updated += 1

    if protect_user_edits:
        try:
            with open(manifest_path, 'w', encoding='utf-8') as f:
                json.dump(manifest, f, ensure_ascii=False, indent=2)
        except IOError:
            pass

    if updated or added or skipped:
        print(f"[Seed] {label} 同步: +{added} 新增, ~{updated} 更新"
              + (f", !{skipped} 用户修改保留" if skipped else ""))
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
        '随工单(路线/角色)',
        protect_user_edits=True)  # 角色/路线可在界面编辑，用户改过则不覆盖（PRD §10.5 R2 / A19）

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

    # 会话僵死收口（v1.4.0 A16）：running 的 chat 置 interrupted、工单置 paused
    try:
        from common.dispatch import reap_chats
        reap_chats()
    except Exception as e:
        print(f"[Traveler] 会话收口失败（非致命）: {e}")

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
