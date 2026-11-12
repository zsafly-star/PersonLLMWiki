"""traveler-svc 播种（v1.5.0 P1）。

首启播种：roles/ 与 routes/ 为空目录时从自带 seed/ 复制（A1 的 4 角色 + 3 路线）。
目录非空即整体跳过——等价保证用户界面编辑不被 seed 覆盖（原 PLW A19 语义；
PLW 的 manifest 智能同步属壳层启动序列，随 PLW 保留，本服务不实现）。
"""
import os
import shutil


def ensure_dirs(home):
    """数据根目录族（roles/routes/demands/tickets/locks）。

    v1.5.0 R1.8：不再创建 cards/（v1.3.0 遗留；已存在的目录不删除，
    用户可手动清理；store.migrate_legacy_cards 仍可读旧卡作迁移源）。
    """
    for sub in ('roles', 'routes', 'demands', 'tickets', 'locks'):
        os.makedirs(os.path.join(home, sub), exist_ok=True)


def seed_if_empty(home, seed_root):
    """roles/ 与 routes/ 为空时从 seed_root/{roles,routes} 复制 .yaml。"""
    for kind in ('roles', 'routes'):
        dst_dir = os.path.join(home, kind)
        src_dir = os.path.join(seed_root, kind)
        if not os.path.isdir(src_dir):
            continue
        existing = [f for f in os.listdir(dst_dir) if f.endswith('.yaml')] \
            if os.path.isdir(dst_dir) else []
        if existing:
            continue  # 非空（用户数据/已播种）不覆盖
        for f in os.listdir(src_dir):
            if f.endswith('.yaml'):
                shutil.copy(os.path.join(src_dir, f), os.path.join(dst_dir, f))
                print(f'[Seed] {kind}/{f}')
