"""发布位机检（v1.5.0 P4 · R4.4，A19 的 zip 部分；不进 pytest）。

用法（在 traveler-svc/ 下执行）：
    python tests/check_release.py

断言（§14.5 A19 前半）：
1. dist/traveler-svc-<VERSION>.zip 存在；
2. 顶层目录只有 traveler-svc/；
3. 名单里没有 __pycache__ / .pytest_cache / *.log / 本地 traveler.db；
4. zip 内 VERSION 与工作区 VERSION 文件一致且无 BOM（v1.5.1 P1 起动态取，0.4.0）；
5. tests/ 与 seed/ 都在。

（A19 后半——解压到临时目录 `python -m app` 起服务——见 §10 记录的
手动步骤，端口 18097。）
"""
import io
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 动态取发布位（v1.5.1 P1：0.3.0 → 0.4.0；此后随 VERSION 文件走，不再硬编码）
VERSION = open(os.path.join(ROOT, 'VERSION'), 'r',
               encoding='utf-8').read().lstrip('\ufeff').strip()

FORBIDDEN = ('__pycache__', '.pytest_cache', '.log', '.db')


def main():
    problems = []

    dist = os.path.join(ROOT, 'dist', 'traveler-svc-%s.zip' % VERSION)
    if not os.path.exists(dist):
        print('FAIL zip 不存在: %s' % dist)
        sys.exit(1)

    with zipfile.ZipFile(dist) as z:
        names = z.namelist()

        # 顶层只有 traveler-svc/
        tops = {n.split('/', 1)[0] for n in names}
        if tops != {'traveler-svc'}:
            problems.append('顶层目录异常: %s' % tops)

        # 禁入名单零命中
        bad = [n for n in names
               if any(p in n for p in FORBIDDEN)]
        if bad:
            problems.append('夹带 %d 个违禁文件，如 %s' % (len(bad), bad[:3]))

        # zip 内 VERSION：与工作区一致且无 BOM
        v = z.read('traveler-svc/VERSION')
        if not v.startswith(VERSION.encode('utf-8')) or v.startswith(b'\xef\xbb\xbf'):
            problems.append('zip 内 VERSION 异常: %r' % v[:16])

        # tests/ 与 seed/ 在包里
        for d in ('tests/', 'seed/'):
            if not any(n.startswith('traveler-svc/' + d) for n in names):
                problems.append('缺目录 %s' % d)

        # 工作区 VERSION 同步核对（防 zip 与源码不一致）
        local = open(os.path.join(ROOT, 'VERSION'), 'rb').read()
        if local != v:
            problems.append('工作区 VERSION %r != zip 内 %r' % (local, v))

    if problems:
        for p in problems:
            print('FAIL ' + p)
        sys.exit(1)
    print('PASS A19 zip 机检：%s（%d 个条目，顶层 traveler-svc/，'
          '无缓存/日志/本地库，VERSION=%s 无 BOM，含 tests/ seed/）'
          % (os.path.basename(dist), len(names), VERSION))


if __name__ == '__main__':
    main()
