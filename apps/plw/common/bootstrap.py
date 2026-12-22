"""应用启动序列（v1.3.0 R1.3 自 apps/plw/app.py 外置）。

apps/plw/app.py 只保留应用装配与路由；加播种源/启动步骤改这里，不再改启动流程主体。
顺序：self-update → 播种 → 目录 → 建表 → 迁移 → Phase2 → 调度器 → 内置服务。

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

    # ===== 旧版数据目录迁入资源根 =====
    # 旧版 INSTANCE/CONFIG/MCP/SKILLS/SHARED 在 ~/.personllmwiki 下；新版统一在
    # RESOURCE_BASE_PATH 下。仅当目标缺失/为空时复制并校验哈希，源目录保留；
    # 迁移失败会中断启动，避免在空目录上新建数据库造成「数据看起来丢失」。
    from common.data_root import (
        migrate_legacy_data, migrate_skills_to_shared, migrate_mcp_to_shared,
        sync_stable_skills_link)
    _mig_report = migrate_legacy_data(Config.USER_DATA_DIR, Config.RESOURCE_BASE_PATH)
    for _item in _mig_report['migrated']:
        print(f"[Migrate] 已迁入 {_item['name']}: {_item['files']} 个文件 → "
              f"{_item['target']}（源目录保留）")
    for _item in _mig_report['skipped']:
        if _item['reason'] == 'target_non_empty':
            print(f"[Migrate] 目标已有数据，跳过 {_item['name']}（未覆盖）")
    for _b in _mig_report['backups']:
        print(f"[Migrate] 旧目标已备份: {_b['from']} → {_b['to']}")
    if _mig_report['errors']:
        raise RuntimeError('数据目录迁移未完成，已中止启动以保护数据：'
                           + '; '.join(_mig_report['errors']))

    # ===== 旧 skills 合并到全局共享技能目录并建兼容链接 =====
    _skills_mig = migrate_skills_to_shared(Config.RESOURCE_BASE_PATH)
    if _skills_mig['status'] == 'migrated':
        print(f"[Migrate] Skills 已合并到全局共享目录: {len(_skills_mig['copied'])} 个文件 → "
              f"{_skills_mig['target']}；旧目录备份: {_skills_mig['backup']}")
        if _skills_mig['conflicts']:
            print(f"[Migrate] Skills 有 {len(_skills_mig['conflicts'])} 个同名冲突文件，"
                  '已保留共享目录版本，旧文件在备份中')
    if _skills_mig['link_error']:
        print(f"[Migrate] Skills 兼容链接创建失败（不影响共享目录使用）: "
              f"{_skills_mig['link_error']}")
    if _skills_mig['errors']:
        raise RuntimeError('Skills 共享目录迁移未完成，已中止启动以保护数据：'
                           + '; '.join(_skills_mig['errors']))

    # ===== 旧 mcp 合并到全局共享 MCP 目录并建兼容链接 =====
    _mcp_mig = migrate_mcp_to_shared(Config.RESOURCE_BASE_PATH)
    if _mcp_mig['status'] == 'migrated':
        print(f"[Migrate] MCP 已合并到全局共享目录: {len(_mcp_mig['copied'])} 个文件 → "
              f"{_mcp_mig['target']}；旧目录备份: {_mcp_mig['backup']}")
        if _mcp_mig['conflicts']:
            print(f"[Migrate] MCP 有 {len(_mcp_mig['conflicts'])} 个同名冲突文件，"
                  '已保留共享目录版本，旧文件在备份中')
    if _mcp_mig['link_error']:
        print(f"[Migrate] MCP 兼容链接创建失败（不影响共享目录使用）: "
              f"{_mcp_mig['link_error']}")
    if _mcp_mig['errors']:
        raise RuntimeError('MCP 共享目录迁移未完成，已中止启动以保护数据：'
                           + '; '.join(_mcp_mig['errors']))

    # ===== 播种逻辑：智能同步 seed/ 到用户目录 =====
    # seed 只提供 PLW 无阻碍运行所需的基线工具；已有文件默认可由用户维护，
    # 修改/停用不会被 seed 升级覆盖，自建/新增的同类型服务保留。
    _seed_smart_sync(
        os.path.join(Config.SEED_DIR, 'mcp'),
        Config.MCP_DIR,
        'MCP 服务',
        protect_user_edits=True)
    _seed_smart_sync(
        os.path.join(Config.SEED_DIR, 'skills'),
        Config.SKILLS_DIR,
        'Skills 技能',
        protect_user_edits=True)  # 全局共享技能由用户维护，seed 只补缺不覆盖用户修改
    _seed_smart_sync(
        os.path.join(Config.SEED_DIR, 'plugins'),
        Config.PLUGIN_PATH,
        '接入插件',
        protect_user_edits=True)  # v1.14.0：随包插件，用户改过 adapter 就不覆盖

    # ===== 外部智能体稳定技能入口 =====
    # 锚点下 links/skills 固定指向当前 shared/skills；更换资源路径后 DSH 无需改配置。
    _skills_link = sync_stable_skills_link()
    if _skills_link['status'] in ('created', 'updated'):
        print(f"[Link] 稳定技能入口: {_skills_link['link_path']} -> "
              f"{_skills_link['target_path']}")
    elif _skills_link['status'] in ('error', 'skipped_not_link'):
        print(f"[Link] 稳定技能入口未更新（非致命）: {_skills_link['error']}")

    # ===== 创建目录 =====
    # 数据目录（均在 RESOURCE_BASE_PATH 下）
    os.makedirs(Config.INSTANCE_PATH, exist_ok=True)
    os.makedirs(Config.CONFIG_DIR, exist_ok=True)

    # 用户内容目录
    _content_dirs = [
        app.config['ARTICLE_PATH'],
        app.config['IMAGE_PATH'],
        app.config['ATTACHMENT_PATH'],
        app.config['WIKI_PATH'],
        app.config['ARTIFACTS_PATH'],
        app.config['PLUGIN_PATH'],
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
    from domains.knowledge.wiki.models import WikiPage  # noqa: F401
    from domains.knowledge.artifact.models import Artifact, ArtifactDerived  # noqa: F401  # v1.10.0 P4
    from domains.knowledge.folder.models import Folder  # noqa: F401  # v2.2 folder 路由裁撤后仍需建表（article.folder_id 外键）
    from common.llm_config import LLMProviderConfig  # noqa: F401
    from common.embedding_config import EmbeddingConfig  # noqa: F401
    db.create_all()
    from common.migrate import run_migrations
    run_migrations(
        app.config['SQLALCHEMY_DATABASE_URI'].replace('sqlite:///', ''))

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
