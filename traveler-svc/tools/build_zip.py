"""发布打包脚本（v1.5.0 P4 · R4.4/D29）。

用法（在 traveler-svc/ 下执行）：
    python tools/build_zip.py

产出 dist/traveler-svc-<VERSION>.zip：
- 顶层目录 traveler-svc/（解压即用）；
- 含 app.py / settings.py / extensions.py / VERSION / pytest.ini /
  domain / runtime / mcp_server / web / seed / tests / tools；
- 排除 __pycache__/、.pytest_cache/、*.log、本地 traveler.db（A19）；
- 版本号取 VERSION 文件（Python 二进制读写，无 BOM——§10 第 4 轮教训）。

不做自动升级：升级 = 解压新版 zip 到新目录后重跑（README「发布与升级」）。
"""
import os
import re
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 排除规则（A19）：缓存 / 测试缓存 / 日志 / 本地数据库 / 构建产物
EXCLUDE_DIRS = {'__pycache__', '.pytest_cache', 'dist', '.git', '.idea', '.vscode'}
EXCLUDE_FILES = {'traveler.db', '.coverage'}


def _excluded(name):
    return (name in EXCLUDE_DIRS or name in EXCLUDE_FILES
            or name.endswith(('.log', '.db', '.pyc')))


def main():
    with open(os.path.join(ROOT, 'VERSION'), 'rb') as f:
        version = f.read().decode('ascii').lstrip('\ufeff').strip()
    assert re.fullmatch(r'\d+\.\d+\.\d+', version), 'VERSION 非法: %r' % version

    dist = os.path.join(ROOT, 'dist')
    os.makedirs(dist, exist_ok=True)
    out = os.path.join(dist, 'traveler-svc-%s.zip' % version)

    count = 0
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for base, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if not _excluded(d)]
            for name in sorted(files):
                if _excluded(name):
                    continue
                path = os.path.join(base, name)
                arc = os.path.join('traveler-svc', os.path.relpath(path, ROOT))
                z.write(path, arc)
                count += 1

    print('OK %s（%d 个文件，版本 %s）' % (out, count, version))


if __name__ == '__main__':
    main()
