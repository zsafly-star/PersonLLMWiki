/**
 * 全局对话框（v1.6.0 P1 复核 R1.1：自 base.html 内联抽出，单一实现）。
 *
 * 被 base.html（整页）与 shell.html（壳，frag 片段注入的页面脚本在壳文档
 * 作用域执行）同时引用；配套样式见 static/css/dialog.css。
 * 依赖方：wiki / automation / shared / settings / memory 等页面模板
 * 与 static/js/modules/memory.js（见各处「依赖全局」注释）。
 */

/**
 * 全局自定义确认弹窗（替代原生 confirm）
 * 用法: if (await customConfirm('确定删除？')) { ... }
 */
function customConfirm(message, title, options) {
    return new Promise(function(resolve) {
        var overlay = document.getElementById('custom-confirm-overlay');
        if (!overlay) {
            overlay = document.createElement('div');
            overlay.id = 'custom-confirm-overlay';
            overlay.className = 'custom-confirm-overlay';
            overlay.innerHTML =
                '<div class="custom-confirm-box">' +
                '<div class="custom-confirm-title" id="cc-title"></div>' +
                '<div class="custom-confirm-msg" id="cc-msg"></div>' +
                '<div class="custom-confirm-btns">' +
                '<button class="cc-btn cc-btn-cancel" id="cc-cancel">取消</button>' +
                '<button class="cc-btn cc-btn-ok" id="cc-ok">确定</button>' +
                '</div></div>';
            document.body.appendChild(overlay);
        }

        var titleEl = overlay.querySelector('#cc-title');
        var msgEl = overlay.querySelector('#cc-msg');
        var okBtn = overlay.querySelector('#cc-ok');
        var cancelBtn = overlay.querySelector('#cc-cancel');

        titleEl.textContent = title || '确认操作';
        msgEl.textContent = message || '';

        // 按钮样式（危险/主色）
        okBtn.className = 'cc-btn cc-btn-ok' + (options && options.primary ? ' cc-btn-primary' : '');
        okBtn.textContent = (options && options.okText) || '确定';
        cancelBtn.textContent = (options && options.cancelText) || '取消';
        cancelBtn.style.display = '';

        overlay.classList.add('open');

        function close(val) {
            overlay.classList.remove('open');
            okBtn.onclick = null;
            cancelBtn.onclick = null;
            overlay.onclick = null;
            resolve(val);
        }

        okBtn.onclick = function() { close(true); };
        cancelBtn.onclick = function() { close(false); };
        overlay.onclick = function(e) { if (e.target === overlay) close(false); };
    });
}

/**
 * 全局自定义提示弹窗（替代原生 alert）
 */
function customAlert(message, title) {
    return new Promise(function(resolve) {
        var overlay = document.getElementById('custom-confirm-overlay');
        if (!overlay) {
            overlay = document.createElement('div');
            overlay.id = 'custom-confirm-overlay';
            overlay.className = 'custom-confirm-overlay';
            overlay.innerHTML =
                '<div class="custom-confirm-box">' +
                '<div class="custom-confirm-title" id="cc-title"></div>' +
                '<div class="custom-confirm-msg" id="cc-msg"></div>' +
                '<div class="custom-confirm-btns">' +
                '<button class="cc-btn cc-btn-ok cc-btn-primary" id="cc-ok">确定</button>' +
                '</div></div>';
            document.body.appendChild(overlay);
        }

        // 确保 cancel 按钮存在（alert 模式下隐藏）
        var cancelBtn = overlay.querySelector('#cc-cancel');
        if (!cancelBtn) {
            cancelBtn = document.createElement('button');
            cancelBtn.id = 'cc-cancel';
            cancelBtn.className = 'cc-btn cc-btn-cancel';
            cancelBtn.textContent = '取消';
            var btns = overlay.querySelector('.custom-confirm-btns');
            btns.insertBefore(cancelBtn, btns.firstChild);
        }
        cancelBtn.style.display = 'none';

        var titleEl = overlay.querySelector('#cc-title');
        var msgEl = overlay.querySelector('#cc-msg');
        var okBtn = overlay.querySelector('#cc-ok');

        titleEl.textContent = title || '提示';
        msgEl.textContent = message || '';
        okBtn.className = 'cc-btn cc-btn-ok cc-btn-primary';
        okBtn.textContent = '确定';

        overlay.classList.add('open');

        function close() {
            overlay.classList.remove('open');
            okBtn.onclick = null;
            overlay.onclick = null;
            resolve();
        }

        okBtn.onclick = close;
        overlay.onclick = function(e) { if (e.target === overlay) close(); };
    });
}

function showToast(message) {
    var t = document.querySelector('.toast-tip');
    if (!t) {
        t = document.createElement('div');
        t.className = 'toast-tip';
        document.body.appendChild(t);
    }
    t.textContent = message;
    t.classList.add('show');
    clearTimeout(t._timer);
    t._timer = setTimeout(function() { t.classList.remove('show'); }, 1500);
}
