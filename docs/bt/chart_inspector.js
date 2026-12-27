/* ============================================================
   BT 圖表覆盤器（WP-BT4 + 方案 A 共用 OHLC 即時算圖 Fallback）
   ============================================================
   由 BT 2.0 抽屜 #sec-chart 掛點接入：讀同一組 URL 參數
   （?run=<run_id>&basket=<basket_id>#sec-chart）。
   雙軌零 404 數據契約：
     1. 預切片優先：查 index.json.chart_runs -> 讀 ../data/bt_charts/<run>/manifest.json
        -> 命中籃子即按需載入 baskets_{chunk}.json
     2. 共用 OHLC Fallback：整份回測未預切片，或單籃不在精選切片內時，
        查 ../data/bt_ohlc/manifest.json（24 隻外匯對）與時間區間閘門：
        - 完全超出區間時零下載 .json.gz，優雅降級顯示時間對照與診斷卡
        - 區間內自動透過 TSA_OHLC.loadSharedOHLC 解壓（In-Flight 去重＋LRU 快取），
          即時計算 8 大指標（SMA20/50、BB、RSI、MACD、ADX/+DI/-DI、ATR、STC）與 BE 打和價線
   零硬編碼色值：全數透過 getComputedStyle 讀取 --bt-chart-* / --tsa-* 語義變數。
   ============================================================ */
(function () {
  'use strict';

  var SLICES = '../data/bt_charts/';
  var OHLC_BASE = '../data/bt_ohlc/';
  var MAIN_ID = 'chart-canvas';
  var SUBS = [
    ['stc_k', 'STC %K', 'primary', 0, 100], ['stc_d', 'STC %D', 'accent', 0, 100],
    ['rsi', 'RSI', 'warn', 0, 100],
    ['macd', 'MACD', 'primary'], ['macd_signal', 'Signal', 'down'],
    ['adx', 'ADX', 'primary', 0], ['plus_di', '+DI', 'up', 0], ['minus_di', '−DI', 'down', 0],
    ['atr', 'ATR', 'warn']
  ];

  var charts = { main: null, subs: [] };
  var reqSeq = 0;
  var state = {
    run: '',
    basket: '',
    vm: null,
    manifest: null,
    ohlcManifest: null,
    order: [],
    visible: {},
    digits: 5,
    activeParams: null,
    activeParamsLabel: '標準預設'
  };

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function num(v, nd) {
    return (v === null || v === undefined || v === '' || isNaN(v))
      ? '—'
      : Number(v).toLocaleString(undefined, {
          minimumFractionDigits: nd === undefined ? 2 : nd,
          maximumFractionDigits: nd === undefined ? 2 : nd
        });
  }

  // ---------- 零硬編碼色票：動態讀取 --bt-chart-* / --tsa-* ----------
  function palette() {
    var root = $('chart-inspector') || document.documentElement;
    var cs = window.getComputedStyle(root);
    var pick = function (tok, fallbackTok) {
      var v = cs.getPropertyValue(tok).trim();
      if (!v && fallbackTok) v = cs.getPropertyValue(fallbackTok).trim();
      return v || 'currentColor';
    };
    return {
      dark: (document.documentElement.getAttribute('data-theme') || 'dark') === 'dark',
      bg: pick('--bt-chart-bg', '--tsa-bg-surface'),
      text: pick('--bt-chart-text', '--tsa-text-primary'),
      grid: pick('--bt-chart-grid', '--tsa-border'),
      border: pick('--bt-chart-border', '--tsa-border-strong'),
      up: pick('--bt-candle-up', '--tsa-success'),
      down: pick('--bt-candle-down', '--tsa-danger'),
      primary: pick('--bt-line-primary', '--tsa-primary'),
      accent: pick('--bt-line-accent', '--tsa-accent'),
      warn: pick('--bt-line-warn', '--tsa-warning'),
      muted: pick('--bt-line-muted', '--tsa-text-secondary')
    };
  }

  // ---------- 狀態列與即時計算膠囊 ----------
  function setStatus(id, text, isErr) {
    var bar = $(id);
    if (!bar) return;
    bar.className = 'chart-status-bar' + (isErr ? ' err' : '');
    var txt = $('chart-hint-text');
    if (txt) txt.textContent = text;
    else bar.textContent = text;
  }

  function setEngineBadge(mode, elapsedMs) {
    var el = $('bt-engine-status');
    if (!el) return;
    el.className = 'bt-engine-status';
    el.textContent = '';
    if (mode === 'loading') {
      el.classList.add('bt-badge--fallback');
      var sp = document.createElement('span');
      sp.className = 'bt-spinner';
      el.appendChild(sp);
      el.appendChild(document.createTextNode('載入壓縮庫中…'));
    } else if (mode === 'fallback') {
      var ms = Math.max(0, Math.round(elapsedMs || 0));
      el.classList.add(ms > 150 ? 'bt-status--warn' : 'bt-badge--fallback');
      el.textContent = '⚡ 即時算圖 · ' + ms + ' ms';
    } else if (mode === 'presliced') {
      el.classList.add('bt-badge--presliced');
      el.textContent = '📊 預切片快取';
    } else if (mode === 'oor') {
      el.classList.add('bt-badge--oor');
      el.textContent = '⚠️ 超出 K 線範圍';
    } else if (mode === 'unsupported') {
      el.classList.add('bt-badge--oor');
      el.textContent = '⚠️ 未支援品種';
    } else {
      el.textContent = '待機中';
    }
  }

  function setPartialNotice(msg) {
    var n = $('bt-chart-notice');
    if (!n) return;
    if (msg) {
      n.textContent = msg;
      n.classList.add('show');
    } else {
      n.textContent = '';
      n.classList.remove('show');
    }
  }

  function setCanvasLoading(on) {
    var host = $(MAIN_ID);
    if (host) host.classList.toggle('is-loading', !!on);
  }

  // ---------- 數據閘門：零 404 載入預切片與共用 OHLC 清單 ----------
  function hasChartRun(run) {
    var idx = window.BT_GET_INDEX ? window.BT_GET_INDEX() : null;
    if (!idx || !Array.isArray(idx.chart_runs)) return true;
    return idx.chart_runs.indexOf(run) >= 0;
  }
  function persist(k, v) {
    try { if (window.sessionStorage) window.sessionStorage.setItem(k, JSON.stringify(v)); } catch (e) {}
    return v;
  }

  function loadManifest(run) {
    if (!run || !hasChartRun(run)) return Promise.resolve(null);
    var mkey = 'v3-manifest-' + run;
    try {
      if (window.sessionStorage) {
        var c = window.sessionStorage.getItem(mkey);
        if (c) return Promise.resolve(JSON.parse(c));
      }
    } catch (e) {}
    return fetch(SLICES + encodeURIComponent(run) + '/manifest.json', { cache: 'no-cache' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { return d ? persist(mkey, d) : null; })
      .catch(function () { return null; });
  }

  function loadSlice(run, chunk) {
    var key = 'v3-chunk-' + run + '-' + chunk;
    try {
      if (window.sessionStorage) {
        var c = window.sessionStorage.getItem(key);
        if (c) return Promise.resolve(JSON.parse(c));
      }
    } catch (e) {}
    return fetch(SLICES + encodeURIComponent(run) + '/baskets_' + chunk + '.json', { cache: 'no-cache' })
      .then(function (r) { if (!r.ok) throw new Error('baskets_' + chunk + '.json → HTTP ' + r.status); return r.json(); })
      .then(function (d) { persist(key, d); return d; });
  }

  function loadOhlcManifest() {
    if (state.ohlcManifest) return Promise.resolve(state.ohlcManifest);
    if (!window.TSA_OHLC || !window.TSA_OHLC.loadManifest) return Promise.resolve(null);
    return window.TSA_OHLC.loadManifest(OHLC_BASE + 'manifest.json').then(function (m) {
      if (m) state.ohlcManifest = m;
      return m;
    });
  }

  function getOhlcEntryForRun(run, ohlcManifest) {
    var m = ohlcManifest || state.ohlcManifest;
    if (!m || !m.entries || !window.TSA_OHLC) return null;
    var r = window.BT_GET_RUN ? window.BT_GET_RUN(run) : null;
    var rawSym = r && r.symbol ? r.symbol : '';
    var norm = window.TSA_OHLC.normalizeSymbol(rawSym);
    if (!norm) return null;
    return m.entries[norm + '_M5'] || null;
  }

  function findBasketMeta(run, basketId) {
    var d = window.BT_GET_RUN_DETAIL ? window.BT_GET_RUN_DETAIL(run) : null;
    if (!d || !Array.isArray(d.baskets)) return null;
    for (var i = 0; i < d.baskets.length; i++) {
      if (d.baskets[i].basket_id === basketId) return d.baskets[i];
    }
    return null;
  }

  function checkBasketRange(basketObj, entry) {
    if (!basketObj || !entry || !window.TSA_OHLC) return 'none';
    var toMin = window.TSA_OHLC.isoToEpochMin;
    var tOpen = toMin(basketObj.open_time);
    var tClose = toMin(basketObj.close_time);
    var minT = toMin(entry.from);
    var maxT = toMin(entry.to);
    if (tOpen === null || minT === null || maxT === null) return 'none';
    if (tClose === null) tClose = maxT;
    var tfMin = entry.tf_min || 5;
    if (tClose < minT || tOpen > maxT + tfMin) return 'oor';
    if (tOpen < minT || tClose > maxT + tfMin) return 'partial';
    return 'full';
  }

  // ---------- 動態小數位：優先使用 run/entry digits ----------
  function detectDigits(run, sliceDigits, symbolHint) {
    if (sliceDigits !== null && sliceDigits !== undefined && !isNaN(sliceDigits)) return Number(sliceDigits);
    var r = window.BT_GET_RUN ? window.BT_GET_RUN(run) : null;
    if (r && r.digits !== null && r.digits !== undefined && !isNaN(r.digits)) return Number(r.digits);
    var sym = String(symbolHint || (r && r.symbol) || '').toUpperCase();
    if (sym === 'XAUJPY') return 0;
    if (sym.indexOf('XAU') === 0) return 2;
    if (sym.indexOf('JPY') >= 0) return 3;
    return 5;
  }

  // ---------- 統一 ViewModel Adapter（預切片 vs 動態即時算圖） ----------
  function adaptPresliced(sl, chunk) {
    var rawBars = sl.bars || [];
    var bars = rawBars.map(function (b) {
      return { time: b[0] * 60, open: b[1], high: b[2], low: b[3], close: b[4] };
    });
    var overlays = {};
    var rawOv = sl.overlays || {};
    Object.keys(rawOv).forEach(function (k) {
      overlays[k] = (rawOv[k] || [])
        .filter(function (pt) { return pt[1] !== null && pt[1] !== undefined; })
        .map(function (pt) { return { time: pt[0] * 60, value: pt[1] }; });
    });
    var beLine = (sl.be_line || [])
      .filter(function (pt) { return pt[1] !== null && pt[1] !== undefined; })
      .map(function (pt) { return { time: pt[0] * 60, value: pt[1] }; });
    var subs = {};
    var rawSubs = sl.subs || {};
    Object.keys(rawSubs).forEach(function (k) {
      subs[k] = (rawSubs[k] || [])
        .filter(function (pt) { return pt[1] !== null && pt[1] !== undefined; })
        .map(function (pt) { return { time: pt[0] * 60, value: pt[1] }; });
    });
    var barTime = function (idx) {
      return (idx !== null && idx !== undefined && rawBars[idx]) ? rawBars[idx][0] * 60 : null;
    };
    var orderMarkers = (sl.markers || []).map(function (m) {
      return {
        seq: m.seq,
        add_type: m.add_type || '',
        dir: m.dir,
        lots: m.lots,
        net: m.net,
        openTime: barTime(m.open ? m.open[0] : null),
        closeTime: barTime(m.close ? m.close[0] : null)
      };
    });
    return {
      source: 'presliced',
      chunk: chunk,
      symbol: sl.symbol || '',
      digits: sl.digits,
      bars: bars,
      overlays: overlays,
      beLine: beLine,
      subs: subs,
      orderMarkers: orderMarkers,
      meta: {
        basket_id: sl.basket_id,
        direction: sl.direction,
        n_orders: sl.n_orders,
        net_profit: sl.net_profit,
        basket_mae_money: sl.basket_mae_money,
        open_time: sl.open_time,
        close_time: sl.close_time,
        source_tf: sl.source_tf,
        n_bars: sl.n_bars || bars.length,
        partial: false
      }
    };
  }

  function adaptDynamic(dyn, basketObj, entry, calcMs) {
    var overlays = {
      ma_fast: dyn.overlays.ov_ma_fast || [],
      ma_slow: dyn.overlays.ov_ma_slow || [],
      bb_upper: dyn.overlays.ov_bb_upper || [],
      bb_basis: dyn.overlays.ov_bb_basis || [],
      bb_lower: dyn.overlays.ov_bb_lower || []
    };
    return {
      source: 'fallback',
      calcMs: calcMs,
      symbol: entry ? entry.sym : '',
      digits: dyn.digits,
      bars: dyn.bars || [],
      overlays: overlays,
      beLine: dyn.beLine || [],
      subs: dyn.subs || {},
      orderMarkers: dyn.orderMarkers || [],
      meta: {
        basket_id: basketObj ? basketObj.basket_id : state.basket,
        direction: basketObj ? basketObj.direction : '—',
        n_orders: basketObj ? basketObj.n_orders : (dyn.orders ? dyn.orders.length : '—'),
        net_profit: basketObj ? basketObj.net_profit : null,
        basket_mae_money: basketObj ? basketObj.basket_mae_money : null,
        open_time: basketObj ? basketObj.open_time : '—',
        close_time: basketObj ? basketObj.close_time : '—',
        source_tf: dyn.tf_min || (entry && entry.tf_min) || 5,
        n_bars: (dyn.bars || []).length,
        partial: !!dyn.partial,
        ohlcFrom: entry ? entry.from : '',
        ohlcTo: entry ? entry.to : ''
      }
    };
  }

  // ---------- 主圖渲染 ----------
  function renderMain() {
    var host = $(MAIN_ID);
    if (!host || !state.vm) return;
    var vm = state.vm, p = palette(), dg = state.digits;
    if (charts.main) { charts.main.remove(); charts.main = null; }
    var chart = LightweightCharts.createChart(host, {
      layout: { background: { type: 'solid', color: p.bg }, textColor: p.text, fontFamily: 'ui-monospace, Consolas, monospace' },
      grid: { vertLines: { color: p.grid }, horzLines: { color: p.grid } },
      rightPriceScale: { borderColor: p.border },
      timeScale: { borderColor: p.border, timeVisible: true, secondsVisible: false },
      crosshair: { mode: 0 },
      localization: { timeFormatter: fmtTime, priceFormatter: function (v) { return Number(v).toFixed(dg); } }
    });
    charts.main = chart;

    var series = chart.addCandlestickSeries({
      upColor: p.up, downColor: p.down, wickUpColor: p.up, wickDownColor: p.down,
      borderUpColor: p.up, borderDownColor: p.down,
      borderVisible: !p.dark,
      priceFormat: { type: 'price', precision: dg, minMove: Math.pow(10, -dg) }
    });
    series.setData(vm.bars || []);

    // 主圖疊加：均線、保力加與 Dragon Wave 軌道
    var ovStyles = {
      bb_basis: { color: p.muted, lineWidth: 1, lineStyle: 2 },
      bb_upper: { color: p.accent, lineWidth: 1, lineStyle: 2 },
      bb_lower: { color: p.accent, lineWidth: 1, lineStyle: 2 },
      ma_fast: { color: p.primary, lineWidth: 2 },
      ma_slow: { color: p.warn, lineWidth: 2 },
      sma12: { color: p.primary, lineWidth: 1 },
      sma34: { color: p.accent, lineWidth: 1 },
      sma144: { color: p.warn, lineWidth: 1 },
      sma169: { color: p.muted, lineWidth: 1 }
    };
    var ov = vm.overlays || {};
    var isDw = (!ov.bb_upper || !ov.bb_upper.length) && (ov.dw0_upper || ov.dw0_basis);
    Object.keys(ov).forEach(function (name) {
      var draw = false, st = ovStyles[name];
      if (st) {
        draw = !!state.visible['ov_' + name];
      } else if (isDw && /^dw[012]_(upper|basis|lower)$/.test(name)) {
        var part = name.split('_')[1];
        draw = !!state.visible['ov_bb_' + part];
        st = { color: p.accent, lineWidth: 1, lineStyle: part === 'basis' ? 0 : 2 };
      }
      if (!draw || !st || !ov[name] || !ov[name].length) return;
      var s = chart.addLineSeries({
        color: st.color, lineWidth: st.lineWidth, lineStyle: st.lineStyle || 0,
        priceLineVisible: false, lastValueVisible: false
      });
      s.setData(ov[name]);
    });

    // BE 打和價線（長虛線高權重）
    if (state.visible.be && vm.beLine && vm.beLine.length) {
      var be = chart.addLineSeries({
        color: p.warn, lineWidth: 2, lineStyle: 2,
        priceLineVisible: false, lastValueVisible: true, title: 'BE'
      });
      be.setData(vm.beLine);
    }

    // 開平倉標記（依主題變數著色）
    var markers = [];
    (vm.orderMarkers || []).forEach(function (m) {
      var first = m.seq === 1;
      if (m.openTime !== null && m.openTime !== undefined) {
        markers.push({
          time: m.openTime,
          position: m.dir > 0 ? 'belowBar' : 'aboveBar',
          shape: m.dir > 0 ? 'arrowUp' : 'arrowDown',
          color: first ? p.primary : (m.dir > 0 ? p.up : p.down),
          size: first ? 2 : 1,
          text: first ? 'L1' : 'L' + m.seq
        });
      }
      if (m.closeTime !== null && m.closeTime !== undefined) {
        markers.push({
          time: m.closeTime,
          position: m.dir > 0 ? 'aboveBar' : 'belowBar',
          shape: 'circle',
          color: p.text,
          size: 0.5
        });
      }
    });
    markers.sort(function (a, b) { return a.time - b.time; });
    series.setMarkers(markers);
    chart.timeScale().fitContent();
    fitHeight();
  }

  // ---------- 副圖渲染 ----------
  function renderSubs() {
    var hosts = document.querySelectorAll('.sub-chart');
    charts.subs.forEach(function (c) { c.remove(); });
    charts.subs = [];
    var isNarrow = window.innerWidth <= 560;
    var subH = isNarrow ? 96 : 110;
    hosts.forEach(function (host) {
      var key = host.getAttribute('data-key');
      var wrap = host.parentNode;
      if (!state.visible[key] || !state.vm) {
        if (wrap && wrap.classList.contains('sub-wrap')) wrap.style.display = 'none';
        else host.style.display = 'none';
        return;
      }
      if (wrap && wrap.classList.contains('sub-wrap')) wrap.style.display = '';
      host.style.display = '';
      var p = palette(), cfg = null;
      SUBS.forEach(function (s) { if (s[0] === key) cfg = s; });
      if (!cfg) return;
      var lineColor = p[cfg[2]] || p.primary;
      var chart = LightweightCharts.createChart(host, {
        layout: { background: { type: 'solid', color: p.bg }, textColor: p.text },
        grid: { vertLines: { color: p.grid }, horzLines: { color: p.grid } },
        rightPriceScale: { borderColor: p.border },
        timeScale: { borderColor: p.border, timeVisible: true, secondsVisible: false, visible: false },
        crosshair: { mode: 0 },
        handleScale: false, handleScroll: false,
        height: subH
      });
      var s = chart.addLineSeries({ color: lineColor, lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false });
      var pts = (state.vm.subs && state.vm.subs[key]) ? state.vm.subs[key] : [];
      s.setData(pts);
      if (cfg[3] !== undefined) {
        s.createPriceLine({ price: cfg[3], color: p.border, lineWidth: 1, lineStyle: 3, axisLabelVisible: false });
      }
      if (cfg[4] !== undefined) {
        s.createPriceLine({ price: cfg[4], color: p.border, lineWidth: 1, lineStyle: 3, axisLabelVisible: false });
      }
      chart.applyOptions({ width: Math.floor(host.clientWidth), height: subH });
      charts.subs.push(chart);
      if (charts.main) {
        charts.main.timeScale().subscribeVisibleLogicalRangeChange(function (r) {
          if (r) { try { chart.timeScale().setVisibleLogicalRange(r); } catch (e) {} }
        });
        chart.timeScale().subscribeVisibleLogicalRangeChange(function (r) {
          if (r) { try { charts.main.timeScale().setVisibleLogicalRange(r); } catch (e) {} }
        });
      }
    });
  }

  function fmtTime(t) { return new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' '); }
  function fitHeight() {
    var host = $(MAIN_ID);
    if (!host) return;
    var h = window.innerWidth <= 560
      ? 240
      : Math.max(280, Math.min(460, Math.round(window.innerWidth * 0.36)));
    host.style.height = h + 'px';
    if (charts.main) {
      charts.main.applyOptions({ width: Math.floor(host.clientWidth), height: Math.floor(host.clientHeight) });
    }
    var subH = window.innerWidth <= 560 ? 96 : 110;
    var subHosts = document.querySelectorAll('.sub-chart');
    var ci = 0;
    subHosts.forEach(function (sh) {
      var key = sh.getAttribute('data-key');
      if (state.visible[key] && state.vm && charts.subs[ci]) {
        charts.subs[ci].applyOptions({ width: Math.floor(sh.clientWidth), height: subH });
        ci++;
      }
    });
  }
  var rsTimer = null;
  window.addEventListener('resize', function () {
    clearTimeout(rsTimer);
    rsTimer = setTimeout(function () { fitHeight(); }, 120);
  });

  // ---------- 診斷卡（右欄，即使超出 K 線範圍亦保持可讀） ----------
  function renderInfo(metaOverride, ordersOverride) {
    var info = $('chart-info');
    if (!info) return;
    var b = metaOverride || (state.vm && state.vm.meta) || null;
    if (!b) { info.innerHTML = ''; return; }
    var srcBadge = '';
    if (state.vm && state.vm.source === 'presliced') {
      srcBadge = ' <span class="badge bt-badge--presliced">📊 預切片</span>';
    } else if (state.vm && state.vm.source === 'fallback') {
      srcBadge = ' <span class="badge bt-badge--fallback">⚡ 即時算圖</span>';
    }
    var html = '<div class="k">籃子</div><div class="v">' + esc(b.basket_id || '—') + srcBadge + '</div>' +
      '<p>方向 ' + esc(b.direction || '—') + '｜層數 ' + (b.n_orders || '—') + '｜淨利 ' + num(b.net_profit) + '｜最大浮虧 ' + num(b.basket_mae_money) + '</p>' +
      '<p>開倉 ' + esc(b.open_time || '—') + ' → 平倉 ' + esc(b.close_time || '—') + (b.source_tf ? '｜K 線週期 ' + b.source_tf + ' 分鐘' : '') + '</p>';
    var marks = ordersOverride || (state.vm && state.vm.orderMarkers) || [];
    if (marks.length) {
      html += '<div class="k" style="margin-top:8px">開倉標記</div><div class="tw"><table class="t"><thead><tr><th>#</th><th>類型</th><th class="num">手數</th><th class="num">淨利</th></tr></thead><tbody>';
      marks.forEach(function (m) {
        html += '<tr><td>' + m.seq + '</td><td>' + esc(m.add_type || '') + '</td><td class="num">' + num(m.lots) + '</td><td class="num">' + num(m.net) + '</td></tr>';
      });
      html += '</tbody></table></div>';
    }
    info.innerHTML = html;
  }

  // ---------- 下拉選單與上下籃同步 ----------
  function syncSelect() {
    var sel = $('ch-pick');
    if (sel && state.basket) sel.value = state.basket;
    var box = $('chart-body');
    if (box) {
      box.querySelectorAll('tr[data-basket]').forEach(function (tr) {
        tr.classList.toggle('sel', tr.getAttribute('data-basket') === state.basket);
      });
    }
  }
  function stepBasket(delta) {
    if (!state.order.length) return;
    var i = state.order.indexOf(state.basket);
    var nxt = state.order[(i < 0 ? 0 : (i + delta + state.order.length) % state.order.length)];
    if (window.BT_SELECT_BASKET) window.BT_SELECT_BASKET(nxt, false);
    else window.BT_CHART.show(state.run, nxt);
  }

  function rerender() {
    if (state.vm) { renderMain(); renderSubs(); }
  }

  function clearCanvas(keepInfo) {
    state.vm = null;
    setCanvasLoading(false);
    setPartialNotice('');
    if (charts.main) { charts.main.remove(); charts.main = null; }
    charts.subs.forEach(function (c) { c.remove(); });
    charts.subs = [];
    if (!keepInfo && $('chart-info')) $('chart-info').innerHTML = '';
  }

  // ---------- 依據預切片 + 共用 OHLC 覆蓋範圍標記籃子列表與下拉選單 ----------
  function populateSelectAndBadges(manifest, ohlcEntry, run) {
    var sel = $('ch-pick');
    var hasPre = (manifest && manifest.baskets) ? manifest.baskets : {};
    var allRows = Array.prototype.slice.call(document.querySelectorAll('#chart-body tr[data-basket]'));
    var slicedKeys = Object.keys(hasPre);

    if (!allRows.length) {
      state.order = slicedKeys;
      if (sel) {
        sel.innerHTML = slicedKeys.map(function (bid) {
          return '<option value="' + esc(bid) + '">📊 ' + esc(bid.replace(/^.*:/, '#')) + '（預切片）</option>';
        }).join('');
      }
      return { firstAvailable: slicedKeys[0] || null, nPre: slicedKeys.length, nLive: 0 };
    }

    var preList = [], liveList = [], oorList = [];
    allRows.forEach(function (tr) {
      var bid = tr.getAttribute('data-basket');
      var td0 = tr.querySelector('td');
      // 清除舊徽章避免重複附加
      if (td0) {
        td0.querySelectorAll('.bt-row-src-badge').forEach(function (el) { el.remove(); });
      }
      var appendRowBadge = function (text, cls) {
        if (!td0) return;
        var sp = document.createElement('span');
        sp.className = 'badge bt-row-src-badge ' + cls;
        sp.style.marginLeft = '6px';
        sp.textContent = text;
        td0.appendChild(sp);
      };

      if (hasPre[bid]) {
        tr.classList.add('has-chart');
        appendRowBadge('📊 有圖', 'bt-badge--presliced');
        preList.push(bid);
      } else if (ohlcEntry) {
        var bObj = findBasketMeta(run, bid);
        var rng = checkBasketRange(bObj, ohlcEntry);
        if (rng === 'full' || rng === 'partial') {
          tr.classList.add('has-chart');
          appendRowBadge('⚡ 即時算圖', 'bt-badge--fallback');
          liveList.push(bid);
        } else {
          appendRowBadge('超出 K 線範圍', 'bt-badge--oor');
          oorList.push(bid);
        }
      } else {
        oorList.push(bid);
      }
    });

    state.order = preList.concat(liveList, oorList);
    if (sel) {
      sel.innerHTML =
        preList.map(function (bid) { return '<option value="' + esc(bid) + '">📊 ' + esc(bid.replace(/^.*:/, '#')) + '（預切片）</option>'; }).join('') +
        liveList.map(function (bid) { return '<option value="' + esc(bid) + '">⚡ ' + esc(bid.replace(/^.*:/, '#')) + '（即時算圖）</option>'; }).join('') +
        oorList.map(function (bid) { return '<option value="' + esc(bid) + '">' + esc(bid.replace(/^.*:/, '#')) + '（超出範圍）</option>'; }).join('');
      if (state.basket) sel.value = state.basket;
    }

    return {
      firstAvailable: preList[0] || liveList[0] || null,
      nPre: preList.length,
      nLive: liveList.length
    };
  }

  // ---------- 公開介面（BT 2.0 呼叫） ----------
  window.BT_CHART = {
    onRun: function (run, selectedBasket) {
      state.run = run;
      var mySeq = ++reqSeq;
      return Promise.all([loadManifest(run), loadOhlcManifest()]).then(function (res) {
        if (mySeq !== reqSeq) return;
        var manifest = res[0];
        var ohlcManifest = res[1];
        state.manifest = manifest;
        var ohlcEntry = getOhlcEntryForRun(run, ohlcManifest);
        var stats = populateSelectAndBadges(manifest, ohlcEntry, run);

        var hasDetail = !!(window.BT_GET_RUN_DETAIL && window.BT_GET_RUN_DETAIL(run));
        if (!stats.firstAvailable) {
          clearCanvas();
          if (!hasDetail && !manifest) {
            setEngineBadge('idle');
            setStatus('chart-hint', '呢個回測冇常駐逐筆明細，暫時未能即時畫圖（請揀附有明細嘅回測）。');
          } else if (!ohlcEntry) {
            setEngineBadge('unsupported');
            setStatus('chart-hint', '此回測品種暫時未收錄喺共用 M5 K 線庫，且未有預切片。');
          } else {
            setEngineBadge('oor');
            setStatus('chart-hint', '此回測所有籃子均超出共用 ' + ohlcEntry.sym + ' M5 K 線庫涵蓋區間（' + ohlcEntry.from + ' → ' + ohlcEntry.to + '）。');
          }
          return;
        }

        var targetBasket = selectedBasket && state.order.indexOf(selectedBasket) >= 0
          ? selectedBasket
          : stats.firstAvailable;
        if (selectedBasket && targetBasket === selectedBasket) {
          return window.BT_CHART.show(run, selectedBasket);
        }
        if (window.BT_SELECT_BASKET) window.BT_SELECT_BASKET(targetBasket, true);
        else return window.BT_CHART.show(run, targetBasket);
      });
    },

    show: function (run, basket) {
      state.run = run;
      state.basket = basket;
      var mySeq = ++reqSeq;
      setPartialNotice('');
      setCanvasLoading(true);
      setStatus('chart-hint', '正在解析 K 線來源…');

      return Promise.all([loadManifest(run), loadOhlcManifest()]).then(function (res) {
        if (mySeq !== reqSeq) return;
        var manifest = res[0];
        var ohlcManifest = res[1];
        state.manifest = manifest;
        var ohlcEntry = getOhlcEntryForRun(run, ohlcManifest);
        syncSelect();

        // 路徑 1：預切片優先
        var chunk = (manifest && manifest.baskets) ? manifest.baskets[basket] : null;
        if (chunk) {
          setStatus('chart-hint', '正在載入預切片 K 線…');
          return loadSlice(run, chunk).then(function (chunkData) {
            if (mySeq !== reqSeq) return;
            var sl = (chunkData.baskets || []).filter(function (b) { return b.basket_id === basket; })[0];
            if (!sl) throw new Error('切片檔入面搵唔到籃子 ' + basket);
            state.vm = adaptPresliced(sl, chunk);
            state.digits = detectDigits(run, sl.digits, sl.symbol);
            setCanvasLoading(false);
            renderMain();
            renderSubs();
            renderInfo();
            syncSelect();
            setEngineBadge('presliced');
            setStatus('chart-hint', '已載入籃子 ' + basket.replace(/^.*:/, '#') + '（' + state.vm.meta.n_bars + ' 根 K 線，' + state.digits + ' 位小數，預切片 baskets_' + chunk + '）。');
          });
        }

        // 路徑 2：共用 OHLC 即時算圖 Fallback（零 404）
        var basketObj = findBasketMeta(run, basket);
        var orders = window.BT_GET_BASKET_TRADES ? window.BT_GET_BASKET_TRADES(run, basket) : [];
        if (!ohlcEntry) {
          clearCanvas(true);
          renderInfo(basketObj, orders.map(function (o, idx) {
            return { seq: o.basket_seq || (idx + 1), add_type: o.add_type || '', lots: o.lots, net: o.net_profit };
          }));
          setEngineBadge('unsupported');
          setStatus('chart-hint', '呢個品種未有共用 M5 K 線庫，亦未有預切片（右側診斷卡仍可檢視該籃數據）。');
          return;
        }

        var rng = checkBasketRange(basketObj, ohlcEntry);
        if (rng === 'oor' || rng === 'none') {
          clearCanvas(true);
          renderInfo(basketObj, orders.map(function (o, idx) {
            return { seq: o.basket_seq || (idx + 1), add_type: o.add_type || '', lots: o.lots, net: o.net_profit };
          }));
          setEngineBadge('oor');
          setStatus('chart-hint', '籃子 ' + basket.replace(/^.*:/, '#') + '（' + (basketObj ? basketObj.open_time + ' → ' + basketObj.close_time : '—') + '）超出共用 ' + ohlcEntry.sym + ' M5 K 線庫區間（' + ohlcEntry.from + ' → ' + ohlcEntry.to + '），未下載壓縮檔。');
          return;
        }

        setEngineBadge('loading');
        setStatus('chart-hint', '正在下載並解壓共用 ' + ohlcEntry.sym + ' M5 壓縮 K 線庫…');
        var url = OHLC_BASE + ohlcEntry.file;
        return window.TSA_OHLC.loadSharedOHLC(url).then(function (store) {
          if (mySeq !== reqSeq) return;
          var t0 = performance.now();
          var dyn = window.TSA_OHLC.buildBasketSlice(store, basketObj.open_time, basketObj.close_time, orders, undefined, undefined, state.activeParams);
          var calcMs = performance.now() - t0;
          if (!dyn) {
            clearCanvas(true);
            renderInfo(basketObj, orders.map(function (o, idx) {
              return { seq: o.basket_seq || (idx + 1), add_type: o.add_type || '', lots: o.lots, net: o.net_profit };
            }));
            setEngineBadge('oor');
            setStatus('chart-hint', '籃子 ' + basket.replace(/^.*:/, '#') + ' 無法於共用 ' + ohlcEntry.sym + ' M5 庫中對齊 K 線視窗。');
            return;
          }
          state.vm = adaptDynamic(dyn, basketObj, ohlcEntry, calcMs);
          state.digits = detectDigits(run, dyn.digits, ohlcEntry.sym);
          setCanvasLoading(false);
          renderMain();
          renderSubs();
          renderInfo();
          syncSelect();
          setEngineBadge('fallback', calcMs);
          if (dyn.partial) {
            setPartialNotice('⚠️ 局部截斷提示：此籃子部分時段或指標暖機區間跨越共用 ' + ohlcEntry.sym + ' M5 庫邊界（' + ohlcEntry.from + ' → ' + ohlcEntry.to + '），已渲染可用區段。');
          }
          var pTag = state.activeParamsLabel ? ('，參數：' + state.activeParamsLabel) : '';
          setStatus('chart-hint', '即時算圖完成：籃子 ' + basket.replace(/^.*:/, '#') + '（' + state.vm.meta.n_bars + ' 根 M5 燭，' + state.digits + ' 位小數' + pTag + '，耗時 ' + calcMs.toFixed(1) + ' ms）。');
        });
      }).catch(function (e) {
        if (mySeq !== reqSeq) return;
        clearCanvas();
        setEngineBadge('oor');
        setStatus('chart-hint', '載入失敗：' + e.message, true);
      });
    },

    setSeries: function (key, on) {
      state.visible[key] = on;
      if (key.indexOf('ov_') === 0 || key === 'be') { if (state.vm) renderMain(); }
      else renderSubs();
    },

    setActiveParams: function (params, label) {
      state.activeParams = params || null;
      state.activeParamsLabel = label || '標準預設';
      if (state.run && state.basket && state.vm && state.vm.source === 'fallback') {
        window.BT_CHART.show(state.run, state.basket);
      }
    },

    rerender: rerender,
    state: state
  };

  // ---------- 自動掛入 #sec-chart（保留 #chart-body 可見！） ----------
  function mount() {
    var sec = document.getElementById('sec-chart');
    if (!sec || window.BT_CHART_MOUNTED) return;
    window.BT_CHART_MOUNTED = true;
    var html =
      '<div id="chart-inspector">' +
      '  <div id="chart-hint" class="chart-status-bar" role="status">' +
      '    <span id="chart-hint-text" class="chart-status-text">揀一個回測同籃子之後，呢度會優先載入預切片，或自動以共用 M5 K 線庫即時計算 8 大指標。</span>' +
      '    <span id="bt-engine-status" class="bt-engine-status" aria-live="polite">待機中</span>' +
      '  </div>' +
      '  <div id="bt-chart-notice" class="bt-chart-notice" role="alert"></div>' +
      '  <div class="chart-toolbar">' +
      '    <div class="chart-nav">' +
      '      <button id="ch-prev" class="btn" type="button" title="上一個籃子">◀ 上一籃</button>' +
      '      <select id="ch-pick" aria-label="選擇籃子"></select>' +
      '      <button id="ch-next" class="btn" type="button" title="下一個籃子">下一籃 ▶</button>' +
      '    </div>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="be" checked> 打和價</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_ma_fast" checked> 快線</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_ma_slow" checked> 慢線</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_bb_upper" checked> 帶上</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_bb_basis" checked> 帶中</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_bb_lower" checked> 帶下</label>' +
      '  </div>' +
      '  <div class="chart-layout">' +
      '    <div class="chart-main-col"><div id="' + MAIN_ID + '" class="chart-canvas"></div>' +
      '      <div class="sub-grid">' +
      SUBS.map(function (s) {
        return '<div class="sub-wrap"><span class="sub-label">' + esc(s[1]) + '</span><div class="sub-chart" data-key="' + s[0] + '"></div></div>';
      }).join('') +
      '      </div></div>' +
      '    <div id="chart-info" class="chart-info card"></div>' +
      '  </div>' +
      '</div>';
    var wrap = document.createElement('div');
    wrap.innerHTML = html;
    var bodyEl = sec.querySelector('#chart-body');
    if (bodyEl) sec.insertBefore(wrap, bodyEl);
    else sec.appendChild(wrap);

    state.visible = {
      be: true, ov_ma_fast: true, ov_ma_slow: true, ov_bb_upper: true, ov_bb_basis: true, ov_bb_lower: true,
      stc_k: true, stc_d: true, rsi: true, macd: true, macd_signal: true, adx: true, plus_di: true, minus_di: true, atr: false
    };
    sec.querySelectorAll('.chart-toolbar input[data-key]').forEach(function (cb) {
      cb.addEventListener('change', function () { window.BT_CHART.setSeries(cb.getAttribute('data-key'), cb.checked); });
    });
    var subToggles = document.createElement('div');
    subToggles.className = 'chart-toolbar';
    subToggles.innerHTML = SUBS.map(function (s) {
      return '<label class="chart-chk"><input type="checkbox" data-key="' + s[0] + '"' + (state.visible[s[0]] ? ' checked' : '') + '> ' + esc(s[1]) + '</label>';
    }).join('');
    sec.querySelector('.sub-grid').parentNode.insertBefore(subToggles, sec.querySelector('.sub-grid'));
    subToggles.querySelectorAll('input[data-key]').forEach(function (cb) {
      cb.addEventListener('change', function () { window.BT_CHART.setSeries(cb.getAttribute('data-key'), cb.checked); });
    });
    $('ch-prev').addEventListener('click', function () { stepBasket(-1); });
    $('ch-next').addEventListener('click', function () { stepBasket(1); });
    $('ch-pick').addEventListener('change', function () {
      var bid = this.value;
      if (window.BT_SELECT_BASKET) window.BT_SELECT_BASKET(bid, false);
      else if (state.run && bid) window.BT_CHART.show(state.run, bid);
    });
    if (window.BT_ON_THEME_CHANGE) {
      window.BT_ON_THEME_CHANGE(function () { rerender(); });
    } else if ('MutationObserver' in window) {
      new MutationObserver(rerender).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    }
    window.addEventListener('tsa-bt-params-change', function (e) {
      var detail = (e && e.detail) || {};
      window.BT_CHART.setActiveParams(detail.params || null, detail.label || '標準預設');
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
