/* 壳层逻辑（v1.6.0 P1 重构：三段 iframe → 左栏 + #pane 片段注入）。
 *
 * 本文件只管：Wiki|DSH 两态模式、DSH 状态轮询/遮罩、作业徽章（可点，Q5）、
 * svc 版本提示、窗口控制/拖动/缩放、快捷键。页面导航在 shell-nav.js。
 *
 * 跨进程全局契约（不可改名、不可收进 IIFE 私有作用域）：
 *   window.__shellToggleMode  desktop.pyw 托盘热键经 evaluate_js 调用
 *   window.__setWinState      desktop.pyw 最大化事件经 evaluate_js 调用
 *   window.__shellSwitchMode  shell-nav.js 点左栏入口时从 DSH 切回 Wiki 用
 */
(function () {
    var MODE_KEY = 'dsh_shell_mode';
    var MODES = ['wiki', 'dsh'];
    var STATUS_LABEL = { running: 'DSH 在线', starting: 'DSH 启动中，首次初始化可能需几分钟', not_running: 'DSH 未运行', version_low: 'DSH 版本过低', not_installed: 'DSH 未装' };
    var STATUS_SHORT = { running: 'DSH 在线', starting: 'DSH 启动中', not_running: 'DSH 未运行', version_low: 'DSH 版本过低', not_installed: 'DSH 未装' };

    // 深链：/shell?mode=wiki|dsh|ops。ops 不是模式（v1.6.0 Q7）：shell-nav
    // 会把 /traveler?tab=run 注入 pane，此处按 wiki 处理。URL 优先于 localStorage。
    function initialMode() {
        var m = null;
        try { m = new URLSearchParams(location.search).get('mode'); } catch (e) {}
        if (m === 'ops') m = 'wiki';
        if (MODES.indexOf(m) >= 0) return m;
        m = localStorage.getItem(MODE_KEY);
        return MODES.indexOf(m) >= 0 ? m : 'wiki';
    }

    var currentMode = initialMode();
    var dshStatus = null;
    // 已加载到 iframe 的 DSH URL（null 表示尚未加载）；url 变化（裸地址→带 token）时重载
    var dshLoadedUrl = null;
    var statusLoaded = false;
    var pollCount = 0;
    var maximized = false;
    // v1.5.3 版本提示：只拉一次，找到提示后不再重复请求
    var svcHintChecked = false;

    var els = {
        shellBar: document.getElementById('shell-bar'),
        segSwitch: document.getElementById('dsh-switch'),
        iframeDsh: document.getElementById('iframe-dsh'),
        mask: document.getElementById('dsh-mask'),
        maskIcon: document.getElementById('dsh-mask-icon'),
        maskTitle: document.getElementById('dsh-mask-title'),
        maskDesc: document.getElementById('dsh-mask-desc'),
        maskActions: document.getElementById('dsh-mask-actions'),
        segWiki: document.getElementById('seg-wiki'),
        segDsh: document.getElementById('seg-dsh'),
        statusBadge: document.getElementById('dsh-status-badge'),
        opsBadge: document.getElementById('ops-status-badge'),
        svcHint: document.getElementById('svc-hint'),
        svcHintText: document.getElementById('svc-hint-text'),
        svcHintClose: document.getElementById('svc-hint-close'),
        winMin: document.getElementById('win-min'),
        winMax: document.getElementById('win-max'),
        winClose: document.getElementById('win-close'),
        winBarRight: document.getElementById('shell-bar-right'),
        openDsh: document.getElementById('open-dsh'),
    };

    var SVG_MAX = '<svg width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" stroke-width="1"><rect x="0.5" y="0.5" width="9" height="9"/></svg>';
    var SVG_RESTORE = '<svg width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" stroke-width="1"><rect x="0.5" y="2.5" width="7" height="7"/><path d="M2.5 2.5v-2h7v7h-2"/></svg>';

    function safeHttpUrl(u) {
        return /^https?:\/\//i.test(String(u || ''));
    }

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function showToast(msg) {
        var t = document.getElementById('shell-toast');
        t.textContent = msg;
        t.style.display = 'block';
        clearTimeout(t._timer);
        t._timer = setTimeout(function () { t.style.display = 'none'; }, 2600);
    }

    function canUseDsh() {
        return dshStatus && dshStatus.status === 'running';
    }

    function getApi() {
        try {
            if (window.pywebview && window.pywebview.api) return window.pywebview.api;
        } catch (e) {}
        return null;
    }

    function setWinState(max) {
        maximized = !!max;
        document.body.classList.toggle('is-maximized', maximized);
        if (els.winMax) {
            els.winMax.innerHTML = maximized ? SVG_RESTORE : SVG_MAX;
            els.winMax.title = maximized ? '还原' : '最大化';
        }
    }
    window.__setWinState = setWinState;

    function updateSeg() {
        els.segWiki.classList.toggle('is-active', currentMode === 'wiki');
        els.segDsh.classList.toggle('is-active', currentMode === 'dsh');
        els.segWiki.setAttribute('aria-selected', String(currentMode === 'wiki'));
        els.segDsh.setAttribute('aria-selected', String(currentMode === 'dsh'));
    }

    function renderStatus() {
        var st = dshStatus ? dshStatus.status : null;
        var cls = st === 'running' ? 'running'
            : st === 'version_low' ? 'version_low'
            : st === 'not_running' ? 'not_running'
            : st === 'starting' ? 'starting'
            : 'not_installed';
        els.statusBadge.className = 'dsh-status-badge ' + cls;
        els.statusBadge.textContent = STATUS_SHORT[st] || '检测中…';
        els.statusBadge.title = STATUS_LABEL[st] || '检测中…';
    }

    function renderMask() {
        if (!dshStatus || dshStatus.status === 'running') { return; }

        if (dshStatus.status === 'not_installed') {
            els.maskIcon.className = 'icon err';
            els.maskTitle.textContent = '未检测到 DeepSeek Harness';
            els.maskDesc.textContent = 'DSH 模式需要 DeepSeek Harness（DSH）作为执行引擎。请先在「设置 → DeepSeek Harness」中关联已安装的 DSH。';
            els.maskActions.innerHTML = '<a class="shell-btn" href="/settings">去设置关联 DSH</a>';
        } else if (dshStatus.status === 'version_low') {
            els.maskIcon.className = 'icon warn';
            if (dshStatus.version) {
                els.maskTitle.textContent = 'DSH 版本过低';
                els.maskDesc.textContent = '当前 DSH 版本 ' + esc(dshStatus.version) + ' 低于门禁 ' + esc(dshStatus.min_version) + '，请更新 DSH 后再试。';
            } else {
                els.maskTitle.textContent = '无法获取 DSH 版本';
                els.maskDesc.textContent = '已检测到 DSH 命令，但无法获取其版本号。请到「设置 → DeepSeek Harness」确认命令路径。';
            }
            els.maskActions.innerHTML = '<a class="shell-btn" href="/settings">去设置检查 DSH</a>';
        } else if (dshStatus.status === 'starting') {
            els.maskIcon.className = 'icon ok';
            els.maskTitle.textContent = 'DSH 正在启动';
            els.maskDesc.textContent = '首次启动需要初始化 DSH（下载依赖），可能需要几分钟，请稍候…';
            els.maskActions.innerHTML = '';
        } else if (dshStatus.status === 'not_running') {
            els.maskIcon.className = 'icon ok';
            els.maskTitle.textContent = 'DSH 已安装但未运行';
            els.maskDesc.textContent = '点击下方按钮启动 DSH，或确认 DSH 已在本机启动。';
            els.maskActions.innerHTML = '<button class="shell-btn" id="dsh-mask-start" type="button">启动 DSH</button>';
            var b = document.getElementById('dsh-mask-start');
            if (b) b.addEventListener('click', startDsh);
        }
    }

    // 模式 URL（v1.6.0）：dsh → /shell?mode=dsh；wiki → /shell?page=<最后页>
    // （page 归 shell-nav 管，此处从 sessionStorage 读它写入的 shell:last）
    function syncUrlMode() {
        try {
            var u;
            if (currentMode === 'dsh') {
                u = '/shell?mode=dsh';
            } else {
                var last = null;
                try { last = sessionStorage.getItem('shell:last') || '/article'; } catch (e) {}
                u = '/shell?page=' + encodeURIComponent(last);
            }
            history.replaceState(null, '', u);
        } catch (e) {}
    }

    function applyMode() {
        var dshOn = currentMode === 'dsh';
        document.body.classList.toggle('mode-dsh', dshOn);
        els.mask.classList.toggle('show', statusLoaded && dshOn && !canUseDsh());
        updateSeg();

        if (dshOn && canUseDsh() && safeHttpUrl(dshStatus.url) && dshStatus.url !== dshLoadedUrl) {
            els.iframeDsh.src = dshStatus.url;
            dshLoadedUrl = dshStatus.url;
        }
        localStorage.setItem(MODE_KEY, currentMode);
    }

    function switchMode(mode) {
        if (mode === 'dsh') {
            if (!dshStatus || dshStatus.status === 'not_installed' || dshStatus.status === 'version_low') {
                showToast('请到「设置 → DeepSeek Harness」关联或安装 DSH');
                return;
            }
            if (dshStatus.status === 'not_running') {
                startDsh();
                return;
            }
            currentMode = 'dsh';
        } else {
            currentMode = 'wiki';
        }
        applyMode();
        syncUrlMode();
    }
    // 供 shell-nav.js：DSH 模式下点左栏入口/作业徽章时先回 Wiki
    window.__shellSwitchMode = function (mode) { switchMode(mode); };

    function startDsh() {
        var b = document.getElementById('dsh-mask-start');
        if (b) { b.disabled = true; b.textContent = '启动中…'; }
        fetch('/api/agent/start', { method: 'POST' })
            .then(function (r) { return r.json(); })
            .then(function (res) {
                var d = res.data || {};
                if (d.started) {
                    showToast(d.status === 'starting' ? 'DSH 启动中，请稍候' : 'DSH 已启动');
                    currentMode = 'dsh';
                    applyMode();
                    syncUrlMode();
                    refreshStatus();
                } else {
                    showToast(d.error || 'DSH 启动失败');
                    if (b) { b.disabled = false; b.textContent = '启动 DSH'; }
                }
            })
            .catch(function () {
                showToast('启动请求失败');
                if (b) { b.disabled = false; b.textContent = '启动 DSH'; }
            });
    }

    // R2.6 作业状态徽章：● N 在跑 / M 卡住。v1.6.0（Q5）可点：
    // 点击 → 注入 /traveler?tab=run（shell-nav 接管；DSH 模式先切回 Wiki）。
    function renderOpsBadge(running, stuck) {
        if (!els.opsBadge) return;
        var has = running > 0 || stuck > 0;
        els.opsBadge.style.display = has ? '' : 'none';
        if (!has) return;
        els.opsBadge.className = 'dsh-status-badge ops-clickable ' + (stuck > 0 ? 'ops-stuck' : 'ops-run');
        var text = '作业 ' + running + ' 在跑';
        if (stuck > 0) text += ' / ' + stuck + ' 卡住';
        els.opsBadge.textContent = text;
        els.opsBadge.title = (stuck > 0
            ? '有 ' + stuck + ' 个工序执行卡住（租约超时或进程消失），点击查看工单'
            : '有 ' + running + ' 个工序正在执行，点击查看工单');
    }

    function refreshOpsStatus() {
        fetch('/api/ops/status')
            .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
            .then(function (res) {
                var d = (res && res.data) || {};
                renderOpsBadge(d.running || 0, d.stuck || 0);
            })
            .catch(function () { if (els.opsBadge) els.opsBadge.style.display = 'none'; });
    }

    // v1.5.3：traveler-svc 版本不一致提示条（可关闭，只出一次）
    function showSvcHint(msg) {
        if (!els.svcHint || !els.svcHintText) return;
        els.svcHintText.textContent = msg;
        els.svcHint.classList.add('show');
    }

    function refreshSvcHint() {
        if (svcHintChecked) return;
        fetch('/api/traveler/svc_hint')
            .then(function (r) { return r.json(); })
            .then(function (res) {
                var d = (res && res.data) || {};
                if (d.hint) { svcHintChecked = true; showSvcHint(d.hint); }
            })
            .catch(function () {});
    }

    function refreshStatus() {
        fetch('/api/agent/status')
            .then(function (r) { return r.json(); })
            .then(function (res) {
                dshStatus = res.data || {};
                renderStatus();
                renderMask();
                if (currentMode === 'dsh' && canUseDsh() && safeHttpUrl(dshStatus.url) && dshStatus.url !== dshLoadedUrl) {
                    els.iframeDsh.src = dshStatus.url;
                    dshLoadedUrl = dshStatus.url;
                }
                statusLoaded = true;
                applyMode();
                schedulePoll();
            })
            .catch(function () { schedulePoll(); });
    }

    function schedulePoll() {
        pollCount++;
        var delay = pollCount < 3 ? 2000 : 10000;
        // R2.6：作业状态复用同一轮询节奏，不另起一套打点
        refreshOpsStatus();
        // v1.5.3：随轮询拉一次版本提示（找到即止，见 svcHintChecked）
        refreshSvcHint();
        setTimeout(refreshStatus, delay);
    }

    function initWinState() {
        var api = getApi();
        if (api && typeof api.is_maximized === 'function') {
            try {
                api.is_maximized().then(function (m) { setWinState(!!m); }).catch(function () {});
            } catch (e) {}
        }
    }

    // 窗口控制按钮
    els.winMin.addEventListener('click', function () { var api = getApi(); if (api) api.minimize(); });
    els.winMax.addEventListener('click', function () {
        var api = getApi(); if (!api) return;
        api.toggle_maximize();
        setWinState(!maximized); // 乐观切换
    });
    els.winClose.addEventListener('click', function () { var api = getApi(); if (api) api.close(); });

    // 拖动：栏上按下后移动超过阈值才触发（避免与双击最大化冲突）。
    // R0：原生模态循环在 WebView2 宿主里收不到鼠标移动，改回 JS 触发 →
    // Python 后台线程 SetWindowPos 跟随光标。
    var dragState = { armed: false, startX: 0, startY: 0, active: false };
    els.shellBar.addEventListener('mousedown', function (e) {
        if (e.button !== 0) return;
        if (e.target.closest('button, .dsh-status-badge')) return;
        dragState.armed = true;
        dragState.active = false;
        dragState.startX = e.clientX;
        dragState.startY = e.clientY;
    });
    document.addEventListener('mousemove', function (e) {
        if (!dragState.armed || dragState.active) return;
        if (Math.abs(e.clientX - dragState.startX) > 3 || Math.abs(e.clientY - dragState.startY) > 3) {
            dragState.active = true;
            var api = getApi();
            if (api && typeof api.start_drag === 'function') api.start_drag();
        }
    });
    document.addEventListener('mouseup', function (e) {
        // T5 顶边吸附：拖动松手时光标在主屏物理顶边 → 原生最大化
        if (dragState.active && e.screenY >= 0 && e.screenY <= 8) {
            var api = getApi();
            if (api && typeof api.snap_maximize === 'function') api.snap_maximize();
        }
        dragState.armed = false;
        dragState.active = false;
    });

    // 双击标题栏 → 最大化/还原（交互区 stopPropagation 避免误触发）
    els.shellBar.addEventListener('dblclick', function () {
        dragState.armed = false;
        dragState.active = false;
        var api = getApi(); if (!api) return;
        api.toggle_maximize();
        setWinState(!maximized); // 乐观切换，Python 事件回调会校正
    });
    [els.segSwitch, els.statusBadge, els.opsBadge, els.winBarRight].forEach(function (el) {
        if (!el) return;
        el.addEventListener('dblclick', function (e) { e.stopPropagation(); });
    });

    // 边缘缩放（R0 恢复 JS 驱动）：命中带 mousedown → Python 后台线程按
    // 方向拖动边/角（最小尺寸 1024×600 与 WM_GETMINMAXINFO 一致）。
    document.querySelectorAll('.resize-strip').forEach(function (strip) {
        strip.addEventListener('mousedown', function (e) {
            var api = getApi();
            if (api && typeof api.start_resize === 'function') {
                api.start_resize(strip.getAttribute('data-dir'));
                e.preventDefault();
            }
        });
    });

    // Web 模式降级：无 pywebview.api 时隐藏窗口按钮区
    function updateWinControlsVisibility() {
        if (els.winBarRight) {
            els.winBarRight.style.display = getApi() ? '' : 'none';
        }
    }
    updateWinControlsVisibility();

    // 栏上开关直接切换模式
    els.segWiki.addEventListener('click', function () { switchMode('wiki'); });
    els.segDsh.addEventListener('click', function () { switchMode('dsh'); });

    // 左栏底部「在 DSH 中打开」（R1.9）：行为同点 DSH 段
    if (els.openDsh) {
        els.openDsh.addEventListener('click', function () { switchMode('dsh'); });
    }

    // 作业徽章点击（Q5）：注入工单页（在跑/待人工都不过滤，P1 不做筛选）
    if (els.opsBadge) {
        els.opsBadge.addEventListener('click', function () {
            if (document.body.classList.contains('mode-dsh')) {
                window.__shellSwitchMode('wiki');
            }
            if (window.__shellNav && window.__shellNav.navigate) {
                window.__shellNav.navigate('/traveler?tab=run');
            }
        });
    }

    // v1.5.3 版本提示条：关闭后本次进程不再弹
    if (els.svcHintClose) {
        els.svcHintClose.addEventListener('click', function () {
            if (els.svcHint) els.svcHint.classList.remove('show');
        });
    }

    // 托盘/外部调用入口：Wiki↔DSH 两态轮换
    window.__shellToggleMode = function () {
        switchMode(currentMode === 'wiki' ? 'dsh' : 'wiki');
    };

    // 键盘快捷键：Ctrl+Shift+M 两态切换；Alt+1/2 显式直达
    // （v1.6.0 Q6：Alt+3 作业段已移除，不留空分支）
    window.addEventListener('keydown', function (e) {
        if (e.ctrlKey && e.shiftKey && (e.key === 'M' || e.key === 'm')) {
            e.preventDefault();
            switchMode(currentMode === 'wiki' ? 'dsh' : 'wiki');
        } else if (e.altKey && (e.key === '1' || e.key === '2')) {
            e.preventDefault();
            switchMode(e.key === '1' ? 'wiki' : 'dsh');
        }
    });

    // 窗口状态初始化（等 pywebview 注入完成）
    function onApiReady() {
        updateWinControlsVisibility();
        initWinState();
    }
    window.addEventListener('pywebviewready', onApiReady);
    if (getApi()) onApiReady();

    // 初始：应用记忆模式并拉取状态
    applyMode();
    refreshStatus();
})();
