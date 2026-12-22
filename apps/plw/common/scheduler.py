"""定时任务调度器。

基于 APScheduler，支持 cron 表达式定时任务。
- 硬编码任务：SAP 物料同步、记忆空闲沉降

通过 .env 配置：
  SCHEDULER_ENABLED=true          # 启用调度器（默认 true）
  SAP_SYNC_CRON="0 0 * * *"      # SAP 同步 cron 表达式（默认每天 0 点）
  SAP_MCP_DB_PATH=D:/.../materials.db  # SAP MCP 数据库路径
"""

import os
import json

from common.paths import repo_root
import logging
from datetime import datetime

from config import Config

logger = logging.getLogger(__name__)

_scheduler = None


def _sync_sap_and_import():
    """定时任务：从 SAP SQLite 直连导入物料到 Wiki。

    1.1 架构收敛已移除 PLW 主动 HTTP 调 SAP MCP sync_materials 的依赖，
    SAP 物料数据刷新由外部流程触发，PLW 仅直连 SQLite 导入，
    详见 doc/01-架构/01-架构与集成.md 第三部分。
    """
    logger.info('[Scheduler] SAP 物料同步任务开始')

    # Step 1: 从 SAP SQLite 直连导入到 Wiki
    sap_db_path = os.environ.get('SAP_MCP_DB_PATH', '')
    if not sap_db_path:
        # 尝试默认路径
        from common.import_sap_materials import import_materials_from_sap_db
        default_path = os.path.normpath(os.path.join(repo_root(__file__), 'MCP', 'sap', 'data', 'materials.db'))
        if os.path.isfile(default_path):
            sap_db_path = default_path

    if not sap_db_path or not os.path.isfile(sap_db_path):
        logger.warning('[Scheduler] SAP MCP 数据库不存在，跳过导入')
        return

    try:
        from common.import_sap_materials import import_materials_from_sap_db
        from app import app

        with app.app_context():
            result = import_materials_from_sap_db(sap_db_path)
            logger.info(f'[Scheduler] 导入完成: {json.dumps(result, ensure_ascii=False)}')

    except Exception as e:
        logger.error(f'[Scheduler] 导入失败: {e}')


def _idle_memory_settle():
    """定时检查 _raw 暂存，空闲超时后批量沉降记忆（多信号沉降通道，轨道 B）。"""
    try:
        from domains.knowledge.memory.settle import settle_if_idle
        result = settle_if_idle()
        if result and result.get('written'):
            logger.info(
                f"[Scheduler] 记忆空闲沉降完成: 写入 {len(result['written'])} 条, "
                f"跳过 {len(result['skipped'])} 条"
            )
    except Exception as e:
        logger.warning(f'[Scheduler] 记忆空闲沉降失败: {e}')


def init_scheduler(app):
    """初始化定时任务调度器。

    在 Flask app 启动时调用。
    """
    global _scheduler

    if _scheduler is not None:
        return _scheduler

    enabled = os.environ.get('SCHEDULER_ENABLED', 'true').lower() == 'true'
    if not enabled:
        logger.info('[Scheduler] 调度器已禁用（SCHEDULER_ENABLED != true）')
        return None

    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger

    _scheduler = BackgroundScheduler(daemon=True)

    # SAP 物料同步任务
    cron_expr = os.environ.get('SAP_SYNC_CRON', '0 0 * * *')  # 默认每天 0 点
    parts = cron_expr.split()

    if len(parts) == 5:
        trigger = CronTrigger(
            minute=parts[0],
            hour=parts[1],
            day=parts[2],
            month=parts[3],
            day_of_week=parts[4],
        )
    else:
        logger.warning(f'[Scheduler] cron 表达式格式错误: {cron_expr}，使用默认每天 0 点')
        trigger = CronTrigger(hour=0, minute=0)

    _scheduler.add_job(
        func=_sync_sap_and_import,
        trigger=trigger,
        id='sap_sync',
        name='SAP 物料同步',
        replace_existing=True,
        misfire_grace_time=3600,
    )

    # 记忆空闲沉降（多信号沉降通道，轨道 B）：周期性检查 _raw 暂存是否空闲超时
    try:
        from apscheduler.triggers.interval import IntervalTrigger
        settle_interval = int(os.environ.get('MEMORY_SETTLE_CHECK_INTERVAL_S', '60'))
        _scheduler.add_job(
            func=_idle_memory_settle,
            trigger=IntervalTrigger(seconds=settle_interval),
            id='memory_idle_settle',
            name='记忆空闲沉降',
            replace_existing=True,
            misfire_grace_time=30,
        )
        logger.info(f'[Scheduler] 记忆空闲沉降任务已注册，检查间隔 {settle_interval}s')
    except Exception as e:
        logger.warning(f'[Scheduler] 记忆空闲沉降任务注册失败: {e}')

    _scheduler.start()
    logger.info(f'[Scheduler] 调度器已启动，SAP 同步 cron: {cron_expr}')

    return _scheduler


def get_scheduler_status():
    """获取调度器状态"""
    if _scheduler is None:
        return {'running': False, 'jobs': []}

    jobs = []
    for job in _scheduler.get_jobs():
        jobs.append({
            'id': job.id,
            'name': job.name,
            'next_run': job.next_run_time.isoformat() if job.next_run_time else None,
            'trigger': str(job.trigger),
        })

    return {
        'running': _scheduler.running,
        'jobs': jobs,
    }


def trigger_job_now(job_id='sap_sync'):
    """手动触发一个定时任务"""
    if _scheduler is None:
        return False, '调度器未启动'

    job = _scheduler.get_job(job_id)
    if job is None:
        return False, f'任务不存在: {job_id}'

    # 添加一次性立即执行任务
    _scheduler.add_job(
        func=job.func,
        args=job.args,
        kwargs=job.kwargs,
        id=f'{job_id}_manual_{datetime.now().strftime("%Y%m%d%H%M%S")}',
        replace_existing=False,
    )
    return True, f'任务 {job_id} 已触发'
