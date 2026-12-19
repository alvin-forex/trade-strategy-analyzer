/* ============================================================
   BT 圖表覆盤器（WP-BT4）— K 線主圖＋副圖＋診斷卡
   ============================================================
   由 BT3 嘅 #sec-chart 掛點接入：讀同一組 URL 參數
   （?run=<run_id>&basket=<basket_id>#sec-chart），
   載入 docs/data/bt_charts/{run_id}/baskets_{chunk}.json，
   用離線打包嘅 Lightweight Charts（docs/js/vendor/）畫：
     · 主圖：K 線＋開倉箭嘴（L1 醒目）＋打和價虛線＋S/L、T/P
     · 副圖（可勾選）：STC %K/%D、RSI、MACD、ADX/DI、ATR
   深淺色主題由 BT_ON_THEME_CHANGE 即時重繪（零返工掛鈎）。
   檔案唔內嵌任何數據；全部 fetch()。
   ============================================================ */
(function () {
  'use strict';

  var SLICES = '../data/bt_charts/';
  var MAIN_ID = 'chart-canvas';
  var SUBS = [
    ['stc_k', 'STC %K', '#5CA8FF', 0, 100], ['stc_d', 'STC %D', '#38BDF8', 0, 100],
    ['rsi', 'RSI', '#EAB308', 0, 100],
    ['macd', 'MACD', '#5CA8FF'], ['macd_signal', 'Signal', '#EF4444'],
    ['adx', 'ADX', '#5CA8FF', 0], ['plus_di', '+DI', '#22C55E', 0], ['minus_di', '−DI', '#EF4444', 0],
    ['atr', 'ATR', '#F97316']
  ];
  var TF_SEC = { 60: 3600, 240: 14400, 1440: 86400, 10080: 604800, 43200: 2592000 };
  var charts = { main: null, subs: [] };
  var state = { run: '', basket: '', series: null, slice: null, visible: {} };

  function $(id) { return document.getElementById(id); }
  function esc(s) { return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function num(v, nd) { return (v === null || v === undefined || v === '' || isNaN(v)) ? '—' : Number(v).toLocaleString(undefined, { minimumFractionDigits: nd === undefined ? 2 : nd, maximumFractionDigits: nd === undefined ? 2 : nd }); }

  function palette() {
    var dark = (document.documentElement.getAttribute('data-theme') || 'dark') === 'dark';
    return {
      dark: dark,
      bg: dark ? '#0F1520' : '#FFFFFF',
      text: dark ? '#E6EDF5' : '#1E293B',
      grid: dark ? '#1C2638' : '#E2E8F0',
      border: dark ? '#2A3650' : '#CBD5E1',
      up: '#22C55E', down: '#EF4444',
      primary: dark ? '#5CA8FF' : '#2563EB',
      accent: dark ? '#38BDF8' : '#0EA5E9',
      yellow: '#EAB308', orange: '#F97316', gold: '#FFD700'
    };
  }

  // ---------- 數據 ----------
  function sliceFiles(run) {                                     // manifest -> 邊個 chunk 有邊個籃
    var mkey = 'slices-' + run;
    if (window.sessionStorage) {
      var c = window.sessionStorage.getItem(mkey);
      if (c) { return Promise.resolve(JSON.parse(c)); }
    }
    return fetch('../data/bt_registry/index.json', { cache: 'no-cache' }).then(function (r) { return r.json(); }).then(function () {
      return [];                                                 // manifest 喺 DB；呢度用目錄掃描後備
    }).catch(function () { return []; }).then(function (fallback) {
      if (fallback.length) return persist(mkey, fallback);
      // 後備：逐個 chunk 讀 manifest 行（文件唔大）
      var out = [], n = 1;
      function next() {
        return fetch(SLICES + encodeURIComponent(run) + '/baskets_' + n + '.json', { cache: 'no-cache' }).then(function (r) {
          if (!r.ok) return null;
          return r.json().then(function (chunk) {
            (chunk.baskets || []).forEach(function (b, i) { out.push({ basket_id: b.basket_id, chunk: n, offset: i }); });
            n++; return next();
          });
        }).catch(function () { return null; });
      }
      return next().then(function () { return persist(mkey, out); });
    });
  }
  function persist(k, v) { if (window.sessionStorage) window.sessionStorage.setItem(k, JSON.stringify(v)); return v; }

  function loadSlice(run, chunk) {
    var key = 'chunk-' + run + '-' + chunk;
    if (window.sessionStorage) {
      var c = window.sessionStorage.getItem(key);
      if (c) return Promise.resolve(JSON.parse(c));
    }
    return fetch(SLICES + encodeURIComponent(run) + '/baskets_' + chunk + '.json', { cache: 'no-cache' })
      .then(function (r) { if (!r.ok) throw new Error('baskets_' + chunk + '.json → HTTP ' + r.status); return r.json(); })
      .then(function (d) { persist(key, d); return d; });
  }

  // ---------- 時間軸：分鐘 -> Lightweight Charts 嘅 business day／UTCTimestamp ----------
  function tfSeconds(tf) { return TF_SEC[tf] || tf * 60; }
  function toTime(min, tfMin) {
    // 用 UTCTimestamp（秒）；keepOriginalTimeBarSpacing 唔需要
    return min * 60;
  }

  // ---------- 主圖 ----------
  function renderMain() {
    var host = $(MAIN_ID);
    if (!host || !state.slice) return;
    var p = palette(), tf = state.slice.source_tf || 60;
    if (charts.main) { charts.main.remove(); charts.main = null; }
    var chart = LightweightCharts.createChart(host, {
      layout: { background: { type: 'solid', color: p.bg }, textColor: p.text, fontFamily: 'ui-monospace, Consolas, monospace' },
      grid: { vertLines: { color: p.grid }, horzLines: { color: p.grid } },
      rightPriceScale: { borderColor: p.border },
      timeScale: { borderColor: p.border, timeVisible: true, secondsVisible: false },
      crosshair: { mode: 0 },
      localization: { timeFormatter: fmtTime, priceFormatter: function (v) { return num(v, 5); } }
    });
    charts.main = chart;
    var bars = state.slice.bars || [];
    var series = chart.addCandlestickSeries({
      upColor: p.up, downColor: p.down, wickUpColor: p.up, wickDownColor: p.down,
      borderVisible: false, priceFormat: { type: 'price', precision: 5, minMove: 0.00001 }
    });
    series.setData(bars.map(function (b) {
      return { time: b[0] * 60, open: b[1], high: b[2], low: b[3], close: b[4] };
    }));
    // 主圖疊加：均線／帶（overlays 係 [minute, value] 序列）
    var ovStyles = {
      bb_basis: { color: p.accent, lineWidth: 1 }, bb_upper: { color: p.accent, lineWidth: 1, lineStyle: 2 },
      bb_lower: { color: p.accent, lineWidth: 1, lineStyle: 2 },
      ma_fast: { color: p.primary, lineWidth: 2 }, ma_slow: { color: p.orange, lineWidth: 2 },
      sma12: { color: p.primary, lineWidth: 1 }, sma34: { color: p.accent, lineWidth: 1 },
      sma144: { color: p.orange, lineWidth: 1 }, sma169: { color: p.gold, lineWidth: 1 }
    };
    Object.keys(state.slice.overlays || {}).forEach(function (name) {
      var st = ovStyles[name];
      if (!st || !state.visible['ov_' + name]) return;
      var s = chart.addLineSeries({ color: st.color, lineWidth: st.lineWidth, lineStyle: st.lineStyle || 0, priceLineVisible: false, lastValueVisible: false });
      s.setData((state.slice.overlays[name] || []).filter(function (pt) { return pt[1] !== null; })
        .map(function (pt) { return { time: pt[0] * 60, value: pt[1] }; }));
    });
    // 打和價虛線（be_line：[minute, price|null]）
    if (state.visible.be && state.slice.be_line) {
      var be = chart.addLineSeries({ color: p.yellow, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, title: 'BE' });
      be.setData(state.slice.be_line.filter(function (pt) { return pt[1] !== null; }).map(function (pt) { return { time: pt[0] * 60, value: pt[1] }; }));
    }
    // 開平倉箭嘴：L1 用大 marker，L2+ 細 marker
    // marker.open/close = [barIndex, price]; bars[barIndex][0] = minute (chart time = minute*60)
    var barTime = function (idx) {
      var bars = state.slice.bars || [];
      return (idx !== null && idx !== undefined && bars[idx]) ? bars[idx][0] * 60 : null;
    };
    var markers = [];
    (state.slice.markers || []).forEach(function (m) {
      var first = m.seq === 1;
      var ot = barTime(m.open ? m.open[0] : null);
      var ct = barTime(m.close ? m.close[0] : null);
      if (ot !== null) markers.push({ time: ot, position: m.dir > 0 ? 'belowBar' : 'aboveBar', shape: m.dir > 0 ? 'arrowUp' : 'arrowDown', color: first ? p.primary : (m.dir > 0 ? p.up : p.down), size: first ? 2 : 1, text: first ? 'L1' : 'L' + m.seq });
      if (ct !== null) markers.push({ time: ct, position: m.dir > 0 ? 'aboveBar' : 'belowBar', shape: 'circle', color: p.text, size: 0.5 });
    });
    markers.sort(function (a, b) { return a.time - b.time; });
    series.setMarkers(markers);
    chart.timeScale().fitContent();
    fitHeight();
  }

  // ---------- 副圖 ----------
  function renderSubs() {
    var hosts = document.querySelectorAll('.sub-chart');
    charts.subs.forEach(function (c) { c.remove(); });
    charts.subs = [];
    hosts.forEach(function (host) {
      var key = host.getAttribute('data-key');
      if (!state.visible[key] || !state.slice) { host.style.display = 'none'; return; }
      host.style.display = '';
      var p = palette();
      var cfg = null;
      SUBS.forEach(function (s) { if (s[0] === key) cfg = s; });
      if (!cfg) return;
      var chart = LightweightCharts.createChart(host, {
        layout: { background: { type: 'solid', color: p.bg }, textColor: p.text },
        grid: { vertLines: { color: p.grid }, horzLines: { color: p.grid } },
        rightPriceScale: { borderColor: p.border },
        timeScale: { borderColor: p.border, timeVisible: true, secondsVisible: false, visible: false },
        crosshair: { mode: 0 },
        handleScale: false, handleScroll: false,
        height: 110
      });
      var s = chart.addLineSeries({ color: cfg[2], lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
      var pts = (state.slice.subs[key] || []).filter(function (pt) { return pt[1] !== null; });
      s.setData(pts.map(function (pt) { return { time: pt[0] * 60, value: pt[1] }; }));
      if (cfg[3] !== undefined) { s.createPriceLine({ price: cfg[3], color: p.border, lineWidth: 1, lineStyle: 3, axisLabelVisible: false }); }
      if (cfg[4] !== undefined) { s.createPriceLine({ price: cfg[4], color: p.border, lineWidth: 1, lineStyle: 3, axisLabelVisible: false }); }
      chart.applyOptions({ width: Math.floor(host.clientWidth), height: 110 });
      charts.subs.push(chart);
      // 同主圖時間軸雙向同步
      if (charts.main) {
        charts.main.timeScale().subscribeVisibleLogicalRangeChange(function (r) { if (r) { try { chart.timeScale().setVisibleLogicalRange(r); } catch (e) {} } });
        chart.timeScale().subscribeVisibleLogicalRangeChange(function (r) { if (r) { try { charts.main.timeScale().setVisibleLogicalRange(r); } catch (e) {} } });
      }
    });
  }

  function fmtTime(t) {
    var d = new Date(t * 1000);
    return d.toISOString().slice(0, 16).replace('T', ' ');
  }
  function fitHeight() {
    var host = $(MAIN_ID);
    if (!host) return;
    host.style.height = Math.max(280, Math.min(480, Math.round(window.innerWidth * 0.38))) + 'px';
    if (charts.main) charts.main.applyOptions({ width: Math.floor(host.clientWidth), height: Math.floor(host.clientHeight) });
  }
  var rsTimer = null;
  window.addEventListener('resize', function () {
    clearTimeout(rsTimer);
    rsTimer = setTimeout(function () { fitHeight(); }, 120);   // debounce; also re-fits sub charts via renderSubs
  });

  // ---------- 診斷卡（右欄：呢個籃嘅資料） ----------
  function renderInfo() {
    var b = state.slice || {};
    var info = $('chart-info');
    if (!info) return;
    var html = '<div class="k">籃子</div><div class="v">' + esc(b.basket_id || '—') + '</div>' +
      '<p>方向 ' + esc(b.direction || '—') + '｜層數 ' + (b.n_orders || '—') + '｜淨利 ' + num(b.net_profit) + '｜最大浮虧 ' + num(b.basket_mae_money) + '</p>' +
      '<p>開倉 ' + esc(b.open_time || '—') + ' → 平倉 ' + esc(b.close_time || '—') + '｜K 線週期 ' + (b.source_tf || '—') + ' 分鐘</p>';
    var marks = (b.markers || []);
    if (marks.length) {
      html += '<div class="k">開倉標記</div><table class="t" style="font-size:.78rem"><thead><tr><th>#</th><th>類型</th><th class="num">手數</th><th class="num">淨利</th></tr></thead><tbody>';
      marks.forEach(function (m) { html += '<tr><td>' + m.seq + '</td><td>' + esc(m.add_type || '') + '</td><td class="num">' + num(m.lots) + '</td><td class="num">' + num(m.net) + '</td></tr>'; });
      html += '</tbody></table>';
    }
    info.innerHTML = html;
  }

  // ---------- 主題即時重繪 ----------
  function rerender() { if (state.slice) { renderMain(); renderSubs(); } }

  // ---------- 公開介面（BT3 呼叫） ----------
  window.BT_CHART = {
    onRun: function (run, selectedBasket) {                     // 標出有 K 線切片嘅籃；未揀籃就自動開第一個
      return sliceFiles(run).then(function (idx) {
        if (!idx.length) return;
        var has = {};
        idx.forEach(function (x) { has[x.basket_id] = 1; });
        var firstWith = null;
        document.querySelectorAll('#chart-body tr[data-basket]').forEach(function (tr) {
          var bid = tr.getAttribute('data-basket');
          if (has[bid]) {
            tr.classList.add('has-chart');
            var td0 = tr.querySelector('td');
            if (td0 && !td0.querySelector('.badge.ok')) {
              var sp = document.createElement('span');
              sp.className = 'badge ok';
              sp.style.marginLeft = '6px';
              sp.textContent = '📊 有圖';
              td0.appendChild(sp);
            }
            if (!firstWith) firstWith = bid;
          }
        });
        if (!selectedBasket && firstWith) {
          var tr0 = document.querySelector('#chart-body tr[data-basket="' + firstWith.replace(/"/g, '\\"') + '"]');
          if (tr0) tr0.click();
        }
      }).catch(function () {});
    },
    show: function (run, basket) {                              // 載入並畫一個籃
      state.run = run; state.basket = basket;
      var box = $('chart-inspector');
      if (box) { box.className = ''; }
      setStatus('chart-hint', '正在載入 K 線切片…');
      return sliceFiles(run).then(function (idx) {
        var hit = idx.filter(function (x) { return x.basket_id === basket; })[0];
        var chunk = hit ? hit.chunk : 1;
        return loadSlice(run, chunk).then(function (chunkData) {
          return { hit: hit, chunk: chunk, chunkData: chunkData };
        });
      }).then(function (r) {
        var sl = (r.chunkData.baskets || []).filter(function (b) { return b.basket_id === basket; })[0];
        if (!sl) throw new Error('搵唔到籃子 ' + basket);
        state.slice = sl;
        renderMain(); renderSubs(); renderInfo();
        setStatus('chart-hint', '已載入（' + (sl.n_bars || 0) + ' 根 K 線，baskets_' + r.chunk + '）。');
      }).catch(function (e) {
        setStatus('chart-hint', '載入失敗：' + e.message + '（要先用 cli slices 匯出呢個 run 嘅切片）', true);
      });
    },
    setSeries: function (key, on) {                             // 勾選盒
      state.visible[key] = on;
      if (key.indexOf('ov_') === 0 || key === 'be') { if (state.slice) { renderMain(); } }
      else { renderSubs(); }
    },
    rerender: rerender,
    state: state
  };

  function setStatus(id, text, isErr) {
    var n = $(id);
    if (!n) return;
    n.className = 'status' + (isErr ? ' err' : '');
    n.textContent = text;
  }

  // ---------- 自動掛入 BT3 嘅 #sec-chart ----------
  function mount() {
    var sec = document.getElementById('sec-chart');
    if (!sec || window.BT_CHART_MOUNTED) return;
    window.BT_CHART_MOUNTED = true;
    var p = palette();
    var html =
      '<div id="chart-inspector">' +
      '  <div id="chart-hint" class="status" role="status">揀一個回測同籃子之後，呢度會載入 K 線切片（要先用 cli slices 匯出）。</div>' +
      '  <div class="chart-toolbar">' +
      '    <label class="chart-chk"><input type="checkbox" data-key="be" checked> 打和價</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_ma_fast" checked> 快線</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_ma_slow" checked> 慢線</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_bb_upper"> 帶上</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_bb_basis"> 帶中</label>' +
      '    <label class="chart-chk"><input type="checkbox" data-key="ov_bb_lower"> 帶下</label>' +
      '  </div>' +
      '  <div class="chart-layout">' +
      '    <div class="chart-main-col"><div id="' + MAIN_ID + '" class="chart-canvas"></div>' +
      '      <div class="sub-grid">' +
      SUBS.map(function (s) { return '<div class="sub-wrap"><span class="sub-label">' + esc(s[1]) + '</span><div class="sub-chart" data-key="' + s[0] + '"></div></div>'; }).join('') +
      '      </div></div>' +
      '    <div id="chart-info" class="chart-info card"></div>' +
      '  </div>' +
      '</div>';
    var mount = document.createElement('div');
    mount.innerHTML = html;
    var old = sec.querySelector('#chart-body');
    if (old) old.style.display = 'none';
    sec.appendChild(mount);
    // 預設顯示
    state.visible = { be: true, ov_ma_fast: true, ov_ma_slow: true, stc_k: true, stc_d: true, rsi: true, macd: true, macd_signal: true, adx: true, plus_di: true, minus_di: true, atr: false };
    sec.querySelectorAll('.chart-toolbar input[data-key]').forEach(function (cb) {
      cb.addEventListener('change', function () { window.BT_CHART.setSeries(cb.getAttribute('data-key'), cb.checked); });
    });
    // 副圖勾選（info 咭入面）
    var subToggles = document.createElement('div');
    subToggles.className = 'chart-toolbar';
    subToggles.innerHTML = SUBS.map(function (s) { return '<label class="chart-chk"><input type="checkbox" data-key="' + s[0] + '"' + (state.visible[s[0]] ? ' checked' : '') + '> ' + esc(s[1]) + '</label>'; }).join('');
    sec.querySelector('.sub-grid').parentNode.insertBefore(subToggles, sec.querySelector('.sub-grid'));
    subToggles.querySelectorAll('input[data-key]').forEach(function (cb) {
      cb.addEventListener('change', function () { window.BT_CHART.setSeries(cb.getAttribute('data-key'), cb.checked); });
    });
    // 主題掛鈎（BT3 提供）
    if (window.BT_ON_THEME_CHANGE) window.BT_ON_THEME_CHANGE(function () { rerender(); });
    else if ('MutationObserver' in window) {
      new MutationObserver(rerender).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    }
    window.addEventListener('resize', function () { if (charts.main) { var h = $(MAIN_ID); charts.main.applyOptions({ width: h.clientWidth, height: h.clientHeight }); } });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
