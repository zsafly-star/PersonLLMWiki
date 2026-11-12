"""版本位一致性校验（v1.7.0 R5d）。

真源 = 根 VERSION（x.y.z 三段数字）。校验：
  1) VERSION 是 3 段数字（x.y.z）；
  2) 运行期 config.APP_VERSION == VERSION（防止 APP_VERSION 再被硬编码）；
  3) versions.json 的 latest 形如 x.y.z（发布清单，只查形态、不要求等于 VERSION）。

app_version.txt 是 4 段构建号、由 build_desktop.py 生成，不参与校验。
改坏 VERSION（格式错 / 与 APP_VERSION 不一致）时非零退出。

用法：
  python packaging/sync_version.py
"""

import json
import os
import re
import sys

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(THIS_DIR)      # 仓库根
PLW_DIR = os.path.join(PROJECT_DIR, 'apps', 'plw')

_VERSION_RE = re.compile(r'^\d+\.\d+\.\d+$')


def _read(path):
    with open(path, 'r', encoding='utf-8') as f:
        return f.read().strip()


def main():
    errors = []
    version = None
    app_version = None

    version_path = os.path.join(PROJECT_DIR, 'VERSION')
    if not os.path.isfile(version_path):
        errors.append('缺根 VERSION 文件')
    else:
        version = _read(version_path)
        if not _VERSION_RE.match(version):
            errors.append(f'VERSION 不是 3 段数字（x.y.z）：{version!r}')

    # 运行期 APP_VERSION：从 apps/plw 导入 config（config 启动时读根 VERSION）
    if PLW_DIR not in sys.path:
        sys.path.insert(0, PLW_DIR)
    try:
        import config
        app_version = config.APP_VERSION
    except Exception as e:
        errors.append(f'无法导入 config.APP_VERSION：{e}')

    if app_version is not None and version is not None:
        if app_version != version:
            errors.append(f'APP_VERSION({app_version!r}) != VERSION({version!r})')

    versions_json = os.path.join(PROJECT_DIR, 'versions.json')
    if os.path.isfile(versions_json):
        try:
            with open(versions_json, 'r', encoding='utf-8') as f:
                data = json.load(f)
            latest = data.get('latest')
            if not isinstance(latest, str) or not _VERSION_RE.match(latest):
                errors.append(f'versions.json latest 不是 x.y.z：{latest!r}')
        except Exception as e:
            errors.append(f'versions.json 解析失败：{e}')

    if errors:
        for e in errors:
            print(f'[sync_version] ERROR: {e}')
        print(f'[sync_version] VERSION={version!r} APP_VERSION={app_version!r}')
        return 1

    print(f'[sync_version] OK: VERSION={version!r} APP_VERSION={app_version!r}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
