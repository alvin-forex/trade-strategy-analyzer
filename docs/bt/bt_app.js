/* ============================================================
   BT 研發檔案庫 2.0 極簡工作台 — 前端引擎（Vanilla ES2020，零依賴、零 CDN）
   數據一律 fetch() 自 ../data/bt_registry/，HTML 唔內嵌任何交易明細。
   三大招式架構：
     招式 A：頂部 3 主分頁（回測選股器／跨 EA 濾網排行榜／並排對比）
             ＋ 點選即滑出右側覆盤工作台抽屜（4 個秒切子頁籤＋↑/↓ 鍵盤導航）
     招式 B：4 粒老闆一鍵決策場景掣（實戰合格／最新批次／觀察名單／全部歷史庫）
             ＋ 即時關鍵字搜尋 ＋ 只看 DD ≤ 20% 風控紅線開關
     招式 C：humanizeRun 去機器碼化標題 ＋ 視覺化紅黃綠 MaxDD 迷你條 ＋ 行內快捷動作
   URL Deep-Link 契約（100% 向下相容 WP-BT3 / WP-BT4）：
     ?run=<run_id>&basket=<basket_id>&family=<ea_family>&symbol=<SYM>&tf=<TF>&verdict=<V>#<sec-id>
   ============================================================ */
(function () {
  'use strict';

  var DATA = '../data/bt_registry/';
  var TRADES_BASE = '../data/bt_trades/';
  var TRADE_PACK_LRU_MAX = 4;
  var REDLINE = 20;                       // MaxDD 紅線（%），同 strategy_campaigns.risk_redline_dd_pct 預設一致
  var PAGE = 200;                         // 回測清單每次顯示行數
  var RAW_PAGE = 500;                     // 逐筆明細每次渲染行數

  var S = {                               // URL state（唯一真值）
    run: '', basket: '', family: '', symbol: '', tf: '', batch: '', verdict: '',
    q: '', dd20: '', preset: ''
  };
  var D = {                               // 已載入數據快取
    index: null, runs: [], runsById: {}, setById: {}, campaignsById: {},
    chartRunSet: {},
    tradesManifest: null,
    sets: {},                             // sha12 -> groups json
    whatif: {}, board: {}, runDetail: {}
  };
  var tradesManifestPromise = null;
  var tradePackCache = {};                // packFile -> decoded pack JSON
  var tradePackLru = [];                  // LRU order (oldest first, max TRADE_PACK_LRU_MAX)
  var tradePackInflight = {};             // packFile -> in-flight Promise

  var activeMode = 'explorer';            // 'explorer' | 'leaderboard' | 'compare'
  var activeSubTab = 'lineage';           // 'lineage' | 'chart' | 'defense' | 'raw'
  var drawerOpen = false;
  var compareIds = [];                    // 最多儲存 3 個 run_id
  var latestBatchId = '';

  var sortKey = 'net_profit', sortDir = -1;
  var rawSortKey = 'order_no', rawSortDir = 1;
  var boardScope = 'L1';
  var boardGroup = '';
  var shown = PAGE;
  var rawShown = RAW_PAGE;

  // ---------- 基礎工具 ----------
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function num(v, nd) {
    if (v === null || v === undefined || v === '' || isNaN(v)) return '—';
    return Number(v).toLocaleString(undefined, {
      minimumFractionDigits: nd === undefined ? 2 : nd,
      maximumFractionDigits: nd === undefined ? 2 : nd
    });
  }
  function int(v) { return (v === null || v === undefined || v === '' || isNaN(v)) ? '—' : Number(v).toLocaleString(); }
  function esc(s) {
    return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function escRegExp(s) { return String(s || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
  function badge(text, kind) { return '<span class="badge ' + (kind || '') + '">' + esc(text) + '</span>'; }
  function verdictBadge(v) {
    if (!v) return '—';
    if (v === 'WATCHLIST_P0') return badge('★ 觀察 P0', 'gold');
    if (v === 'WATCHLIST_P1') return badge('★ 觀察 P1', 'info');
    if (v === 'ITERATE') return badge('🔄 待改', 'warn');
    if (v === 'RETIRED') return badge('🛑 淘汰', 'grey');
    return badge(v, '');
  }
  function coverBadge(v) {
    if (v === 'full') return badge('K 線完整', 'ok');
    if (v === 'partial') return badge('K 線局部', 'warn');
    if (v === 'none') return badge('冇 K 線', 'bad');
    return '';
  }
  function groupLabel(g) {
    return {
      entry_params: '入口',
      grid_lot_params: '網格手數',
      exit_risk_params: '出場風控',
      session_filter_params: '時段過濾',
      other_params: '其他'
    }[g] || g;
  }
  function getJSON(url) {
    return fetch(url, { cache: 'no-cache' }).then(function (r) {
      if (!r.ok) throw new Error(url + ' → HTTP ' + r.status);
      return r.json();
    });
  }
  function getText(url) {
    return fetch(url, { cache: 'no-cache' }).then(function (r) {
      if (!r.ok) throw new Error(url + ' → HTTP ' + r.status);
      return r.text();
    });
  }
  function rowsOf(block) {
    if (!block || !block.cols || !block.rows) return [];
    var cols = block.cols, out = [], i, j, o;
    for (i = 0; i < block.rows.length; i++) {
      o = {};
      for (j = 0; j < cols.length; j++) o[cols[j]] = block.rows[i][j];
      out.push(o);
    }
    return out;
  }
  function setStatus(id, text, isErr) {
    var n = $(id);
    if (!n) return;
    n.className = 'status' + (isErr ? ' err' : '');
    n.textContent = text;
  }

  // ---------- 招式 C：去機器碼化 humanizeRun(r) ----------
  function humanizeRun(r) {
    var sha12 = String(r.set_sha256 || '').slice(0, 12);
    var setMeta = sha12 ? D.setById[sha12] : null;
    var raw = String(r.run_id || '');
    var title = '';
    if (setMeta && setMeta.name) {
      title = String(setMeta.name).replace(/\.set$/i, '').trim();
    }
    if (!title) {
      var s = raw;
      s = s.replace(/^\d{6,10}_/, '');
      s = s.replace(/_BT_\d{9,}$/i, '');
      s = s.replace(/_\d{10,}$/, '');
      s = s.replace(/_\d+USD$/i, '');
      if (r.symbol) {
        var symRe = new RegExp('^' + escRegExp(r.symbol) + '_(?:M\\d+|H\\d+|D\\d+|W\\d+)?_?', 'i');
        s = s.replace(symRe, '');
      }
      if (r.symbol && r.tf) {
        var tailSymRe = new RegExp('_' + escRegExp(r.symbol) + '_' + escRegExp(r.tf) + '$', 'i');
        s = s.replace(tailSymRe, '');
      }
      title = s.replace(/^_+|_+$/g, '') || raw;
    }
    return {
      title: title,
      sub: '批次 ' + (r.batch_id || '—') + (sha12 ? ' · #' + sha12.slice(0, 6) : ''),
      sha12: sha12,
      hasSet: !!(sha12 && setMeta)
    };
  }

  function safeFilename(name) {
    return String(name || 'strategy').replace(/[\\/:*?"<>|\s]+/g, '_').replace(/^_+|_+$/g, '') || 'strategy';
  }

  // ---------- K 線圖表隱藏頁籤喚醒重繪防護 ----------
  function wakeChartCanvas() {
    requestAnimationFrame(function () {
      if (window.BT_CHART && typeof window.BT_CHART.rerender === 'function') {
        window.BT_CHART.rerender();
      }
      window.dispatchEvent(new Event('resize'));
      setTimeout(function () {
        if (window.BT_CHART && typeof window.BT_CHART.rerender === 'function') {
          window.BT_CHART.rerender();
        }
        window.dispatchEvent(new Event('resize'));
      }, 220);
    });
  }

  // ---------- URL State 與 Deep-Link 路由 ----------
  function readState() {
    var q = new URLSearchParams(location.search);
    ['run', 'basket', 'family', 'symbol', 'tf', 'batch', 'verdict', 'q', 'dd20', 'preset'].forEach(function (k) {
      S[k] = q.get(k) || '';
    });
  }
  function currentHashForState() {
    if (drawerOpen) {
      if (activeSubTab === 'chart') return '#sec-chart';
      if (activeSubTab === 'analytics') return '#sec-analytics';
      if (activeSubTab === 'defense') return '#sec-defense';
      if (activeSubTab === 'raw') return '#sec-raw';
      return '#sec-lineage';
    }
    if (activeMode === 'leaderboard') return '#sec-indicators';
    return '';
  }
  function writeState() {
    var q = new URLSearchParams(), k;
    var keys = ['run', 'basket', 'family', 'symbol', 'tf', 'batch', 'verdict', 'q', 'dd20', 'preset'];
    for (var i = 0; i < keys.length; i++) {
      k = keys[i];
      if (!drawerOpen && (k === 'run' || k === 'basket') && !S[k]) continue;
      if (S[k]) q.set(k, S[k]);
    }
    var h = currentHashForState();
    var url = location.pathname + (q.toString() ? '?' + q.toString() : '') + h;
    try { history.replaceState(null, '', url); } catch (e) { /* file:// 或內嵌沙盒維持現狀 */ }
  }

  function detectInitialSubTab() {
    var h = location.hash || '';
    if (S.basket || h === '#sec-chart') return 'chart';
    if (h === '#sec-analytics') return 'analytics';
    if (h === '#sec-defense') return 'defense';
    if (h === '#sec-raw') return 'raw';
    return 'lineage';
  }

  // ---------- 頂部主模式分頁切換 ----------
  function switchMode(mode, skipWrite) {
    if (['explorer', 'leaderboard', 'compare'].indexOf(mode) < 0) mode = 'explorer';
    activeMode = mode;
    var tabs = document.querySelectorAll('#wb-mode-tabs .wb-mode-tab');
    for (var i = 0; i < tabs.length; i++) {
      var isAct = tabs[i].getAttribute('data-mode') === mode;
      tabs[i].classList.toggle('active', isAct);
      tabs[i].setAttribute('aria-selected', isAct ? 'true' : 'false');
    }
    var map = {
      explorer: $('panel-explorer'),
      leaderboard: $('sec-indicators'),
      compare: $('panel-compare')
    };
    Object.keys(map).forEach(function (m) {
      if (map[m]) map[m].classList.toggle('active', m === mode);
    });
    if (mode === 'compare') renderCompare();
    if (!skipWrite) writeState();
  }

  function bindModeTabs() {
    var nav = $('wb-mode-tabs');
    if (!nav) return;
    nav.addEventListener('click', function (e) {
      var btn = e.target.closest('.wb-mode-tab[data-mode]');
      if (!btn) return;
      switchMode(btn.getAttribute('data-mode'), false);
    });
  }

  // ---------- 載入全庫索引與摘要 ----------
  function detectLatestBatch() {
    if (D.index && Array.isArray(D.index.batches) && D.index.batches.length) {
      var lastB = D.index.batches[D.index.batches.length - 1];
      if (lastB && lastB.batch_id) return String(lastB.batch_id);
    }
    var bmap = {};
    D.runs.forEach(function (r) { if (r.batch_id) bmap[r.batch_id] = 1; });
    var barr = Object.keys(bmap).sort(function (a, b) {
      return String(a).localeCompare(String(b), undefined, { numeric: true });
    });
    return barr.length ? barr[barr.length - 1] : '';
  }

  function isQualifiedRun(r) {
    return Number(r.n_trades) >= 30 &&
      Number(r.profit_factor) >= 1.3 &&
      Number(r.max_dd_pct) <= REDLINE &&
      Number(r.net_profit) > 0;
  }

  function updatePresetCounts() {
    var nQual = 0, nLat = 0, nWatch = 0, nAll = 0;
    D.runs.forEach(function (r) {
      var hasT = Number(r.n_trades) > 0;
      if (hasT) nAll++;
      if (isQualifiedRun(r)) nQual++;
      if (latestBatchId && r.batch_id === latestBatchId && (hasT || r.verdict === 'RETIRED')) nLat++;
      if (String(r.verdict || '').indexOf('WATCHLIST') === 0 && hasT) nWatch++;
    });
    if ($('p-cnt-qualified')) $('p-cnt-qualified').textContent = int(nQual);
    if ($('p-cnt-latest')) $('p-cnt-latest').textContent = int(nLat);
    if ($('p-cnt-watchlist')) $('p-cnt-watchlist').textContent = int(nWatch);
    if ($('p-cnt-all')) $('p-cnt-all').textContent = int(nAll);
    if ($('p-sub-latest')) {
      $('p-sub-latest').textContent = latestBatchId ? ('批次 ' + latestBatchId) : '自動鎖定最新入庫批次';
    }
  }

  function loadTradesManifest() {
    if (D.tradesManifest) return Promise.resolve(D.tradesManifest);
    if (tradesManifestPromise) return tradesManifestPromise;
    tradesManifestPromise = fetch(TRADES_BASE + 'manifest.json', { cache: 'no-cache' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (m) {
        if (m && Array.isArray(m.files) && m.runs) {
          D.tradesManifest = m;
          if (D.runs.length) renderRunTable();
        }
        return D.tradesManifest;
      })
      .catch(function () { return null; });
    return tradesManifestPromise;
  }

  function touchTradePackLru(packFile) {
    var idx = tradePackLru.indexOf(packFile);
    if (idx >= 0) tradePackLru.splice(idx, 1);
    tradePackLru.push(packFile);
    while (tradePackLru.length > TRADE_PACK_LRU_MAX) {
      var evict = tradePackLru.shift();
      delete tradePackCache[evict];
    }
  }

  function loadCompressedTradePack(packFile) {
    if (tradePackCache[packFile]) {
      touchTradePackLru(packFile);
      return Promise.resolve(tradePackCache[packFile]);
    }
    if (tradePackInflight[packFile]) return tradePackInflight[packFile];
    var url = TRADES_BASE + packFile;
    var isGz = /\.gz($|[?#])/i.test(packFile);
    var p = fetch(url, { cache: 'force-cache' })
      .then(function (r) {
        if (!r.ok) throw new Error(url + ' → HTTP ' + r.status);
        if (isGz) {
          if (typeof DecompressionStream === 'undefined') {
            throw new Error('此瀏覽器不支援原生 DecompressionStream(gzip) 解壓');
          }
          var ds = new DecompressionStream('gzip');
          return new Response(r.body.pipeThrough(ds)).json();
        }
        return r.json();
      })
      .then(function (data) {
        delete tradePackInflight[packFile];
        tradePackCache[packFile] = data;
        touchTradePackLru(packFile);
        return data;
      })
      .catch(function (err) {
        delete tradePackInflight[packFile];
        throw err;
      });
    tradePackInflight[packFile] = p;
    return p;
  }

  function epochMinToIso(m) {
    if (m === null || m === undefined || !Number.isFinite(m)) return '';
    return new Date(m * 60000).toISOString().slice(0, 16);
  }

  function decodeRunFromPack(rid, rawPackEntry) {
    var schema = (D.tradesManifest && D.tradesManifest.schema) || {};
    var dirMap = Array.isArray(schema.dir) ? schema.dir : ['buy', 'sell'];
    var addMap = Array.isArray(schema.add_type) ? schema.add_type : ['FIRST', 'AVERAGING_DOWN', 'PYRAMID_ADD', 'HEDGE'];
    var s = Number(rawPackEntry.s) || 100000;

    var rawB = rawPackEntry.b || [];
    var baskets = new Array(rawB.length);
    var curBt = Number(rawPackEntry.bt0) || 0;
    for (var i = 0; i < rawB.length; i++) {
      var rb = rawB[i];
      curBt = (i === 0) ? (Number(rawPackEntry.bt0) || 0) : (curBt + (Number(rb[2]) || 0));
      var durB = rb[3];
      baskets[i] = {
        basket_id: rid + ':' + rb[0],
        direction: dirMap[rb[1]] || '',
        open_time: epochMinToIso(curBt),
        close_time: (durB === null || durB === undefined) ? '' : epochMinToIso(curBt + Number(durB)),
        n_orders: rb[4],
        max_layer: rb[5],
        total_lots: (rb[6] === null || rb[6] === undefined) ? null : rb[6] / 100,
        net_profit: (rb[7] === null || rb[7] === undefined) ? null : rb[7] / 100,
        break_even_price: (rb[8] === null || rb[8] === undefined) ? null : rb[8] / s,
        basket_mae_money: (rb[9] === null || rb[9] === undefined) ? null : rb[9] / 100,
        basket_mae_pips: (rb[10] === null || rb[10] === undefined) ? null : rb[10] / 10,
        mfe_mae_source: ''
      };
    }

    var rawT = rawPackEntry.t || [];
    var trades = new Array(rawT.length);
    var curTt = Number(rawPackEntry.tt0) || 0;
    var curTp = Number(rawPackEntry.tp0) || 0;
    for (var j = 0; j < rawT.length; j++) {
      var rt = rawT[j];
      curTt = (j === 0) ? (Number(rawPackEntry.tt0) || 0) : (curTt + (Number(rt[4]) || 0));
      curTp = (j === 0) ? (Number(rawPackEntry.tp0) || 0) : (curTp + (Number(rt[6]) || 0));
      var durT = rt[5];
      var dpClose = rt[7];
      var bObj = baskets[rt[0]];
      trades[j] = {
        basket_id: bObj ? bObj.basket_id : (rid + ':' + rt[0]),
        order_no: rt[1],
        direction: dirMap[rt[2]] || '',
        lots: (rt[3] === null || rt[3] === undefined) ? null : rt[3] / 100,
        open_time: epochMinToIso(curTt),
        close_time: (durT === null || durT === undefined) ? '' : epochMinToIso(curTt + Number(durT)),
        open_price: curTp / s,
        close_price: (dpClose === null || dpClose === undefined) ? null : (curTp + Number(dpClose)) / s,
        net_profit: (rt[8] === null || rt[8] === undefined) ? null : rt[8] / 100,
        basket_seq: rt[9],
        add_type: addMap[rt[10]] || ''
      };
    }

    return {
      head: { run_id: rid, source: 'compressed_pack' },
      baskets: baskets,
      trades: trades
    };
  }

  function loadAll() {
    loadTradesManifest();
    getJSON(DATA + 'index.json').then(function (idx) {
      D.index = idx;
      D.setById = {};
      (idx.sets || []).forEach(function (s) { D.setById[s.sha12] = s; });
      D.campaignsById = {};
      rowsOf(idx.campaigns).forEach(function (c) { D.campaignsById[c.campaign_id] = c; });
      D.chartRunSet = {};
      (idx.chart_runs || []).forEach(function (rid) { D.chartRunSet[rid] = 1; });

      $('m-asof').textContent = ((idx.meta && idx.meta.generated_at) || '').slice(0, 10) || '—';
      $('m-sets').textContent = int(idx.meta && idx.meta.n_sets);
      $('m-batches').textContent = int((idx.batches || []).length);

      var jobs = [];
      (idx.batches || []).forEach(function (b) {
        (b.files || [b.file]).forEach(function (f) { jobs.push(getJSON(DATA + f)); });
      });
      return Promise.all(jobs);
    }).then(function (blocks) {
      D.runs = [];
      blocks.forEach(function (blk) { D.runs = D.runs.concat(rowsOf(blk)); });
      D.runsById = {};
      D.runs.forEach(function (r) {
        D.runsById[r.run_id] = r;
        r._human = humanizeRun(r);
        var sha12 = r._human.sha12;
        var setMeta = sha12 ? D.setById[sha12] : null;
        r._searchBlob = [
          r.run_id || '',
          r._human.title || '',
          (setMeta && setMeta.name) || '',
          r.ea_name || '',
          r.symbol || '',
          r.tf || '',
          r.batch_id || '',
          r.verdict || '',
          sha12 || ''
        ].join(' ').toLowerCase();
      });
      $('m-runs').textContent = int(D.runs.length);

      latestBatchId = detectLatestBatch();
      updatePresetCounts();
      fillFilters();
      syncFilterControlsFromState();
      bindFilters();
      renderRunTable();
      renderBoardList();

      if (location.hash === '#sec-indicators') {
        switchMode('leaderboard', true);
      }
      if (S.run && D.runsById[S.run]) {
        selectRun(S.run, true, detectInitialSubTab());
      } else if (S.run) {
        setStatus('run-status', '網址指明嘅回測 ' + S.run + ' 唔喺公開層。', true);
      }
    }).catch(function (e) {
      setStatus('run-status', '載入回測摘要失敗：' + e.message + '（請確認 docs/data/bt_registry/ 已匯出）', true);
    });
  }

  function fillFilters() {
    var fam = {}, sym = {}, tf = {}, bat = {};
    D.runs.forEach(function (r) {
      if (r.ea_name) fam[r.ea_name] = 1;
      if (r.symbol) sym[r.symbol] = 1;
      if (r.tf) tf[r.tf] = 1;
      if (r.batch_id) bat[r.batch_id] = 1;
    });
    function fill(id, keys) {
      var sel = $(id);
      if (!sel) return;
      var arr = Object.keys(keys).sort(function (a, b) {
        return String(a).localeCompare(String(b), undefined, { numeric: true });
      });
      arr.forEach(function (k) {
        var o = el('option', '', k);
        o.value = k;
        sel.appendChild(o);
      });
    }
    fill('f-family', fam);
    fill('f-symbol', sym);
    fill('f-tf', tf);
    fill('f-batch', bat);
  }

  // ---------- 招式 B：一鍵場景、篩選與搜尋同步 ----------
  function syncFilterControlsFromState() {
    if ($('f-family')) $('f-family').value = S.family || '';
    if ($('f-symbol')) $('f-symbol').value = S.symbol || '';
    if ($('f-tf')) $('f-tf').value = S.tf || '';
    if ($('f-batch')) $('f-batch').value = S.batch || '';
    if ($('f-search')) $('f-search').value = S.q || '';

    var pills = document.querySelectorAll('#f-verdict .pill');
    for (var i = 0; i < pills.length; i++) {
      pills[i].classList.toggle('active', pills[i].getAttribute('data-verdict') === (S.verdict || ''));
    }

    var ddBtn = $('f-dd20');
    if (ddBtn) {
      var ddOn = S.dd20 === '1';
      ddBtn.classList.toggle('active', ddOn);
      ddBtn.setAttribute('aria-pressed', ddOn ? 'true' : 'false');
    }

    updateActivePresetUI();
  }

  function updateActivePresetUI() {
    var activeKey = S.preset || '';
    if (!activeKey) {
      if (!S.family && !S.symbol && !S.tf && !S.batch && !S.verdict && !S.dd20) {
        activeKey = 'all';
      } else if (S.batch && S.batch === latestBatchId && !S.family && !S.symbol && !S.tf && !S.verdict && !S.dd20) {
        activeKey = 'latest';
      } else if (S.verdict === 'WATCHLIST' && !S.family && !S.symbol && !S.tf && !S.batch && !S.dd20) {
        activeKey = 'watchlist';
      }
    }
    var btns = document.querySelectorAll('#preset-strip .preset-btn');
    for (var i = 0; i < btns.length; i++) {
      btns[i].classList.toggle('active', btns[i].getAttribute('data-preset') === activeKey);
    }
  }

  function applyPreset(presetKey) {
    S.family = '';
    S.symbol = '';
    S.tf = '';
    S.batch = '';
    S.verdict = '';
    S.dd20 = '';
    S.preset = '';

    if (presetKey === 'qualified') {
      S.preset = 'qualified';
      S.dd20 = '1';
      sortKey = 'net_profit';
      sortDir = -1;
    } else if (presetKey === 'latest') {
      S.preset = 'latest';
      S.batch = latestBatchId || '';
    } else if (presetKey === 'watchlist') {
      S.preset = 'watchlist';
      S.verdict = 'WATCHLIST';
    } else {
      S.preset = '';
    }

    syncFilterControlsFromState();
    writeState();
    refresh();
  }

  function reconcilePresetAfterManualChange() {
    if (S.preset === 'qualified' && S.dd20 !== '1') S.preset = '';
    if (S.preset === 'latest' && S.batch !== latestBatchId) S.preset = '';
    if (S.preset === 'watchlist' && S.verdict !== 'WATCHLIST') S.preset = '';
    updateActivePresetUI();
  }

  function bindFilters() {
    var presetStrip = $('preset-strip');
    if (presetStrip) {
      presetStrip.addEventListener('click', function (e) {
        var btn = e.target.closest('.preset-btn[data-preset]');
        if (!btn) return;
        applyPreset(btn.getAttribute('data-preset'));
      });
    }

    [['f-family', 'family'], ['f-symbol', 'symbol'], ['f-tf', 'tf'], ['f-batch', 'batch']].forEach(function (p) {
      var node = $(p[0]);
      if (!node) return;
      node.addEventListener('change', function () {
        S[p[1]] = this.value;
        reconcilePresetAfterManualChange();
        writeState();
        refresh();
      });
    });

    var pills = document.querySelectorAll('#f-verdict .pill');
    for (var i = 0; i < pills.length; i++) {
      pills[i].addEventListener('click', function () {
        for (var j = 0; j < pills.length; j++) pills[j].classList.toggle('active', pills[j] === this);
        S.verdict = this.getAttribute('data-verdict');
        reconcilePresetAfterManualChange();
        writeState();
        refresh();
      });
    }

    var searchInp = $('f-search');
    if (searchInp) {
      var qTimer = null;
      searchInp.addEventListener('input', function () {
        var val = this.value;
        clearTimeout(qTimer);
        qTimer = setTimeout(function () {
          S.q = val.trim();
          writeState();
          refresh();
        }, 60);
      });
    }

    var ddBtn = $('f-dd20');
    if (ddBtn) {
      ddBtn.addEventListener('click', function () {
        S.dd20 = S.dd20 === '1' ? '' : '1';
        var on = S.dd20 === '1';
        this.classList.toggle('active', on);
        this.setAttribute('aria-pressed', on ? 'true' : 'false');
        reconcilePresetAfterManualChange();
        writeState();
        refresh();
      });
    }

    var resetBtn = $('f-reset');
    if (resetBtn) {
      resetBtn.addEventListener('click', function () {
        S.q = '';
        applyPreset('all');
      });
    }

    if ($('copy-link')) {
      $('copy-link').addEventListener('click', function () { copyCurrentUrl('run-status'); });
    }
  }

  function copyCurrentUrl(statusTargetId) {
    writeState();
    var url = location.href;
    var done = function () {
      if (statusTargetId === 'dw-copy-link') {
        var b = $('dw-copy-link');
        if (b) {
          var old = b.textContent;
          b.textContent = '✓ 已複製連結';
          setTimeout(function () { b.textContent = old; }, 1600);
        }
      } else {
        setStatus(statusTargetId || 'run-status', '已複製目前視圖直達連結。');
      }
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(done, function () { fallbackCopy(url, done); });
    } else fallbackCopy(url, done);
  }

  function fallbackCopy(text, done) {
    var ta = el('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand('copy');
      if (done) done();
    } catch (e) {
      setStatus('run-status', '複製失敗，請手動複製網址列。', true);
    }
    document.body.removeChild(ta);
  }

  // ---------- 第 1 主分頁：篩選＋8 張 KPI 卡＋去機器碼回測清單 ----------
  function matched(onlyWithTrades) {
    var tokens = S.q ? S.q.toLowerCase().split(/\s+/).filter(Boolean) : [];
    return D.runs.filter(function (r) {
      if (S.preset === 'qualified' && !isQualifiedRun(r)) return false;
      if (S.family && r.ea_name !== S.family) return false;
      if (S.symbol && r.symbol !== S.symbol) return false;
      if (S.tf && r.tf !== S.tf) return false;
      if (S.batch && r.batch_id !== S.batch) return false;
      if (S.dd20 === '1' && Number(r.max_dd_pct) > REDLINE) return false;
      if (S.verdict === 'TOP3') {
        if (!Number(r.top3_flag)) return false;
      } else if (S.verdict && String(r.verdict || '').indexOf(S.verdict) !== 0) {
        return false;
      }
      if (tokens.length) {
        var blob = r._searchBlob || '';
        for (var i = 0; i < tokens.length; i++) {
          if (blob.indexOf(tokens[i]) < 0) return false;
        }
      }
      return !onlyWithTrades || Number(r.n_trades) > 0 || S.verdict === 'RETIRED';
    });
  }

  function filtered() { return matched(true); }

  function getSortedFilteredRows() {
    var rows = filtered().slice();
    rows.sort(function (a, b) {
      var x = sortKey === 'run_id' ? (a._human ? a._human.title : a.run_id) : a[sortKey];
      var y = sortKey === 'run_id' ? (b._human ? b._human.title : b.run_id) : b[sortKey];
      if (typeof x === 'string' || typeof y === 'string') {
        var sx = String(x || ''), sy = String(y || '');
        return sx < sy ? -sortDir : sx > sy ? sortDir : 0;
      }
      return ((Number(x) || 0) - (Number(y) || 0)) * sortDir;
    });
    return rows;
  }

  function usd(v) {
    if (v === null || v === undefined || v === '' || isNaN(v)) return '—';
    return Math.abs(Number(v)) >= 1000 ? num(v, 0) : num(v, 2);
  }
  function sum(rows, k) {
    return rows.reduce(function (a, r) { var v = Number(r[k]); return a + (isNaN(v) ? 0 : v); }, 0);
  }
  function median(rows, k) {
    var v = rows.map(function (r) { return Number(r[k]); }).filter(function (x) { return !isNaN(x); }).sort(function (a, b) { return a - b; });
    if (!v.length) return NaN;
    var m = v.length >> 1;
    return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
  }
  function kpi(title, tri, extra, over) {
    return '<div class="kpi' + (over ? ' over' : '') + '"><div class="k">' + esc(title) + '</div>' +
      (tri ? '<div class="trio">' + tri.map(function (t) { return '<div><small>' + esc(t[0]) + '</small><b>' + t[1] + '</b></div>'; }).join('') + '</div>' : '') +
      (extra || '') + '</div>';
  }

  function renderKpis(rows) {
    var allMatch = matched(false);
    var n = rows.length, trades = sum(rows, 'n_trades');
    var ddMax = Math.max.apply(null, [0].concat(rows.map(function (r) { return Number(r.max_dd_pct) || 0; })));
    var over = rows.filter(function (r) { return Number(r.max_dd_pct) > REDLINE; }).length;
    var ddPct = Math.min(100, ddMax / REDLINE * 50);
    var under = Math.max.apply(null, [0].concat(rows.map(function (r) { return Number(r.max_dd_duration_days) || 0; })));
    var unrec = rows.filter(function (r) { return Number(r.dd_unrecovered) === 1; }).length;
    var wsum = rows.reduce(function (a, r) { var w = Number(r.win_pct), t = Number(r.n_trades); return a + (isNaN(w) ? 0 : w * t); }, 0);
    var flag = rows.filter(function (r) { return Number(r.top3_flag) === 1; }).length;
    var pfLow = rows.filter(function (r) { return Number(r.profit_factor) < 1; }).length;
    var html = '';
    html += kpi('淨利（USD）', [['原始', usd(sum(rows, 'net_profit'))], ['剔除 Top 3', usd(sum(rows, 'net_ex_top3'))], ['剔除最佳月份', usd(sum(rows, 'net_ex_best_month'))]]);
    html += kpi('Profit Factor（中位數）', [['原始', num(median(rows, 'profit_factor'))], ['剔除 Top 3', num(median(rows, 'pf_ex_top3'))], ['剔除最佳月份', num(median(rows, 'pf_ex_best_month'))]],
      '<div style="margin-top:6px">' + badge(pfLow + ' 個 PF<1', pfLow ? 'bad' : 'ok') + (flag ? ' ' + badge(flag + ' 個靠極端行情', 'warn') : '') + '</div>');
    html += kpi('Expectancy（USD／筆）', [['原始', num(trades ? sum(rows, 'net_profit') / trades : NaN)], ['剔除 Top 3', num(median(rows, 'expectancy_ex_top3'))], ['—', '']]);
    html += kpi('最大回撤（組內最差）', [['原始', num(ddMax) + '%']],
      '<div class="bar' + (ddMax > REDLINE ? ' over' : '') + '"><span style="width:' + ddPct.toFixed(1) + '%"></span><span class="line" style="left:50%"></span></div>' +
      '<div style="margin-top:6px">' + badge('紅線 ' + REDLINE + '%', ddMax > REDLINE ? 'bad' : 'ok') + (over ? ' ' + badge(over + ' 個超線', 'bad') : '') + '</div>', ddMax > REDLINE);
    html += kpi('勝率（按筆數加權）', [['原始', num(trades ? wsum / trades : NaN) + '%']]);
    html += kpi('交易／籃子', [['交易', int(trades)], ['籃子', int(sum(rows, 'n_baskets'))], ['回測', int(n)]]);
    html += kpi('最長水下（日）', [['組內最長', num(under, 1)], ['未修復', int(unrec)]], '', unrec > 0);
    var withTr = allMatch.filter(function (r) { return Number(r.n_trades) > 0; }).length;
    var zeroTr = allMatch.filter(function (r) { return Number(r.n_trades) === 0; }).length;
    var batches = Object.keys(allMatch.reduce(function (a, r) { a[r.batch_id] = 1; return a; }, {})).length;
    html += kpi('回測分佈', [['有交易', int(withTr)], ['零交易', int(zeroTr)], ['批次', int(batches)]]);
    $('kpis').innerHTML = html;
  }

  var RUN_COLS = [
    ['_cmp', '對比', 'col-cmp sticky-cmp', true],
    ['run_id', '策略名稱／批次', 'sticky-main', false],
    ['ea_name', 'EA 家族', '', false],
    ['symbol', '品種', '', false],
    ['tf', '週期', '', false],
    ['verdict', '裁決', '', false],
    ['n_trades', '交易', 'num', false],
    ['net_profit', '淨利', 'num', false],
    ['net_ex_top3', '剔除 Top 3', 'num', false],
    ['profit_factor', 'PF', 'num', false],
    ['max_dd_pct', 'MaxDD', 'num', false],
    ['max_dd_duration_days', '最長水下日', 'num', false],
    ['top3_flag', '極端', '', false],
    ['_actions', '操作', 'col-act', true]
  ];

  function renderDdCell(ddVal) {
    var dd = Number(ddVal);
    if (ddVal === null || ddVal === undefined || ddVal === '' || isNaN(dd)) return '<td class="num">—</td>';
    var kind = dd <= 15 ? 'ok' : (dd <= REDLINE ? 'warn' : 'bad');
    var label = num(dd) + '%' + (dd > REDLINE ? ' 超線' : '');
    var w = Math.max(2, Math.min(100, (dd / 30) * 100));
    return '<td class="num"><div class="dd-cell">' +
      badge(label, kind) +
      '<div class="dd-mini-bar"><span class="dd-fill ' + kind + '" style="width:' + w.toFixed(1) + '%"></span></div>' +
      '</div></td>';
  }

  function renderProfitCell(val) {
    var n = Number(val);
    if (val === null || val === undefined || val === '' || isNaN(n)) return '<td class="num">—</td>';
    var cls = n > 0 ? ' val-pos' : (n < 0 ? ' val-neg' : '');
    return '<td class="num' + cls + '">' + num(n) + '</td>';
  }

  function renderPfCell(val) {
    var n = Number(val);
    if (val === null || val === undefined || val === '' || isNaN(n)) return '<td class="num">—</td>';
    var cls = n >= 1.3 ? ' val-pos' : (n < 1.0 ? ' val-neg' : '');
    return '<td class="num' + cls + '">' + num(n) + '</td>';
  }

  function renderRunTable() {
    var rows = getSortedFilteredRows();
    renderKpis(rows);
    if ($('tab-count-explorer')) $('tab-count-explorer').textContent = int(rows.length);

    $('run-table').tHead.innerHTML = '<tr>' + RUN_COLS.map(function (c) {
      var noSort = !!c[3];
      if (noSort) return '<th class="' + c[2] + '">' + esc(c[1]) + '</th>';
      var isCur = sortKey === c[0];
      return '<th class="' + c[2] + '" data-k="' + c[0] + '" aria-sort="' + (isCur ? (sortDir > 0 ? 'ascending' : 'descending') : 'none') + '">' +
        esc(c[1]) + (isCur ? (sortDir > 0 ? ' ▲' : ' ▼') : '') + '</th>';
    }).join('') + '</tr>';

    var body = $('run-table').tBodies[0];
    body.innerHTML = '';
    var part = rows.slice(0, shown);
    part.forEach(function (r) {
      var h = r._human || humanizeRun(r);
      var checked = compareIds.indexOf(r.run_id) >= 0;
      var hasChart = !!D.chartRunSet[r.run_id];
      var hasCompressed = !!(D.tradesManifest && D.tradesManifest.runs && D.tradesManifest.runs[r.run_id] !== undefined);
      var tr = el('tr', 'click' + (r.run_id === S.run ? ' sel' : ''));
      tr.setAttribute('data-run', r.run_id);

      var dlBtn = h.sha12
        ? '<a class="btn-row act-dl" href="' + DATA + 'sets/' + esc(h.sha12) + '.set" download="' + esc(safeFilename(h.title) + '_' + h.sha12) + '.set" title="直接下載原版 .set">⬇ .set</a>'
        : '';

      tr.innerHTML = RUN_COLS.map(function (c) {
        var k = c[0], v = r[k];
        if (k === '_cmp') {
          return '<td class="col-cmp sticky-cmp"><input type="checkbox" class="cmp-chk" data-cmp="' + esc(r.run_id) + '"' + (checked ? ' checked' : '') + ' aria-label="勾選加入並排對比"></td>';
        }
        if (k === 'run_id') {
          return '<td class="sticky-main">' +
            '<div class="run-title" title="' + esc(r.run_id) + '">' + esc(h.title) + '</div>' +
            '<div class="run-sub"><span>' + esc(h.sub) + '</span>' + (hasChart ? badge('📊 K線', 'ok') : (hasCompressed ? badge('⚡ 明細', 'info') : '')) + '</div>' +
            '</td>';
        }
        if (k === 'verdict') return '<td>' + verdictBadge(v) + '</td>';
        if (k === 'top3_flag') return '<td>' + (Number(v) ? badge('⚠️', 'warn') : '') + '</td>';
        if (k === 'n_trades') return '<td class="num">' + int(v) + '</td>';
        if (k === 'net_profit' || k === 'net_ex_top3') return renderProfitCell(v);
        if (k === 'profit_factor') return renderPfCell(v);
        if (k === 'max_dd_pct') return renderDdCell(v);
        if (k === 'max_dd_duration_days') {
          return '<td class="num">' + num(v, 1) + (Number(r.dd_unrecovered) === 1 ? ' ' + badge('未修復', 'bad') : '') + '</td>';
        }
        if (k === '_actions') {
          return '<td class="col-act"><div class="row-actions">' +
            '<button type="button" class="btn-row act-open" data-open="' + esc(r.run_id) + '">詳情</button>' +
            dlBtn +
            '</div></td>';
        }
        if (c[2] === 'num') return '<td class="num">' + num(v) + '</td>';
        return '<td>' + esc(v === null || v === undefined ? '' : v) + '</td>';
      }).join('');

      body.appendChild(tr);
    });

    var msg = rows.length
      ? ('共 ' + int(rows.length) + ' 個回測' + (rows.length > shown ? '，顯示首 ' + int(shown) + ' 個' : '') + '；點任何一行滑出覆盤工作台，點欄位標題可排序。')
      : '冇符合篩選條件嘅回測，請放寬條件或點「↺ 重置篩選」。';
    if (S.run && D.runsById[S.run]) {
      var curH = D.runsById[S.run]._human || humanizeRun(D.runsById[S.run]);
      msg += ' 目前開啟：' + curH.title + (rows.some(function (r) { return r.run_id === S.run; }) ? '' : '（唔喺目前篩選清單內）');
    }
    setStatus('run-status', msg);

    var old = $('more-runs');
    if (old) old.parentNode.removeChild(old);
    if (rows.length > shown) {
      var b = el('button', 'btn more', '載入更多（仲有 ' + int(rows.length - shown) + ' 個）');
      b.id = 'more-runs';
      b.addEventListener('click', function () { shown += PAGE; renderRunTable(); });
      $('run-status').parentNode.insertBefore(b, $('run-status').nextSibling);
    }

    if (drawerOpen && S.run) updateDrawerNavPosition(rows);
  }

  function bindRunTableEvents() {
    var tbl = $('run-table');
    if (!tbl) return;

    tbl.tHead.addEventListener('click', function (e) {
      var th = e.target.closest('th[data-k]');
      if (!th) return;
      var k = th.getAttribute('data-k');
      if (sortKey === k) sortDir = -sortDir;
      else {
        sortKey = k;
        sortDir = (k === 'run_id' || k === 'ea_name' || k === 'symbol' || k === 'tf') ? 1 : -1;
      }
      renderRunTable();
    });

    tbl.tBodies[0].addEventListener('click', function (e) {
      var dlLink = e.target.closest('a.act-dl');
      if (dlLink) {
        e.stopPropagation();
        return;
      }
      var cmpTd = e.target.closest('td.col-cmp');
      if (cmpTd) {
        e.stopPropagation();
        var chk = e.target.closest('input.cmp-chk');
        if (!chk) {
          chk = cmpTd.querySelector('input.cmp-chk');
          if (chk) {
            chk.checked = !chk.checked;
            toggleCompare(chk.getAttribute('data-cmp'), chk);
          }
        }
        return;
      }
      var openBtn = e.target.closest('button.act-open');
      if (openBtn) {
        e.stopPropagation();
        selectRun(openBtn.getAttribute('data-open'), false);
        return;
      }
      var tr = e.target.closest('tr[data-run]');
      if (tr) {
        selectRun(tr.getAttribute('data-run'), false);
      }
    });

    tbl.tBodies[0].addEventListener('change', function (e) {
      var chk = e.target.closest('input.cmp-chk');
      if (!chk) return;
      e.stopPropagation();
      toggleCompare(chk.getAttribute('data-cmp'), chk);
    });
  }

  function refresh() { shown = PAGE; renderRunTable(); }

  // ---------- 招式 A：右側詳情覆盤抽屜與子頁籤狀態機 ----------
  function updateDrawerNavPosition(sortedRows) {
    var rows = sortedRows || getSortedFilteredRows();
    var idx = -1;
    for (var i = 0; i < rows.length; i++) {
      if (rows[i].run_id === S.run) { idx = i; break; }
    }
    var posEl = $('dw-pos'), prevBtn = $('dw-prev'), nextBtn = $('dw-next');
    if (idx >= 0) {
      if (posEl) posEl.textContent = (idx + 1) + ' / ' + rows.length;
      if (prevBtn) prevBtn.disabled = (idx <= 0);
      if (nextBtn) nextBtn.disabled = (idx >= rows.length - 1);
    } else {
      if (posEl) posEl.textContent = '清單外';
      if (prevBtn) prevBtn.disabled = true;
      if (nextBtn) nextBtn.disabled = true;
    }
  }

  function renderDrawerHeader(rid) {
    var r = D.runsById[rid];
    if (!r) return;
    var h = r._human || humanizeRun(r);
    $('dw-title').textContent = h.title;
    $('dw-verdict').innerHTML = verdictBadge(r.verdict);
    $('dw-meta-tags').textContent = [r.ea_name || '—', r.symbol || '—', r.tf || '—', '批次 ' + (r.batch_id || '—')].join(' · ');
    $('dw-runid').textContent = r.run_id;
    $('dw-runid').title = r.run_id;

    var dl = $('dw-dl-set');
    if (dl) {
      if (h.sha12) {
        dl.href = DATA + 'sets/' + encodeURIComponent(h.sha12) + '.set';
        dl.setAttribute('download', safeFilename(h.title) + '_' + h.sha12 + '.set');
        dl.style.display = '';
      } else {
        dl.style.display = 'none';
      }
    }

    var netVal = Number(r.net_profit);
    var netCls = !isNaN(netVal) ? (netVal > 0 ? 'val-pos' : (netVal < 0 ? 'val-neg' : '')) : '';
    var pfVal = Number(r.profit_factor);
    var pfCls = !isNaN(pfVal) ? (pfVal >= 1.3 ? 'val-pos' : (pfVal < 1.0 ? 'val-neg' : '')) : '';
    var ddVal = Number(r.max_dd_pct);
    var ddCls = !isNaN(ddVal) ? (ddVal <= 15 ? 'val-pos' : (ddVal > REDLINE ? 'val-neg' : 'chg')) : '';
    var uwCls = Number(r.dd_unrecovered) === 1 ? 'val-neg' : '';

    $('dw-kpis').innerHTML =
      '<div class="dw-kpi-chip"><span>淨利（USD）</span><b class="' + netCls + '">' + usd(r.net_profit) + '</b></div>' +
      '<div class="dw-kpi-chip"><span>Profit Factor</span><b class="' + pfCls + '">' + num(r.profit_factor) + '</b></div>' +
      '<div class="dw-kpi-chip"><span>最大回撤 MaxDD</span><b class="' + ddCls + '">' + num(r.max_dd_pct) + '%</b></div>' +
      '<div class="dw-kpi-chip"><span>最長水下</span><b class="' + uwCls + '">' + num(r.max_dd_duration_days, 1) + ' 日' + (Number(r.dd_unrecovered) === 1 ? '（未修復）' : '') + '</b></div>';

    updateDrawerNavPosition();
  }

  function switchSubTab(subTab, resetScroll, skipWrite) {
    if (['lineage', 'chart', 'analytics', 'defense', 'raw'].indexOf(subTab) < 0) subTab = 'lineage';
    activeSubTab = subTab;

    var btns = document.querySelectorAll('#dw-subtabs .wb-subtab');
    for (var i = 0; i < btns.length; i++) {
      var isAct = btns[i].getAttribute('data-subtab') === subTab;
      btns[i].classList.toggle('active', isAct);
      btns[i].setAttribute('aria-selected', isAct ? 'true' : 'false');
    }

    var panes = {
      lineage: $('sec-lineage'),
      chart: $('sec-chart'),
      analytics: $('sec-analytics'),
      defense: $('sec-defense'),
      raw: $('sec-raw')
    };
    Object.keys(panes).forEach(function (k) {
      if (panes[k]) panes[k].classList.toggle('active', k === subTab);
    });

    if (resetScroll && $('dw-scroll-body')) {
      $('dw-scroll-body').scrollTop = 0;
    }
    if (!skipWrite) writeState();

    if (drawerOpen && subTab === 'chart') {
      wakeChartCanvas();
    } else if (drawerOpen && subTab === 'analytics' && S.run && window.BT_ENTRY_ANALYTICS && window.BT_ENTRY_ANALYTICS.onRun) {
      window.BT_ENTRY_ANALYTICS.onRun(S.run);
    }
  }

  function openRunDrawer(rid, targetSubTab, fromUrl) {
    drawerOpen = true;
    var dw = $('run-drawer'), bd = $('run-drawer-backdrop');
    if (dw) { dw.classList.add('open'); dw.setAttribute('aria-hidden', 'false'); }
    if (bd) { bd.classList.add('open'); bd.setAttribute('aria-hidden', 'false'); }
    document.body.classList.add('wb-drawer-open');

    renderDrawerHeader(rid);
    switchSubTab(targetSubTab || activeSubTab, true, fromUrl);
  }

  function closeRunDrawer() {
    if (!drawerOpen) return;
    drawerOpen = false;
    var dw = $('run-drawer'), bd = $('run-drawer-backdrop');
    if (dw) { dw.classList.remove('open'); dw.setAttribute('aria-hidden', 'true'); }
    if (bd) { bd.classList.remove('open'); bd.setAttribute('aria-hidden', 'true'); }
    document.body.classList.remove('wb-drawer-open');
    writeState();
  }

  function stepRunInDrawer(delta) {
    var rows = getSortedFilteredRows();
    if (!rows.length) return;
    var idx = -1;
    for (var i = 0; i < rows.length; i++) {
      if (rows[i].run_id === S.run) { idx = i; break; }
    }
    if (idx < 0) return;
    var nxtIdx = idx + delta;
    if (nxtIdx < 0 || nxtIdx >= rows.length) return;
    if (nxtIdx >= shown) {
      shown = Math.ceil((nxtIdx + 1) / PAGE) * PAGE;
    }
    selectRun(rows[nxtIdx].run_id, false, activeSubTab);
  }

  function bindDrawerEvents() {
    if ($('run-drawer-backdrop')) {
      $('run-drawer-backdrop').addEventListener('click', closeRunDrawer);
    }
    if ($('dw-close')) {
      $('dw-close').addEventListener('click', closeRunDrawer);
    }
    if ($('dw-prev')) {
      $('dw-prev').addEventListener('click', function () { stepRunInDrawer(-1); });
    }
    if ($('dw-next')) {
      $('dw-next').addEventListener('click', function () { stepRunInDrawer(1); });
    }
    if ($('dw-copy-link')) {
      $('dw-copy-link').addEventListener('click', function () { copyCurrentUrl('dw-copy-link'); });
    }
    if ($('dw-copy-id')) {
      $('dw-copy-id').addEventListener('click', function () {
        if (!S.run) return;
        var btn = this;
        var done = function () {
          var old = btn.textContent;
          btn.textContent = '✓ 已複製';
          setTimeout(function () { btn.textContent = old; }, 1400);
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(S.run).then(done, function () { fallbackCopy(S.run, done); });
        } else fallbackCopy(S.run, done);
      });
    }
    if ($('dw-subtabs')) {
      $('dw-subtabs').addEventListener('click', function (e) {
        var btn = e.target.closest('.wb-subtab[data-subtab]');
        if (!btn) return;
        switchSubTab(btn.getAttribute('data-subtab'), true, false);
      });
    }

    document.addEventListener('keydown', function (e) {
      if (!drawerOpen) return;
      var tag = (document.activeElement && document.activeElement.tagName) || '';
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
        if (e.key === 'Escape') {
          document.activeElement.blur();
          closeRunDrawer();
        }
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        closeRunDrawer();
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        stepRunInDrawer(-1);
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        stepRunInDrawer(1);
      }
    });
  }

  // ---------- 揀回測並載入單筆詳情 ----------
  function selectRun(rid, fromUrl, targetSubTab) {
    if (!D.runsById[rid]) return;
    S.run = rid;
    rawShown = RAW_PAGE;
    if (!fromUrl) {
      S.basket = '';
    }
    openRunDrawer(rid, targetSubTab || activeSubTab, fromUrl);
    if (!fromUrl) writeState();

    renderRunTable();
    renderLineage(rid);
    renderDefense(rid);

    setStatus('chart-body', '正在載入籃子與 K 線覆盤資料…');
    setStatus('raw-body', '正在載入逐筆交易明細…');
    if ($('raw-count')) $('raw-count').textContent = '';

    loadRunDetail(rid).then(function () {
      if (S.run !== rid) return;
      renderChart(rid);
      renderRaw(rid);
      if (S.basket) selectBasket(S.basket, true);
      if (drawerOpen && activeSubTab === 'chart') wakeChartCanvas();
      if (drawerOpen && activeSubTab === 'analytics' && window.BT_ENTRY_ANALYTICS && window.BT_ENTRY_ANALYTICS.onRun) {
        window.BT_ENTRY_ANALYTICS.onRun(rid);
      }
    }).catch(function () {
      if (S.run !== rid) return;
      setStatus('chart-body', '呢個回測冇逐筆交易明細（可能為零交易回測，或尚未匯出壓縮交易包）。');
      setStatus('raw-body', '呢個回測冇逐筆交易明細（可能為零交易回測，或尚未匯出壓縮交易包）。');
      if (window.BT_CHART && window.BT_CHART.onRun) window.BT_CHART.onRun(rid, '');
      if (window.BT_ENTRY_ANALYTICS && window.BT_ENTRY_ANALYTICS.onRun) window.BT_ENTRY_ANALYTICS.onRun(rid);
    });
  }

  function loadRunDetail(rid) {
    if (D.runDetail[rid]) return Promise.resolve(D.runDetail[rid]);
    if (D.chartRunSet[rid]) {
      return getJSON(DATA + 'runs/' + encodeURIComponent(rid) + '.json').then(function (head) {
        var trades = rowsOf(head.trades || { cols: head.trades_cols || [], rows: [] });
        var parts = head.trades_parts || [];
        var jobs = parts.map(function (p) { return getJSON(DATA + p); });
        return Promise.all(jobs).then(function (blocks) {
          blocks.forEach(function (b) { trades = trades.concat(rowsOf(b)); });
          D.runDetail[rid] = { head: head, baskets: rowsOf(head.baskets), trades: trades };
          return D.runDetail[rid];
        });
      });
    }
    return loadTradesManifest().then(function (manifest) {
      if (!manifest || !manifest.runs || manifest.runs[rid] === undefined) {
        throw new Error('NO_DETAIL');
      }
      var fileIdx = manifest.runs[rid];
      var packFile = manifest.files && manifest.files[fileIdx];
      if (!packFile) throw new Error('NO_PACK_FILE');
      return loadCompressedTradePack(packFile).then(function (pack) {
        var entry = pack && pack.runs ? pack.runs[rid] : null;
        if (!entry) throw new Error('MISSING_RUN_IN_PACK');
        D.runDetail[rid] = decodeRunFromPack(rid, entry);
        return D.runDetail[rid];
      });
    });
  }

  // ---------- 抽屜子頁籤 1：初心＋.set 血統 ----------
  function slug(text) { return String(text || '').replace(/[^A-Za-z0-9]+/g, '-').replace(/^-+|-+$/g, '').toLowerCase(); }
  function loadSet(sha12) {
    if (D.sets[sha12]) return Promise.resolve(D.sets[sha12]);
    var meta = D.setById[sha12];
    if (!meta) return Promise.reject(new Error('未知 .set ' + sha12));
    return getJSON(DATA + meta.groups_file).then(function (g) { D.sets[sha12] = g; return g; });
  }
  function paramTable(groups, parentGroups, onlyChanged) {
    var order = ['entry_params', 'grid_lot_params', 'exit_risk_params', 'session_filter_params', 'other_params'];
    var html = '', n = 0;
    order.forEach(function (g) {
      var cur = groups[g] || {}, par = (parentGroups && parentGroups[g]) || {}, keys = Object.keys(cur).sort(), rows = [];
      keys.forEach(function (k) {
        var changed = par[k] === undefined ? 'added' : (par[k] !== cur[k] ? 'chg' : '');
        if (parentGroups && onlyChanged && !changed) return;
        rows.push('<tr><td>' + esc(k) + '</td><td class="wrap">' + esc(cur[k]) + '</td>' +
          (parentGroups ? '<td class="wrap">' + (par[k] === undefined ? '<span class="chg">（新增）</span>' : esc(par[k])) + '</td>' : '') + '</tr>');
      });
      if (rows.length) {
        html += '<tr><td class="diff-group" colspan="' + (parentGroups ? 3 : 2) + '">' + esc(groupLabel(g)) + '</td></tr>' + rows.join('');
        n += rows.length;
      }
    });
    if (!n) return '<p class="note">冇差異。</p>';
    return '<div class="tw"><table class="t"><thead><tr><th>參數</th><th class="wrap">這一版</th>' +
      (parentGroups ? '<th class="wrap">上一版</th>' : '') + '</tr></thead><tbody>' + html + '</tbody></table></div>';
  }

  function renderLineage(rid) {
    var r = D.runsById[rid], box = $('lineage-body');
    if (!r) { setStatus('lineage-body', '未揀回測。'); return; }
    box.className = '';
    var camp = D.campaignsById[slug(r.ea_name) + ':' + r.batch_id];
    var sha12 = String(r.set_sha256 || '').slice(0, 12), meta = D.setById[sha12];
    var html = '<div class="cards">';
    if (camp) {
      html += '<div class="card"><div class="k">策略初心卡（' + esc(camp.campaign_id) + '）</div><div class="v">' + esc(camp.ea_family) + ' · ' + esc(camp.strategy_archetype) + '</div>' +
        '<p>' + esc(camp.intent_summary) + '</p><p>目標市況：' + esc(camp.target_regime || '—') + '；入場假設：' + esc(camp.entry_hypothesis || '—') + '</p>' +
        '<p>可接受回撤紅線：' + num(camp.risk_redline_dd_pct, 1) + '%；基準 .set：' + esc(camp.baseline_set_sha256 ? String(camp.baseline_set_sha256).slice(0, 12) : '—') + '</p></div>';
    } else {
      html += '<div class="card"><div class="k">策略初心卡</div><div class="v">—</div><p>呢個批次未有初心卡草稿。</p></div>';
    }
    if (meta) {
      html += '<div class="card"><div class="k">呢個回測用嘅 .set</div><div class="v">' + esc(meta.name || sha12) + '</div>' +
        '<p>指紋 ' + esc(sha12) + '；類型 ' + esc(meta.archetype) + '；首跑 ' + esc(meta.first_start || '—') + '</p>' +
        '<div class="actions"><a class="btn" href="' + DATA + 'sets/' + esc(sha12) + '.set" download="' + esc(sha12) + '.set">⬇ 下載原版 .set</a>' +
        '<button class="btn" type="button" id="copy-set">📋 複製標準化 .set</button></div></div>';
    }
    html += '</div><h3>血統樹</h3>';
    var chain = [], cur = meta, guard = 0;
    while (cur && guard++ < 30) { chain.unshift(cur); cur = cur.parent ? D.setById[cur.parent] : null; }
    var kids = (D.index && D.index.sets ? D.index.sets : []).filter(function (s) { return s.parent === sha12; });
    html += '<ul class="tree">';
    chain.forEach(function (s, i) {
      html += '<li class="' + (i === 0 ? 'root ' : '') + (s.sha12 === sha12 ? 'cur' : '') + '"><a href="#sec-lineage" data-set="' + esc(s.sha12) + '">' + esc(s.name || s.sha12) + '</a> ' + badge(s.sha12, 'grey') + ' ' + esc(s.first_start || '') + '</li>';
    });
    kids.forEach(function (s) {
      html += '<li><a href="#sec-lineage" data-set="' + esc(s.sha12) + '">' + esc(s.name || s.sha12) + '</a> ' + badge(s.sha12, 'grey') + (s.first_start ? ' ' + esc(s.first_start) : '') + '</li>';
    });
    html += '</ul><div id="set-detail" class="status">正在載入參數…</div>';
    box.innerHTML = html;

    if (meta) {
      $('copy-set').addEventListener('click', function () {
        getText(DATA + 'sets/' + sha12 + '.set').then(function (t) {
          fallbackCopy(t.replace(/\r+\n/g, '\n'), function () {
            setStatus('set-detail', '已複製標準化 .set（換行統一）。');
          });
        }).catch(function (e) { setStatus('set-detail', '複製失敗：' + e.message, true); });
      });
      box.querySelectorAll('a[data-set]').forEach(function (a) {
        a.addEventListener('click', function (e) { e.preventDefault(); showSet(a.getAttribute('data-set'), sha12); });
      });
      showSet(sha12, sha12);
    } else {
      setStatus('set-detail', '呢個回測冇 .set 指紋。', true);
    }
  }

  function showSet(target, current) {
    var meta = D.setById[target];
    loadSet(target).then(function (g) {
      var parentSha = meta && meta.parent, pr = parentSha ? loadSet(parentSha) : Promise.resolve(null);
      return pr.then(function (pg) {
        var box = $('set-detail');
        if (!box) return;
        box.className = '';
        var isCur = target === current;
        var html = '<h3>' + esc((meta && meta.name) || target) + (isCur ? '（呢個回測用嘅版本）' : '（樹上其他版本）') + '</h3>';
        if (g.diff && g.diff.length) {
          var byGroup = {};
          g.diff.forEach(function (d) { (byGroup[d.group || 'other_params'] = byGroup[d.group || 'other_params'] || []).push(d); });
          html += '<div class="tw"><table class="t"><thead><tr><th>組</th><th>參數</th><th class="wrap">上一版</th><th class="wrap">這一版</th></tr></thead><tbody>';
          Object.keys(byGroup).forEach(function (grp) {
            byGroup[grp].forEach(function (d) {
              html += '<tr><td>' + esc(groupLabel(grp)) + '</td><td>' + esc(d.key) + '</td><td class="wrap">' + esc(d.old) + '</td><td class="wrap"><span class="chg">' + esc(d.new) + '</span></td></tr>';
            });
          });
          html += '</tbody></table></div>';
        } else {
          html += '<p class="note">呢個版本冇配到父代（冇同家族較早、參數差異細過 40% 嘅版本），或者本身就係第一版。</p>';
        }
        html += '<div class="actions"><button class="btn" type="button" id="all-params">展開全量參數（五組）</button>' +
          (parentSha ? ' <span class="note">父代：' + esc(meta.parent) + '</span>' : '') + '</div><div id="all-params-box"></div>';
        box.innerHTML = html;
        $('all-params').addEventListener('click', function () {
          var b = $('all-params-box');
          if (b.innerHTML) { b.innerHTML = ''; return; }
          b.innerHTML = paramTable(g.groups, pg ? pg.groups : null, false);
        });
      });
    }).catch(function (e) { setStatus('set-detail', '載入參數失敗：' + e.message, true); });
  }

  // ---------- 抽屜子頁籤 3：防禦模擬（What-If） ----------
  var WI_ORDER = ['base', 'basket_sl', 'account_sl', 'lot_charge', 'hedge', 'cop', 'col'];
  var WI_LABEL = {
    base: '原始（Base）',
    basket_sl: '籃子止損',
    account_sl: '帳戶止損',
    lot_charge: '蓄力手數',
    hedge: 'Flash Pro 對沖',
    cop: '跟勝 CoP',
    col: '跟虧 CoL'
  };
  function wiRule(r) {
    var a = r.rule || [];
    if (r.variant === 'basket_sl') return a[0] === 'pips' ? '固定 ' + a[1] + ' pips' : a[0] === 'atr' ? a[1] + '×ATR14' : a[2] + '% × ' + a[1] + ' 根平均高低';
    if (r.variant === 'account_sl') return '股權跌 ' + r.pct + '% 止損；重啟：' + (r.restart_name || r.restart_mode);
    if (r.variant === 'lot_charge') return '頭 ' + r.pre_order_count + ' 張單壓到 ' + r.pre_order_lot + ' 手';
    if (r.variant === 'hedge') return '間距 ' + a[0] + ' points；止盈 ' + a[1] + '／止蝕 ' + a[2] + ' points';
    if (r.variant === 'cop') return '順勢行 ' + r.wait_pips + ' pips 先入；TP ' + r.tp_pips + '／SL ' + r.sl_pips;
    if (r.variant === 'col') return a[0] === 'layer' ? '到第 ' + a[1] + ' 層先入' : '逆勢 ' + a[1] + ' pips 先入';
    return '—';
  }
  function wiNote(r) {
    var t = [];
    if (r.n_stops) t.push('止損 ' + r.n_stops + ' 次');
    if (r.n_skipped) t.push('跳過 ' + r.n_skipped + ' 張單');
    var tot = (r.n_trades !== null && r.n_trades !== undefined) ? r.n_trades : r.n_total;
    if (r.variant === 'cop') t.push('觸發率 ' + num(100 * r.trigger_rate, 1) + '%、勝率 ' + num(100 * r.win_rate, 1) + '%（分母＝全部 ' + int(tot) + ' 張）');
    if (r.variant === 'col') t.push('複製 ' + int(r.n_copies) + ' 張、額外淨利 ' + num(r.overlay_net) + '；原本淨利 ' + num(r.base_net));
    if (r.variant === 'hedge') t.push('對沖 ' + int(r.n_hedges) + ' 層、出場 ' + esc(r.exit || '—'));
    return t.join('；');
  }
  function renderDefense(rid) {
    if (!D.runsById[rid]) { setStatus('defense-body', '未揀回測。'); return; }
    if (!D.index || (D.index.whatif_runs || []).indexOf(rid) < 0) {
      setStatus('defense-body', '呢個回測未有防禦模擬結果（只有常駐觀察回測先有匯出防禦模擬）。');
      return;
    }
    setStatus('defense-body', '正在載入防禦模擬…');
    var p = D.whatif[rid]
      ? Promise.resolve(D.whatif[rid])
      : getJSON(DATA + 'whatif/' + encodeURIComponent(rid) + '.json').then(function (blk) {
          D.whatif[rid] = rowsOf(blk);
          return D.whatif[rid];
        });
    p.then(function (rows) {
      if (S.run !== rid) return;
      var by = {};
      rows.forEach(function (r) { (by[r.variant] = by[r.variant] || []).push(r); });
      var html = '', cards = '';
      WI_ORDER.forEach(function (v) {
        if (!by[v]) return;
        html += '<tr><td class="diff-group" colspan="8">' + esc(WI_LABEL[v] || v) + '</td></tr>';
        by[v].forEach(function (r) {
          html += '<tr>' +
            '<td>' + esc(wiRule(r)) + '</td>' +
            '<td class="num">' + num(r.net) + '</td>' +
            '<td class="num">' + num(r.pf) + '</td>' +
            '<td class="num">' + num(r.expectancy) + '</td>' +
            '<td class="num">' + num(r.max_dd_pct) + '%</td>' +
            '<td class="num">' + int(r.n_trades) + '</td>' +
            '<td class="wrap">' + esc(wiNote(r)) + '</td>' +
            '<td>' + coverBadge(r.bars_cover) + ' ' + esc(r.path_precision || '') + '</td>' +
            '</tr>';
          cards += '<div class="card"><div class="k">' + esc(WI_LABEL[v] || v) + '</div><div class="v">' + esc(wiRule(r)) + '</div>' +
            '<p>淨利 ' + num(r.net) + '｜PF ' + num(r.pf) + '｜MaxDD ' + num(r.max_dd_pct) + '%｜' + int(r.n_trades) + ' 筆</p>' +
            '<p>' + esc(wiNote(r)) + '</p><p>' + coverBadge(r.bars_cover) + ' ' + esc(r.path_precision || '') + '</p></div>';
        });
      });
      $('defense-body').className = '';
      $('defense-body').innerHTML = '<div class="tw wide wi-table"><table class="t"><thead><tr><th>規則</th><th class="num">淨利</th><th class="num">PF</th><th class="num">Expectancy</th><th class="num">MaxDD</th><th class="num">筆數</th><th class="wrap">備註</th><th>K 線覆蓋</th></tr></thead><tbody>' + html + '</tbody></table></div><div class="wi-cards">' + cards + '</div>';
    }).catch(function (e) { setStatus('defense-body', '載入防禦模擬失敗：' + e.message, true); });
  }

  // ---------- 第 2 主分頁：跨 EA 濾網排行榜 ----------
  function renderBoardList() {
    var files = (D.index && D.index.board_files) || [], sel = $('board-group');
    if (!files.length || !sel) { setStatus('board-body', '未有排行榜數據。'); return; }
    sel.innerHTML = files.map(function (f) {
      return '<option value="' + esc(f.group_key) + '">' + esc(f.group_key) + '（' + int(f.n_rows) + ' 行）</option>';
    }).join('');
    var biggest = files.slice().sort(function (x, y) { return y.n_rows - x.n_rows; })[0].group_key;
    var want = boardGroup || (S.run && D.runsById[S.run] ? D.runsById[S.run].ea_name : '') || biggest;
    if (!files.some(function (f) { return f.group_key === want; })) want = biggest;
    sel.value = want;
    boardGroup = want;
    loadBoard(boardScope);
  }

  function loadBoard(scope) {
    if (!D.index) return;
    var box = $('board-body');
    var f = (D.index.board_files || []).filter(function (x) { return x.group_key === boardGroup; })[0];
    if (!f) { setStatus('board-body', '未有排行榜數據。'); return; }
    setStatus('board-body', '正在載入排行榜…');
    var p = D.board[f.group_key]
      ? Promise.resolve(D.board[f.group_key])
      : getJSON(DATA + f.file).then(function (b) { D.board[f.group_key] = rowsOf(b); return D.board[f.group_key]; });
    p.then(function (rows) {
      var part = rows.filter(function (r) { return r.scope === scope; });
      var html = '<div class="tw wide"><table class="t"><thead><tr><th>濾網</th><th class="num">保留籃</th><th class="num">抽走單</th><th class="num">PF<br>原始→之後</th><th class="num">淨利<br>原始→之後</th><th class="num">毒籃攔截</th><th>好單保留</th><th class="num">MaxDD</th><th>IS／OOS</th><th>落地</th></tr></thead><tbody>';
      part.forEach(function (r) {
        var keep = Number(r.good_keep_pct), cons = r.consistency;
        html += '<tr><td>' + esc(r.filter_id) + '</td><td class="num">' + int(r.n_kept) + '／' + int(r.n_total) + (Number(r.n_no_snapshot) ? ' <span class="arrow">（' + int(r.n_no_snapshot) + ' 冇快照）</span>' : '') + '</td><td class="num">' + int(r.n_orders_dropped) + '</td>' +
          '<td class="num">' + num(r.pf_base) + ' <span class="arrow">→</span> ' + num(r.pf_after) + '</td><td class="num">' + num(r.net_base) + ' <span class="arrow">→</span> ' + num(r.net_after) + '</td>' +
          '<td class="num">' + num(r.poison_intercept_pct, 1) + '%</td><td>' + num(keep, 1) + '% ' + badge(keep >= 60 ? '≥60%' : '<60%', keep >= 60 ? 'ok' : 'bad') + '</td><td class="num">' + num(r.max_dd_after_pct) + '%</td>' +
          '<td>' + esc('IS n=' + r.is_n + ' PF=' + num(r.is_pf)) + '<br>' + esc('OOS n=' + r.oos_n + ' PF=' + num(r.oos_pf)) + ' ' + badge(cons === 'grey' ? '未夠數' : cons, cons === 'consistent' ? 'ok' : cons === 'grey' ? 'grey' : 'bad') + '</td>' +
          '<td class="wrap">' + esc(r.landing_path) + '</td></tr>';
      });
      html += '</tbody></table></div>';
      if (scope === 'L2') html += '<p class="note">L2 濾網係「抽走唔過嘅加倉、籃保留」，所以保留籃一定係 100%；效果請睇 PF 同淨利嘅前後變化，同埋抽走咗幾多張單。籃淨利係離線近似。</p>';
      if (!part.length) html = '<p class="note">呢個範圍未有數據。</p>';
      box.className = '';
      box.innerHTML = html;
    }).catch(function (e) { setStatus('board-body', '載入排行榜失敗：' + e.message, true); });
  }

  // ---------- 抽屜子頁籤 2：K 線圖表覆盤掛點（100% 遵守 chart_inspector.js 契約） ----------
  function basketLabel(b) { return String(b.basket_id || '').replace(/^.*:/, '#'); }
  function renderChart(rid) {
    var d = D.runDetail[rid], box = $('chart-body');
    if (!d) { setStatus('chart-body', '呢個回測冇常駐明細。'); return; }
    box.className = '';
    var html = '<div class="tw wide chart-basket-list"><table class="t"><thead><tr><th>籃</th><th>方向</th><th class="num">層數</th><th class="num">張</th><th>開倉</th><th>平倉</th><th class="num">淨利</th><th class="num">最大浮虧</th><th>路徑</th></tr></thead><tbody>';
    d.baskets.forEach(function (b) {
      html += '<tr class="click' + (b.basket_id === S.basket ? ' sel' : '') + '" data-basket="' + esc(b.basket_id) + '">' +
        '<td>' + esc(basketLabel(b)) + '</td>' +
        '<td>' + esc(b.direction) + '</td>' +
        '<td class="num">' + int(b.max_layer) + '</td>' +
        '<td class="num">' + int(b.n_orders) + '</td>' +
        '<td>' + esc(b.open_time) + '</td>' +
        '<td>' + esc(b.close_time) + '</td>' +
        '<td class="num">' + num(b.net_profit) + '</td>' +
        '<td class="num">' + num(b.basket_mae_money) + '</td>' +
        '<td>' + esc(b.mfe_mae_source || '') + '</td></tr>';
    });
    html += '</tbody></table></div><div id="basket-pick" class="note" aria-live="polite">' +
      (S.basket ? '已揀籃子 ' + esc(S.basket) + '。' : '點一個籃子，網址會記住佢。') +
      'K 線覆盤器直接用 ?run=…&basket=… 嘅網址參數開圖。</div>';
    box.innerHTML = html;
    box.querySelectorAll('tr[data-basket]').forEach(function (tr) {
      tr.addEventListener('click', function () { selectBasket(tr.getAttribute('data-basket'), false); });
    });
    if (window.BT_CHART && window.BT_CHART.onRun) {
      window.BT_CHART.onRun(rid, S.basket).then(function () {
        if (drawerOpen && activeSubTab === 'chart') wakeChartCanvas();
      });
    }
  }

  function selectBasket(bid, fromUrl) {
    S.basket = bid;
    if (!fromUrl) writeState();
    if (window.BT_CHART && S.run) {
      window.BT_CHART.show(S.run, bid).then(function () {
        if (drawerOpen && activeSubTab === 'chart') wakeChartCanvas();
      });
    }
    var box = $('chart-body');
    if (box) {
      box.querySelectorAll('tr[data-basket]').forEach(function (tr) {
        tr.classList.toggle('sel', tr.getAttribute('data-basket') === bid);
      });
    }
    var n = $('basket-pick');
    if (n) n.textContent = '已揀籃子 ' + bid + '。K 線覆盤器直接用 ?run=…&basket=… 嘅網址參數開圖。';
  }

  // ---------- 抽屜子頁籤 4：原始逐筆交易明細與 CSV 匯出 ----------
  var RAW_COLS = [
    ['order_no', '單號', 1], ['direction', '方向', 1], ['lots', '手數', 1], ['open_time', '開倉時間', 1], ['close_time', '平倉時間', 1],
    ['open_price', '開倉價', 1], ['close_price', '平倉價', 1], ['basket_seq', '籃內次序', 1], ['add_type', '加倉類型', 1], ['close_type', '平倉類型', 1],
    ['profit_raw', '報告 Profit', 1], ['balance_residual', '捨入殘差', 1], ['net_profit', '淨利', 1], ['net_pips', '淨 pips', 1],
    ['mae_pips', '最大浮虧 pips', 1], ['mfe_pips', '最大浮盈 pips', 1], ['mfe_mae_source', '路徑', 1], ['split_tag', 'IS／OOS', 1],
    ['stc_k', 'STC %K', 1], ['stc_d', 'STC %D', 1], ['adx', 'ADX', 1], ['di_diff', 'DI差', 1], ['regime', '市況', 1],
    ['macd_diff_inc', 'MACD動能↑', 1], ['atr_points', 'ATR points', 1], ['hl_avg_points', 'H-L均值 pt', 1],
    ['vlt_rising', '波幅升', 1], ['rsi', 'RSI', 1],
    ['bb_dist_upper_pips', '距上軌 pips', 1], ['bb_dist_lower_pips', '距下軌 pips', 1], ['bb_pos', 'BB位置', 1],
    ['crossma_dir', 'CrossMA', 1], ['tunnel_bull', 'Vegas多頭', 1], ['tunnel_bear', 'Vegas空頭', 1],
    ['nbar_hl_pips', 'N-bar H-L', 1],
    ['ccy_base', 'Base強弱', 1], ['ccy_quote', 'Quote強弱', 1], ['ccy_diff', '強弱差', 1],
    ['corr', '相關係數', 1], ['maxccy_count', '同幣持倉', 1]
  ];

  function rawRows() {
    var d = D.runDetail[S.run];
    if (!d) return [];
    var kw = ($('raw-filter').value || '').trim().toLowerCase();
    var rows = d.trades.filter(function (t) {
      if (!kw) return true;
      return RAW_COLS.some(function (c) {
        return String(t[c[0]] === null || t[c[0]] === undefined ? '' : t[c[0]]).toLowerCase().indexOf(kw) >= 0;
      });
    });
    rows.sort(function (a, b) {
      var x = a[rawSortKey], y = b[rawSortKey];
      if (typeof x === 'string') return x < y ? -rawSortDir : x > y ? rawSortDir : 0;
      return ((x === null || x === undefined ? -Infinity : Number(x)) - (y === null || y === undefined ? -Infinity : Number(y))) * rawSortDir;
    });
    return rows;
  }

  function renderRaw(rid) {
    var box = $('raw-body');
    if (!D.runDetail[rid]) { setStatus('raw-body', '呢個回測冇常駐明細。'); $('raw-count').textContent = ''; return; }
    var rows = rawRows(), part = rows.slice(0, rawShown);
    var html = '<div class="tw wide"><table class="t" id="raw-table"><thead><tr>' + RAW_COLS.map(function (c) {
      return '<th data-k="' + c[0] + '" aria-sort="' + (rawSortKey === c[0] ? (rawSortDir > 0 ? 'ascending' : 'descending') : 'none') + '">' +
        esc(c[1]) + (rawSortKey === c[0] ? (rawSortDir > 0 ? ' ▲' : ' ▼') : '') + '</th>';
    }).join('') + '</tr></thead><tbody>';
    part.forEach(function (t) {
      html += '<tr>' + RAW_COLS.map(function (c) {
        var v = t[c[0]];
        if (c[0] === 'net_profit' || c[0] === 'profit_raw' || c[0] === 'balance_residual') return '<td class="num">' + num(v) + '</td>';
        if (c[0] === 'lots' || c[0] === 'open_price' || c[0] === 'close_price') return '<td class="num">' + (v === null || v === undefined ? '—' : String(v)) + '</td>';
        if (c[0] === 'macd_diff_inc') return '<td>' + (v === 1 || v === true ? badge('↑', 'ok') : v === 0 || v === false ? badge('↓', 'bad') : '—') + '</td>';
        if (c[0] === 'vlt_rising') return '<td>' + (v === 1 || v === true ? badge('升', 'warn') : v === 0 || v === false ? badge('跌', 'info') : '—') + '</td>';
        if (c[0] === 'tunnel_bull' || c[0] === 'tunnel_bear') return '<td>' + (v === 1 || v === true ? badge('是', 'ok') : '—') + '</td>';
        if (c[0] === 'regime') return '<td>' + (v ? badge(v, v === 'strong_up' ? 'ok' : v === 'strong_down' ? 'bad' : '') : '—') + '</td>';
        if (['stc_k', 'stc_d', 'rsi', 'adx', 'di_diff', 'atr_points', 'hl_avg_points', 'bb_dist_upper_pips', 'bb_dist_lower_pips', 'bb_pos', 'nbar_hl_pips', 'ccy_base', 'ccy_quote', 'ccy_diff', 'corr', 'maxccy_count'].indexOf(c[0]) >= 0) {
          return '<td class="num">' + (v === null || v === undefined ? '—' : num(v, 1)) + '</td>';
        }
        return '<td>' + esc(v === null || v === undefined ? '' : v) + '</td>';
      }).join('') + '</tr>';
    });
    html += '</tbody></table></div>';
    box.className = '';
    box.innerHTML = html;
    $('raw-count').textContent = '符合 ' + int(rows.length) + ' 筆' + (rows.length > rawShown ? '，顯示首 ' + int(rawShown) + ' 筆' : '');
    var old = $('more-raw');
    if (old) old.parentNode.removeChild(old);
    if (rows.length > rawShown) {
      var b = el('button', 'btn more', '載入更多（仲有 ' + int(rows.length - rawShown) + ' 筆）');
      b.id = 'more-raw';
      b.addEventListener('click', function () { rawShown += RAW_PAGE; renderRaw(S.run); });
      $('raw-body').appendChild(b);
    }
  }

  function bindRaw() {
    $('raw-filter').addEventListener('input', function () { rawShown = RAW_PAGE; if (S.run) renderRaw(S.run); });
    $('raw-body').addEventListener('click', function (e) {
      var th = e.target.closest('th[data-k]');
      if (!th) return;
      var k = th.getAttribute('data-k');
      if (rawSortKey === k) rawSortDir = -rawSortDir; else { rawSortKey = k; rawSortDir = 1; }
      renderRaw(S.run);
    });
    $('raw-csv').addEventListener('click', function () {
      var rows = rawRows();
      if (!rows.length) { setStatus('raw-body', '冇可匯出嘅資料。'); return; }
      var lines = [RAW_COLS.map(function (c) { return c[1]; }).join(',')];
      rows.forEach(function (t) {
        lines.push(RAW_COLS.map(function (c) {
          var v = t[c[0]];
          v = v === null || v === undefined ? '' : String(v);
          return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
        }).join(','));
      });
      var blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
      var a = el('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'bt_trades_' + S.run + '.csv';
      document.body.appendChild(a);
      a.click();
      setTimeout(function () { URL.revokeObjectURL(a.href); a.parentNode.removeChild(a); }, 1000);
    });
  }

  // ---------- 招式 A 第 3 主分頁：並排對比（Compare 2-3 Runs） ----------
  function updateCompareBadge() {
    var b = $('tab-count-compare');
    if (!b) return;
    b.textContent = '已選 ' + compareIds.length + '/3';
    b.className = 'badge ' + (compareIds.length >= 2 ? 'ok' : 'info');
  }

  function toggleCompare(rid, chkEl) {
    if (!rid) return;
    var pos = compareIds.indexOf(rid);
    if (pos >= 0) {
      compareIds.splice(pos, 1);
      if (chkEl) chkEl.checked = false;
    } else {
      if (compareIds.length >= 3) {
        if (chkEl) chkEl.checked = false;
        setStatus('run-status', '並排對比最多支援 3 份回測，請先取消勾選其中一份。', true);
        return;
      }
      compareIds.push(rid);
      if (chkEl) chkEl.checked = true;
    }
    updateCompareBadge();
    if (activeMode === 'compare') renderCompare();
  }

  function bindCompareControls() {
    if ($('cmp-diff-only')) {
      $('cmp-diff-only').addEventListener('change', function () {
        if (activeMode === 'compare') renderCompare();
      });
    }
    if ($('cmp-clear')) {
      $('cmp-clear').addEventListener('click', function () {
        compareIds = [];
        updateCompareBadge();
        renderRunTable();
        renderCompare();
      });
    }
    var box = $('compare-body');
    if (box) {
      box.addEventListener('click', function (e) {
        var goExp = e.target.closest('[data-go-explorer]');
        if (goExp) { switchMode('explorer', false); return; }
        var rmBtn = e.target.closest('[data-cmp-rm]');
        if (rmBtn) {
          var rid = rmBtn.getAttribute('data-cmp-rm');
          var idx = compareIds.indexOf(rid);
          if (idx >= 0) compareIds.splice(idx, 1);
          updateCompareBadge();
          renderRunTable();
          renderCompare();
          return;
        }
        var openBtn = e.target.closest('[data-cmp-open]');
        if (openBtn) {
          selectRun(openBtn.getAttribute('data-cmp-open'), false);
        }
      });
    }
  }

  function renderCompare() {
    var box = $('compare-body');
    if (!box) return;
    var runs = compareIds.map(function (id) { return D.runsById[id]; }).filter(Boolean);
    if (!runs.length) {
      box.className = 'status';
      box.innerHTML = '尚未勾選回測。請喺「🗂️ 回測選股器」清單左側勾選 2 至 3 份回測進行核心指標與 .set 參數並排對照。 ' +
        '<button type="button" class="btn primary" data-go-explorer="1" style="margin-left:8px">前往回測選股器挑選</button>';
      return;
    }

    var diffOnly = $('cmp-diff-only') ? $('cmp-diff-only').checked : true;
    box.className = '';

    var colHeaders = runs.map(function (r) {
      var h = r._human || humanizeRun(r);
      return '<th><div class="cmp-col-head">' +
        '<div class="cmp-col-title" title="' + esc(r.run_id) + '">' + esc(h.title) + '</div>' +
        '<div class="cmp-col-meta">' + esc([r.ea_name, r.symbol, r.tf, '批次 ' + r.batch_id].join(' · ')) + '</div>' +
        '<div class="cmp-col-btns">' +
        '<button type="button" class="btn-mini" data-cmp-open="' + esc(r.run_id) + '">🔍 開啟詳情抽屜</button>' +
        '<button type="button" class="btn-mini" data-cmp-rm="' + esc(r.run_id) + '">✕ 移除</button>' +
        '</div></div></th>';
    }).join('');

    var METRICS = [
      { k: '_verdict', label: '裁決狀態', mode: 'raw', fmt: function (r) { return verdictBadge(r.verdict); } },
      { k: 'net_profit', label: '淨利（USD）', mode: 'max', fmt: function (r) { return usd(r.net_profit); } },
      { k: 'net_ex_top3', label: '剔除 Top 3 淨利（USD）', mode: 'max', fmt: function (r) { return usd(r.net_ex_top3); } },
      { k: 'net_ex_best_month', label: '剔除最佳月份淨利（USD）', mode: 'max', fmt: function (r) { return usd(r.net_ex_best_month); } },
      { k: 'profit_factor', label: 'Profit Factor (PF)', mode: 'max', fmt: function (r) { return num(r.profit_factor); } },
      { k: 'pf_ex_top3', label: '剔除 Top 3 PF', mode: 'max', fmt: function (r) { return num(r.pf_ex_top3); } },
      { k: 'expectancy', label: 'Expectancy（USD／筆）', mode: 'max', fmt: function (r) {
          var t = Number(r.n_trades), np = Number(r.net_profit);
          return (r.expectancy !== undefined && r.expectancy !== null) ? num(r.expectancy) : num(t ? np / t : NaN);
        }, valOf: function (r) {
          var t = Number(r.n_trades), np = Number(r.net_profit);
          return (r.expectancy !== undefined && r.expectancy !== null) ? Number(r.expectancy) : (t ? np / t : NaN);
        }
      },
      { k: 'max_dd_pct', label: '最大回撤 MaxDD (%)', mode: 'min', fmt: function (r) { return num(r.max_dd_pct) + '%'; } },
      { k: 'max_dd_duration_days', label: '最長水下（日）', mode: 'min', valOf: function (r) {
          var d = Number(r.max_dd_duration_days);
          return isNaN(d) ? NaN : (Number(r.dd_unrecovered) === 1 ? d + 1000000 : d);
        }, fmt: function (r) {
          return num(r.max_dd_duration_days, 1) + (Number(r.dd_unrecovered) === 1 ? ' ' + badge('未修復', 'bad') : '');
        }
      },
      { k: 'win_pct', label: '勝率 (%)', mode: 'max', fmt: function (r) { return num(r.win_pct) + '%'; } },
      { k: 'n_trades', label: '總交易筆數／籃子數', mode: 'none', fmt: function (r) { return int(r.n_trades) + ' 筆 ／ ' + int(r.n_baskets) + ' 籃'; } },
      { k: 'top3_flag', label: '極端行情依賴（Top3 Flag）', mode: 'raw', fmt: function (r) { return Number(r.top3_flag) ? badge('⚠️ 靠極端行情', 'warn') : badge('穩健', 'ok'); } }
    ];

    var perfRows = METRICS.map(function (m) {
      var vals = runs.map(function (r) { return m.valOf ? m.valOf(r) : Number(r[m.k]); });
      var validVals = vals.filter(function (v) { return !isNaN(v); });
      var bestVal = null;
      if (runs.length >= 2 && validVals.length >= 2 && (m.mode === 'max' || m.mode === 'min')) {
        bestVal = m.mode === 'max' ? Math.max.apply(null, validVals) : Math.min.apply(null, validVals);
      }
      var tds = runs.map(function (r, idx) {
        var isBest = bestVal !== null && !isNaN(vals[idx]) && vals[idx] === bestVal;
        var cls = (m.mode === 'raw' ? '' : 'num') + (isBest ? ' cmp-best' : '');
        var content = m.mode === 'raw' ? m.fmt(r) : esc(m.fmt(r)) + (isBest ? ' ' + badge('★ 最優', 'ok') : '');
        if (m.k === 'max_dd_duration_days') content = m.fmt(r) + (isBest ? ' ' + badge('★ 最優', 'ok') : '');
        return '<td class="' + cls.trim() + '">' + content + '</td>';
      }).join('');
      return '<tr><td class="sticky">' + esc(m.label) + '</td>' + tds + '</tr>';
    }).join('');

    var html = '<h3>📊 核心績效並排矩陣</h3>' +
      '<div class="tw wide"><table class="t"><thead><tr><th class="sticky">比較指標</th>' + colHeaders + '</tr></thead><tbody>' + perfRows + '</tbody></table></div>' +
      '<h3>🧬 .set 參數跨版本差異對照</h3><div id="cmp-set-matrix" class="status">正在載入並比對 .set 參數…</div>';

    box.innerHTML = html;

    var setJobs = runs.map(function (r) {
      var sha12 = String(r.set_sha256 || '').slice(0, 12);
      if (!sha12 || !D.setById[sha12]) return Promise.resolve(null);
      return loadSet(sha12).catch(function () { return null; });
    });

    Promise.all(setJobs).then(function (setList) {
      var mBox = $('cmp-set-matrix');
      if (!mBox) return;
      var order = ['entry_params', 'grid_lot_params', 'exit_risk_params', 'session_filter_params', 'other_params'];
      var bodyHtml = '', shownCount = 0;

      order.forEach(function (grp) {
        var keyMap = {};
        setList.forEach(function (g) {
          if (g && g.groups && g.groups[grp]) {
            Object.keys(g.groups[grp]).forEach(function (k) { keyMap[k] = 1; });
          }
        });
        var keys = Object.keys(keyMap).sort();
        var grpRows = [];
        keys.forEach(function (k) {
          var rowVals = setList.map(function (g) {
            if (!g || !g.groups) return '（無 .set 紀錄）';
            var obj = g.groups[grp] || {};
            return obj[k] === undefined ? '—' : String(obj[k]);
          });
          var first = rowVals[0];
          var hasDiff = rowVals.some(function (v) { return v !== first; });
          if (diffOnly && runs.length >= 2 && !hasDiff) return;
          var cells = rowVals.map(function (v) {
            return '<td class="wrap">' + (hasDiff && runs.length >= 2 ? '<span class="chg">' + esc(v) + '</span>' : esc(v)) + '</td>';
          }).join('');
          grpRows.push('<tr class="' + (hasDiff && runs.length >= 2 ? 'cmp-diff-row' : '') + '"><td class="sticky">' + esc(k) + '</td>' + cells + '</tr>');
        });
        if (grpRows.length) {
          bodyHtml += '<tr><td class="diff-group" colspan="' + (runs.length + 1) + '">' + esc(groupLabel(grp)) + '</td></tr>' + grpRows.join('');
          shownCount += grpRows.length;
        }
      });

      if (!shownCount) {
        mBox.className = 'status';
        mBox.textContent = diffOnly
          ? '所選回測嘅 .set 參數完全一致（冇差異項目）；取消勾選上方「只顯示有差異嘅 .set 參數」即可檢視全量參數。'
          : '所選回測均無可用嘅 .set 參數紀錄。';
        return;
      }
      mBox.className = '';
      mBox.innerHTML = '<div class="tw wide"><table class="t"><thead><tr><th class="sticky">參數鍵</th>' + colHeaders + '</tr></thead><tbody>' + bodyHtml + '</tbody></table></div>';
    });
  }

  // ---------- 主題事件與 WP-BT4 全域公開介面（100% 相容保留） ----------
  var themeCbs = [];
  function onThemeChange(cb) {
    themeCbs.push(cb);
    return function () { themeCbs = themeCbs.filter(function (f) { return f !== cb; }); };
  }
  function currentTheme() { return document.documentElement.getAttribute('data-theme') || 'dark'; }
  function fireTheme() {
    var t = currentTheme();
    themeCbs.forEach(function (f) { try { f(t); } catch (e) { /* 單一訂閱者例外不阻斷其他 */ } });
  }
  if ('MutationObserver' in window) {
    new MutationObserver(fireTheme).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  }
  window.addEventListener('tsa-theme-change', fireTheme);

  window.BT_ON_THEME_CHANGE = onThemeChange;
  window.BT_GET_INDEX = function () { return D.index; };
  window.BT_GET_RUN = function (rid) { return D.runsById[rid] || null; };
  window.BT_GET_RUN_DETAIL = function (rid) { return D.runDetail[rid] || null; };
  window.BT_LOAD_SET = loadSet;
  window.BT_GET_BASKET_TRADES = function (rid, bid) {
    var d = D.runDetail[rid];
    if (!d || !Array.isArray(d.trades)) return [];
    return d.trades.filter(function (t) { return t.basket_id === bid; });
  };
  window.BT_SELECT_BASKET = selectBasket;
  window.BT_OPEN_BASKET_CHART = function (bid) {
    if (!bid || !S.run) return;
    switchSubTab('chart', true, false);
    selectBasket(bid, false);
  };
  window.BT_STATE = S;

  // ---------- 排行榜頁籤綁定與啟動 ----------
  function bindBoardTabs() {
    var tabs = document.querySelectorAll('#board-tabs .pill');
    for (var i = 0; i < tabs.length; i++) {
      tabs[i].addEventListener('click', function () {
        for (var j = 0; j < tabs.length; j++) tabs[j].classList.toggle('active', tabs[j] === this);
        boardScope = this.getAttribute('data-scope');
        loadBoard(boardScope);
      });
    }
    var sel = $('board-group');
    if (sel) sel.addEventListener('change', function () { boardGroup = this.value; loadBoard(boardScope); });
  }

  readState();
  bindModeTabs();
  bindRunTableEvents();
  bindDrawerEvents();
  bindRaw();
  bindBoardTabs();
  bindCompareControls();
  loadAll();
})();
