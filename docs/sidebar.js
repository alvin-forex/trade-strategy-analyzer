/* TSA Sidebar Navigation JS - 統一導航 + 主題切換 + 自動注入 CSS
 * 2026-12-05 統一真值改造：window.TSA_NAV_ITEMS 為全站唯一選單清單，
 * 獨立頁（sidebar.js）與統一框架（shell.html）共用同一份陣列，杜絕兩邊唔同步。
 */
(function(){
  window.TSA_NAV_ITEMS = [
    { type:'link', href:'admin/index.html', page:'index', icon:'🏠', label:'首頁' },
    { type:'link', href:'shell.html', page:'shell', icon:'🧭', label:'統一導航 Shell', shellSkip:true },
    { type:'link', href:'signal_ranking.html', page:'signal_ranking', icon:'🏆', label:'Signal 排名' },
    { type:'link', href:'ccy_ranking.html', page:'ccy_ranking', icon:'💱', label:'CCY 排名' },
    { type:'link', href:'pair_dna/index.html', page:'pair_dna', icon:'🧬', label:'貨幣特性與季節性' },
    { type:'link', href:'zigzag/index.html', page:'zigzag', icon:'📐', label:'ZigZag 波段報告' },
    { type:'link', href:'portfolios/portfolio_master_report_v2.html', page:'portfolios', icon:'💼', label:'Portfolio 統一版' },
    { type:'sep' },
    { type:'link', href:'reviews/', page:'reviews', icon:'📅', label:'覆盤報告' },
    { type:'link', href:'ccy_power/index.html', page:'ccy_power', icon:'⚡', label:'CCY Power' },
    { type:'sep' },
    { type:'section', icon:'📊', label:'外匯分析' },
    { type:'link', href:'forex_news.html', page:'forex_news', icon:'📄', label:'外匯新聞', sub:true },
    { type:'sep' },
    { type:'section', icon:'🧮', label:'工具' },
    { type:'link', href:'volatility_table/index.html', page:'volatility', icon:'📊', label:'波幅表', sub:true },
    { type:'link', href:'set_fit/index.html', page:'set_fit', icon:'🧪', label:'策略檔適應性健檢', sub:true },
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

  // 如果喺 iframe 內或由 shell.html 自己宿主渲染，唔重複注入獨立 sidebar
  if(window !== window.top || window.TSA_SHELL_HOST) return;
  // === 自動注入 sidebar.css（新頁面只需加 <script src="sidebar.js">）===
  var path = window.location.pathname;
  var cssDepth = '';
  /* 2026-11-04 P5：深度邏輯升級 root 層感知——11-01 重組（34b49ae0）後大多數
     子站已落 root 層（ccy_power/portfolios/reviews/reports/4h_reports/
     forex_reports/forex_hub/ccy/downloads/data/home/prd），舊清單只識 admin
     舊路徑 → root 子目錄頁 depth='' 全部 link 死。改：admin/=../，
     root 一層子目錄=../，其餘（root 頁）=''。 */
  /* 2026-11-05 W4：深度通用化——rootSub 白名單只識一層子目錄，reviews/monthly｜
     weekly 兩層頁會出 ../ 死鏈（sidebar nav 半數 404）。改按路徑段數計：
     admin=../；root 內以 path 段數（減檔名）推深度，N 段目錄=N-1 個 ../；
     root 頁=''。對現有 0/1 層頁行為逐頁等價（admin 舊路徑分支照顧）。 */
  /* 2026-11-27 AC 修正：GitHub Pages 專案站路徑係 /<repo>/<dir>/file，
     舊寫法把 repo 段都算入深度，令所有子目錄頁的導航 link 全部 404。
     改為先剝掉 '<repo>/' 前綴，再按實際剩餘目錄層數計 depth。 */
  var REPO_BASE = '/trade-strategy-analyzer/';
  var relPath = path.indexOf(REPO_BASE) === 0 ? path.slice(REPO_BASE.length) : path.replace(/^\//,'');
  var segN = relPath.split('/').length - 1; /* 'file'→0；'dir/file'→1；'a/b/file'→2 */
  cssDepth = segN > 0 ? new Array(segN + 1).join('../') : '';

  // Check if sidebar.css already loaded
  var cssLoaded = false;
  var links = document.querySelectorAll('link[rel="stylesheet"]');
  for(var i=0; i<links.length; i++){
    if(links[i].href.indexOf('sidebar.css') >= 0) { cssLoaded = true; break; }
  }
  if(!cssLoaded){
    var cssLink = document.createElement('link');
    cssLink.rel = 'stylesheet';
    cssLink.href = cssDepth + 'sidebar.css';
    document.head.appendChild(cssLink);
  }

  // === 主題初始化（必須最先執行，避免閃屏）===
  var savedTheme = localStorage.getItem('tsa-theme') || 'dark';
  document.documentElement.setAttribute('data-theme', savedTheme);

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
    <!-- 主題切換按鈕（底部）-->
    <div class="sidebar-footer">
      <button class="sidebar-theme-toggle" id="tsa-theme-btn" title="切換亮/暗模式">
        <span class="theme-icon">🌙</span>
        <span class="theme-label">深色模式</span>
      </button>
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
      localStorage.setItem('tsa-theme', next);
      updateThemeUI(next);
      // 觸發自訂事件，等頁面內容可選擇性更新
      window.dispatchEvent(new CustomEvent('tsa-theme-change', {detail:{theme:next}}));
    };
  }

  // === 高亮當前頁面 ===
  var filename = path.split('/').pop().replace('.html','');
  var links = sidebar.querySelectorAll('.sidebar-link');
  links.forEach(function(link){
    var dp = link.getAttribute('data-page');
    if(dp==='index' && (filename==='index' || filename==='dashboard') && !path.includes('/ccy_power/') && !path.includes('/volatility_table/') && !path.includes('/pair_dna/') && !path.includes('/set_fit/') && !path.includes('/zigzag/')) link.classList.add('active');
    else if(dp==='shell' && filename==='shell') link.classList.add('active');
    else if(dp==='signal_ranking' && filename==='signal_ranking') link.classList.add('active');
    else if(dp==='ccy_ranking' && filename==='ccy_ranking') link.classList.add('active');
    else if(dp==='volatility' && (path.includes('/volatility_table/') || filename==='volatility' || filename==='ccy_timeframe_volatility')) link.classList.add('active');
    else if(dp==='set_fit' && path.includes('/set_fit/')) link.classList.add('active');
    else if(dp==='pair_dna' && path.includes('/pair_dna/')) link.classList.add('active');
    else if(dp==='zigzag' && path.includes('/zigzag/')) link.classList.add('active');
    else if(dp==='tha' && path.includes('/tha/')) link.classList.add('active');
    else if(dp==='crossma' && path.includes('/crossma/')) link.classList.add('active');
    else if(dp==='ccy_power' && (path.includes('/ccy_power/') || filename==='ccy_power')) link.classList.add('active');
    else if(dp==='portfolios' && path.includes('/admin/portfolios/')) link.classList.add('active');
    else if(dp==='reviews' && path.includes('/admin/reviews/')) link.classList.add('active');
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
