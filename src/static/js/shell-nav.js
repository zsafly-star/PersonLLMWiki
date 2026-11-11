/* 壳内导航（v1.6.0 P1）：fetch(url?frag=1) → 注入 #pane-inner → 脚本重执行
 * → pushState('/shell?page=…') + popstate + 滚动还原 + 链接拦截（R1.10）
 * + 项目区分组/平铺（R1.7）+ 兜底卡（R1.8）。
 *
 * URL 是唯一真相（D5）：壳内导航一律 pushState '/shell?page=' + encodeURIComponent(path)，
 * 不许 pushState 成裸路径（Q3：否则 F5 掉出壳）。
 * 恢复优先级（Q9）：URL ?page= > sessionStorage > /article；?mode=ops（Q7）
 * 映射为注入 /traveler?tab=run + 高亮「待办（需求）」。
 */
(function () {
    'use strict';
    var pane = document.getElementById('pane');
    var paneInner = document.getElementById('pane-inner');
    var rail = document.querySelector('.rail');
    var projList = document.getElementById('proj-list');
    var projAdd = document.getElementById('proj-add');
    var projViewSeg = document.getElementById('proj-view-seg');
    var projNewChat = document.getElementById('proj-new-chat');

    var LAST_KEY = 'shell:last';
    var VIEW_KEY = 'shell:projview';
    var navSeq = 0;           // 竞态令牌：过期响应丢弃
    var currentPage = null;
    var ticketsOk = true;     // Q4：tickets 拉取失败 → 降级平铺、项目名留空

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function toast(msg) {
        var t = document.getElementById('shell-toast');
        if (!t) return;
        t.textContent = msg;
        t.style.display = 'block';
        clearTimeout(t._timer);
        t._timer = setTimeout(function () { t.style.display = 'none'; }, 2600);
    }

    function relTime(iso) {
        var t = Date.parse(iso);
        if (!t) return '';
        var diff = Date.now() - t;
        if (diff < 0) diff = 0;
        if (diff < 60000) return '刚刚';
        if (diff < 3600000) return Math.floor(diff / 60000) + ' 分钟前';
        if (diff < 86400000) return Math.floor(diff / 3600000) + ' 小时前';
        if (diff < 604800000) return Math.floor(diff / 86400000) + ' 天前';
        var d = new Date(t);
        return (d.getMonth() + 1) + '-' + d.getDate();
    }

    /* ── 滚动还原（R1.6）：#pane 自身 + 第一个内滚元素（PLW 页面在内部列滚动） ── */

    function saveScroll(url) {
        if (!url) return;
        var innerIdx = -1, innerTop = 0;
        var all = paneInner.querySelectorAll('*');
        for (var i = 0; i < all.length; i++) {
            if (all[i].scrollTop > 0) { innerIdx = i; innerTop = all[i].scrollTop; break; }
        }
        var key = 'shell:scroll:' + url;
        try {
            // 当前无可记滚动（恢复尚未完成/刚注入）时不洗掉旧记录
            if (pane.scrollTop === 0 && innerIdx < 0) {
                var old = JSON.parse(sessionStorage.getItem(key) || 'null');
                if (old && (old.innerTop > 0 || old.pane > 0)) return;
            }
            sessionStorage.setItem(key, JSON.stringify({
                pane: pane.scrollTop, innerIdx: innerIdx, innerTop: innerTop,
            }));
        } catch (e) {}
    }

    function restoreScroll(url) {
        var saved = null;
        try { saved = JSON.parse(sessionStorage.getItem('shell:scroll:' + url) || 'null'); } catch (e) {}
        pane.scrollTop = (saved && saved.pane) || 0;
        if (!saved || saved.innerIdx < 0) return;
        var target = saved.innerTop || 0;
        if (!target) return;
        // 虚拟列表类页面异步渲染：单帧设置会被未布局容器吞掉，重试至生效
        var tries = 0;
        function attempt() {
            var el = paneInner.querySelectorAll('*')[saved.innerIdx];
            if (el) {
                el.scrollTop = target;
                if (Math.abs(el.scrollTop - target) < 4) return; // 已生效
            }
            tries++;
            if (tries <= 10) requestAnimationFrame(attempt);
            else if (tries === 11) setTimeout(attempt, 600); // 长尾兜底一次
        }
        requestAnimationFrame(attempt);
    }

    /* ── 左栏高亮：URL → 入口（/traveler 且非 roles 一律归「待办（需求）」，与 Q7 一致） ── */

    function activeEntryKey(url) {
        var path = url.split('?')[0].split('#')[0];
        if (path.indexOf('/traveler') === 0) {
            return /tab=roles/.test(url) ? '/traveler?tab=roles' : '/todo';
        }
        if (path.indexOf('/article') === 0) return '/article';
        if (path.indexOf('/picture') === 0) return '/picture';
        if (path.indexOf('/wiki') === 0 || path.indexOf('/memory') === 0) return '/wiki';
        if (path.indexOf('/todo') === 0) return '/todo';
        if (path.indexOf('/automation') === 0) return '/automation';
        if (path.indexOf('/settings') === 0) return '/settings';
        return null;
    }

    function updateActive(url) {
        var key = activeEntryKey(url);
        document.querySelectorAll('.rail .e[data-page]').forEach(function (el) {
            el.classList.toggle('on', el.getAttribute('data-page') === key);
        });
    }

    /* ── svc 资源懒加载（A10 同源）：frag 不含 <head>，app.css 由壳在首次进
          /traveler 页时补（经代理 /traveler/static/…，不直连 8091） ── */

    var svcAssetsReady = false;
    function ensureSvcAssets() {
        if (svcAssetsReady) return;
        svcAssetsReady = true;
        if (!document.querySelector('link[data-svc="appcss"]')) {
            var l = document.createElement('link');
            l.rel = 'stylesheet';
            l.href = '/traveler/static/css/app.css';
            l.setAttribute('data-svc', 'appcss');
            document.head.appendChild(l);
        }
    }

    /* svc 片段的 /static/ 引用改写为 /traveler/static/（svc 侧真实路径，
       PLW 代理剥前缀转发，见 traveler/__init__.py forward_static） */
    function rewriteStaticRefs() {
        paneInner.querySelectorAll('[src]').forEach(function (el) {
            var v = el.getAttribute('src');
            if (v && v.indexOf('/static/') === 0) el.setAttribute('src', '/traveler' + v);
        });
        paneInner.querySelectorAll('[href]').forEach(function (el) {
            var v = el.getAttribute('href');
            if (v && v.indexOf('/static/') === 0) el.setAttribute('href', '/traveler' + v);
        });
    }

    /* ── 注入（D4）：innerHTML 不执行脚本 → 抽出重建。
          src 按 URL 去重（已加载不重跑，SPA 同款）；inline 重建执行。 ── */

    function loadSrcScripts(srcs, done) {
        var remaining = srcs.length;
        if (!remaining) { done(); return; }
        srcs.forEach(function (src) {
            var next = function () {
                remaining--;
                if (remaining === 0) done();
            };
            if (document.querySelector('script[src="' + src + '"]')) return next();
            var s = document.createElement('script');
            s.src = src;
            s.onload = next;
            s.onerror = next; // 容忍 404 等加载失败，不阻断后续
            document.body.appendChild(s);
        });
    }

    function runInline(text) {
        try {
            var ns = document.createElement('script');
            ns.textContent = text;
            document.body.appendChild(ns);
            ns.remove();
        } catch (e) {}
    }

    function afterInject() {
        try { if (window.lucide && window.lucide.createIcons) window.lucide.createIcons(); } catch (e) {}
        // 新 DOM 重挂钩（各函数元素缺失时 no-op；SPA 时代同款依赖集）
        ['initEditor', 'initCharts', 'initSettingsPage', 'bindGlobalEvents'].forEach(function (fn) {
            try { if (typeof window[fn] === 'function') window[fn](); } catch (e) {}
        });
        // 页面若监听 DOMContentLoaded（此时早已 complete），补派发合成事件
        try { document.dispatchEvent(new Event('DOMContentLoaded')); } catch (e) {}
    }

    function injectHtml(html, fromSvc) {
        paneInner.innerHTML = html;
        if (fromSvc) rewriteStaticRefs();
        var scripts = Array.prototype.slice.call(paneInner.querySelectorAll('script'));
        var srcs = [], inlines = [];
        scripts.forEach(function (s) {
            var src = s.getAttribute('src');
            if (src) srcs.push(src); else inlines.push(s.textContent);
            s.remove(); // 原节点不执行，移除防 DOM 重复
        });
        loadSrcScripts(srcs, function () {
            inlines.forEach(runInline);
            afterInject();
        });
    }

    /* ── 兜底卡（R1.7/R1.8）：HTTP 非 2xx、fetch 抛错、或响应看着是整页
          （svc 停时代理回退整页 HTML）都算失败 ── */

    function renderFallback(url, err) {
        paneInner.innerHTML =
            '<div class="nav-fallback">' +
            '<h3>这块没加载出来</h3>' +
            '<p>' + esc(String(err && err.message ? err.message : err)) + '</p>' +
            '<button type="button">重试</button>' +
            '</div>';
        var b = paneInner.querySelector('.nav-fallback button');
        if (b) b.addEventListener('click', function () { navigate(url, { push: false }); });
    }

    /* ── 导航主流程（R1.4/R1.5） ── */

    function shellUrlFor(url) {
        return '/shell?page=' + encodeURIComponent(url);
    }

    /* ── R5e Q5：已迁移到 SPA 的旧 /traveler* 内容导航 → 整页跳转 /app/*
          （不再 fetch+frag 注入，避免 302 跟随把 SPA index.html 塞进 #pane-inner）。
          pool（legacy island #2）、打印页、未知路径返回 null（仍走注入）。 ── */
    function legacyToApp(url) {
        if (url.indexOf('/traveler') !== 0) return null;
        var noHash = url.split('#')[0];
        var q = noHash.indexOf('?');
        var path = q >= 0 ? noHash.slice(0, q) : noHash;
        var query = q >= 0 ? noHash.slice(q + 1) : '';
        var tab = null, ticket = null;
        try {
            var params = new URLSearchParams(query);
            tab = params.get('tab');
            ticket = params.get('ticket');
        } catch (e) {}
        if (path === '/traveler') {
            if (tab === null) return '/app/run';
            if (tab === 'run') return ticket ? '/app/run?ticket=' + encodeURIComponent(ticket) : '/app/run';
            if (tab === 'roles') return '/app/roles';
            if (tab === 'chats') return '/app/chats';
            if (tab === 'routes') return '/app/routes';
            return null;                       // tab=pool 及其它 → 保留注入
        }
        if (path === '/traveler/routes') return '/app/routes';
        if (path === '/traveler/roles') return '/app/roles';
        var m = path.match(/^\/traveler\/ticket\/([^/]+)$/);
        if (m) return '/app/run?ticket=' + encodeURIComponent(m[1]);
        m = path.match(/^\/traveler\/chat\/([^/]+)$/);
        if (m) return '/app/chat/' + encodeURIComponent(m[1]);
        return null;
    }

    function navigate(url, opts) {
        opts = opts || {};
        var app = legacyToApp(url);
        if (app) {
            window.location.href = app;        // R5e Q5：整页跳转，不再注入
            return Promise.resolve(false);
        }
        if (document.body.classList.contains('mode-dsh') && window.__shellSwitchMode) {
            window.__shellSwitchMode('wiki'); // 左栏在 DSH 模式下仍可点
        }
        var seq = ++navSeq;
        if (currentPage) saveScroll(currentPage);
        var target = url + (url.indexOf('?') >= 0 ? '&' : '?') + 'frag=1';
        return fetch(target, { credentials: 'same-origin' })
            .then(function (r) {
                if (!r.ok) throw new Error('HTTP ' + r.status);
                return r.text();
            })
            .then(function (html) {
                if (seq !== navSeq) return false;
                // 整页响应（代理兜底/服务端异常）不是片段
                if (/<html/i.test(html) || /<!--frame-->/.test(html) || /<!DOCTYPE/i.test(html)) {
                    throw new Error('响应不是片段（服务可能未启动）');
                }
                var fromSvc = url.indexOf('/traveler') === 0;
                if (fromSvc) ensureSvcAssets();
                currentPage = url;
                injectHtml(html, fromSvc);
                try { sessionStorage.setItem(LAST_KEY, url); } catch (e) {}
                updateActive(url);
                if (opts.push !== false) {
                    history.pushState(null, '', shellUrlFor(url));
                } else {
                    try {
                        if (new URLSearchParams(location.search).get('page') !== url) {
                            history.replaceState(null, '', shellUrlFor(url));
                        }
                    } catch (e) {}
                }
                restoreScroll(url);
                refreshProjects();
                return true;
            })
            .catch(function (err) {
                if (seq !== navSeq) return false;
                renderFallback(url, err);
                currentPage = url;
                try { sessionStorage.setItem(LAST_KEY, url); } catch (e) {}
                updateActive(url);
                if (opts.push !== false) history.pushState(null, '', shellUrlFor(url));
                return false;
            });
    }

    /* ── 链接拦截（R1.10）：#pane-inner 内同源 <a> 一律片段注入；
          target=_blank / 跨域 / download / 纯锚点不拦 ── */

    pane.addEventListener('click', function (e) {
        if (e.defaultPrevented) return;
        if (e.button !== 0) return;
        var a = e.target.closest('a');
        if (!a || !a.getAttribute('href')) return;
        if (a.target === '_blank' || a.hasAttribute('download')) return;
        var href = a.getAttribute('href');
        if (href.charAt(0) === '#') return; // 页内锚点
        var u;
        try { u = new URL(href, location.origin); } catch (err) { return; }
        if (u.origin !== location.origin) return;   // 跨域
        if (!/^https?:$/.test(u.protocol)) return;  // javascript:/mailto: 等放行默认
        e.preventDefault();
        navigate(u.pathname + (u.search || '') + (u.hash || ''));
    });

    /* 左栏入口（含 foot 的设置）：data-page 即目标 */
    rail.addEventListener('click', function (e) {
        var item = e.target.closest('.e[data-page]');
        if (!item) return;
        e.preventDefault();
        navigate(item.getAttribute('data-page'));
    });

    /* ── popstate（R1.5/D5）：URL 是唯一真相 ── */
    window.addEventListener('popstate', function () {
        var params;
        try { params = new URLSearchParams(location.search); } catch (e) { return; }
        if (params.get('mode') === 'dsh') {
            if (window.__shellSwitchMode) window.__shellSwitchMode('dsh');
            return;
        }
        if (document.body.classList.contains('mode-dsh') && window.__shellSwitchMode) {
            window.__shellSwitchMode('wiki');
        }
        var page = params.get('page');
        if (page && page !== currentPage) navigate(page, { push: false });
    });

    /* ── 项目区（R1.7）：projects + chats（+ tickets 仅 GET 映射用，失败降级） ── */

    var projCache = { projects: [], chats: [] };

    function chatMeta(c) {
        // 状态点：run=执行中(teal) / rev=待人工(amber) / free=其他(grey)
        var cls = 'free', label = '已结束';
        if (c.status === 'running' || c.status === 'pending') { cls = 'run'; label = '执行中'; }
        else if (c.verdict === 'need_human') { cls = 'rev'; label = '待人工'; }
        else if (c.verdict === 'fail' || c.status === 'interrupted' || c.status === 'lost') { label = '失败'; }
        var title = null;
        if (c.ticket_id) {
            var t = projCache.ticketsById[c.ticket_id];
            title = (t && t.title) || null;
        } else {
            title = c.conclusion || '手工会话';
            label = '手工会话';
        }
        return { cls: cls, label: label, title: title || '会话 ' + c.id };
    }

    function tkBadge(ticketId) {
        if (!ticketId) return '';
        var tk = /^T\d+$/.test(ticketId) ? ticketId : 'T' + String(ticketId).padStart(3, '0');
        return '<span class="tag tk">' + esc(tk) + '</span> ';
    }

    function chatTime(c) {
        return Date.parse(c.finished_at || c.started_at || '') || 0;
    }

    function sessRowHtml(c) {
        var m = chatMeta(c);
        var act = currentPage === '/traveler/chat/' + c.id ? ' act' : '';
        return '<button class="sess' + act + '" type="button" data-chat="/traveler/chat/' + esc(c.id) + '">' +
            '<span class="sd ' + m.cls + '"></span>' +
            '<span><div class="tt">' + tkBadge(c.ticket_id) + esc(m.title) + '</div>' +
            '<div class="mm">' + esc(m.label) + ' · ' + esc(relTime(c.finished_at || c.started_at)) + '</div></span>' +
            '</button>';
    }

    function renderProjects() {
        var view = 'group';
        try { view = localStorage.getItem(VIEW_KEY) || 'group'; } catch (e) {}
        if (!ticketsOk) view = 'flat'; // Q4：映射缺失 → 平铺、项目名留空
        if (projViewSeg) {
            projViewSeg.querySelectorAll('span[data-view]').forEach(function (s) {
                s.classList.toggle('on', s.getAttribute('data-view') === view);
            });
        }
        var chats = (projCache.chats || []).slice().sort(function (a, b) {
            return chatTime(b) - chatTime(a);
        });
        if (!projCache.projects.length && !chats.length) {
            projList.innerHTML = '<div class="empty">项目区为空。点上方「＋」关联本地项目文件夹，跑过的会话会出现在这里。</div>';
            return;
        }
        var html = '';
        if (view === 'flat') {
            html += chats.map(sessRowHtml).join('');
        } else {
            var groups = projCache.projects.map(function (p) {
                return { name: p.name, path: p.path || '', chats: [] };
            });
            var unassigned = { name: '未归属', path: '', chats: [] };
            var byName = {};
            groups.forEach(function (g) { byName[g.name] = g; });
            chats.forEach(function (c) {
                var projName = '';
                if (c.ticket_id) {
                    var t = projCache.ticketsById[c.ticket_id];
                    projName = (t && t.project) || '';
                } else {
                    projName = c.project || '';  // 手工会话读 project 列（A19，D11）
                }
                var g = byName[projName] || unassigned;
                g.chats.push(c);
            });
            groups.forEach(function (g) {
                html += '<div class="grp"><span class="gname">' + esc(g.name) + '</span>' +
                    (g.path ? '<span class="path" title="' + esc(g.path) + '">' + esc(g.path) + '</span>' : '') +
                    '<span class="cn">' + g.chats.length + '</span></div>';
                html += g.chats.map(sessRowHtml).join('');
            });
            if (unassigned.chats.length) {
                html += '<div class="grp"><span class="gname">未归属</span><span class="cn">' +
                    unassigned.chats.length + '</span></div>';
                html += unassigned.chats.map(sessRowHtml).join('');
            }
        }
        projList.innerHTML = html || '<div class="empty">暂无会话</div>';
    }

    function fetchJson(url, opts) {
        opts = opts || {};
        return fetch(url, {
            method: opts.method || 'GET',
            headers: opts.body ? { 'Content-Type': 'application/json' } : undefined,
            body: opts.body
        }).then(function (r) {
            return r.json().then(function (body) {
                if (!r.ok || (body && body.code && body.code !== 200)) {
                    throw new Error((body && body.message) || ('HTTP ' + r.status));
                }
                return body;
            });
        });
    }

    function refreshProjects() {
        Promise.all([
            fetchJson('/api/traveler/projects').catch(function () { return null; }),
            fetchJson('/api/traveler/chats?limit=100').catch(function () { return null; }),
            fetchJson('/api/traveler/tickets?stage=all&limit=200').catch(function () { return null; }),
        ]).then(function (rs) {
            projCache.projects = (rs[0] && rs[0].data) || [];
            projCache.chats = (rs[1] && rs[1].data && rs[1].data.rows) || [];
            var tickets = (rs[2] && rs[2].data && rs[2].data.items) || null;
            ticketsOk = !!tickets; // Q4：失败 → 平铺降级，不崩
            projCache.ticketsById = {};
            (tickets || []).forEach(function (t) { projCache.ticketsById[t.id] = t; });
            renderProjects();
        });
    }

    if (projViewSeg) {
        projViewSeg.addEventListener('click', function (e) {
            var s = e.target.closest('span[data-view]');
            if (!s) return;
            try { localStorage.setItem(VIEW_KEY, s.getAttribute('data-view')); } catch (err) {}
            renderProjects();
        });
    }

    if (projList) {
        projList.addEventListener('click', function (e) {
            var row = e.target.closest('.sess[data-chat]');
            if (!row) return;
            navigate(row.getAttribute('data-chat'));
        });
    }

    if (projAdd) {
        projAdd.addEventListener('click', function () {
            // ＋ 复用需求池既有弹窗（§9：不新写新建项目 UI）
            navigate('/traveler?tab=pool').then(function (ok) {
                if (ok && window.__pool && typeof window.__pool.openLinkFolder === 'function') {
                    try { window.__pool.openLinkFolder(); } catch (e) {}
                }
            });
        });
    }

    /* ── 新建会话（P2 D12/Q17）：弹窗选项目 + 输 prompt → POST /api/traveler/chats ── */
    function openNewChat() {
        var overlay = document.getElementById('nc-overlay');
        if (!overlay) {
            overlay = document.createElement('div');
            overlay.id = 'nc-overlay';
            overlay.className = 'custom-confirm-overlay';
            overlay.innerHTML =
                '<div class="custom-confirm-box nc-box">' +
                '<div class="custom-confirm-title">新建会话</div>' +
                '<select id="nc-project"><option value="">不选项目（未归属）</option></select>' +
                '<textarea id="nc-prompt" placeholder="输入你要交给智能体的任务…"></textarea>' +
                '<div class="custom-confirm-btns">' +
                '<button class="cc-btn cc-btn-cancel" id="nc-cancel" type="button">取消</button>' +
                '<button class="cc-btn cc-btn-ok cc-btn-primary" id="nc-ok" type="button">开始</button>' +
                '</div></div>';
            document.body.appendChild(overlay);
            overlay.addEventListener('click', function (e) { if (e.target === overlay) closeNewChat(); });
            overlay.querySelector('#nc-cancel').onclick = closeNewChat;
            overlay.querySelector('#nc-ok').onclick = submitNewChat;
        }
        var sel = overlay.querySelector('#nc-project');
        sel.innerHTML = '<option value="">不选项目（未归属）</option>';
        (projCache.projects || []).forEach(function (p) {
            var o = document.createElement('option');
            o.value = p.name;
            o.textContent = p.name;
            sel.appendChild(o);
        });
        overlay.querySelector('#nc-prompt').value = '';
        overlay.classList.add('open');
        overlay.querySelector('#nc-prompt').focus();
    }

    function closeNewChat() {
        var overlay = document.getElementById('nc-overlay');
        if (overlay) overlay.classList.remove('open');
    }

    function submitNewChat() {
        var overlay = document.getElementById('nc-overlay');
        var project = (overlay.querySelector('#nc-project').value || '').trim() || null;
        var prompt = (overlay.querySelector('#nc-prompt').value || '').trim();
        if (!prompt) { toast('请先输入任务描述'); return; }  // Q17：无项目可提交，无 prompt 禁提交
        fetchJson('/api/traveler/chats', {
            method: 'POST',
            body: JSON.stringify({ project: project, prompt: prompt })
        }).then(function (res) {
            closeNewChat();
            toast('会话已创建');
            refreshProjects();  // Q17：成功后只刷新项目区，不整体 reload
            var cid = res && res.data && res.data.chat_id;
            if (cid) navigate('/traveler/chat/' + cid);
        }).catch(function (e) {
            toast(e.message || '创建失败');
        });
    }

    if (projNewChat) {
        projNewChat.addEventListener('click', openNewChat);
    }

    /* ── 页面脚本报错捕获（R1.8）：不限频会刷屏，10s 一条 ── */
    var lastErrToast = 0;
    function pageErrToast(msg) {
        var now = Date.now();
        if (now - lastErrToast < 10000) return;
        lastErrToast = now;
        toast('页面脚本报错：' + msg);
    }
    window.addEventListener('error', function (e) {
        if (e && e.message) pageErrToast(e.message);
    });
    window.addEventListener('unhandledrejection', function (e) {
        var r = e && e.reason;
        pageErrToast(r && r.message ? r.message : '未处理的 Promise 拒绝');
    });

    /* ── 初始注入（Q9：URL ?page= > sessionStorage > /article；Q7：mode=ops → 工单页） ── */
    function initialPage() {
        var params;
        try { params = new URLSearchParams(location.search); } catch (e) {}
        if (params && params.get('mode') === 'ops') return '/traveler?tab=run';
        var p = params && params.get('page');
        if (p) return p;
        try { p = sessionStorage.getItem(LAST_KEY); if (p) return p; } catch (e) {}
        return '/article';
    }

    window.__shellNav = { navigate: navigate, refreshProjects: refreshProjects };
    navigate(initialPage(), { push: false });
})();
