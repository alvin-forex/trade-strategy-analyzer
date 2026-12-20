/* ============================================================
   BT 圖表覆盤器（WP-BT4）— K 線主圖＋副圖＋診斷卡
   ============================================================
   由 BT3 嘅 #sec-chart 掛點接入：讀同一組 URL 參數
   （?run=<run_id>&basket=<basket_id>#sec-chart）。
   數據契約（100% 零 HTTP 404）：
     1. 先查 index.json.chart_runs：唔喺清單就友善提示，絕唔發 404 fetch
     2. 喺清單先抓幾 KB 嘅 manifest.json（basket_id -> chunk）
     3. 點邊個籃先按需抓對應嗰 1 個 baskets_{chunk}.json
   保留 #chart-body 可見（240px 可滾動清單）＋工具列「上一籃／下拉／下一籃」。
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
  var charts = { main: null, subs: [] };
  var state = { run: '', basket: '', slice: null, manifest: null, order: [], visible: {}, digits: 5 };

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

  // ---------- 數據：先查 chart_runs，再讀 manifest.json，絕唔盲試 404 ----------
  function hasChartRun(run) {
    var idx = window.BT_GET_INDEX ? window.BT_GET_INDEX() : null;
    if (!idx || !Array.isArray(idx.chart_runs)) return true;      // 舊 index 無此欄時容許查 manifest
    return idx.chart_runs.indexOf(run) >= 0;
  }
  function persist(k, v) { try { if (window.sessionStorage) window.sessionStorage.setItem(k, JSON.stringify(v)); } catch (e) {} return v; }

  function loadManifest(run) {
    if (!run) return Promise.resolve(null);
    if (!hasChartRun(run)) return Promise.resolve(null);           // 未切片：零 404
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

  // ---------- 動態小數位：日圓 3 位、黃金 2 位、XAUJPY 0 位、外匯 5 位 ----------
  function detectDigits(run, slice) {
    var r = window.BT_GET_RUN ? window.BT_GET_RUN(run) : null;
    if (r && r.digits !== null && r.digits !== undefined && !isNaN(r.digits)) return Number(r.digits);
    var sym = String((slice && slice.symbol) || (r && r.symbol) || '').toUpperCase();
    if (sym === 'XAUJPY') return 0;
    if (sym.indexOf('XAU') === 0) return 2;
    if (sym.indexOf('JPY') >= 0) return 3;
    return 5;
  }

  // ---------- 主圖 ----------
  function renderMain() {
    var host = $(MAIN_ID);
    if (!host || !state.slice) return;
    var p = palette(), dg = state.digits;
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
    var bars = state.slice.bars || [];
    var series = chart.addCandlestickSeries({
      upColor: p.up, downColor: p.down, wickUpColor: p.up, wickDownColor: p.down,
      borderVisible: false, priceFormat: { type: 'price', precision: dg, minMove: Math.pow(10, -dg) }
    });
    series.setData(bars.map(function (b) {
      return { time: b[0] * 60, open: b[1], high: b[2], low: b[3], close: b[4] };
    }));
    // 主圖疊加：支援 bb_* 同 Dragon Wave 嘅 dw0_* / dw1_* / dw2_*（勾選帶上／中／下即自動對應）
    var ovStyles = {
      bb_basis: { color: p.accent, lineWidth: 1 }, bb_upper: { color: p.accent, lineWidth: 1, lineStyle: 2 },
      bb_lower: { color: p.accent, lineWidth: 1, lineStyle: 2 },
      ma_fast: { color: p.primary, lineWidth: 2 }, ma_slow: { color: p.orange, lineWidth: 2 },
      sma12: { color: p.primary, lineWidth: 1 }, sma34: { color: p.accent, lineWidth: 1 },
      sma144: { color: p.orange, lineWidth: 1 }, sma169: { color: p.gold, lineWidth: 1 }
    };
    var ov = state.slice.overlays || {};
    var isDw = !ov.bb_upper && (ov.dw0_upper || ov.dw0_basis);
    Object.keys(ov).forEach(function (name) {
      var draw = false, st = ovStyles[name];
      if (st) {
        draw = !!state.visible['ov_' + name];
      } else if (isDw && /^dw[012]_(upper|basis|lower)$/.test(name)) {
        var part = name.split('_')[1];
        draw = !!state.visible['ov_bb_' + part];
        st = { color: p.accent, lineWidth: name.indexOf('dw0_') === 0 ? 1 : 1, lineStyle: part === 'basis' ? 0 : 2 };
      }
      if (!draw || !st) return;
      var s = chart.addLineSeries({ color: st.color, lineWidth: st.lineWidth, lineStyle: st.lineStyle || 0, priceLineVisible: false, lastValueVisible: false });
      s.setData((ov[name] || []).filter(function (pt) { return pt[1] !== null; })
        .map(function (pt) { return { time: pt[0] * 60, value: pt[1] }; }));
    });
    // 打和價虛線
    if (state.visible.be && state.slice.be_line) {
      var be = chart.addLineSeries({ color: p.yellow, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, title: 'BE' });
      be.setData(state.slice.be_line.filter(function (pt) { return pt[1] !== null; }).map(function (pt) { return { time: pt[0] * 60, value: pt[1] }; }));
    }
    // 開平倉箭嘴：marker.open/close 係 barIndex，經 bars[idx][0]*60 轉時間
    var barTime = function (idx) {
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
      var p = palette(), cfg = null;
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
      if (charts.main) {
        charts.main.timeScale().subscribeVisibleLogicalRangeChange(function (r) { if (r) { try { chart.timeScale().setVisibleLogicalRange(r); } catch (e) {} } });
        chart.timeScale().subscribeVisibleLogicalRangeChange(function (r) { if (r) { try { charts.main.timeScale().setVisibleLogicalRange(r); } catch (e) {} } });
      }
    });
  }

  function fmtTime(t) { return new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' '); }
  function fitHeight() {
    var host = $(MAIN_ID);
    if (!host) return;
    host.style.height = Math.max(280, Math.min(480, Math.round(window.innerWidth * 0.38))) + 'px';
    if (charts.main) charts.main.applyOptions({ width: Math.floor(host.clientWidth), height: Math.floor(host.clientHeight) });
  }
  var rsTimer = null;
  window.addEventListener('resize', function () {
    clearTimeout(rsTimer);
    rsTimer = setTimeout(function () { fitHeight(); }, 120);
  });

  // ---------- 診斷卡（右欄） ----------
  function renderInfo() {
    var b = state.slice || {}, info = $('chart-info');
    if (!info) return;
    var html = '<div class="k">籃子</div><div class="v">' + esc(b.basket_id || '—') + '</div>' +
      '<p>方向 ' + esc(b.direction || '—') + '｜層數 ' + (b.n_orders || '—') + '｜淨利 ' + num(b.net_profit) + '｜最大浮虧 ' + num(b.basket_mae_money) + '</p>' +
      '<p>開倉 ' + esc(b.open_time || '—') + ' → 平倉 ' + esc(b.close_time || '—') + '｜K 線週期 ' + (b.source_tf || '—') + ' 分鐘</p>';
    var marks = (b.markers || []);
    if (marks.length) {
      html += '<div class="k">開倉標記</div><div class="tw"><table class="t" style="font-size:.78rem"><thead><tr><th>#</th><th>類型</th><th class="num">手數</th><th class="num">淨利</th></tr></thead><tbody>';
      marks.forEach(function (m) { html += '<tr><td>' + m.seq + '</td><td>' + esc(m.add_type || '') + '</td><td class="num">' + num(m.lots) + '</td><td class="num">' + num(m.net) + '</td></tr>'; });
      html += '</tbody></table></div>';
    }
    info.innerHTML = html;
  }

  // ---------- 下拉選單與上下籃同步 ----------
  function syncSelect() {
    var sel = $('ch-pick');
    if (sel && state.basket) sel.value = state.basket;
    var box = $('chart-body');
    if (box) box.querySelectorAll('tr[data-basket]').forEach(function (tr) { tr.classList.toggle('sel', tr.getAttribute('data-basket') === state.basket); });
  }
  function stepBasket(delta) {
    if (!state.order.length) return;
    var i = state.order.indexOf(state.basket);
    var nxt = state.order[(i < 0 ? 0 : (i + delta + state.order.length) % state.order.length)];
    if (window.BT_SELECT_BASKET) window.BT_SELECT_BASKET(nxt, false);
    else window.BT_CHART.show(state.run, nxt);
  }

  // ---------- 主題即時重繪 ----------
  function rerender() { if (state.slice) { renderMain(); renderSubs(); } }

  // ---------- 公開介面（BT3 呼叫） ----------
  function clearCanvas() {
    state.slice = null;
    if (charts.main) { charts.main.remove(); charts.main = null; }
    charts.subs.forEach(function (c) { c.remove(); });
    charts.subs = [];
    if ($('chart-info')) $('chart-info').innerHTML = '';
  }

  function populateSelect(manifest, run) {
    var sel = $('ch-pick');
    if (!sel) return;
    var sliced = manifest && manifest.baskets ? Object.keys(manifest.baskets) : [];
    var allRows = Array.prototype.slice.call(document.querySelectorAll('#chart-body tr[data-basket]'));
    if (!allRows.length) {
      state.order = sliced;
      sel.innerHTML = sliced.map(function (bid) { return '<option value="' + esc(bid) + '">📊 ' + esc(bid.replace(/^.*:/, '#')) + '</option>'; }).join('');
      return;
    }
    // 有切片嘅籃排最前，方便一撳即見圖
    var withChart = [], others = [];
    allRows.forEach(function (tr) {
      var bid = tr.getAttribute('data-basket');
      if (manifest && manifest.baskets && manifest.baskets[bid]) withChart.push(bid);
      else others.push(bid);
    });
    state.order = withChart.concat(others);
    sel.innerHTML =
      withChart.map(function (bid) { return '<option value="' + esc(bid) + '">📊 ' + esc(bid.replace(/^.*:/, '#')) + '（有圖）</option>'; }).join('') +
      others.map(function (bid) { return '<option value="' + esc(bid) + '">' + esc(bid.replace(/^.*:/, '#')) + '</option>'; }).join('');
    if (state.basket) sel.value = state.basket;
  }

  window.BT_CHART = {
    onRun: function (run, selectedBasket) {
      state.run = run;
      return loadManifest(run).then(function (manifest) {
        state.manifest = manifest;
        if (!manifest || !manifest.baskets || !Object.keys(manifest.baskets).length) {
          populateSelect(null, run);
          clearCanvas();
          setStatus('chart-hint', hasChartRun(run)
            ? '呢個回測喺本機 K 線時段內冇可用籃子。'
            : '呢個回測暫時未有匯出 K 線切片（目前 11 個常駐觀察名單回測已有切片，可先揀佢哋試睇）。');
          return;
        }
        var has = manifest.baskets, firstWith = null;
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
        populateSelect(manifest, run);
        if (selectedBasket && has[selectedBasket]) {
          window.BT_CHART.show(run, selectedBasket);
        } else if (firstWith) {
          if (window.BT_SELECT_BASKET) window.BT_SELECT_BASKET(firstWith, true);
          else window.BT_CHART.show(run, firstWith);
        }
      });
    },
    show: function (run, basket) {
      state.run = run; state.basket = basket;
      setStatus('chart-hint', '正在載入 K 線切片…');
      return loadManifest(run).then(function (manifest) {
        state.manifest = manifest;
        populateSelect(manifest, run);
        syncSelect();
        if (!manifest || !manifest.baskets) {
          clearCanvas();
          setStatus('chart-hint', '呢個回測暫時未有匯出 K 線切片（請揀帶有 📊 有圖 嘅常駐回測）。');
          return;
        }
        var chunk = manifest.baskets[basket];
        if (!chunk) {
          clearCanvas();
          setStatus('chart-hint', '籃子 ' + basket.replace(/^.*:/, '#') + ' 唔喺精選切片清單入面（請點帶有「📊 有圖」徽章嘅籃子，或者用上方上下籃按鈕）。');
          return;
        }
        return loadSlice(run, chunk).then(function (chunkData) {
          var sl = (chunkData.baskets || []).filter(function (b) { return b.basket_id === basket; })[0];
          if (!sl) throw new Error('切片檔入面搵唔到籃子 ' + basket);
          state.slice = sl;
          state.digits = detectDigits(run, sl);
          renderMain(); renderSubs(); renderInfo();
          syncSelect();
          setStatus('chart-hint', '已載入籃子 ' + basket.replace(/^.*:/, '#') + '（' + (sl.n_bars || 0) + ' 根 K 線，' + state.digits + ' 位小數，baskets_' + chunk + '）。');
        });
      }).catch(function (e) {
        clearCanvas();
        setStatus('chart-hint', '載入失敗：' + e.message, true);
      });
    },
    setSeries: function (key, on) {
      state.visible[key] = on;
      if (key.indexOf('ov_') === 0 || key === 'be') { if (state.slice) renderMain(); }
      else renderSubs();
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

  // ---------- 自動掛入 BT3 嘅 #sec-chart（保留 #chart-body 可見！） ----------
  function mount() {
    var sec = document.getElementById('sec-chart');
    if (!sec || window.BT_CHART_MOUNTED) return;
    window.BT_CHART_MOUNTED = true;
    var html =
      '<div id="chart-inspector">' +
      '  <div id="chart-hint" class="status" role="status">揀一個回測同籃子之後，呢度會載入 K 線切片。</div>' +
      '  <div class="chart-toolbar">' +
      '    <div class="chart-nav">' +
      '      <button id="ch-prev" class="btn" type="button" title="上一個有圖籃子">◀ 上一籃</button>' +
      '      <select id="ch-pick" aria-label="選擇籃子"></select>' +
      '      <button id="ch-next" class="btn" type="button" title="下一個有圖籃子">下一籃 ▶</button>' +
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
      SUBS.map(function (s) { return '<div class="sub-wrap"><span class="sub-label">' + esc(s[1]) + '</span><div class="sub-chart" data-key="' + s[0] + '"></div></div>'; }).join('') +
      '      </div></div>' +
      '    <div id="chart-info" class="chart-info card"></div>' +
      '  </div>' +
      '</div>';
    var mount = document.createElement('div');
    mount.innerHTML = html;
    // 插喺說明段落之後、#chart-body 之前；絕唔隱藏 #chart-body
    var bodyEl = sec.querySelector('#chart-body');
    if (bodyEl) sec.insertBefore(mount, bodyEl);
    else sec.appendChild(mount);

    state.visible = { be: true, ov_ma_fast: true, ov_ma_slow: true, ov_bb_upper: true, ov_bb_basis: true, ov_bb_lower: true,
      stc_k: true, stc_d: true, rsi: true, macd: true, macd_signal: true, adx: true, plus_di: true, minus_di: true, atr: false };
    sec.querySelectorAll('.chart-toolbar input[data-key]').forEach(function (cb) {
      cb.addEventListener('change', function () { window.BT_CHART.setSeries(cb.getAttribute('data-key'), cb.checked); });
    });
    var subToggles = document.createElement('div');
    subToggles.className = 'chart-toolbar';
    subToggles.innerHTML = SUBS.map(function (s) { return '<label class="chart-chk"><input type="checkbox" data-key="' + s[0] + '"' + (state.visible[s[0]] ? ' checked' : '') + '> ' + esc(s[1]) + '</label>'; }).join('');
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
    if (window.BT_ON_THEME_CHANGE) window.BT_ON_THEME_CHANGE(function () { rerender(); });
    else if ('MutationObserver' in window) {
      new MutationObserver(rerender).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
