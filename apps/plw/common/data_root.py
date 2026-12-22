"""数据根迁移：把旧版固定位于 ~/.personllmwiki/ 的数据目录安全迁入资源目录。

背景：INSTANCE / CONFIG / MCP / SKILLS / SHARED 统一挂在 RESOURCE_BASE_PATH 下，
~/.personllmwiki 仅保留 .env 作为指路牌（锚点）。

安全原则（数据零丢失）：
- 源目录只读，不修改、不删除（迁移后仍作为本地备份保留）；
- 先复制到目标同级临时目录，逐文件校验大小 + sha256 后再原子落位；
- 目标非空默认跳过不覆盖；显式 prefer_legacy=True 时，先把已有目标整体改名
  为 <name>.pre-migration-<timestamp> 备份，再落位；
- 成功迁移的目录记录在锚点 `.data_root_migrated.json`，后续启动不再重复迁移
  （避免用户切换 RESOURCE_BASE_PATH 到新目录后把旧锚点数据又带过去）；
- 可重复执行（幂等）。

CLI：
    python -m common.data_root [--anchor DIR] [--resource DIR]
                               [--prefer-legacy] [--ignore-marker] [--timestamp TS]
"""
import hashlib
import json
import os
import shutil
import sys
import time

# 需要随资源根存放的数据子目录
DATA_SUBDIRS = ('instance', 'config', 'mcp', 'skills', 'shared')

# 锚点目录下的迁移记录文件名
_MARKER_NAME = '.data_root_migrated.json'


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _collect(root):
    """收集目录清单：返回 (files, dirs)。

    files: {posix 相对路径: ('file', size, sha256) | ('link', target)}
    dirs:  posix 相对路径集合（含空目录）
    """
    files = {}
    dirs = set()
    for cur, _dirnames, filenames in os.walk(root):
        rel_cur = os.path.relpath(cur, root)
        if rel_cur != '.':
            dirs.add(rel_cur.replace(os.sep, '/'))
        for fn in filenames:
            abs_path = os.path.join(cur, fn)
            rel = os.path.relpath(abs_path, root).replace(os.sep, '/')
            if os.path.islink(abs_path):
                files[rel] = ('link', os.readlink(abs_path))
            else:
                files[rel] = ('file', os.path.getsize(abs_path), _sha256(abs_path))
    return files, dirs


def _dir_has_content(path):
    """目录存在且非空（含仅隐藏文件）。"""
    if not os.path.isdir(path):
        return False
    try:
        return bool(os.listdir(path))
    except OSError:
        return True


def _unique_path(path):
    """若备份/临时路径已存在则追加序号，避免覆盖历史备份。"""
    if not os.path.lexists(path):
        return path
    n = 1
    while os.path.lexists(f'{path}-{n}'):
        n += 1
    return f'{path}-{n}'


def _load_marker(anchor_dir):
    marker_path = os.path.join(anchor_dir, _MARKER_NAME)
    if not os.path.isfile(marker_path):
        return {}
    try:
        with open(marker_path, 'r', encoding='utf-8') as f:
            data = json.load(f) or {}
        migrated = data.get('migrated')
        return migrated if isinstance(migrated, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_marker(anchor_dir, migrated):
    marker_path = os.path.join(anchor_dir, _MARKER_NAME)
    payload = {'version': 1, 'migrated': migrated}
    tmp_path = _unique_path(marker_path + '.tmp')
    try:
        os.makedirs(anchor_dir, exist_ok=True)
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, marker_path)
        return True
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        return False


def _same_path(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def migrate_legacy_data(anchor_dir, resource_dir, *, prefer_legacy=False,
                        respect_marker=True, timestamp=None):
    """把 anchor_dir 下的旧版数据目录安全复制到 resource_dir。

    返回报告 dict：
    {
      'anchor_dir', 'resource_path', 'timestamp',
      'migrated': [{'name','source','target','files','bytes'}],
      'skipped':  [{'name','reason'}],   # already_migrated / target_non_empty / target_not_dir / same_root
      'backups':  [{'name','from','to'}],
      'errors':   ['name: 错误信息'],
      'marker_written': bool,
    }
    任何 errors 非空都表示有目录未能安全迁入（目标未被破坏，源目录保持原样）。
    """
    anchor_dir = os.path.abspath(anchor_dir)
    resource_dir = os.path.abspath(resource_dir)
    ts = timestamp or time.strftime('%Y%m%d%H%M%S')
    report = {
        'anchor_dir': anchor_dir,
        'resource_path': resource_dir,
        'timestamp': ts,
        'migrated': [],
        'skipped': [],
        'backups': [],
        'errors': [],
        'marker_written': False,
    }

    if _same_path(anchor_dir, resource_dir):
        for name in DATA_SUBDIRS:
            if os.path.isdir(os.path.join(anchor_dir, name)):
                report['skipped'].append({'name': name, 'reason': 'same_root'})
        return report

    marker = _load_marker(anchor_dir) if respect_marker else {}
    marker_dirty = False

    for name in DATA_SUBDIRS:
        src = os.path.join(anchor_dir, name)
        dst = os.path.join(resource_dir, name)

        if not os.path.isdir(src):
            continue
        if _same_path(src, dst):
            report['skipped'].append({'name': name, 'reason': 'same_root'})
            continue
        if respect_marker and name in marker:
            report['skipped'].append({'name': name, 'reason': 'already_migrated'})
            continue

        backup_path = None
        try:
            if os.path.isdir(dst) and os.listdir(dst):
                if not prefer_legacy:
                    report['skipped'].append({'name': name, 'reason': 'target_non_empty'})
                    continue
                backup_path = _unique_path(f'{dst}.pre-migration-{ts}')
                os.rename(dst, backup_path)
                report['backups'].append({'name': name, 'from': dst, 'to': backup_path})
            elif os.path.exists(dst):
                if os.path.isdir(dst):
                    # 空目录：确认确实为空后移除，由原子落位接管
                    os.rmdir(dst)
                else:
                    if not prefer_legacy:
                        report['skipped'].append({'name': name, 'reason': 'target_not_dir'})
                        continue
                    backup_path = _unique_path(f'{dst}.pre-migration-{ts}')
                    os.rename(dst, backup_path)
                    report['backups'].append({'name': name, 'from': dst, 'to': backup_path})

            os.makedirs(resource_dir, exist_ok=True)
            stage = _unique_path(f'{dst}.migrating-{ts}-{os.getpid()}')
            try:
                shutil.copytree(src, stage, symlinks=True)
                src_files, src_dirs = _collect(src)
                dst_files, dst_dirs = _collect(stage)
                if src_files != dst_files or src_dirs != dst_dirs:
                    raise RuntimeError('复制校验失败：文件清单或内容哈希不一致')
                os.replace(stage, dst)
            except Exception:
                shutil.rmtree(stage, ignore_errors=True)
                raise

            total_bytes = sum(v[1] for v in src_files.values() if v[0] == 'file')
            report['migrated'].append({
                'name': name,
                'source': src,
                'target': dst,
                'files': len(src_files),
                'bytes': total_bytes,
            })
            marker[name] = {
                'source': src,
                'target': dst,
                'timestamp': ts,
                'files': len(src_files),
            }
            marker_dirty = True
        except Exception as e:  # noqa: BLE001 - 迁移失败需记录并保留源数据
            # 目标已落位前失败：若先前把旧目标改名备份过则恢复回去
            if backup_path and not os.path.exists(dst) and os.path.exists(backup_path):
                try:
                    os.rename(backup_path, dst)
                    report['backups'] = [
                        b for b in report['backups'] if b.get('to') != backup_path]
                except OSError:
                    pass
            report['errors'].append(f'{name}: {e}')

    if marker_dirty:
        report['marker_written'] = _save_marker(anchor_dir, marker)

    return report


def _is_dir_link(path):
    """路径是否为符号链接或 Windows junction（兼容 Python 3.10）。"""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction is not None:
        try:
            return bool(isjunction(path))
        except OSError:
            return False
    if os.name == 'nt':
        try:
            import ctypes
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
            return attrs not in (-1, 0xFFFFFFFF) and bool(attrs & 0x400)
        except Exception:  # noqa: BLE001 - 检测失败按普通目录处理
            return False
    return False


def _same_real_path(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        pass
    try:
        return _same_path(os.path.realpath(a), os.path.realpath(b))
    except OSError:
        return _same_path(a, b)


def _create_dir_link(link_path, target_path):
    """在 link_path 创建指向 target_path 的目录链接（Windows 用 junction）。"""
    os.makedirs(os.path.dirname(link_path), exist_ok=True)
    if os.name == 'nt':
        import subprocess
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        result = subprocess.run(
            ['cmd', '/c', 'mklink', '/J', link_path, target_path],
            capture_output=True, creationflags=flags,
        )
        if result.returncode != 0:
            raw = result.stderr or result.stdout or b'mklink /J failed'
            detail = raw.decode('gbk', errors='replace').strip()
            raise OSError(detail)
    else:
        os.symlink(target_path, link_path, target_is_directory=True)


def _migrate_dir_to_shared(resource_dir, name, *, timestamp=None, create_link=True):
    """把旧版 <resource>/<name> 合并到 <resource>/shared/<name> 并保留兼容链接。

    流程：
    1. 把旧目录中目标缺失的文件复制过去并逐文件 sha256 校验；
       目标已存在且内容不同的记为 conflicts，不覆盖；
    2. 旧目录整体改名为 <resource>/<name>.pre-shared-<timestamp> 备份（数据不丢）；
    3. 在旧路径创建指向共享目录的 junction/symlink，兼容仍读取旧路径的智能体。
    返回报告 dict；已链接/已无旧目录时幂等返回。
    """
    resource_dir = os.path.abspath(resource_dir)
    ts = timestamp or time.strftime('%Y%m%d%H%M%S')
    src = os.path.join(resource_dir, name)
    dst = os.path.join(resource_dir, 'shared', name)
    report = {
        'resource_path': resource_dir,
        'source': src,
        'target': dst,
        'timestamp': ts,
        'status': '',
        'copied': [],
        'conflicts': [],
        'backup': None,
        'link_created': False,
        'link_error': '',
        'errors': [],
    }

    try:
        os.makedirs(dst, exist_ok=True)
        if not os.path.lexists(src):
            if create_link:
                _create_dir_link(src, dst)
                report['link_created'] = True
                report['status'] = 'link_created'
            else:
                report['status'] = 'target_only'
            return report

        if _is_dir_link(src):
            if os.path.isdir(src) and _same_real_path(src, dst):
                report['status'] = 'already_linked'
            else:
                report['status'] = 'skipped_foreign_link'
            return report

        if not os.path.isdir(src):
            report['status'] = 'skipped_not_dir'
            return report

        src_files, src_dirs = _collect(src)
        copied = []
        conflicts = []
        for rel, info in src_files.items():
            src_path = os.path.join(src, *rel.split('/'))
            dst_path = os.path.join(dst, *rel.split('/'))
            if os.path.exists(dst_path):
                if info[0] == 'file' and os.path.isfile(dst_path) \
                        and _sha256(dst_path) == info[2]:
                    continue
                conflicts.append(rel)
                continue
            os.makedirs(os.path.dirname(dst_path), exist_ok=True)
            if info[0] == 'link':
                os.symlink(info[1], dst_path)
            else:
                shutil.copy2(src_path, dst_path)
            copied.append(rel)

        for rel_dir in sorted(src_dirs):
            os.makedirs(os.path.join(dst, *rel_dir.split('/')), exist_ok=True)

        for rel in copied:
            src_path = os.path.join(src, *rel.split('/'))
            dst_path = os.path.join(dst, *rel.split('/'))
            if os.path.islink(src_path):
                if os.readlink(src_path) != os.readlink(dst_path):
                    raise RuntimeError(f'复制校验失败（链接不一致）: {rel}')
            elif _sha256(src_path) != _sha256(dst_path):
                raise RuntimeError(f'复制校验失败（哈希不一致）: {rel}')

        report['copied'] = copied
        report['conflicts'] = conflicts

        backup_dir = _unique_path(
            os.path.join(resource_dir, f'{name}.pre-shared-{ts}'))
        os.rename(src, backup_dir)
        report['backup'] = backup_dir

        if create_link:
            try:
                _create_dir_link(src, dst)
                report['link_created'] = True
            except Exception as e:  # noqa: BLE001 - 链接失败回滚旧目录，不阻塞启动
                try:
                    os.rename(backup_dir, src)
                    report['backup'] = None
                except OSError:
                    pass
                report['link_error'] = str(e)
                report['status'] = 'migrated_no_link'
                return report

        report['status'] = 'migrated'
    except Exception as e:  # noqa: BLE001 - 迁移失败需保留旧目录并上报
        report['errors'].append(str(e))
        report['status'] = 'error'

    return report


def migrate_skills_to_shared(resource_dir, *, timestamp=None, create_link=True):
    """把旧版 <resource>/skills 合并到全局共享技能目录并保留兼容链接。"""
    return _migrate_dir_to_shared(
        resource_dir, 'skills', timestamp=timestamp, create_link=create_link)


def migrate_mcp_to_shared(resource_dir, *, timestamp=None, create_link=True):
    """把旧版 <resource>/mcp 合并到全局共享 MCP 目录并保留兼容链接。"""
    return _migrate_dir_to_shared(
        resource_dir, 'mcp', timestamp=timestamp, create_link=create_link)


# 外部智能体（DSH）稳定技能入口：固定在锚点下，不随 RESOURCE_BASE_PATH 变化
def stable_skills_link_path(anchor_dir=None):
    if not anchor_dir:
        try:
            from config import Config
            anchor_dir = Config.USER_DATA_DIR
        except Exception:
            anchor_dir = os.path.join(os.path.expanduser('~'), '.personllmwiki')
    return os.path.join(anchor_dir, 'links', 'skills')


def _remove_dir_link(path):
    """仅删除 junction/symlink 本身，不触碰链接目标。"""
    if os.path.islink(path):
        os.unlink(path)
    else:
        try:
            os.rmdir(path)
        except OSError:
            os.unlink(path)


def sync_stable_skills_link(target_path=None, link_path=None):
    """维护锚点稳定技能入口，使其始终指向当前共享技能目录。

    更换 RESOURCE_BASE_PATH 并重启后，外部智能体仍读取同一 link_path 即可加载
    新的 shared/skills，无需修改自身配置。幂等；link_path 为真实目录时拒绝覆盖。
    """
    report = {'link_path': '', 'target_path': '', 'status': '', 'error': ''}
    try:
        if not target_path:
            from config import Config
            target_path = Config.SKILLS_DIR
        if not link_path:
            link_path = stable_skills_link_path()
        target_path = os.path.abspath(target_path)
        link_path = os.path.abspath(link_path)
        report.update(link_path=link_path, target_path=target_path)

        if os.path.normcase(link_path) == os.path.normcase(target_path):
            report['status'] = 'already_linked'
            return report

        os.makedirs(target_path, exist_ok=True)
        existed = os.path.lexists(link_path)
        if existed:
            if not _is_dir_link(link_path):
                report['status'] = 'skipped_not_link'
                report['error'] = f'稳定入口路径已是普通文件/目录，拒绝覆盖: {link_path}'
                return report
            try:
                if os.path.isdir(link_path) and _same_real_path(link_path, target_path):
                    report['status'] = 'already_linked'
                    return report
            except OSError:
                pass
            _remove_dir_link(link_path)

        _create_dir_link(link_path, target_path)
        report['status'] = 'updated' if existed else 'created'
    except Exception as e:  # noqa: BLE001 链接失败不应阻塞启动
        report['status'] = 'error'
        report['error'] = str(e)
    return report


def _parse_args(argv):
    import argparse
    parser = argparse.ArgumentParser(description='把旧数据目录安全迁入资源目录')
    parser.add_argument('--anchor', help='锚点目录（默认 Config.USER_DATA_DIR）')
    parser.add_argument('--resource', help='资源根目录（默认 Config.RESOURCE_BASE_PATH）')
    parser.add_argument('--prefer-legacy', action='store_true',
                        help='目标非空时先改名备份旧目标，再用锚点数据落位')
    parser.add_argument('--ignore-marker', action='store_true',
                        help='忽略锚点迁移记录，允许重新迁移')
    parser.add_argument('--skills-to-shared', action='store_true',
                        help='把 <resource>/skills 合并进 shared/skills 并建兼容链接')
    parser.add_argument('--mcp-to-shared', action='store_true',
                        help='把 <resource>/mcp 合并进 shared/mcp 并建兼容链接')
    parser.add_argument('--timestamp', help='自定义时间戳（用于备份/临时目录命名）')
    return parser.parse_args(argv)


def main(argv=None):
    args = _parse_args(argv)
    if args.anchor and args.resource:
        anchor, resource = args.anchor, args.resource
    else:
        from config import Config
        anchor = args.anchor or Config.USER_DATA_DIR
        resource = args.resource or Config.RESOURCE_BASE_PATH

    report = migrate_legacy_data(
        anchor,
        resource,
        prefer_legacy=args.prefer_legacy,
        respect_marker=not args.ignore_marker,
        timestamp=args.timestamp,
    )
    payload = dict(report)
    shared_errors = []
    if args.skills_to_shared:
        skills_report = migrate_skills_to_shared(
            resource, timestamp=args.timestamp)
        payload['skills_to_shared'] = skills_report
        shared_errors += skills_report.get('errors') or []
    if args.mcp_to_shared:
        mcp_report = migrate_mcp_to_shared(
            resource, timestamp=args.timestamp)
        payload['mcp_to_shared'] = mcp_report
        shared_errors += mcp_report.get('errors') or []
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1 if report['errors'] or shared_errors else 0


if __name__ == '__main__':
    sys.exit(main())
