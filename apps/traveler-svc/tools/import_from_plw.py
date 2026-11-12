"""从 PLW（PersonLLMWiki）导入随工单数据到 traveler-svc（v1.5.0 P1，R1.3/A2）。

用法（在 traveler-svc/ 目录下）：

    python tools/import_from_plw.py [--plw-home <dir>] [--svc-home <dir>] [--dry-run]

默认路径：
- 源 PLW 数据根：环境变量 PLW_HOME 或 ~/.personllmwiki
- 目标数据根：环境变量 TRAVELER_SVC_HOME 或 ~/.traveler

迁移内容（真源划分，PRD §3.1）：
1. 文件真源 4 目录 roles/ routes/ demands/ tickets/：
   逐文件拷贝，目标已存在一律跳过（不覆盖用户在 traveler-svc 侧的修改）；
   每目录维护 `.imported` 标记文件（记录本工具拷入的文件名）。
2. DB 真源两表 traveler_chat / traveler_event：
   INSERT OR REPLACE 重放，行数以源为准；traveler_run 属 v1.3.0 遗留，
   明确不迁移（traveler-svc 不再有卡片运行流水）。

幂等（A2）：连续跑两次，第二次文件「新增 0」、DB 行数不变。
"""
import argparse
import os
import shutil
import sqlite3
import sys

# R1.9：PowerShell 默认 GBK 控制台下中文输出不乱码
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

# 让脚本在任意 cwd 下都能找到 traveler-svc 根的 settings/domain
_SVC_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SVC_ROOT not in sys.path:
    sys.path.insert(0, _SVC_ROOT)

from domain.migrate import MIGRATIONS  # noqa: E402

FILE_DIRS = ('roles', 'routes', 'demands', 'tickets')
IMPORTED_MARK = '.imported'

_CHAT_COLS = ('id', 'ticket_id', 'parent_id', 'step', 'role_id', 'dsh_session_id',
              'status', 'verdict', 'verdict_raw', 'code', 'started_at', 'finished_at',
              'tokens_in', 'tokens_out')
_EVENT_COLS = ('chat_id', 'seq', 'type', 'payload', 'ts')


def import_files(plw_traveler_dir, svc_home, dry_run=False):
    """拷 4 目录文件（不覆盖），返回 (copied, skipped) 计数列表。"""
    stats = []
    for sub in FILE_DIRS:
        src_dir = os.path.join(plw_traveler_dir, sub)
        dst_dir = os.path.join(svc_home, sub)
        if not os.path.isdir(src_dir):
            print(f'[Files] 源目录不存在，跳过: {src_dir}')
            stats.append((sub, 0, 0))
            continue
        if not dry_run:
            # R2.6①：dry-run 不在目标根建目录（观察项 1）
            os.makedirs(dst_dir, exist_ok=True)

        mark_path = os.path.join(dst_dir, IMPORTED_MARK)
        imported = set()
        if os.path.isfile(mark_path):
            with open(mark_path, 'r', encoding='utf-8') as f:
                imported = {line.strip() for line in f if line.strip()}

        copied = skipped = 0
        for name in sorted(os.listdir(src_dir)):
            src = os.path.join(src_dir, name)
            if not os.path.isfile(src):
                continue
            dst = os.path.join(dst_dir, name)
            if os.path.exists(dst):
                skipped += 1  # 已存在（含上次导入/用户自建）一律不覆盖
                continue
            if not dry_run:
                shutil.copy2(src, dst)
                imported.add(name)
                with open(mark_path, 'w', encoding='utf-8') as f:
                    f.write('\n'.join(sorted(imported)) + '\n')
            copied += 1
        print(f'[Files] {sub}: 新增 {copied}, 已存在跳过 {skipped}')
        stats.append((sub, copied, skipped))
    return stats


def _ensure_tables(conn):
    """目标库建 traveler 两表（复用 domain.migrate 的 DDL，幂等）。"""
    for m in MIGRATIONS:
        if not m['probe'](conn):
            conn.execute(m['sql'])
    conn.commit()


def import_db(plw_db_path, svc_db_path, dry_run=False):
    """两表 INSERT OR REPLACE 重放，返回 (chats, events) 写入数。"""
    if not os.path.isfile(plw_db_path):
        print(f'[DB] 源库不存在，跳过: {plw_db_path}')
        return 0, 0

    src = sqlite3.connect(plw_db_path)
    # R2.6①：dry-run 不建目标库文件（connect 本身就会 create）
    dst = None if dry_run else sqlite3.connect(svc_db_path)
    try:
        if dst is not None:
            _ensure_tables(dst)

        chats = src.execute(
            'SELECT %s FROM traveler_chat' % ', '.join(_CHAT_COLS)).fetchall()
        events = src.execute(
            'SELECT %s FROM traveler_event' % ', '.join(_EVENT_COLS)).fetchall()

        if not dry_run:
            dst.executemany(
                'INSERT OR REPLACE INTO traveler_chat (%s) VALUES (%s)' % (
                    ', '.join(_CHAT_COLS), ', '.join('?' * len(_CHAT_COLS))), chats)
            dst.executemany(
                'INSERT OR REPLACE INTO traveler_event (%s) VALUES (%s)' % (
                    ', '.join(_EVENT_COLS), ', '.join('?' * len(_EVENT_COLS))), events)
            dst.commit()
        print(f'[DB] traveler_chat 写入 {len(chats)} 行, traveler_event 写入 {len(events)} 行'
              + ('（dry-run 未落盘）' if dry_run else ''))
        return len(chats), len(events)
    finally:
        src.close()
        if dst is not None:
            dst.close()


def main():
    ap = argparse.ArgumentParser(description='从 PLW 导入随工单数据')
    ap.add_argument('--plw-home', default=os.environ.get(
        'PLW_HOME', os.path.expanduser(os.path.join('~', '.personllmwiki'))))
    ap.add_argument('--svc-home', default=os.environ.get(
        'TRAVELER_SVC_HOME', os.path.expanduser(os.path.join('~', '.traveler'))))
    ap.add_argument('--dry-run', action='store_true', help='只统计不写入')
    args = ap.parse_args()

    plw_traveler_dir = os.path.join(args.plw_home, 'traveler')
    plw_db = os.path.join(args.plw_home, 'instance', 'sseditor.db')
    svc_db = os.path.join(args.svc_home, 'traveler.db')

    print(f'源 PLW 数据根: {args.plw_home}')
    print(f'目标数据根:    {args.svc_home}')
    if args.dry_run:
        print('（dry-run 模式：不写入）')

    if not args.dry_run:
        os.makedirs(args.svc_home, exist_ok=True)
    import_files(plw_traveler_dir, args.svc_home, dry_run=args.dry_run)
    # R1.8：cards/ 是 v1.3.0 遗留，不导入（源目录存在也跳过，单列一行说明）
    if os.path.isdir(os.path.join(plw_traveler_dir, 'cards')):
        print('[Files] cards 已跳过（v1.3.0 遗留，不导入）')
    import_db(plw_db, svc_db, dry_run=args.dry_run)
    print('导入完成（traveler_run 遗留表不迁移）')


if __name__ == '__main__':
    main()
