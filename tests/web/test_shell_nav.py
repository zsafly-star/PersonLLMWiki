"""v1.6.0 P1 壳导航回归（§3.5 可机检部分）。

- A3：frag/非 frag 分侧标记（PLW 侧）
- R1.4/R1.5：shell-nav.js 源级检查——v2.1 随 agent 域/shell-nav.js 裁撤整体退役
- A14（复核新增）：customConfirm/customAlert/showToast 单一实现 dialog.js，
  壳与非 frag 整页都引；frag 片段不带（由壳文档作用域提供）

v1.7.0 R5b：frag/非 frag 断言随页面下线改判为 302 + Location（见 TestFragMarkers）。
v2.1：shell-nav.js 与 /todo 路由随 agent/todo 域裁撤移除，TestShellNavSource 退役。
"""


class TestFragMarkers:
    """v1.7.0 R5b：frag=1 随页面下线（/article /wiki /settings 均 302 到 /app/*）。

    原 A3 frag/非 frag 互斥断言改判为 302 + Location（保强度）；frag 分支本身在步5
    收敛 base.html 时移除。改判记录见 task/v1.7.0.md §19.3。
    """

    def test_article_frag_redirects_to_app(self, client_full):
        resp = client_full.get('/article?frag=1')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/app/article')

    def test_article_full_redirects_to_app(self, client_full):
        resp = client_full.get('/article')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/app/article')

    def test_other_pages_frag_redirects_to_app(self, client_full):
        """原 /wiki、/settings 的 frag 均 302 到对应 /app/*。"""
        cases = {'/wiki': '/app/wiki', '/settings': '/app/settings'}
        for path, target in cases.items():
            resp = client_full.get(path + '?frag=1')
            assert resp.status_code == 302, f'{path} 应 302'
            assert resp.headers['Location'].endswith(target), f'{path} 应跳 {target}'
