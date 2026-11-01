"""随工单转发蓝图（v1.5.0 P1 R1.4）。

traveler 子系统已独立为 traveler-svc（本仓 traveler-svc/ 目录，自包含服务，
默认 http://127.0.0.1:8091，见 Config.TRAVELER_SVC_URL）。PLW 侧：

- /traveler 与 /traveler/<path:sub>：探活可达 → 302 保路径+query 转发
  （供 shell iframe 与浏览器书签跟随）；不可达 → 200 提示页（告知起服务命令）。
- /api/ops/status、/api/ops/attention：直接 302（fetch 自动跟随；服务不可达时
  fetch 进 catch，与原 404 时 shell.js 隐藏徽章的行为等价）。

历史数据不迁移删除：PLW 库 traveler_chat/traveler_event/traveler_run 三张旧表
保留不动，数据迁出用 traveler-svc/tools/import_from_plw.py。
"""
from flask import Blueprint, redirect, request

from config import Config

traveler_bp = Blueprint('traveler', __name__)


def _svc_alive():
    """探活 traveler-svc（0.5s 超时，任何 HTTP 响应即存活；仅页面路由使用）。"""
    import urllib.request
    try:
        with urllib.request.urlopen(
                Config.TRAVELER_SVC_URL.rstrip('/') + '/traveler', timeout=0.5):
            return True
    except Exception:
        return False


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
    '<p>随工单子系统自 v1.5.0 起独立运行，请在仓库根目录执行：</p>'
    '<p><code>cd traveler-svc &amp;&amp; python -m app</code></p>'
    '<p>默认地址 <code>%(url)s</code>（可用 TRAVELER_SVC_URL 配置），'
    '启动后刷新本页即可。</p>'
    '<p>历史数据导入：<code>python tools/import_from_plw.py</code></p>'
    '</div></body></html>'
)


@traveler_bp.route('/traveler')
@traveler_bp.route('/traveler/<path:sub>')
def forward_page(sub=''):
    if not _svc_alive():
        return _FALLBACK_HTML % {'url': Config.TRAVELER_SVC_URL}, 200
    return redirect(_svc_url(request.full_path), code=302)


@traveler_bp.route('/api/ops/status')
def forward_ops_status():
    return redirect(_svc_url('/api/ops/status'), code=302)


@traveler_bp.route('/api/ops/attention')
def forward_ops_attention():
    return redirect(_svc_url('/api/ops/attention'), code=302)


__all__ = ['traveler_bp']
