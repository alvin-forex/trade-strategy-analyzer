/* TSA 策略提示橫幅 — 客戶端渲染器（卡 #136）
 *
 * 資料源：docs/data/alerts.json（單一真相源；改 JSON 就全站生效，唔使改 HTML）
 * 掛載：由 docs/sidebar.js 載入（sidebar.js 已覆蓋 746／758 頁），自己計深度、
 *       自己建容器，唔需要每頁加 mount point。
 *
 * 設計要點
 *  - 冇資料／fetch 失敗 → 靜靜哋唔顯示。提示橫幅唔可以因為 404 而整爛個頁。
 *  - `dismissible` 的條目收起後記入 localStorage，key 帶 `updated` 日期：
 *    內容一更新就自動再彈（唔會因為一年前收過一次而永遠見唔到）。
 *  - 密碼頁（staticrypt-body）唔顯示——嗰版係登入表單，加提示只會混淆。
 */
(function () {
  'use strict';

  // 密碼頁（staticrypt 未解鎖）唔顯示——嗰版係登入表單，加提示只會混淆。
  // 解鎖後 staticrypt 會 document.write 換走整份文件，plaintext 內含嘅
  // sidebar.js 會再載本腳本一次，屆時 body 已無 staticrypt-body。
  if (document.body && document.body.classList.contains('staticrypt-body')) return;
  // iframe / shell 宿主內唔重複渲染
  if (window !== window.top || window.TSA_SHELL_HOST) return;

  var REPO_BASE = '/trade-strategy-analyzer/';
  var LS_PREFIX = 'tsa_alert_dismissed_';

  function depthPrefix() {
    var path = window.location.pathname;
    var rel = path.indexOf(REPO_BASE) === 0 ? path.slice(REPO_BASE.length) : path.replace(/^\//, '');
    var segN = rel.split('/').length - 1; // 'file.html'→0；'dir/file.html'→1
    return segN > 0 ? new Array(segN + 1).join('../') : '';
  }

  /* 同 engine/alerts_banner.py::page_group 同一套規則（兩邊要一齊改） */
  function pageGroup() {
    var p = window.location.pathname.replace(/\\/g, '/').toLowerCase();
    p = p.replace(REPO_BASE, '/');
    // 只剝 `index.html`（10 字），保留前面嘅斜線 —— 同 Python 版一致。
    // 如果連斜線一齊剝（-11），`/portfolios/index.html` 會變 `/portfolios`，
    // 下面嘅 `portfolios/` 前綴比對就永遠唔中，成個 portfolios 組會跌入 other。
    if (p.slice(-10) === 'index.html' && (p.length === 10 || p.slice(-11, -10) === '/')) {
      p = p.slice(0, -10);
    }
    if (p.indexOf('docs/') === 0) p = p.slice(5);
    p = p.replace(/^\//, '');
    if (p === '' || p === 'index.html' || p === 'shell.html') return 'home';
    var groups = ['portfolios', 'martingale', 'ccy_power'];
    for (var i = 0; i < groups.length; i++) {
      if (p.indexOf(groups[i] + '/') === 0) return groups[i];
    }
    return 'other';
  }

  function esc(s) {
    return String(s === null || s === undefined ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function pick(payload) {
    var group = pageGroup();
    var list = (payload && payload.alerts) || [];
    var out = [];
    for (var i = 0; i < list.length; i++) {
      var it = list[i];
      if (!it || it.enabled === false) continue;
      var scope = it.scope || [];
      if (scope.indexOf('all') < 0 && scope.indexOf(group) < 0) continue;
      var stamp = String(it.updated || '');
      try {
        if (localStorage.getItem(LS_PREFIX + it.id) === stamp) continue;
      } catch (e) { /* 私密模式：照顯示 */ }
      out.push(it);
    }
    return out;
  }

  function injectCss() {
    if (document.getElementById('tsa-alert-css')) return;
    var css = document.createElement('style');
    css.id = 'tsa-alert-css';
    css.textContent = [
      '.tsa-alert-banner{position:relative;z-index:900;margin:0 0 12px 0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif}',
      'body.has-sidebar .tsa-alert-banner{margin-left:0}',
      '.tsa-alert-head{display:flex;align-items:center;gap:8px;padding:6px 12px;background:#1e293b;color:#e2e8f0;font-size:13px;font-weight:600;border-radius:8px 8px 0 0}',
      '.tsa-alert-head-title{flex:1}',
      '.tsa-alert-close{background:transparent;border:0;color:#94a3b8;font-size:18px;line-height:1;cursor:pointer;padding:0 4px}',
      '.tsa-alert-close:hover{color:#e2e8f0}',
      '.tsa-alert-wrap{display:flex;flex-direction:column;gap:1px;border-radius:0 0 8px 8px;overflow:hidden}',
      '.tsa-alert{padding:9px 12px;font-size:13px;line-height:1.55;border-left:4px solid #64748b;background:#161b22;color:#c9d1d9}',
      '.tsa-alert-critical{border-left-color:#ef4444;background:#2a1416}',
      '.tsa-alert-warn{border-left-color:#eab308;background:#2a2410}',
      '.tsa-alert-info{border-left-color:#38bdf8;background:#0f1e2a}',
      '.tsa-alert-title{font-weight:700;margin-bottom:2px}',
      '.tsa-alert-text{opacity:.95}',
      '.tsa-alert-caveat{margin-top:4px;font-size:12px;color:#fbbf24;opacity:.95}',
      '.tsa-alert-unverified{margin-top:4px;font-size:12px;color:#f87171;font-weight:600}',
      '.tsa-alert-src{margin-top:4px;font-size:11px;opacity:.6}',
      '[data-theme="light"] .tsa-alert{background:#fff;color:#1e293b}',
      '[data-theme="light"] .tsa-alert-critical{background:#fef2f2}',
      '[data-theme="light"] .tsa-alert-warn{background:#fefce8}',
      '[data-theme="light"] .tsa-alert-info{background:#f0f9ff}',
      '[data-theme="light"] .tsa-alert-head{background:#e2e8f0;color:#0f172a}',
      '@media (max-width:720px){.tsa-alert{padding:8px 10px;font-size:12.5px}.tsa-alert-src{display:none}}'
    ].join('\n');
    document.head.appendChild(css);
  }

  function render(items) {
    if (!items.length) return;

    var wrap = document.createElement('div');
    wrap.className = 'tsa-alert-banner';
    wrap.setAttribute('data-source', 'docs/data/alerts.json');

    var head = document.createElement('div');
    head.className = 'tsa-alert-head';
    head.innerHTML = '<span class="tsa-alert-head-title">⚠️ 策略提示</span>' +
      '<button class="tsa-alert-close" type="button" aria-label="收起提示">×</button>';
    wrap.appendChild(head);

    var body = document.createElement('div');
    body.className = 'tsa-alert-wrap';
    body.setAttribute('role', 'region');
    body.setAttribute('aria-label', '策略提示');

    items.forEach(function (it) {
      var el = document.createElement('div');
      el.className = 'tsa-alert tsa-alert-' + (it.severity || 'info');
      el.setAttribute('role', 'note');
      el.setAttribute('data-alert-id', it.id || '');

      var html = '<div class="tsa-alert-title">' + esc(it.title) + '</div>' +
        '<div class="tsa-alert-text">' + esc(it.text) + '</div>';
      if (it.caveat) html += '<div class="tsa-alert-caveat">※ ' + esc(it.caveat) + '</div>';
      if (it.verified === false) {
        html += '<div class="tsa-alert-unverified">待回測確認（數字未經獨立核實）</div>';
      }
      if (it.source) html += '<div class="tsa-alert-src">來源：' + esc(it.source) + '</div>';
      el.innerHTML = html;
      body.appendChild(el);
    });

    wrap.appendChild(body);

    // 收起：記住每條的 `updated` 日期，內容更新即再彈
    head.querySelector('.tsa-alert-close').addEventListener('click', function () {
      items.forEach(function (it) {
        if (it.dismissible === false) return;
        try { localStorage.setItem(LS_PREFIX + it.id, String(it.updated || '')); } catch (e) { }
      });
      wrap.remove();
    });

    document.body.insertBefore(wrap, document.body.firstChild);
  }

  var url = depthPrefix() + 'data/alerts.json';
  if (typeof fetch !== 'function') return;
  fetch(url, { cache: 'no-cache' })
    .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(function (payload) {
      var items = pick(payload);
      if (!items.length) return;
      injectCss();
      render(items);
    })
    .catch(function () { /* 冇資料就靜靜哋唔顯示 */ });
})();
