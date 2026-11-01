"""套件级泄漏检查（v1.5.0 P2 · R2.6②，§10 观察项 5）。

跑完整 traveler-svc 测试套件前后，对真实数据根（默认 ~/.traveler）做
「文件清单 + sha256」快照比对，两者必须完全一致——证明测试不再向真实
数据根写出任何文件。

用法（在 traveler-svc/ 目录下；跑之前先停掉常驻的 traveler-svc）：

    python tests/check_no_leak.py

退出码：0 = 无泄漏且套件全绿；1 = 有差异或套件失败（差异明细打印到 stdout）。
"""
import hashlib
import os
import subprocess
import sys

_SVC_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HOME = os.path.expanduser(os.environ.get(
    'TRAVELER_SVC_HOME', os.path.join('~', '.traveler')))


def snapshot(root):
    """{相对路径: sha256}；目录不存在返回空 dict。"""
    items = {}
    if not os.path.isdir(root):
        return items
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            try:
                with open(path, 'rb') as f:
                    digest = hashlib.sha256(f.read()).hexdigest()
            except OSError:
                digest = '<unreadable>'
            items[os.path.relpath(path, root)] = digest
    return items


def main():
    before = snapshot(_HOME)
    proc = subprocess.run(
        [sys.executable, '-m', 'pytest', 'tests', '-q'],
        cwd=_SVC_ROOT)
    after = snapshot(_HOME)

    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(k for k in set(before) & set(after)
                     if before[k] != after[k])
    leak = bool(added or removed or changed)

    print('\n[check_no_leak] 数据根: %s' % _HOME)
    print('[check_no_leak] before=%d files, after=%d files'
          % (len(before), len(after)))
    for label, keys in (('新增', added), ('删除', removed), ('变更', changed)):
        for k in keys:
            print('[check_no_leak] %s: %s' % (label, k))

    if leak:
        print('[check_no_leak] FAIL：测试泄漏到了真实数据根')
        return 1
    if proc.returncode != 0:
        print('[check_no_leak] FAIL：测试套件未全绿（exit=%d）' % proc.returncode)
        return 1
    print('[check_no_leak] PASS：真实数据根前后一致，套件全绿')
    return 0


if __name__ == '__main__':
    sys.exit(main())
