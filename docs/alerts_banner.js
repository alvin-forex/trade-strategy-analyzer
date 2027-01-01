/* TSA 策略提示 — sidebar 🔔（卡 #136 → #153 方案 B，老闆 12-16 08:54 批）
 *
 * 資料源：docs/data/alerts.json（單一真相源；改 JSON 就全站生效，唔使改 HTML）
 * 掛載：由 docs/sidebar.js 載入（sidebar.js 已覆蓋全站），自己計深度、自己建元素。
 *
 * 方案 B（#153）——舊版係 body 頂一個 700 幾像素高嘅橫幅，佔首屏 78–102%（12-16 live 量度）。
 * 而家：
 *  - 桌面：sidebar 導覽列最頂一粒「🔔 策略提示」＋未讀 badge；點開先展開提示面板（fixed，
 *    唔入 normal flow ⇒ 正文零遮擋、零跳動）。
 *  - 手機（≤768px，sidebar.css 呢個斷點會收埋 sidebar）：右上角一粒固定 🔔。
 *  - 每條顯示「更新 MM-DD」同公開短標籤 source_label；內部 source（檔名／卡號／信箱路徑）
 *    永遠唔上公開頁。
 *  - expires 冇寫就當 updated + 14 日；過期唔顯示。`dismissible` 條目「全部已讀」後記入
 *    localStorage，key 帶 `updated` 日期——內容一更新就自動再彈。
 *  - 色全部用宿主 token（tsa_tokens.css／sidebar.css），冇硬編。
 *  - 冇資料／fetch 失敗／冇 sidebar → 靜靜哋唔顯示。提示唔可以因為 404 而整爛個頁。
 *  - 密碼頁（staticrypt-body）唔顯示；iframe／shell 宿主內唔重複渲染。
 *
 * 純函數部分掛喺 window.TSA_ALERTS_CORE（engine/tests/test_alerts_sidebar_bell.py 用 node 真行），
 * 同 engine/alerts_banner.py 嘅 is_active／effective_expiry／format_updated 同一套規則。
 */
(function () {
  'use strict';

  var REPO_BASE = '/trade-strategy-analyzer/';
  var LS_PREFIX = 'tsa_alert_dismissed_';
  var DEFAULT_EXPIRY_DAYS = 14;
  var MOBILE_MAX = 768;          // 同 sidebar.css 嘅手機斷點一致

  /* 同 engine/alerts_banner.py::page_group 同一套規則（兩邊要一齊改） */
  function pageGroup() {
    var p = window.location.pathname.replace(/\\/g, '/').toLowerCase();
    p = p.replace(REPO_BASE, '/');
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

  /* ---------- 日期（全部用 UTC 算，避開 DST／時區令日期偏一日） ---------- */
  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function parseIsoDate(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
    return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) : NaN;
  }

  function addDays(iso, n) {
    var t = parseIsoDate(iso);
    if (isNaN(t)) return '';
    return new Date(t + n * 86400000).toISOString().slice(0, 10);
  }

  function todayIso(now) {
    now = now || new Date();
    return now.getFullYear() + '-' + pad(now.getMonth() + 1) + '-' + pad(now.getDate());
  }

  function effectiveExpiry(it) {
    if (it && it.expires) return String(it.expires);
    return (it && it.updated) ? addDays(it.updated, DEFAULT_EXPIRY_DAYS) : '';
  }

  /* 未過期就 active；expires 嗰日仲顯示（「有效至」），第二日先落架 */
  function isActive(it, today) {
    var e = effectiveExpiry(it);
    return !e || today <= e;
  }

  function sourceLabel(it) {
    return (it && it.source_label && String(it.source_label).trim()) || '';
  }

  function isDismissed(it) {
    try {
      return localStorage.getItem(LS_PREFIX + it.id) === String(it.updated || '');
    } catch (e) {
      return false; /* 私密模式：照顯示 */
    }
  }

  function pick(payload, today) {
    var group = pageGroup();
    var list = (payload && payload.alerts) || [];
    var out = [];
    for (var i = 0; i < list.length; i++) {
      var it = list[i];
      if (!it || it.enabled === false) continue;
      var scope = it.scope || [];
      if (scope.indexOf('all') < 0 && scope.indexOf(group) < 0) continue;
      if (!isActive(it, today)) continue;
      if (isDismissed(it)) continue;
      out.push(it);
    }
    return out;
  }

  window.TSA_ALERTS_CORE = {
    pageGroup: pageGroup, pick: pick, isActive: isActive, effectiveExpiry: effectiveExpiry,
    addDays: addDays, todayIso: todayIso, sourceLabel: sourceLabel, LS_PREFIX: LS_PREFIX,
    DEFAULT_EXPIRY_DAYS: DEFAULT_EXPIRY_DAYS, MOBILE_MAX: MOBILE_MAX
  };

  // 密碼頁（staticrypt 未解鎖）唔顯示；解鎖後 plaintext 內嘅 sidebar.js 會再載本腳本一次。
  if (document.body && document.body.classList.contains('staticrypt-body')) return;
  if (window !== window.top || window.TSA_SHELL_HOST) return;
  if (typeof fetch !== 'function') return;

  function depthPrefix() {
    var path = window.location.pathname;
    var rel = path.indexOf(REPO_BASE) === 0 ? path.slice(REPO_BASE.length) : path.replace(/^\//, '');
    var segN = rel.split('/').length - 1;
    return segN > 0 ? new Array(segN + 1).join('../') : '';
  }

  /* 宿主 token。全站有 144 頁冇載 tsa_tokens.css（例：crossma/v1.html、set_fit/index.html）——
     嗰啲頁 `var(--bg-card)` 係空，面板會變透明。所以：頁面有 token 就用 token（跟主題）；
     冇 token 就用下面呢組後備值（同 tsa_tokens.css 深色值逐個相同，測試會對）。
     `--sidebar-*` 由 sidebar.css 喺 :root 定義，一定有。 */
  var TOKENS = {
    'bg-card': '#161E2E', bg: '#0F1520', text: '#E6EDF5', 'text2': '#A8B4C4', border: '#2A3650',
    'bg-hover': '#1C2638', primary: '#5CA8FF', red: '#EF4444', yellow: '#EAB308', accent: '#38BDF8'
  };

  function hasHostTokens() {
    try {
      return !!getComputedStyle(document.documentElement).getPropertyValue('--bg-card').trim();
    } catch (e) {
      return false;
    }
  }

  function injectCss() {
    if (document.getElementById('tsa-alert-css')) return;
    var host = hasHostTokens();
    /* 全有或全無：頁面冇齊 token 就唔好引用 `var(--x)`——有啲頁（例：set_fit）自己定咗 `--text` 但冇 `--bg-card`，
       半參半後備會變成淺色主題深字配深底。 */
    function v(name) { return host ? 'var(--' + name + ')' : TOKENS[name]; }
    var lines = [
      '/* 🔔 本體：桌面喺 sidebar 導覽列最頂（同 nav link 同款高）；sidebar.css 嘅 `#tsa-sidebar *` 全部 !important，所以呢度要跟 */',
      '.tsa-alert-bell{position:relative;display:flex;align-items:center;gap:10px;width:100%;padding:10px 18px;box-sizing:border-box;background:transparent;border:0;border-left:3px solid transparent;color:var(--sidebar-text) !important;font:inherit;font-size:14px !important;font-weight:600 !important;line-height:1.4 !important;cursor:pointer;text-align:left}',
      '.tsa-alert-bell:hover,.tsa-alert-bell[aria-expanded="true"]{background:var(--sidebar-hover-bg);color:var(--sidebar-logo-text) !important}',
      '.tsa-alert-bell .tsa-alert-bell-icon{font-size:16px !important;line-height:1}',
      '.tsa-alert-badge{margin-left:auto;min-width:20px;height:20px;padding:0 6px;box-sizing:border-box;border-radius:10px;background:' + v('primary') + ';color:' + v('bg-card') + ' !important;font-size:12px !important;font-weight:700;line-height:20px;text-align:center}',
      '.tsa-alert-badge[hidden]{display:none}',
      '/* 手機：sidebar 收埋 ⇒ 右上角一粒固定 🔔（同漢堡掣同款 40px） */',
      '.tsa-alert-bell-mobile{display:none;position:fixed;top:10px;right:12px;z-index:1001;width:40px;height:40px;padding:0;justify-content:center;background:var(--sidebar-bg);border:1px solid var(--sidebar-border);border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,.3)}',
      '.tsa-alert-bell-mobile .tsa-alert-bell-label{display:none}',
      '.tsa-alert-bell-mobile .tsa-alert-badge{position:absolute;top:-6px;right:-6px;margin:0}',
      '@media (max-width:768px){.tsa-alert-bell-mobile{display:flex}}',
      '/* 面板：fixed，唔入 normal flow */',
      '.tsa-alert-panel{position:fixed;z-index:1002;box-sizing:border-box;overflow-y:auto;background:' + v('bg-card') + ';color:' + v('text') + ';border:1px solid ' + v('border') + ';border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.35);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif;font-size:13px;line-height:1.5}',
      '.tsa-alert-panel[hidden]{display:none}',
      '.tsa-alert-head{position:sticky;top:0;display:flex;align-items:center;gap:8px;padding:8px 12px;background:' + v('bg-hover') + ';color:' + v('text') + ';font-weight:700}',
      '.tsa-alert-head-title{flex:1}',
      '.tsa-alert-foot{color:' + v('text2') + ';font-size:11px;font-weight:500}',
      '.tsa-alert-readall{background:' + v('primary') + ';color:' + v('bg-card') + ';border:0;border-radius:6px;padding:4px 10px;font-size:12px;font-weight:700;cursor:pointer}',
      '.tsa-alert-wrap{display:flex;flex-direction:column;gap:1px}',
      '.tsa-alert{padding:9px 12px;border-left:4px solid ' + v('accent') + ';background:' + v('bg-card') + ';color:' + v('text') + '}',
      '.tsa-alert-critical{border-left-color:' + v('red') + '}',
      '.tsa-alert-warn{border-left-color:' + v('yellow') + '}',
      '.tsa-alert-title{font-weight:700;margin-bottom:2px;color:' + v('text') + '}',
      '.tsa-alert-text{color:' + v('text') + '}',
      '.tsa-alert-caveat{margin-top:4px;font-size:12px;color:' + v('text2') + '}',
      '.tsa-alert-unverified{display:inline-block;margin-top:4px;padding:1px 8px;border-radius:999px;background:' + v('red') + ';color:' + v('bg') + ';font-size:12px;font-weight:600}',
      '.tsa-alert-meta{display:flex;flex-wrap:wrap;gap:10px;margin-top:4px;font-size:11px;color:' + v('text2') + '}',
      '@media (max-width:768px){.tsa-alert{padding:8px 10px;font-size:12.5px}}'
    ];
    if (host) {
      lines.splice(lines.length - 2, 0, '[data-theme="light"] .tsa-alert-unverified{color:var(--bg-card)}');
    }
    var css = document.createElement('style');
    css.id = 'tsa-alert-css';
    css.textContent = lines.join('\n');
    document.head.appendChild(css);
  }

  function itemHtml(it) {
    var html = '<div class="tsa-alert-title">' + esc(it.title) + '</div>' +
      '<div class="tsa-alert-text">' + esc(it.text) + '</div>';
    if (it.caveat) html += '<div class="tsa-alert-caveat">※ ' + esc(it.caveat) + '</div>';
    if (it.verified === false) {
      html += '<div class="tsa-alert-unverified">待回測確認（數字未經獨立核實）</div>';
    }
    var meta = '';
    var upd = /^\d{4}-\d{2}-\d{2}$/.test(String(it.updated || ''));
    if (upd) meta += '<span class="tsa-alert-updated">更新 ' + String(it.updated).slice(5) + '</span>';
    if (sourceLabel(it)) meta += '<span class="tsa-alert-src">來源：' + esc(sourceLabel(it)) + '</span>';
    if (meta) html += '<div class="tsa-alert-meta">' + meta + '</div>';
    return '<div class="tsa-alert tsa-alert-' + (it.severity || 'info') + '" role="note" data-alert-id="' + esc(it.id || '') + '">' + html + '</div>';
  }

  function badgeHtml(n) {
    return '<span class="tsa-alert-badge"' + (n ? '' : ' hidden') + ' aria-label="' + n + ' 條未讀提示">' + n + '</span>';
  }

  function mount(items, payload) {
    var sidebar = document.getElementById('tsa-sidebar');
    var links = sidebar && sidebar.querySelector('.sidebar-links');
    if (!links) return;                      // 冇 sidebar 嘅頁唔顯示（同「冇資料」一樣靜靜哋）
    injectCss();

    var bell = document.createElement('button');
    bell.type = 'button';
    bell.className = 'tsa-alert-bell';
    bell.id = 'tsa-alert-bell';
    bell.setAttribute('aria-haspopup', 'dialog');
    bell.setAttribute('aria-expanded', 'false');
    bell.setAttribute('data-source', 'docs/data/alerts.json');
    bell.innerHTML = '<span class="tsa-alert-bell-icon" aria-hidden="true">🔔</span>' +
      '<span class="tsa-alert-bell-label">策略提示</span>' + badgeHtml(items.length);
    links.insertBefore(bell, links.firstChild);

    var bellMobile = document.createElement('button');
    bellMobile.type = 'button';
    bellMobile.className = 'tsa-alert-bell tsa-alert-bell-mobile';
    bellMobile.id = 'tsa-alert-bell-mobile';
    bellMobile.setAttribute('aria-haspopup', 'dialog');
    bellMobile.setAttribute('aria-expanded', 'false');
    bellMobile.setAttribute('aria-label', '策略提示');
    bellMobile.innerHTML = bell.innerHTML;
    document.body.appendChild(bellMobile);

    var panel = document.createElement('div');
    panel.className = 'tsa-alert-panel';
    panel.id = 'tsa-alert-panel';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', '策略提示');
    panel.setAttribute('data-source', 'docs/data/alerts.json');
    panel.hidden = true;
    var fileStamp = /^\d{4}-\d{2}-\d{2}$/.test(String((payload && payload.updated) || ''));
    panel.innerHTML = '<div class="tsa-alert-head">' +
      '<span class="tsa-alert-head-title">🔔 策略提示</span>' +
      (fileStamp ? '<span class="tsa-alert-foot">清單更新 ' + String(payload.updated).slice(5) + '</span>' : '') +
      '<button class="tsa-alert-readall" type="button">全部已讀</button></div>' +
      '<div class="tsa-alert-wrap" role="region" aria-label="策略提示">' +
      items.map(itemHtml).join('') + '</div>';
    document.body.appendChild(panel);

    function place() {
      var vw = document.documentElement.clientWidth;
      if (vw <= MOBILE_MAX) {
        panel.style.left = '8px';
        panel.style.right = '8px';
        panel.style.top = '60px';
        panel.style.width = 'auto';
      } else {
        var r = bell.getBoundingClientRect();
        var left = Math.max(8, Math.round(r.left));
        panel.style.left = left + 'px';
        panel.style.right = 'auto';
        panel.style.top = Math.round(r.bottom + 6) + 'px';
        panel.style.width = Math.min(360, vw - left - 16) + 'px';
      }
      panel.style.maxHeight = 'calc(100vh - ' + (parseInt(panel.style.top, 10) + 12) + 'px)';
    }

    function setOpen(open) {
      panel.hidden = !open;
      bell.setAttribute('aria-expanded', String(open));
      bellMobile.setAttribute('aria-expanded', String(open));
      if (open) place();
    }

    function toggle() { setOpen(panel.hidden); }
    bell.addEventListener('click', toggle);
    bellMobile.addEventListener('click', toggle);
    document.addEventListener('click', function (e) {
      if (panel.hidden) return;
      var t = e.target;
      if (panel.contains(t) || bell.contains(t) || bellMobile.contains(t)) return;
      setOpen(false);
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') setOpen(false);
    });
    window.addEventListener('resize', function () { if (!panel.hidden) place(); });

    /* 全部已讀：記住每條嘅 `updated` 日期（內容更新即再彈）；dismissible:false 唔收 */
    panel.querySelector('.tsa-alert-readall').addEventListener('click', function () {
      var left = 0;
      items.forEach(function (it) {
        if (it.dismissible === false) { left += 1; return; }
        try { localStorage.setItem(LS_PREFIX + it.id, String(it.updated || '')); } catch (e) { }
        var node = panel.querySelector('[data-alert-id="' + (it.id || '') + '"]');
        if (node) node.remove();
      });
      var badges = [bell, bellMobile];
      badges.forEach(function (b) {
        var badge = b.querySelector('.tsa-alert-badge');
        badge.hidden = !left;
        badge.textContent = String(left);
        badge.setAttribute('aria-label', left + ' 條未讀提示');
      });
      if (!left) setOpen(false);
    });
  }

  var url = depthPrefix() + 'data/alerts.json';
  fetch(url, { cache: 'no-cache' })
    .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(function (payload) {
      var items = pick(payload, todayIso());
      if (!items.length) return;
      mount(items, payload);
    })
    .catch(function () { /* 冇資料就靜靜哋唔顯示 */ });
})();
