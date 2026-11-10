"""window_geometry 纯几何函数单测。

覆盖 KL-1.2.3-02 的恢复坐标校验收紧，回归锚点为线上坏值
`[1220, -168, 3502, 2018] → None`。
"""
import pytest

from common.window_geometry import validate_restore_bounds

# 主屏单显示器度量：2560×1440 @ (0,0)
MAIN = dict(vx=0, vy=0, vx2=2560, vy2=1440)


class TestValidateRestoreBounds:
    def test_online_bad_value_rejected(self):
        """线上坏值 [1220, -168, 3502, 2018] → None（回归锚点）。"""
        assert validate_restore_bounds([1220, -168, 3502, 2018], **MAIN) is None

    def test_valid_bounds_returned_unchanged(self):
        """正常坐标 [813, 0, 1837, 1239] → 原样返回。"""
        assert validate_restore_bounds([813, 0, 1837, 1239], **MAIN) == \
            (813, 0, 1837, 1239)

    def test_top_touching_top_edge_valid(self):
        """顶栏贴屏幕最上沿（top == vy）→ 有效。"""
        assert validate_restore_bounds([100, 0, 1100, 600], **MAIN) == \
            (100, 0, 1100, 600)

    def test_right_overflow_but_visible_still_valid(self):
        """右边越界但交集 ≥ min_w×min_h → 仍有效（水平越界交拖动钳制处理）。"""
        assert validate_restore_bounds([2000, 100, 3500, 500], **MAIN) == \
            (2000, 100, 3500, 500)

    def test_none_input_returns_none(self):
        assert validate_restore_bounds(None, **MAIN) is None

    def test_degenerate_bounds_return_none(self):
        """宽度或高度非正 → None。"""
        assert validate_restore_bounds([100, 0, 100, 600], **MAIN) is None
        assert validate_restore_bounds([100, 0, 1100, 0], **MAIN) is None
