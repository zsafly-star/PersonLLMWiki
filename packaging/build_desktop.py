"""桌面版打包编排脚本。

用法：
  python packaging/build_desktop.py              # 自动递增版本号
  python packaging/build_desktop.py 1.0.0.007    # 指定版本号

流程：
  1. 调用 PyInstaller（用 desktop.spec）打 EXE
  2. 复制 seed/ 到输出目录
  3. 调用 Inno Setup（ISCC.exe）打安装包
  4. 产出到 release/ 目录
"""

import glob
import os
import re
import shutil
import subprocess
import sys

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(THIS_DIR)
SRC_DIR = os.path.join(PROJECT_DIR, 'apps', 'plw')
PACKAGING_DIR = THIS_DIR
RELEASE_DIR = os.path.join(PROJECT_DIR, 'release')


def _get_base_version():
    """读取 VERSION 文件获取基础版本号"""
    version_file = os.path.join(PROJECT_DIR, 'VERSION')
    if os.path.isfile(version_file):
        with open(version_file, 'r') as f:
            return f.read().strip()
    return '1.0.0'


def _get_next_build_number(base_version):
    """扫描 installer 目录，返回下一个 build 号（3 位补零）"""
    installer_dir = os.path.join(RELEASE_DIR, 'installer')
    os.makedirs(installer_dir, exist_ok=True)
    
    pattern = re.compile(
        re.escape(f'PersonLLMWiki-Setup-{base_version}.') + r'(\d+)\.exe$')
    max_n = 0
    for f in os.listdir(installer_dir):
        m = pattern.match(f)
        if m:
            n = int(m.group(1))
            if n > max_n:
                max_n = n
    return f'{max_n + 1:03d}'


def auto_version():
    """自动生成下一个版本号"""
    base = _get_base_version()
    build = _get_next_build_number(base)
    return f'{base}.{build}'


def write_app_version(version):
    """生成 app_version.txt（含完整构建号，供安装版运行时读取当前版本）。

    desktop.spec 的 datas 会把它打进 _internal/app_version.txt，
    settings.routes._get_current_version() 在 sys.frozen 时优先读它。
    """
    path = os.path.join(PROJECT_DIR, 'app_version.txt')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(version.strip() + '\n')
    print(f"[build] 已生成 app_version.txt: {version}")
    return path


def _ensure_native_dll_path():
    """把当前 Python 环境的原生运行库目录补进 PATH（PyInstaller 靠 PATH 解析依赖）。

    conda 把 libffi / libssl / sqlite3 等运行库放在 ``<env>\\Library\\bin``（不在 DLLs/），
    未激活 conda shell 直接跑 ``python packaging/build_desktop.py`` 时，PyInstaller 的
    依赖分析找不到这些 DLL，冻结包会缺 ``ffi.dll`` 等 → 启动即
    ``ImportError: DLL load failed while importing _ctypes: 找不到指定的模块``
    （1.4.2.004 实测）。这里显式补齐，让打包结果不依赖调用方是否 activate 过。
    """
    prefixes = [p for p in (sys.prefix, sys.base_prefix, sys.exec_prefix) if p]
    dirs = []
    for prefix in prefixes:
        for sub in (os.path.join('Library', 'bin'),
                    os.path.join('Library', 'usr', 'bin'),
                    'DLLs', ''):
            d = os.path.join(prefix, sub) if sub else prefix
            if os.path.isdir(d) and d not in dirs:
                dirs.append(d)

    parts = [p for p in os.environ.get('PATH', '').split(os.pathsep) if p]
    added = []
    for d in reversed(dirs):  # 依次插到最前，最终顺序：Library\bin → usr\bin → DLLs → 前缀
        if d not in parts:
            parts.insert(0, d)
            added.append(d)
    if added:
        os.environ['PATH'] = os.pathsep.join(parts)
        print(f"[build] PATH 已补充原生运行库目录: {', '.join(added)}")


def run_pyinstaller():
    """调用 PyInstaller 打包"""
    print("[build] === PyInstaller 打包 ===")
    _ensure_native_dll_path()
    spec = os.path.join(PACKAGING_DIR, "desktop.spec")
    cmd = [
        sys.executable, "-m", "PyInstaller",
        spec,
        "--noconfirm",
        "--distpath", os.path.join(RELEASE_DIR, "dist"),
        "--workpath", os.path.join(PACKAGING_DIR, "build"),
    ]
    print(f"[build] 运行: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=SRC_DIR)
    if result.returncode != 0:
        print("[build] PyInstaller 失败！")
        sys.exit(1)

    exe_path = os.path.join(RELEASE_DIR, "dist", "PersonLLMWiki", "PersonLLMWiki.exe")
    if not os.path.isfile(exe_path):
        print(f"[build] 未找到产出 EXE: {exe_path}")
        sys.exit(1)
    print(f"[build] EXE 已生成: {exe_path}")


def copy_seed_to_output():
    """将 seed/ 复制到输出目录（EXE 同级，用于首次播种）"""
    print("[build] === 复制 seed/ 到输出目录 ===")
    seed_src = os.path.join(PROJECT_DIR, 'seed')
    seed_dst = os.path.join(RELEASE_DIR, "dist", "PersonLLMWiki", "seed")

    if not os.path.isdir(seed_src):
        print(f"[build] 警告: 未找到 seed 目录: {seed_src}")
        return

    if os.path.isdir(seed_dst):
        print(f"[build] 移除旧 seed: {seed_dst}")
        shutil.rmtree(seed_dst)

    shutil.copytree(seed_src, seed_dst,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    print(f"[build] seed/ 已复制到: {seed_dst}")


def find_iscc():
    """查找 Inno Setup 编译器 ISCC.exe"""
    # 常见安装路径
    candidates = [
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    # 尝试 PATH
    found = shutil.which("ISCC")
    if found:
        return found
    return None


def run_inno_setup(version):
    """调用 Inno Setup 编译安装包"""
    print("[build] === Inno Setup 打包 ===")
    iscc = find_iscc()
    if not iscc:
        print("[build] 错误: 未找到 ISCC.exe，请安装 Inno Setup 6")
        print("[build] 下载地址: https://jrsoftware.org/isdl.php")
        sys.exit(1)

    iss = os.path.join(PACKAGING_DIR, "installer.iss")
    output_dir = os.path.join(RELEASE_DIR, "installer")
    os.makedirs(output_dir, exist_ok=True)

    cmd = [iscc, f"/DAppVersion={version}", iss]
    print(f"[build] 运行: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=PACKAGING_DIR)
    if result.returncode != 0:
        print("[build] Inno Setup 失败！")
        sys.exit(1)

    installer = os.path.join(output_dir, f"PersonLLMWiki-Setup-{version}.exe")
    if not os.path.isfile(installer):
        print(f"[build] 未找到安装包: {installer}")
        sys.exit(1)

    size_mb = os.path.getsize(installer) / 1024 / 1024
    print(f"\n[build] 安装包已生成:")
    print(f"  路径: {installer}")
    print(f"  大小: {size_mb:.1f} MB")
    return installer


if __name__ == "__main__":
    if len(sys.argv) >= 2:
        version = sys.argv[1]
    else:
        version = auto_version()

    print(f"PersonLLMWiki 桌面版打包工具")
    print(f"版本: {version}")
    print()

    write_app_version(version)
    run_pyinstaller()
    copy_seed_to_output()
    installer_path = run_inno_setup(version)

    print(f"\n[build] 完成！安装包: {installer_path}")
