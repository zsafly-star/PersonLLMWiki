/* tr-events.js — 会话事件渲染共用层（v1.5.2 P2 · R2.3 / §12.5）
   中栏（traveler.html）与详情页（chat_log.html）共用同一套分组/渲染，
   避免两份实现漂移。UMD 风格挂 window.TREvents；零依赖（D11/C1）。

   API：
   - TREvents.groupSteps(events)   → [{kind:'status'|'step'|'event', events:[…], ev}]
       连续 thinking/tool_call/tool_result 合成一个 step 组；连续 status 合成一组；
       其余事件各自成组（kind:'event'，单条挂在 ev 上）。
   - TREvents.eventHtml(ev)        → 单条事件顶层节点 HTML（带 data-seq；
       含 plan_deviate / dispatch 定位属性 / 时间角标 / 长文折叠）。
   - TREvents.stepHtml(group, opts)→ 步骤节点 HTML；opts.doing=true →
       is-doing + 展开内层 + 计时器 span（data-doing-start，由页面每秒改文本）。
   - TREvents.statusGroupHtml(evs) → 连续状态事件（1 条=单行，多条=折叠）。
   - TREvents.renderList(events, opts) → 整段 HTML（一次性渲染/向上翻页用）。
   - TREvents.tickDoing()          → 刷新所有"进行中 · Ns"计时文本（只改文本）。
   - TREvents.Stream(el, opts)     → 只追加渲染引擎：
       opts.showTech() → 技术流水模式（逐条 eventHtml，无分组）；
       opts.isRunning() → 当前组是否算"未闭合"（doing）。
       append(evs)：只追加新节点；唯一允许重建的是**尾部**未闭合组
       （新步骤事件并入当前组 / 连续 status 并入折叠 / 非步骤事件到达时
       把尾组定格折叠）——已渲染的更早节点永不重写（A15 的 isConnected 依据）。
*/
(function (window, document) {
    'use strict';

    function esc(s) {
        return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function parseTs(ts) {
        if (!ts) return NaN;
        var m = String(ts).match(/(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})/);
        if (!m) return NaN;
        return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]),
            Number(m[4]), Number(m[5]), Number(m[6])).getTime();
    }
    function fmtTime(ts) {
        var m = String(ts || '').match(/(\d{2}):(\d{2}):(\d{2})/);
        return m ? m[0] : '';
    }
    function timeHtml(ts) {
        var t = fmtTime(ts);
        return t ? '<span class="ev-time">' + esc(t) + '</span>' : '';
    }
    function fmtDurMs(ms) {
        if (!isFinite(ms) || ms <= 0) return '';
        if (ms < 1000) return (ms / 1000).toFixed(1) + 's';
        var totalSec = Math.round(ms / 1000);
        var m = Math.floor(totalSec / 60), s = totalSec % 60;
        return m > 0 ? (m + 'm ' + (s < 10 ? '0' : '') + s + 's') : (s + 's');
    }
    function roleLabel(role) {
        if (role === 'user') return '用户';
        if (role === 'assistant') return '助手';
        if (role === 'dispatch') return '调度';
        return role || '助手';
    }
    function collapseText(text) {
        var s = String(text == null ? '' : text);
        if (s.length < 400) return '<div class="ev-body">' + esc(s) + '</div>';
        return '<details><summary>' + esc(s.slice(0, 200)) + ' …（展开全文）</summary>' +
            '<div class="ev-body">' + esc(s) + '</div></details>';
    }
    function isStepEvent(t) {
        return t === 'thinking' || t === 'tool_call' || t === 'tool_result';
    }
    function seqAttr(ev) {
        return ev && ev.seq != null ? ' data-seq="' + esc(ev.seq) + '"' : '';
    }

    function eventHtml(ev) {
        var t = ev.type, p = ev.payload || {};
        if (t === 'text') {
            var role = p.role || 'assistant';
            // 调度流水（v1.5.2 R1.2）：「工序 结论 → 去向」打 data-dispatch，
            // 右栏菱形点击据此定位到主对话里的对应句子
            var dispAttr = '';
            if (role === 'dispatch' && p.text) {
                var seg = String(p.text).split(' ');
                if (seg.length >= 2) dispAttr = ' data-dispatch="' + esc(seg[0] + ':' + seg[1]) + '"';
            }
            return '<div class="ev-text ev-' + esc(role) + '"' + seqAttr(ev) + dispAttr +
                '><span class="ev-role">' + esc(roleLabel(role)) + timeHtml(ev.ts) +
                '</span>' + collapseText(p.text) + '</div>';
        }
        if (t === 'plan_deviate') {
            // 偏离流水（v1.5.1 落库 / v1.5.2 R1.2 展示）：⇢ 插入 补测（理由：…）
            var act = { insert: '插入', jump: '跳转', follow: '跟随' }[p.action] || p.action || '偏离';
            return '<div class="ev-deviate" data-dev-id="' + esc(p.deviation_id || p.id || '') +
                '"' + seqAttr(ev) + '>⇢ 偏离 ' + esc(act) + ' ' + esc(p.to || '') +
                '（理由：' + esc(p.reason || '未注明') + '）' + timeHtml(ev.ts) + '</div>';
        }
        if (t === 'final') {
            return '<div class="ev-final"' + seqAttr(ev) + '><span class="ev-role">结论' +
                timeHtml(ev.ts) + '</span>' + collapseText(p.text) + '</div>';
        }
        if (t === 'thinking') {
            return '<details class="ev-collapse"' + seqAttr(ev) + '><summary>thinking · 思考过程' +
                timeHtml(ev.ts) + '</summary><pre>' + esc(JSON.stringify(p, null, 2)) + '</pre></details>';
        }
        if (t === 'tool_call') {
            var name = p.name || p.tool || p.tool_name || 'tool';
            return '<details class="ev-collapse"' + seqAttr(ev) + '><summary>🔧 工具调用 · ' +
                esc(name) + timeHtml(ev.ts) + '</summary><pre>' +
                esc(JSON.stringify(p, null, 2)) + '</pre></details>';
        }
        if (t === 'tool_result') {
            var ok = (p.is_error === true || p.error) ? '失败' : '完成';
            return '<details class="ev-collapse"' + seqAttr(ev) + '><summary>📄 工具结果 · ' +
                esc(ok) + timeHtml(ev.ts) + '</summary><pre>' +
                esc(JSON.stringify(p, null, 2)) + '</pre></details>';
        }
        if (t === 'session') {
            return '<div class="ev-sys"' + seqAttr(ev) + '>会话建立 · ' +
                esc(p.sessionId || p.session_id || p.id || '') + timeHtml(ev.ts) + '</div>';
        }
        if (t === 'status') {
            return '<div class="ev-sys"' + seqAttr(ev) + '>状态更新' + timeHtml(ev.ts) + '</div>';
        }
        return '<details class="ev-collapse"' + seqAttr(ev) + '><summary>[未知事件 ' + esc(t) + ']' +
            timeHtml(ev.ts) + '</summary><pre>' + esc(JSON.stringify(p, null, 2)) + '</pre></details>';
    }

    function statusGroupHtml(evs) {
        if (!evs.length) return '';
        if (evs.length === 1) return eventHtml(evs[0]);
        var last = evs[evs.length - 1];
        return '<details class="ev-collapse ev-status-fold"' + seqAttr(last) +
            '><summary>状态更新 ×' + evs.length + timeHtml(last.ts) + '</summary><pre>' +
            esc(JSON.stringify(evs.map(function (e) { return e.payload; }), null, 2)) +
            '</pre></details>';
    }

    /* 步骤聚合：工具名去重列表 + 首末时间差（stepHtml 与结束态"每步一行"共用） */
    function stepMeta(group) {
        var toolNames = [];
        group.forEach(function (ev) {
            var p = ev.payload || {};
            if (ev.type === 'tool_call') {
                toolNames.push(p.name || p.tool || p.tool_name || 'tool');
            }
        });
        var uniq = toolNames.filter(function (v, i, a) { return a.indexOf(v) === i; });
        var label = uniq.length ? uniq[0] : '';
        if (uniq.length > 1) label += ' +' + (uniq.length - 1);
        var a = parseTs(group[0].ts), b = parseTs(group[group.length - 1].ts);
        var dur = (!isNaN(a) && !isNaN(b) && b >= a) ? fmtDurMs(b - a) : '';
        return { label: label, dur: dur, startMs: isNaN(a) ? null : a };
    }

    function stepHtml(group, opts) {
        opts = opts || {};
        var meta = stepMeta(group);
        var parts = { thinking: [], tool_call: [], tool_result: [] };
        group.forEach(function (ev) { (parts[ev.type] = parts[ev.type] || []).push(ev.payload || {}); });
        var doing = !!opts.doing;
        var openAttr = doing ? ' open' : '';
        var timer = doing
            ? '<span class="tr-tl-doing" data-doing-start="' +
              (meta.startMs != null ? meta.startMs : Date.now()) + '">进行中 · 0s</span>'
            : '';
        var head = '<span class="tr-tl-head">' + esc(meta.label || '步骤') +
            '<span class="tr-tl-count">' + group.length + ' 条</span>' +
            (doing ? '' : (meta.dur ? '<span class="tr-tl-dur">' + esc(meta.dur) + '</span>' : '')) +
            timer + timeHtml(group[group.length - 1].ts) + '</span>';
        var body = '';
        if (parts.thinking.length) body += '<details' + openAttr + '><summary>thinking · 思考过程</summary><pre>' + esc(JSON.stringify(parts.thinking, null, 2)) + '</pre></details>';
        if (parts.tool_call.length) body += '<details' + openAttr + '><summary>🔧 工具调用</summary><pre>' + esc(JSON.stringify(parts.tool_call, null, 2)) + '</pre></details>';
        if (parts.tool_result.length) body += '<details' + openAttr + '><summary>📄 工具结果</summary><pre>' + esc(JSON.stringify(parts.tool_result, null, 2)) + '</pre></details>';
        return '<div class="tr-tl-step' + (doing ? ' is-doing' : '') + '"' +
            seqAttr(group[group.length - 1]) + ' data-kind="step">' + head + body + '</div>';
    }

    function groupSteps(events) {
        var out = [], i = 0, evs = events || [];
        while (i < evs.length) {
            var ev = evs[i];
            if (ev.type === 'status') {
                var g = [];
                while (i < evs.length && evs[i].type === 'status') { g.push(evs[i]); i++; }
                out.push({ kind: 'status', events: g });
            } else if (isStepEvent(ev.type)) {
                var g2 = [];
                while (i < evs.length && isStepEvent(evs[i].type)) { g2.push(evs[i]); i++; }
                out.push({ kind: 'step', events: g2 });
            } else {
                out.push({ kind: 'event', ev: ev, events: [ev] });
                i++;
            }
        }
        return out;
    }

    function renderList(events, opts) {
        opts = opts || {};
        if (opts.showTech) return (events || []).map(eventHtml).join('');
        return groupSteps(events).map(function (g) {
            if (g.kind === 'status') return statusGroupHtml(g.events);
            if (g.kind === 'step') return stepHtml(g.events, { doing: !!opts.doing });
            return eventHtml(g.ev);
        }).join('');
    }

    /* 每秒刷新"进行中 · Ns"（只改文本，不重建 DOM） */
    function tickDoing() {
        var els = document.querySelectorAll('[data-doing-start]');
        for (var i = 0; i < els.length; i++) {
            var start = Number(els[i].getAttribute('data-doing-start'));
            if (isFinite(start)) {
                els[i].textContent = '进行中 · ' + fmtDurMs(Math.max(0, Date.now() - start));
            }
        }
    }

    function nodeFromHtml(html) {
        var t = document.createElement('template');
        t.innerHTML = String(html).trim();
        return t.content.firstElementChild;
    }

    function Stream(el, opts) {
        this.el = el;
        this.opts = opts || {};
        this.tail = null;   // {kind:'step'|'status', evs:[…], node} | null
        this.lastSeq = 0;
        this.nodes = 0;
    }
    Stream.prototype._doing = function () {
        return this.opts.isRunning ? !!this.opts.isRunning() : false;
    };
    Stream.prototype._appendNode = function (html) {
        var node = nodeFromHtml(html);
        if (node) { this.el.appendChild(node); this.nodes++; }
        return node;
    };
    /* 重建尾节点：唯一允许更新的节点（未闭合 step 扩容 / 连续 status 合并 /
       尾组定格）。更早的节点永不重写。 */
    Stream.prototype._rerenderTail = function (stepOpts) {
        if (!this.tail || !this.tail.node || !this.tail.node.isConnected) return;
        var html = this.tail.kind === 'step'
            ? stepHtml(this.tail.evs, stepOpts || {})
            : statusGroupHtml(this.tail.evs);
        var node = nodeFromHtml(html);
        if (!node) return;
        this.tail.node.replaceWith(node);
        this.tail.node = node;
    };
    Stream.prototype.reset = function (events) {
        this.el.innerHTML = '';
        this.tail = null;
        this.lastSeq = 0;
        this.nodes = 0;
        this.append(events);
    };
    Stream.prototype.append = function (evs) {
        var self = this;
        (evs || []).forEach(function (ev) {
            if (ev && ev.seq != null && ev.seq > self.lastSeq) self.lastSeq = ev.seq;
            if (self.opts.showTech && self.opts.showTech()) {
                self._appendNode(eventHtml(ev));
                self.tail = null;
                return;
            }
            var t = ev.type;
            if (isStepEvent(t)) {
                if (self.tail && self.tail.kind === 'step') {
                    self.tail.evs.push(ev);
                    self._rerenderTail({ doing: self._doing() });
                } else {
                    var n = self._appendNode(stepHtml([ev], { doing: self._doing() }));
                    self.tail = { kind: 'step', evs: [ev], node: n };
                }
                return;
            }
            if (t === 'status') {
                if (self.tail && self.tail.kind === 'status') {
                    self.tail.evs.push(ev);
                    self._rerenderTail();
                } else {
                    var n2 = self._appendNode(statusGroupHtml([ev]));
                    self.tail = { kind: 'status', evs: [ev], node: n2 };
                }
                return;
            }
            // 非步骤事件：若尾组是未闭合 step → 先定格（去掉 is-doing，冻结耗时）
            if (self.tail && self.tail.kind === 'step') self._rerenderTail({ doing: false });
            self._appendNode(eventHtml(ev));
            self.tail = null;
        });
        return (evs || []).length;
    };

    window.TREvents = {
        esc: esc, parseTs: parseTs, fmtDurMs: fmtDurMs, isStepEvent: isStepEvent,
        stepMeta: stepMeta, eventHtml: eventHtml, stepHtml: stepHtml,
        statusGroupHtml: statusGroupHtml, groupSteps: groupSteps,
        renderList: renderList, tickDoing: tickDoing, Stream: Stream,
    };
})(window, document);
