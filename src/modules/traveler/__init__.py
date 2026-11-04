"""随工单转发蓝图（v1.5.0 P1 R1.4；R1.7 按需拉起）。

traveler 子系统已独立为 traveler-svc（本仓 traveler-svc/ 目录，自包含服务，
默认 http://127.0.0.1:8091，见 Config.TRAVELER_SVC_URL）。PLW 侧：

- /traveler 与 /traveler/<path:sub>：ensure_svc()（探活失败先按需拉起一次，
  TRAVELER_SVC_AUTOSTART=0 关闭）→ 可达则 302 保路径+query 转发；仍不可达
  → 200 提示页（带 reason，说明为什么没起来）。
- /api/ops/status、/api/ops/attention：直接 302，**不触发拉起**（避免 fetch
  触发 spawn；不可达时 fetch 进 catch，与原 404 时 shell.js 隐藏徽章等价）。

历史数据不迁移删除：PLW 库 traveler_chat/traveler_event/traveler_run 三张旧表
保留不动，数据迁出用 traveler-svc/tools/import_from_plw.py。
"""
from flask import Blueprint, jsonify, redirect, request

from config import Config
from modules.traveler.svc import ensure_svc, pending_hint

traveler_bp = Blueprint('traveler', __name__)


def _svc_alive():
    """探活（保留为模块级入口，供旧调用方/测试引用）。"""
    from modules.traveler.svc import svc_alive
    return svc_alive()


def _svc_url(path_with_query):
    """拼接目标 URL：保路径与 query（request.full_path 末尾可能带 ?，剥掉）。"""
    target = Config.TRAVELER_SVC_URL.rstrip('/') + path_with_query
    return target[:-1] if target.endswith('?') else target


_FALLBACK_HTML = (
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">'
    '<title>随工单服务未启动</title>'
    '<style>body{font-family:"Microsoft YaHei UI",system-ui,sans-serif;'
    'background:#F8FAFC;color:#1E293B;display:flex;align-items:center;'
    'justify-content:center;height:100vh;margin:0}'
    '.card{background:#fff;border:1px solid #E2E8F0;border-radius:12px;'
    'padding:32px 40px;max-width:480px;text-align:center}'
    'code{background:#F1F5F9;border-radius:6px;padding:2px 8px;font-size:13px}'
    'h1{font-size:17px;margin:0 0 12px}p{font-size:13px;color:#475569;'
    'line-height:1.8;margin:6px 0}</style></head><body><div class="card">'
    '<h1>随工单已独立为 traveler-svc，当前未启动</h1>'
    '<p>未自动拉起原因：<code>%(reason)s</code></p>'
    '<p>随工单子系统自 v1.5.0 起独立运行，可手动在仓库根目录执行：</p>'
    '<p><code>cd traveler-svc &amp;&amp; python -m app</code></p>'
    '<p>默认地址 <code>%(url)s</code>（可用 TRAVELER_SVC_URL 配置），'
    '启动后刷新本页即可。</p>'
    '<p>历史数据导入：<code>python tools/import_from_plw.py</code></p>'
    '</div></body></html>'
)


@traveler_bp.route('/traveler')
@traveler_bp.route('/traveler/<path:sub>')
def forward_page(sub=''):
    alive, _started, detail = ensure_svc()
    if not alive:
        return _FALLBACK_HTML % {'url': Config.TRAVELER_SVC_URL,
                                 'reason': detail}, 200
    return redirect(_svc_url(request.full_path), code=302)


@traveler_bp.route('/api/ops/status')
def forward_ops_status():
    return redirect(_svc_url('/api/ops/status'), code=302)


@traveler_bp.route('/api/ops/attention')
def forward_ops_attention():
    return redirect(_svc_url('/api/ops/attention'), code=302)


@traveler_bp.route('/api/traveler/svc_hint')
def svc_hint():
    """版本一致性提示（v1.5.3）：只读当前提示，**不触发拉起**。"""
    return jsonify({'code': 200, 'data': {'hint': pending_hint()}})


__all__ = ['traveler_bp']
