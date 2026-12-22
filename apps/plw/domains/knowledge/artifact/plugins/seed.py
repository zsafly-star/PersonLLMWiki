"""把随包插件复制到用户资源目录（幂等、不覆盖用户改过的版本）。"""
import os
import shutil

from config import Config


def ensure_seed_plugins():
    src_root = os.path.join(Config.SEED_DIR, 'plugins')
    if not os.path.isdir(src_root):
        return []
    copied = []
    os.makedirs(Config.PLUGIN_PATH, exist_ok=True)
    for name in sorted(os.listdir(src_root)):
        src = os.path.join(src_root, name)
        dst = os.path.join(Config.PLUGIN_PATH, name)
        if not os.path.isdir(src) or os.path.exists(dst):
            continue
        try:
            shutil.copytree(src, dst)
            copied.append(name)
        except OSError:
            continue
    return copied
