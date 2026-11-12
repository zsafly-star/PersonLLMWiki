"""common/paths.py 两套锚点函数测试（v1.7.0 R5d）。

repo_root() 找含 VERSION 的目录（仓库根）；app_dir() 找同时含 app.py 与 config.py
的目录（app 代码目录）。后端目录改名（移到 apps/plw）后这两套锚点必须仍成立——靠标记文件
上溯，不靠固定层数，因此删/移目录能复现"找不到"的失败分支。
"""
import os

import pytest

from common.paths import app_dir, repo_root


def test_repo_root_points_to_dir_with_version_marker():
    root = repo_root(__file__)
    assert os.path.isfile(os.path.join(root, 'VERSION'))


def test_app_dir_points_to_dir_with_app_py_and_config_py():
    plw_dir = os.path.join(repo_root(__file__), 'apps', 'plw')
    # 从任意子目录上溯，都应收敛到 apps/plw（app.py + config.py 所在）
    assert app_dir(os.path.join(plw_dir, 'modules', 'wiki')) == plw_dir
    assert app_dir(plw_dir) == plw_dir


def test_repo_root_raises_without_version_marker(tmp_path):
    with pytest.raises(RuntimeError):
        repo_root(str(tmp_path))


def test_app_dir_raises_without_app_py_and_config_py(tmp_path):
    with pytest.raises(RuntimeError):
        app_dir(str(tmp_path))
