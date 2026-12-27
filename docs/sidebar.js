/* TSA Sidebar Navigation JS - 統一導航 + 主題切換 + 自動注入 CSS + 全站單一輕量密碼閘門
 * 2026-12-05 統一真值改造：window.TSA_NAV_ITEMS 為全站唯一選單清單，
 * 獨立頁（sidebar.js）與統一框架（shell.html）共用同一份陣列，杜絕兩邊唔同步。
 * 2026-12-22 Batch 1 統一底座改造：前置注入 tsa-theme.css + 實作全站單一輕量密碼閘門（tsa2026）。
 */
(function(){
  // === 1. 全站唯一選單真值（嚴禁硬寫死第二份清單）===
  window.TSA_NAV_ITEMS = [
    { type:'link', href:'admin/index.html', page:'index', icon:'🏠', label:'首頁' },
    { type:'link', href:'shell.html', page:'shell', icon:'🧭', label:'統一導航 Shell', shellSkip:true },
    { type:'link', href:'signal_ranking.html', page:'signal_ranking', icon:'🏆', label:'Signal 排名' },
    { type:'link', href:'ccy_ranking.html', page:'ccy_ranking', icon:'💱', label:'CCY 排名' },
    { type:'link', href:'pair_dna/index.html', page:'pair_dna', icon:'🧬', label:'貨幣特性與季節性' },
    { type:'link', href:'zigzag/index.html', page:'zigzag', icon:'📐', label:'ZigZag 波段報告' },
    { type:'sep' },
    /* 2026-12-16 老闆指令：覆盤報告（reviews/）整個區塊刪除，日後重做 ⇒ 入口暫停 */
    { type:'link', href:'ccy_power/index.html', page:'ccy_power', icon:'⚡', label:'CCY Power' },
    { type:'sep' },
    { type:'section', icon:'📊', label:'外匯分析' },
    { type:'link', href:'forex_news.html', page:'forex_news', icon:'📄', label:'外匯新聞', sub:true },
    { type:'sep' },
    { type:'section', icon:'🧮', label:'工具' },
    { type:'link', href:'volatility_table/index.html', page:'volatility', icon:'📊', label:'波幅表', sub:true },
    { type:'link', href:'set_fit/index.html', page:'set_fit', icon:'🧪', label:'策略檔適應性健檢', sub:true },
    { type:'link', href:'bt/index.html', page:'bt', icon:'🗂️', label:'BT 研發檔案庫', sub:true },
    { type:'link', href:'tha/v52.html', page:'tha', icon:'🧮', label:'交易分析 THA', sub:true },
    { type:'link', href:'crossma/v1.html', page:'crossma', icon:'📈', label:'CrossMA 參數記錄', sub:true },
    { type:'link', href:'tug_of_war_calculator.html', page:'tug_of_war', icon:'⚔️', label:'拔河計算機', sub:true }
  ];

  window.renderTsaNavHtml = function(prefix, isShell){
    return window.TSA_NAV_ITEMS.filter(function(it){ return !(isShell && it.shellSkip); }).map(function(it){
      if(it.type === 'sep') return '<div class="sidebar-sep"></div>';
      if(it.type === 'section') return '<div class="sidebar-section-title"><span class="icon">' + it.icon + '</span>' + it.label + '</div>';
      var cls = 'sidebar-link' + (it.sub ? ' sub-link' : '');
      return '<a href="' + prefix + it.href + '" class="' + cls + '" data-page="' + it.page + '"><span class="icon">' + it.icon + '</span>' + it.label + '</a>';
    }).join('\n      ');
  };

  // === 2. 計算相對路徑深度 cssDepth（提前至 iframe 守衛前，確保子頁與獨立頁都能注入 tsa-theme.css）===
  var path = window.location.pathname;
  var cssDepth = '';
  /* 2026-11-27 AC 修正：GitHub Pages 專案站路徑係 /<repo>/<dir>/file，
     先剝掉 '<repo>/' 前綴，再按實際剩餘目錄層數計 depth。 */
  var REPO_BASE = '/trade-strategy-analyzer/';
  var relPath = path.indexOf(REPO_BASE) === 0 ? path.slice(REPO_BASE.length) : path.replace(/^\//,'');
  var segN = relPath.split('/').length - 1; /* 'file'→0；'dir/file'→1；'a/b/file'→2 */
  cssDepth = segN > 0 ? new Array(segN + 1).join('../') : '';

  // === 3. 主題初始化與前置自動注入 tsa-theme.css（頂層與 iframe 內頁皆執行）===
  var savedTheme = 'dark';
  try { savedTheme = localStorage.getItem('tsa-theme') || 'dark'; } catch(e) {}
  document.documentElement.setAttribute('data-theme', savedTheme);

  (function ensureTsaThemeCss(){
    var head = document.head || document.getElementsByTagName('head')[0];
    if(!head) return;
    var themeLoaded = false;
    var allLinks = document.querySelectorAll('link[rel="stylesheet"]');
    for(var i = 0; i < allLinks.length; i++){
      var hrefAttr = allLinks[i].getAttribute('href') || '';
      if(hrefAttr.indexOf('tsa-theme.css') >= 0 || allLinks[i].href.indexOf('tsa-theme.css') >= 0){
        themeLoaded = true;
        break;
      }
    }
    if(!themeLoaded){
      var themeLink = document.createElement('link');
      themeLink.rel = 'stylesheet';
      themeLink.href = cssDepth + 'tsa-theme.css';
      head.insertBefore(themeLink, head.firstChild);
    }
  })();

  // === 4. 全站輕量單一密碼閘門模組（Single Passcode Gate）===
  // 純 JS 同步簡易雜湊（djb2），零外部依賴，支援 http:// / https:// / file://
  function tsaSimpleHash(str){
    var h = 5381;
    for(var i = 0; i < str.length; i++){
      h = ((h << 5) + h) ^ str.charCodeAt(i);
    }
    return (h >>> 0).toString(16);
  }

  /* 預設全站通行密碼：'TSA-ffisthebest'（對應 djb2 hex 雜湊值為 'b726092d'；2026-12-27 老闆指示由 tsa2026 改換）
   * 如日後需更改密碼，只需修改下方預設字串或直接替換 passHash 常數即可。 */
  window.TSA_AUTH_CONFIG = window.TSA_AUTH_CONFIG || {
    storageKey: 'tsa-auth-v1',
    passHash: 'b726092d' // tsaSimpleHash('TSA-ffisthebest')
  };

  window.tsaIsUnlocked = function(){
    try {
      return localStorage.getItem(window.TSA_AUTH_CONFIG.storageKey) === window.TSA_AUTH_CONFIG.passHash;
    } catch(e) {
      return false;
    }
  };

  window.tsaUnlock = function(pwd){
    if(tsaSimpleHash(String(pwd || '').trim()) === window.TSA_AUTH_CONFIG.passHash){
      try {
        localStorage.setItem(window.TSA_AUTH_CONFIG.storageKey, window.TSA_AUTH_CONFIG.passHash);
      } catch(e) {}
      var gate = document.getElementById('tsa-auth-gate');
      if(gate) gate.remove();
      document.documentElement.classList.remove('tsa-locked');
      return true;
    }
    return false;
  };

  window.mountTsaAuthGate = function(){
    // 已解鎖或處於 iframe 內（由頂層 shell.html 統一攔截）則不渲染遮罩
    if(window.tsaIsUnlocked()) return;
    if(window !== window.top) return;

    function renderGate(){
      if(window.tsaIsUnlocked()) return;
      var existing = document.getElementById('tsa-auth-gate');
      if(existing){
        var existingInput = existing.querySelector('.tsa-auth-input');
        if(existingInput) existingInput.focus();
        return;
      }
      if(!document.body) return;

      document.documentElement.classList.add('tsa-locked');

      var gate = document.createElement('div');
      gate.id = 'tsa-auth-gate';
      gate.className = 'tsa-auth-gate';
      gate.setAttribute('role', 'dialog');
      gate.setAttribute('aria-modal', 'true');
      gate.setAttribute('aria-labelledby', 'tsa-auth-title');
      gate.innerHTML = [
        '<div class="tsa-auth-card" id="tsa-auth-card">',
        '  <div class="tsa-auth-badge" aria-hidden="true">🦀</div>',
        '  <h2 class="tsa-auth-title" id="tsa-auth-title">TSA 訪問驗證</h2>',
        '  <p class="tsa-auth-sub">請輸入全站通行密碼以瀏覽策略數據（輸入一次即全站通行）</p>',
        '  <form id="tsa-auth-form" autocomplete="off">',
        '    <div class="tsa-auth-field">',
        '      <input type="password" class="tsa-auth-input" id="tsa-auth-input" placeholder="請輸入通行密碼" autocomplete="current-password" required />',
        '      <button type="button" class="tsa-auth-eye" id="tsa-auth-eye" title="顯示／隱藏密碼" aria-label="顯示或隱藏密碼">👁️</button>',
        '    </div>',
        '    <button type="submit" class="tsa-auth-submit" id="tsa-auth-submit">解鎖進入</button>',
        '    <div class="tsa-auth-error" id="tsa-auth-error" aria-live="polite"></div>',
        '  </form>',
        '</div>'
      ].join('');

      // 僅以 fixed 遮罩覆蓋於 body，嚴禁清空或阻斷原頁面業務 DOM 生成
      document.body.appendChild(gate);

      var form = gate.querySelector('#tsa-auth-form');
      var input = gate.querySelector('#tsa-auth-input');
      var eyeBtn = gate.querySelector('#tsa-auth-eye');
      var errEl = gate.querySelector('#tsa-auth-error');
      var card = gate.querySelector('#tsa-auth-card');

      if(eyeBtn && input){
        eyeBtn.onclick = function(){
          var isPwd = input.type === 'password';
          input.type = isPwd ? 'text' : 'password';
          eyeBtn.textContent = isPwd ? '🙈' : '👁️';
          input.focus();
        };
      }

      if(form && input){
        form.onsubmit = function(ev){
          ev.preventDefault();
          if(window.tsaUnlock(input.value)){
            errEl.textContent = '';
          } else {
            errEl.textContent = '密碼不正確，請重新輸入';
            card.classList.remove('tsa-shake');
            void card.offsetWidth; // 觸發重繪以重播搖晃動畫
            card.classList.add('tsa-shake');
            input.select();
          }
        };
        setTimeout(function(){ try { input.focus(); } catch(e) {} }, 30);
      }
    }

    if(document.body){
      renderGate();
    } else {
      document.addEventListener('DOMContentLoaded', renderGate);
    }
  };

  window.tsaLock = function(){
    try { localStorage.removeItem(window.TSA_AUTH_CONFIG.storageKey); } catch(e) {}
    window.mountTsaAuthGate();
  };

  // 頂層頁面自動檢查並掛載密碼閘門（shell.html 亦會顯式呼叫一次，內部具防重入保護）
  window.mountTsaAuthGate();

  // === 5. Iframe / Shell Host 守衛：如果喺 iframe 內或由 shell.html 自己宿主渲染，唔重複注入獨立 sidebar ===
  if(window !== window.top || window.TSA_SHELL_HOST) return;

  // === 6. 自動注入 sidebar.css（新頁面只需加 <script src="sidebar.js">）===
  var cssLoaded = false;
  var styleLinks = document.querySelectorAll('link[rel="stylesheet"]');
  for(var i = 0; i < styleLinks.length; i++){
    if(styleLinks[i].href.indexOf('sidebar.css') >= 0) { cssLoaded = true; break; }
  }
  if(!cssLoaded){
    var cssLink = document.createElement('link');
    cssLink.rel = 'stylesheet';
    cssLink.href = cssDepth + 'sidebar.css';
    document.head.appendChild(cssLink);
  }

  // === 計算相對路徑深度 ===
  var depth = cssDepth; // reuse computed depth

  // === 建立 Sidebar HTML ===
  var sidebar = document.createElement('nav');
  sidebar.className = 'sidebar';
  sidebar.id = 'tsa-sidebar';
  sidebar.innerHTML = `
    <div class="sidebar-logo">
      <a href="${depth}index.html">🦀 TSA</a>
      <div class="sub">Trade Strategy Analyzer</div>
    </div>
    <div class="sidebar-links">
      ${window.renderTsaNavHtml(depth, false)}
    </div>
    <!-- 主題切換與鎖定按鈕（底部）-->
    <div class="sidebar-footer">
      <button class="sidebar-theme-toggle" id="tsa-theme-btn" type="button" title="切換亮/暗模式">
        <span class="theme-icon">🌙</span>
        <span class="theme-label">深色模式</span>
      </button>
      <button class="sidebar-lock-btn" id="tsa-lock-btn" type="button" title="鎖定網站（需重新輸入密碼）">🔒 鎖定網站</button>
    </div>
  `;

  // === Mobile 漢堡按鈕 ===
  var toggle = document.createElement('button');
  toggle.className = 'sidebar-toggle';
  toggle.id = 'tsa-sidebar-toggle';
  toggle.innerHTML = '☰';
  toggle.setAttribute('aria-label', '開啟選單');
  toggle.onclick = function(){
    sidebar.classList.toggle('open');
    var ov = document.getElementById('tsa-overlay');
    if(ov) ov.classList.toggle('show');
  };

  // === Mobile 遮罩 ===
  var overlay = document.createElement('div');
  overlay.className = 'sidebar-overlay';
  overlay.id = 'tsa-overlay';
  overlay.onclick = function(){
    sidebar.classList.remove('open');
    overlay.classList.remove('show');
  };

  // === 插入 DOM ===
  document.body.appendChild(sidebar);
  document.body.appendChild(toggle);
  document.body.appendChild(overlay);
  document.body.classList.add('has-sidebar');

  // === 主題切換功能 ===
  var themeBtn = document.getElementById('tsa-theme-btn');
  var themeIcon = sidebar.querySelector('.theme-icon');
  var themeLabel = sidebar.querySelector('.theme-label');

  function updateThemeUI(theme){
    if(theme === 'dark'){
      themeIcon.textContent = '☀️';
      themeLabel.textContent = '淺色模式';
    } else {
      themeIcon.textContent = '🌙';
      themeLabel.textContent = '深色模式';
    }
  }

  // 初始化按鈕 UI
  updateThemeUI(savedTheme);

  // 主題切換事件
  if(themeBtn){
    themeBtn.onclick = function(){
      var current = document.documentElement.getAttribute('data-theme');
      var next = current === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      try { localStorage.setItem('tsa-theme', next); } catch(e) {}
      updateThemeUI(next);
      // 觸發自訂事件，等頁面內容可選擇性更新
      window.dispatchEvent(new CustomEvent('tsa-theme-change', {detail:{theme:next}}));
    };
  }

  // 重新上鎖按鈕事件
  var lockBtn = document.getElementById('tsa-lock-btn');
  if(lockBtn){
    lockBtn.onclick = function(){
      if(typeof window.tsaLock === 'function') window.tsaLock();
    };
  }

  // === 高亮當前頁面 ===
  var filename = path.split('/').pop().replace('.html','');
  var navLinks = sidebar.querySelectorAll('.sidebar-link');
  navLinks.forEach(function(link){
    var dp = link.getAttribute('data-page');
    if(dp==='index' && (filename==='index' || filename==='dashboard') && !path.includes('/ccy_power/') && !path.includes('/volatility_table/') && !path.includes('/pair_dna/') && !path.includes('/set_fit/') && !path.includes('/zigzag/') && !path.includes('/bt/')) link.classList.add('active');
    else if(dp==='shell' && filename==='shell') link.classList.add('active');
    else if(dp==='signal_ranking' && filename==='signal_ranking') link.classList.add('active');
    else if(dp==='ccy_ranking' && filename==='ccy_ranking') link.classList.add('active');
    else if(dp==='volatility' && (path.includes('/volatility_table/') || filename==='volatility' || filename==='ccy_timeframe_volatility')) link.classList.add('active');
    else if(dp==='set_fit' && path.includes('/set_fit/')) link.classList.add('active');
    else if(dp==='bt' && path.includes('/bt/')) link.classList.add('active');
    else if(dp==='pair_dna' && path.includes('/pair_dna/')) link.classList.add('active');
    else if(dp==='zigzag' && path.includes('/zigzag/')) link.classList.add('active');
    else if(dp==='tha' && path.includes('/tha/')) link.classList.add('active');
    else if(dp==='crossma' && path.includes('/crossma/')) link.classList.add('active');
    else if(dp==='ccy_power' && (path.includes('/ccy_power/') || filename==='ccy_power')) link.classList.add('active');
    else if(dp==='portfolios' && path.includes('/admin/portfolios/')) link.classList.add('active');
    else if(dp==='review_filter' && filename==='review_filter') link.classList.add('active');
    else if(dp==='forex_hub_4h' && (path.includes('/admin/forex_hub/') || path.includes('/admin/4h_reports/') || path.includes('/reports/'))) link.classList.add('active');
    else if(dp==='forex_hub_daily' && path.includes('/admin/forex_hub/') && window.location.hash==='#daily') link.classList.add('active');
    else if(dp!=='index' && filename.includes(dp)) link.classList.add('active');
  });

  // === 通用 Tab 切換邏輯 ===
  document.addEventListener('DOMContentLoaded', function(){
    var tabBtns = document.querySelectorAll('.tab[data-tab], .tab[onclick]');
    tabBtns.forEach(function(btn){
      // Skip if already has onclick handler
      if(btn.getAttribute('onclick')) return;
      btn.addEventListener('click', function(){
        var target = btn.getAttribute('data-tab');
        if(!target) return;
        // Find closest tabs container
        var tabsContainer = btn.closest('.tabs') || btn.parentElement;
        var contentArea = tabsContainer ? tabsContainer.nextElementSibling : null;
        if(!contentArea) {
          // Try finding content as sibling of parent .tabs-layout
          var layout = btn.closest('.tabs-layout');
          if(layout) contentArea = layout.querySelector('.tabs-content');
        }
        if(!contentArea) return;
        // Deactivate all tabs in same container
        tabsContainer.querySelectorAll('.tab').forEach(function(t){ t.classList.remove('active'); });
        btn.classList.add('active');
        // Hide all panels in content area
        contentArea.querySelectorAll('.tab-panel').forEach(function(p){ p.classList.remove('active'); });
        // Show target panel
        var panel = contentArea.querySelector('#' + target);
        if(panel) panel.classList.add('active');
      });
    });
  });

  // === 策略提示橫幅（卡 #136）：alerts_banner.js 自己 fetch data/alerts.json
  // 並建容器，呢度只負責載入腳本。放喺 sidebar.js 係因為 746／758 頁都已載它，
  // 唔使逐頁加 mount point。腳本自己會跳過密碼頁同 iframe。
  (function loadAlertsBanner(){
    if(document.getElementById('tsa-alerts-banner-js')) return;
    var s = document.createElement('script');
    s.id = 'tsa-alerts-banner-js';
    s.src = cssDepth + 'alerts_banner.js';
    s.async = true;
    document.head.appendChild(s);
  })();
})();
