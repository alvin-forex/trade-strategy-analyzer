/* ============================================================
   BT 2.0「🎯 入單指標診斷（Entry Indicator Analytics）」模組
   - 支援 7 大週期（M1/M5/M15/M30/H1/H4/D1），嚴格 Zero Lookahead（已收盤 K 棒）
   - L1 頭單（一槍過 / 2–3 層 / 4+ 層）與 L2+ 馬丁層（收尾成功 / 繼續被拖入）對比統計
   - 多條件即時 What-if 指標過濾模擬（原始 vs 過濾後 7 大指標對比）
   - 全量入單指標快照表，點擊任一筆單直接下鑽同抽屜「📈 K 線圖表覆盤」
   - 100% 繁體中文，零硬編碼色值（純 CSS Class 驅動 --tsa-* 語義變數）
   ============================================================ */
(function () {
  'use strict';

  var OHLC_BASE = '../data/bt_ohlc/';
  var D1_BASE = '../data/';
  var TFS = ['M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1'];
  var LAYERS = [
    ['L1', 'L1 頭單'],
    ['L2', 'L2'],
    ['L3', 'L3'],
    ['L4', 'L4'],
    ['L5+', 'L5+'],
    ['ALL', '全部層數']
  ];
  var IND_META = [
    { key: 'adx', label: 'ADX (14)', nd: 1, group: 'ADX' },
    { key: 'rsi', label: 'RSI (14)', nd: 1, group: 'RSI' },
    { key: 'stc_k', label: 'STC %K', nd: 1, group: 'STC' },
    { key: 'stc_d', label: 'STC %D', nd: 1, group: 'STC' },
    { key: 'bb_pct_b', label: 'BB %B', nd: 2, group: 'BB' },
    { key: 'atr_pips', label: 'ATR (pips)', nd: 1, group: 'ATR' },
    { key: 'macd_hist', label: 'MACD Hist', nd: 5, group: 'MACD' },
    { key: 'ma_bias_pct', label: 'MA 乖離 (%)', nd: 3, group: 'MA' }
  ];
  var GROUP_LABELS = {
    MA: 'MA 均線乖離',
    BB: 'BB 保力加 %B',
    ATR: 'ATR 波幅',
    ADX: 'ADX 趨勢強度',
    RSI: 'RSI 相對強弱',
    STC: 'STC (Stochastic)',
    MACD: 'MACD 動能柱'
  };
  var ALL_GROUPS = ['MA', 'BB', 'ATR', 'ADX', 'RSI', 'STC', 'MACD'];

  // 依據 A7 官方手冊核對之 5 大 EA 家族基準內建指標
  var EA_BASE_CAPS = {
    'dragon wave': ['BB', 'ATR'],
    'flash': ['MACD'],
    'mkd': ['STC', 'MACD'],
    's10': ['MACD', 'MA'],
    'sma': ['MA', 'BB', 'RSI']
  };
  var BUCKET_DEFS = [
    {
      key: 'adx', label: 'ADX (14)',
      bins: [
        { label: '< 20（盤整）', fn: function (v) { return v < 20; } },
        { label: '20 – 30（溫和趨勢）', fn: function (v) { return v >= 20 && v <= 30; } },
        { label: '> 30（強趨勢）', fn: function (v) { return v > 30; } }
      ]
    },
    {
      key: 'rsi', label: 'RSI (14)',
      bins: [
        { label: '< 30（超賣）', fn: function (v) { return v < 30; } },
        { label: '30 – 70（中性）', fn: function (v) { return v >= 30 && v <= 70; } },
        { label: '> 70（超買）', fn: function (v) { return v > 70; } }
      ]
    },
    {
      key: 'stc_k', label: 'STC %K',
      bins: [
        { label: '< 20（低檔）', fn: function (v) { return v < 20; } },
        { label: '20 – 80（中區）', fn: function (v) { return v >= 20 && v <= 80; } },
        { label: '> 80（高檔）', fn: function (v) { return v > 80; } }
      ]
    },
    {
      key: 'bb_pct_b', label: 'BB %B',
      bins: [
        { label: '< 0.2（近下軌）', fn: function (v) { return v < 0.2; } },
        { label: '0.2 – 0.8（軌道內）', fn: function (v) { return v >= 0.2 && v <= 0.8; } },
        { label: '> 0.8（近上軌）', fn: function (v) { return v > 0.8; } }
      ]
    },
    {
      key: 'macd_hist', label: 'MACD Hist',
      bins: [
        { label: '< 0（空方動能）', fn: function (v) { return v < 0; } },
        { label: '>= 0（多方動能）', fn: function (v) { return v >= 0; } }
      ]
    }
  ];

  var PAGE_SIZE = 120;
  var MAX_ANALYSIS_CACHE = 64;
  var reqSeq = 0;
  var mineSeq = 0;
  var ANALYSIS_CACHE = {}; // runId|tf|paramsHash -> analysis result
  var ANALYSIS_ORDER = [];
  var MINING_CACHE = {};   // runId|layer|mineMode|paramsHash -> mining result
  var CAP_CACHE = {};      // runId -> { eaName, builtInGroups, setDetected, setParams, fromSetKeys, hasSetOverrides }

  var S = {
    run: '',
    tf: 'M5',
    layer: 'L1',
    mineMode: 'single',    // 預設單組目前參數（防過擬合預設）；'multi' 為進階 3 檔對照
    activeParams: null,
    activeParamsLabel: '標準預設',
    paramPanelOpen: false,
    rules: [],
    sortKey: 'order_no',
    sortDir: 1,
    shown: PAGE_SIZE,
    ohlcManifest: null,
    analysis: null,
    calcMs: 0,
    notice: '',
    caps: null,
    mining: null,
    miningBusy: false,
    miningProgress: '',
    appliedRecId: ''
  };

  function putAnalysisCache(key, val) {
    var idx = ANALYSIS_ORDER.indexOf(key);
    if (idx >= 0) ANALYSIS_ORDER.splice(idx, 1);
    ANALYSIS_ORDER.push(key);
    ANALYSIS_CACHE[key] = val;
    while (ANALYSIS_ORDER.length > MAX_ANALYSIS_CACHE) {
      var evict = ANALYSIS_ORDER.shift();
      delete ANALYSIS_CACHE[evict];
    }
  }

  function getActiveParams() {
    var raw = S.activeParams || (window.TSA_OHLC ? window.TSA_OHLC.DEFAULT_IND_PARAMS : null);
    return window.TSA_OHLC ? window.TSA_OHLC.normalizeIndicatorParams(raw).params : raw;
  }

  function broadcastActiveParams() {
    var p = getActiveParams();
    window.dispatchEvent(new CustomEvent('tsa-bt-params-change', {
      detail: { params: p, label: S.activeParamsLabel || '標準預設' }
    }));
  }

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function num(v, nd) {
    if (v === null || v === undefined || v === '' || isNaN(v)) return '—';
    return Number(v).toLocaleString(undefined, {
      minimumFractionDigits: nd === undefined ? 2 : nd,
      maximumFractionDigits: nd === undefined ? 2 : nd
    });
  }
  function pct(v) { return (v === null || v === undefined || isNaN(v)) ? '—' : num(v * 100, 1) + '%'; }
  function mean(arr) {
    var s = 0, c = 0;
    for (var i = 0; i < arr.length; i++) {
      if (arr[i] !== null && arr[i] !== undefined && Number.isFinite(arr[i])) { s += arr[i]; c++; }
    }
    return c ? (s / c) : null;
  }
  function median(arr) {
    var vals = [];
    for (var i = 0; i < arr.length; i++) {
      if (arr[i] !== null && arr[i] !== undefined && Number.isFinite(arr[i])) vals.push(arr[i]);
    }
    if (!vals.length) return null;
    vals.sort(function (a, b) { return a - b; });
    var m = vals.length >> 1;
    return vals.length % 2 ? vals[m] : (vals[m - 1] + vals[m]) / 2;
  }

  function getRunSymbol(rid) {
    var r = window.BT_GET_RUN ? window.BT_GET_RUN(rid) : null;
    return (r && r.symbol && window.TSA_OHLC) ? window.TSA_OHLC.normalizeSymbol(r.symbol) : '';
  }

  // ---------- 結合 A7 家族基準表 ＋ .set 參數鍵動態偵測 EA 內建指標 ----------
  function detectEaCapabilities(rid) {
    if (CAP_CACHE[rid]) return Promise.resolve(CAP_CACHE[rid]);
    var r = window.BT_GET_RUN ? window.BT_GET_RUN(rid) : null;
    var eaName = (r && r.ea_name) ? String(r.ea_name) : '';
    var eaLow = eaName.toLowerCase();
    var isDragonWave = eaLow.indexOf('dragon') >= 0;

    var builtInMap = {};
    Object.keys(EA_BASE_CAPS).forEach(function (famKey) {
      if (eaLow.indexOf(famKey) >= 0) {
        EA_BASE_CAPS[famKey].forEach(function (g) { builtInMap[g] = 1; });
      }
    });

    var sha12 = r && r.set_sha256 ? String(r.set_sha256).slice(0, 12) : '';
    var setLoader = (sha12 && window.BT_LOAD_SET)
      ? window.BT_LOAD_SET(sha12).catch(function () { return null; })
      : Promise.resolve(null);

    return setLoader.then(function (setObj) {
      var setDetected = false;
      if (setObj && setObj.groups) {
        setDetected = true;
        var allKeys = [];
        Object.keys(setObj.groups).forEach(function (grp) {
          var obj = setObj.groups[grp] || {};
          Object.keys(obj).forEach(function (k) { allKeys.push(k); });
        });
        for (var i = 0; i < allKeys.length; i++) {
          var kl = allKeys[i].toLowerCase();
          if (/useatr|atrperiod|atrtf|atrmaxratio|price.?atr/.test(kl)) builtInMap.ATR = 1;
          if (/usebb|effbb_|bollinger|band.?period|band.?dev|band.?peak|band.?signal/.test(kl)) builtInMap.BB = 1;
          if (/usersi|effrsi_|rsi.?period|rsi.?filter/.test(kl)) builtInMap.RSI = 1;
          if (/useadx|adx.?period|adx.?main|adx.?dir/.test(kl)) builtInMap.ADX = 1;
          if (/effstc|stochastic|stc.?tf|stc.?timeframe/.test(kl) && !/exi|exit/.test(kl)) builtInMap.STC = 1;
          if (/usemacd|useeffectivemacd|effmacd|macd.?tf|macd.?fast/.test(kl) && !/exi|exit/.test(kl)) builtInMap.MACD = 1;
          if (!isDragonWave && /usecrossma|fastma_|slowma_|basicmaline|entermaline|cooldownma|cross.?ma|followmadirection/.test(kl)) {
            builtInMap.MA = 1;
          }
        }
      }
      var extracted = window.TSA_OHLC && window.TSA_OHLC.extractParamsFromSet
        ? window.TSA_OHLC.extractParamsFromSet(setObj, eaName)
        : { params: null, fromSetKeys: {}, hasSetOverrides: false };
      var res = {
        eaName: eaName || '未知 EA',
        builtInGroups: builtInMap,
        setDetected: setDetected,
        setParams: extracted.params,
        fromSetKeys: extracted.fromSetKeys || {},
        hasSetOverrides: !!extracted.hasSetOverrides
      };
      CAP_CACHE[rid] = res;
      return res;
    });
  }

  function groupOfIndicator(indKey) {
    for (var i = 0; i < IND_META.length; i++) {
      if (IND_META[i].key === indKey) return IND_META[i].group;
    }
    return indKey;
  }

  function isIndicatorBuiltIn(indKey, caps) {
    if (!caps || !caps.builtInGroups) return false;
    return !!caps.builtInGroups[groupOfIndicator(indKey)];
  }

  function formatRuleExpr(item) {
    var meta = IND_META.filter(function (m) { return m.key === item.key; })[0];
    var lbl = (window.TSA_OHLC && window.TSA_OHLC.formatIndicatorFormula && item.params)
      ? window.TSA_OHLC.formatIndicatorFormula(item.key, item.params)
      : (meta ? meta.label : item.key);
    var nd = meta ? meta.nd : 2;
    if (item.op === 'between') {
      return lbl + ' 介於 ' + num(item.v1, nd) + ' ~ ' + num(item.v2, nd);
    }
    return lbl + ' ' + item.op + ' ' + num(item.v1, nd);
  }

  function recIdOf(item) {
    return [item.tf, item.key, item.op, item.v1, item.v2 === null ? '' : item.v2, item.paramsHash || ''].join('|');
  }

  // ---------- 跨全週期（支援單組 vs 短／中／長多參數檔位）非同步切片掃描 ----------
  function runMultiTfMining(rid, layer) {
    var activeP = getActiveParams();
    var activeHash = window.TSA_OHLC.buildParamsHash(activeP);
    var cacheKey = rid + '|' + layer + '|' + S.mineMode + '|' + activeHash;
    if (MINING_CACHE[cacheKey]) {
      S.mining = MINING_CACHE[cacheKey];
      S.miningBusy = false;
      S.miningProgress = '';
      renderMiningSection();
      return Promise.resolve(S.mining);
    }
    var detail = window.BT_GET_RUN_DETAIL ? window.BT_GET_RUN_DETAIL(rid) : null;
    if (!detail || !detail.trades || !detail.trades.length) {
      S.mining = null;
      S.miningBusy = false;
      renderMiningSection();
      return Promise.resolve(null);
    }

    var myMineSeq = ++mineSeq;
    S.miningBusy = true;
    S.miningProgress = '準備掃描全週期…';
    renderMiningSection();

    return Promise.all([loadOhlcManifest(), detectEaCapabilities(rid)]).then(function (arr) {
      if (myMineSeq !== mineSeq || S.run !== rid) return null;
      S.caps = arr[1];
      var sym = getRunSymbol(rid);
      var scanTfs = [];
      if (hasOhlcEntry(sym, 'M1')) scanTfs.push('M1');
      if (hasOhlcEntry(sym, 'M5')) scanTfs.push('M5', 'M15', 'M30', 'H1', 'H4', 'D1');
      else if (window.TSA_OHLC.hasSharedD1(sym)) scanTfs.push('D1');

      var presets;
      var strictMulti = (S.mineMode === 'multi');
      if (strictMulti) {
        var baseLabel = (S.caps && S.caps.hasSetOverrides) ? '.set 基準' : '標準基準';
        var baseParams = (S.caps && S.caps.setParams) ? S.caps.setParams : window.TSA_OHLC.DEFAULT_IND_PARAMS;
        presets = [
          window.TSA_OHLC.PARAM_PRESETS.fast,
          { id: 'base', label: baseLabel, params: baseParams },
          window.TSA_OHLC.PARAM_PRESETS.slow
        ];
      } else {
        presets = [{ id: 'active', label: S.activeParamsLabel || '目前參數', params: activeP }];
      }

      var jobs = [];
      for (var pi = 0; pi < presets.length; pi++) {
        for (var ti = 0; ti < scanTfs.length; ti++) {
          jobs.push({ tf: scanTfs[ti], preset: presets[pi] });
        }
      }

      var l1Mode = (layer === 'L1' || layer === 'ALL');
      var allCandidates = [];
      var tfsDoneMap = {};

      function stepJob(idx) {
        if (myMineSeq !== mineSeq || S.run !== rid || S.layer !== layer) return Promise.resolve(null);
        if (idx >= jobs.length) {
          allCandidates.sort(function (a, b) { return b.score - a.score; });
          var builtInTop = [], externalTop = [];
          var seenBuiltInGrp = {}, seenExtGrp = {};
          for (var i = 0; i < allCandidates.length; i++) {
            var c = allCandidates[i];
            var grp = groupOfIndicator(c.key);
            var isBi = isIndicatorBuiltIn(c.key, S.caps);
            if (isBi) {
              if (!seenBuiltInGrp[grp] && builtInTop.length < 3) {
                seenBuiltInGrp[grp] = 1;
                builtInTop.push(c);
              }
            } else {
              if (!seenExtGrp[grp] && externalTop.length < 3) {
                seenExtGrp[grp] = 1;
                externalTop.push(c);
              }
            }
          }
          var out = {
            builtInTop: builtInTop,
            externalTop: externalTop,
            tfsScanned: Object.keys(tfsDoneMap),
            presetCount: presets.length,
            strictMulti: strictMulti,
            totalQualified: allCandidates.length,
            l1Mode: l1Mode
          };
          MINING_CACHE[cacheKey] = out;
          S.mining = out;
          S.miningBusy = false;
          S.miningProgress = '';
          renderMiningSection();
          return Promise.resolve(out);
        }

        var job = jobs[idx];
        S.miningProgress = '掃描 ' + job.preset.label + ' · ' + job.tf + '（' + (idx + 1) + '/' + jobs.length + '）…';
        renderMiningSection();

        return new Promise(function (resolve) {
          setTimeout(function () {
            ensureAnalysis(rid, job.tf, job.preset.params).then(function (res) {
              if (myMineSeq !== mineSeq || S.run !== rid || S.layer !== layer) return resolve(null);
              if (res && res.analysis && res.analysis.rows) {
                tfsDoneMap[job.tf] = 1;
                var layerRows = filterByLayer(res.analysis.rows, layer);
                var targetRows = (layer === 'ALL' || layer === 'L5+') ? dedupeByBasket(layerRows) : layerRows;
                var found = window.TSA_OHLC.mineIndicatorsForRows(targetRows, {
                  tf: job.tf,
                  l1Mode: l1Mode,
                  strictMultiTest: strictMulti,
                  presetId: job.preset.id,
                  presetLabel: job.preset.label,
                  params: job.preset.params
                });
                for (var k = 0; k < found.length; k++) allCandidates.push(found[k]);
              }
              resolve(stepJob(idx + 1));
            }).catch(function () {
              resolve(stepJob(idx + 1));
            });
          }, 0);
        });
      }

      return stepJob(0);
    });
  }

  // ---------- 可摺疊「⚙️ 指標參數設定」面板（整體 ＋ 各指標獨立快／中／慢常用預設 ＋ 手動輸入） ----------
  var IND_PRESET_DEFS = {
    ma: [
      { label: '快 9/21', vals: { maFast: 9, maSlow: 21 } },
      { label: '中 20/50', vals: { maFast: 20, maSlow: 50 } },
      { label: '慢 50/200', vals: { maFast: 50, maSlow: 200 } }
    ],
    bb: [
      { label: '快 14, 2.0', vals: { bbPeriod: 14, bbDev: 2.0 } },
      { label: '中 20, 2.0', vals: { bbPeriod: 20, bbDev: 2.0 } },
      { label: '慢 50, 2.5', vals: { bbPeriod: 50, bbDev: 2.5 } }
    ],
    rsi: [
      { label: '快 7', vals: { rsiPeriod: 7 } },
      { label: '中 14', vals: { rsiPeriod: 14 } },
      { label: '慢 21', vals: { rsiPeriod: 21 } }
    ],
    adx: [
      { label: '快 7', vals: { adxPeriod: 7 } },
      { label: '中 14', vals: { adxPeriod: 14 } },
      { label: '慢 21', vals: { adxPeriod: 21 } }
    ],
    atr: [
      { label: '快 7', vals: { atrPeriod: 7 } },
      { label: '中 14', vals: { atrPeriod: 14 } },
      { label: '慢 21', vals: { atrPeriod: 21 } }
    ],
    macd: [
      { label: '快 8/17/9', vals: { macdFast: 8, macdSlow: 17, macdSig: 9 } },
      { label: '中 12/26/9', vals: { macdFast: 12, macdSlow: 26, macdSig: 9 } },
      { label: '慢 19/39/9', vals: { macdFast: 19, macdSlow: 39, macdSig: 9 } }
    ],
    stc: [
      { label: '快 5/12/26', vals: { stcLen: 5, stcFast: 12, stcSlow: 26 } },
      { label: '中 10/23/50', vals: { stcLen: 10, stcFast: 23, stcSlow: 50 } },
      { label: '慢 14/30/60', vals: { stcLen: 14, stcFast: 30, stcSlow: 60 } }
    ]
  };

  function presetMatches(vals, curObj) {
    var keys = Object.keys(vals);
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      if (Math.abs(Number(curObj[k]) - Number(vals[k])) > 1e-6) return false;
    }
    return true;
  }

  function renderParamPanel() {
    var box = $('ea-params-box');
    if (!box) return;
    if (!S.run) { box.innerHTML = ''; return; }
    var p = getActiveParams();
    if (!p) return;
    var fKeys = (S.caps && S.caps.fromSetKeys) ? S.caps.fromSetKeys : {};
    var hasSet = !!(S.caps && S.caps.hasSetOverrides);

    var setTag = function (k) {
      return fKeys[k] ? '<span class="ea-badge-set">來自 .set</span>' : '';
    };
    var field = function (k, label, step, min) {
      return '<label class="ea-field">' +
        '<span class="ea-field__label-row"><span class="ea-field__label">' + esc(label) + '</span>' + setTag(k) + '</span>' +
        '<input class="ea-field__input" type="number" min="' + (min || 1) + '" step="' + (step || 1) + '" data-ea-param="' + k + '" value="' + esc(p[k]) + '">' +
      '</label>';
    };
    var indPresetsHtml = function (grpKey) {
      var list = IND_PRESET_DEFS[grpKey] || [];
      return '<div class="ea-ind-presets" data-ea-preset-grp="' + grpKey + '">' +
        list.map(function (it, idx) {
          var act = presetMatches(it.vals, p);
          return '<button type="button" class="ea-mini-preset' + (act ? ' is-active' : '') +
            '" data-ea-ind-preset="' + grpKey + '" data-ea-ind-idx="' + idx + '">' + esc(it.label) + '</button>';
        }).join('') +
      '</div>';
    };

    var summaryStr = 'MA ' + p.maFast + '/' + p.maSlow + ' · BB ' + p.bbPeriod + '/' + p.bbDev.toFixed(1) +
      ' · RSI ' + p.rsiPeriod + ' · ADX ' + p.adxPeriod + ' · ATR ' + p.atrPeriod;

    box.innerHTML =
      '<details id="ea-param-panel" class="ea-param-details"' + (S.paramPanelOpen ? ' open' : '') + '>' +
        '<summary class="ea-param-summary">' +
          '<span class="ea-param-title">⚙️ 指標參數設定</span>' +
          '<span class="ea-param-pill">' + esc(S.activeParamsLabel || '標準預設') + '</span>' +
          '<span class="ea-param-brief">' + esc(summaryStr) + '</span>' +
        '</summary>' +
        '<div class="ea-param-body">' +
          '<div class="ea-preset-bar" role="group" aria-label="整套常用參數預設">' +
            '<span class="ea-ctrl-label">整套一鍵預設</span>' +
            '<button type="button" class="ea-seg-btn" data-ea-full-preset="fast">⚡ 全套快（短線）</button>' +
            '<button type="button" class="ea-seg-btn" data-ea-full-preset="mid">🎯 全套中（標準）</button>' +
            '<button type="button" class="ea-seg-btn" data-ea-full-preset="slow">🐢 全套慢（長線）</button>' +
            (hasSet ? '<button type="button" class="ea-seg-btn" data-ea-full-preset="set">📌 還原 .set</button>' : '') +
          '</div>' +
          '<div class="ea-param-row">' +
            '<div class="ea-param-group"><div class="ea-param-group__head"><span class="ea-param-group__header">均線 MA</span>' + indPresetsHtml('ma') + '</div><div class="ea-param-grid--2">' +
              field('maFast', '快線', 1, 2) + field('maSlow', '慢線', 1, 3) +
            '</div></div>' +
            '<div class="ea-param-group"><div class="ea-param-group__head"><span class="ea-param-group__header">保力加 BB</span>' + indPresetsHtml('bb') + '</div><div class="ea-param-grid--2">' +
              field('bbPeriod', '週期', 1, 2) + field('bbDev', '倍數', 0.1, 0.1) +
            '</div></div>' +
          '</div>' +
          '<div class="ea-param-row ea-param-row--3">' +
            '<div class="ea-param-group"><div class="ea-param-group__head"><span class="ea-param-group__header">RSI</span>' + indPresetsHtml('rsi') + '</div>' +
              field('rsiPeriod', '週期', 1, 2) +
            '</div>' +
            '<div class="ea-param-group"><div class="ea-param-group__head"><span class="ea-param-group__header">ADX</span>' + indPresetsHtml('adx') + '</div>' +
              field('adxPeriod', '週期', 1, 2) +
            '</div>' +
            '<div class="ea-param-group"><div class="ea-param-group__head"><span class="ea-param-group__header">ATR</span>' + indPresetsHtml('atr') + '</div>' +
              field('atrPeriod', '週期', 1, 2) +
            '</div>' +
          '</div>' +
          '<div class="ea-param-row">' +
            '<div class="ea-param-group"><div class="ea-param-group__head"><span class="ea-param-group__header">MACD</span>' + indPresetsHtml('macd') + '</div><div class="ea-param-grid--3">' +
              field('macdFast', '快', 1, 2) + field('macdSlow', '慢', 1, 3) + field('macdSig', '訊號', 1, 2) +
            '</div></div>' +
            '<div class="ea-param-group"><div class="ea-param-group__head"><span class="ea-param-group__header">STC 趨勢循環</span>' + indPresetsHtml('stc') + '</div><div class="ea-param-grid--3">' +
              field('stcLen', 'TC', 1, 2) + field('stcFast', '快', 1, 2) + field('stcSlow', '慢', 1, 3) +
            '</div></div>' +
          '</div>' +
          '<div class="ea-param-actions">' +
            '<button type="button" class="btn primary" id="ea-btn-apply-params">套用並重算（同步 K 線圖）</button>' +
            '<button type="button" class="btn" id="ea-btn-reset-set"' + (hasSet ? '' : ' disabled title="此回測 .set 未覆寫標準指標參數"') + '>還原 .set 參數</button>' +
            '<button type="button" class="btn" id="ea-btn-reset-def">還原標準預設</button>' +
          '</div>' +
        '</div>' +
      '</details>';

    var syncPresetHighlights = function () {
      var cur = {};
      box.querySelectorAll('input[data-ea-param]').forEach(function (inp) {
        cur[inp.getAttribute('data-ea-param')] = Number(inp.value);
      });
      box.querySelectorAll('button[data-ea-ind-preset]').forEach(function (btn) {
        var grp = btn.getAttribute('data-ea-ind-preset');
        var idx = Number(btn.getAttribute('data-ea-ind-idx'));
        var def = IND_PRESET_DEFS[grp] && IND_PRESET_DEFS[grp][idx];
        btn.classList.toggle('is-active', !!(def && presetMatches(def.vals, cur)));
      });
    };

    var det = $('ea-param-panel');
    if (det) {
      det.addEventListener('toggle', function () {
        S.paramPanelOpen = det.open;
      });
    }

    // 單一指標 快／中／慢 預設小按鈕：立即填入輸入框並高亮（用戶仍可手動微調再按套用）
    box.querySelectorAll('button[data-ea-ind-preset]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var grp = btn.getAttribute('data-ea-ind-preset');
        var idx = Number(btn.getAttribute('data-ea-ind-idx'));
        var def = IND_PRESET_DEFS[grp] && IND_PRESET_DEFS[grp][idx];
        if (!def) return;
        Object.keys(def.vals).forEach(function (k) {
          var inp = box.querySelector('input[data-ea-param="' + k + '"]');
          if (inp) inp.value = def.vals[k];
        });
        syncPresetHighlights();
      });
    });

    // 頂部整套一鍵預設按鈕（快／中／慢／還原 .set）
    box.querySelectorAll('button[data-ea-full-preset]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var mode = btn.getAttribute('data-ea-full-preset');
        var targetParams = null, targetLabel = '標準預設';
        if (mode === 'fast') {
          targetParams = window.TSA_OHLC.PARAM_PRESETS.fast.params;
          targetLabel = '短線快反應';
        } else if (mode === 'mid') {
          targetParams = window.TSA_OHLC.DEFAULT_IND_PARAMS;
          targetLabel = '標準預設';
        } else if (mode === 'slow') {
          targetParams = window.TSA_OHLC.PARAM_PRESETS.slow.params;
          targetLabel = '長線平緩';
        } else if (mode === 'set' && S.caps && S.caps.setParams) {
          targetParams = S.caps.setParams;
          targetLabel = '.set 同步';
        }
        if (!targetParams) return;
        S.activeParams = targetParams;
        S.activeParamsLabel = targetLabel;
        S.appliedRecId = '';
        S.notice = '';
        broadcastActiveParams();
        refreshRunAndTf(S.run, S.tf, false);
      });
    });

    box.querySelectorAll('input[data-ea-param]').forEach(function (inp) {
      inp.addEventListener('input', syncPresetHighlights);
    });

    var applyBtn = $('ea-btn-apply-params');
    if (applyBtn) {
      applyBtn.addEventListener('click', function () {
        var raw = Object.assign({}, getActiveParams());
        box.querySelectorAll('input[data-ea-param]').forEach(function (inp) {
          var k = inp.getAttribute('data-ea-param');
          var txt = String(inp.value === null || inp.value === undefined ? '' : inp.value).trim();
          raw[k] = txt === '' ? undefined : Number(txt);
        });
        var norm = window.TSA_OHLC.normalizeIndicatorParams(raw);
        S.activeParams = norm.params;
        S.activeParamsLabel = '自訂';
        S.appliedRecId = '';
        S.notice = norm.warnings.length ? ('⚠️ 參數已自動防呆校正：' + norm.warnings.join('；')) : '';
        broadcastActiveParams();
        refreshRunAndTf(S.run, S.tf, false);
      });
    }
    var resetSetBtn = $('ea-btn-reset-set');
    if (resetSetBtn) {
      resetSetBtn.addEventListener('click', function () {
        if (!S.caps || !S.caps.setParams) return;
        S.activeParams = S.caps.setParams;
        S.activeParamsLabel = '.set 同步';
        S.appliedRecId = '';
        S.notice = '';
        broadcastActiveParams();
        refreshRunAndTf(S.run, S.tf, false);
      });
    }
    var resetDefBtn = $('ea-btn-reset-def');
    if (resetDefBtn) {
      resetDefBtn.addEventListener('click', function () {
        S.activeParams = window.TSA_OHLC.DEFAULT_IND_PARAMS;
        S.activeParamsLabel = '標準預設';
        S.appliedRecId = '';
        S.notice = '';
        broadcastActiveParams();
        refreshRunAndTf(S.run, S.tf, false);
      });
    }
  }

  function renderMiningSection() {
    var box = $('ea-mining');
    if (!box) return;
    if (!S.run || !S.analysis) {
      box.innerHTML = '';
      return;
    }

    var caps = S.caps || { eaName: '—', builtInGroups: {}, setDetected: false };
    var biGroups = ALL_GROUPS.filter(function (g) { return !!caps.builtInGroups[g]; });
    var extGroups = ALL_GROUPS.filter(function (g) { return !caps.builtInGroups[g]; });

    var modeToggleHtml =
      '<div class="ea-mine-mode-bar">' +
        '<span class="ea-ctrl-label">挖掘模式</span>' +
        '<div class="ea-seg-row" role="group" aria-label="挖掘參數模式">' +
          '<button type="button" class="ea-seg-btn' + (S.mineMode === 'single' ? ' is-active' : '') + '" data-ea-mine-mode="single">單組目前參數（防過擬合預設）</button>' +
          '<button type="button" class="ea-seg-btn' + (S.mineMode === 'multi' ? ' is-active' : '') + '" data-ea-mine-mode="multi">多組參數檔位（進階對照 3 檔）</button>' +
        '</div>' +
      '</div>';

    var capBarHtml =
      '<div class="bt-ea-cap-bar">' +
        '<div class="bt-ea-cap-head"><span>🔍 EA 能力判定：<b>' + esc(caps.eaName) + '</b>' +
          (caps.setDetected ? '（已結合 .set 參數動態驗證）' : '（依 EA 家族基準表判定）') + '</span>' +
          (S.miningBusy ? '<span class="bt-mine-prog"><span class="bt-spinner"></span> ' + esc(S.miningProgress) + '</span>' :
            (S.mining ? '<span class="bt-mine-prog">已掃描 ' + S.mining.presetCount + ' 檔 × ' + esc(S.mining.tfsScanned.join('/')) + ' · 合格 ' + S.mining.totalQualified + ' 條</span>' : '')) +
        '</div>' +
        modeToggleHtml +
        '<div class="bt-ea-cap-groups">' +
          '<div class="bt-ea-cap-group"><span class="bt-ea-cap-lbl">🟢 內建可用：</span>' +
            (biGroups.length ? biGroups.map(function (g) { return '<span class="bt-ea-chip bt-ea-chip--builtin">' + esc(GROUP_LABELS[g]) + '</span>'; }).join('') : '<span class="ea-sub-val">無</span>') +
          '</div>' +
          '<div class="bt-ea-cap-group"><span class="bt-ea-cap-lbl">🟣 尚未內建（外部潛力）：</span>' +
            (extGroups.length ? extGroups.map(function (g) { return '<span class="bt-ea-chip bt-ea-chip--external">' + esc(GROUP_LABELS[g]) + '</span>'; }).join('') : '<span class="ea-sub-val">無</span>') +
          '</div>' +
        '</div>' +
      '</div>';

    if (S.miningBusy && !S.mining) {
      box.innerHTML = '<div class="bt-rec-section">' + capBarHtml +
        '<div class="status">正在跨全週期挖掘高勝率指標門檻（嚴格 Zero Lookahead ＋ 防過擬合硬門檻）…</div></div>';
      return;
    }

    var m = S.mining;
    if (!m) {
      box.innerHTML = '<div class="bt-rec-section">' + capBarHtml + '</div>';
      return;
    }

    var l1Mode = m.l1Mode;
    var unitLbl = S.layer === 'ALL' ? '籃' : '筆';

    var renderCard = function (item, isExternal) {
      var ridKey = recIdOf(item);
      var isApplied = S.appliedRecId === ridKey;
      var meta = IND_META.filter(function (x) { return x.key === item.key; })[0];
      var indLbl = meta ? meta.label : item.key;
      var formulaTitle = (window.TSA_OHLC && window.TSA_OHLC.formatIndicatorFormula && item.params)
        ? window.TSA_OHLC.formatIndicatorFormula(item.key, item.params)
        : indLbl;
      var winDeltaStr = (item.winLift >= 0 ? '+' : '') + num(item.winLift * 100, 1) + '%';
      var trapDeltaStr = (item.trapDrop >= 0 ? '−' : '+') + num(Math.abs(item.trapDrop) * 100, 1) + '%';
      var netDelta = item.newNet - item.baseNet;
      var netDeltaStr = (netDelta >= 0 ? '+' : '') + num(netDelta, 1);
      var mtNoteHtml = item.strictMultiTest
        ? '<div class="ea-mt-note">⚠️ 多重檢定防護：經短／中／長多檔掃描，已套用 m=30 貝葉斯收縮且強制通過前後半段雙區間同向檢驗。</div>'
        : '';

      return '<div class="bt-rec-card' + (isExternal ? ' bt-rec-card--external' : '') + '">' +
        '<div class="bt-rec-card__head">' +
          '<span class="bt-rec-tf-badge">' + esc(item.tf) + '</span>' +
          '<span class="bt-rec-ind">' + esc(formulaTitle) + '</span>' +
          '<span class="badge grey">' + esc(item.presetLabel || '基準') + '</span>' +
          (item.oosStable ? '<span class="badge ok">✓ 雙區間穩定</span>' : '') +
          '<code class="bt-rec-threshold">' + esc(formatRuleExpr(item)) + '</code>' +
        '</div>' +
        '<div class="bt-rec-kpis">' +
          '<div class="bt-rec-kpi"><small>' + (l1Mode ? '一槍過率' : '收尾成功率') + '</small>' +
            '<b>' + pct(item.baseWinRate) + ' → ' + pct(item.newWinRate) + ' <span class="bt-rec-delta--pos">(' + winDeltaStr + ')</span></b></div>' +
          '<div class="bt-rec-kpi"><small>' + (l1Mode ? '深套率 (4+層)' : '平均最大層數') + '</small>' +
            (l1Mode
              ? '<b>' + pct(item.baseTrapRate) + ' → ' + pct(item.newTrapRate) + ' <span class="' + (item.trapDrop > 0 ? 'bt-rec-delta--pos' : 'bt-rec-delta--warn') + '">(' + trapDeltaStr + ')</span></b>'
              : '<b>' + num(item.baseAvgMaxL, 2) + ' → ' + num(item.newAvgMaxL, 2) + '</b>') +
          '</div>' +
          '<div class="bt-rec-kpi"><small>' + (l1Mode ? '總淨利（USD）' : '該層淨利參考（須重跑驗證）') + '</small>' +
            (l1Mode
              ? '<b>' + num(item.baseNet, 1) + ' → ' + num(item.newNet, 1) + ' <span class="' + (netDelta >= 0 ? 'bt-rec-delta--pos' : 'bt-rec-delta--warn') + '">(' + netDeltaStr + ')</span></b>'
              : '<b>⚠️ 阻斷加倉影響 BE，淨利須重跑驗證</b>') +
          '</div>' +
          '<div class="bt-rec-kpi"><small>最大單籃浮虧</small>' +
            '<b>' + num(item.baseWorstMae, 1) + ' → ' + num(item.newWorstMae, 1) + '</b></div>' +
        '</div>' +
        '<div class="bt-rec-filter-bar">' +
          '<span>保留 <b>' + item.kept + '/' + item.covered + '</b> ' + unitLbl + '（' + pct(item.kept / item.covered) + '）</span>' +
          '<span class="bt-rec-delta--pos">🛡️ 擋壞單 ' + item.blockedBad + '</span>' +
          '<span class="bt-rec-delta--warn">⚠️ 誤殺好單 ' + item.killedGood + '</span>' +
          '<span>均層 ' + num(item.baseAvgMaxL, 2) + '→' + num(item.newAvgMaxL, 2) + '</span>' +
        '</div>' +
        mtNoteHtml +
        '<button type="button" class="bt-rec-cta' + (isApplied ? ' is-applied' : '') + '" ' +
          'data-rec-tf="' + esc(item.tf) + '" data-rec-key="' + esc(item.key) + '" data-rec-op="' + esc(item.op) + '" ' +
          'data-rec-v1="' + esc(item.v1) + '" data-rec-v2="' + esc(item.v2 === null ? '' : item.v2) + '" ' +
          'data-rec-ext="' + (isExternal ? '1' : '0') + '" data-rec-id="' + esc(ridKey) + '" ' +
          'data-rec-preset-label="' + esc(item.presetLabel || '') + '" data-rec-params="' + esc(JSON.stringify(item.params || {})) + '">' +
          (isApplied ? '✓ 已套用至 What-if 驗證' : '⚡ 一鍵套用到 What-if 驗證') +
        '</button>' +
      '</div>';
    };

    var zone1Html =
      '<div class="bt-rec-zone">' +
        '<h4 class="bt-rec-zone-title bt-rec-zone-title--builtin">🟢 該 EA 內建可用指標 — Top 有效提升建議（跨全週期，可直接調參落地）</h4>' +
        (m.builtInTop.length
          ? '<div class="bt-rec-grid">' + m.builtInTop.map(function (it) { return renderCard(it, false); }).join('') + '</div>'
          : '<div class="status">目前樣本中無達顯著門檻（保留 ≥ 25% 且 ≥ 15 筆、擋單 ≥ 5 筆、勝率提升 ≥ +2% 或深套降 ≥ 2%）之內建指標規則。</div>') +
      '</div>';

    var zone2Html =
      '<div class="bt-rec-zone">' +
        '<h4 class="bt-rec-zone-title bt-rec-zone-title--external">🟣 該 EA 尚未內建指標 — Top 外部潛力建議（跨全週期，研發加裝參考）</h4>' +
        (m.externalTop.length
          ? '<div class="bt-rec-grid">' + m.externalTop.map(function (it) { return renderCard(it, true); }).join('') + '</div>'
          : '<div class="status">目前樣本中無達顯著門檻之外部潛力指標規則。</div>') +
      '</div>';

    box.innerHTML = '<div class="bt-rec-section">' + capBarHtml + zone1Html + zone2Html + '</div>';
  }

  function hasOhlcEntry(sym, tf) {
    return !!(S.ohlcManifest && S.ohlcManifest.entries && S.ohlcManifest.entries[sym + '_' + tf]);
  }

  function loadOhlcManifest() {
    if (S.ohlcManifest) return Promise.resolve(S.ohlcManifest);
    if (!window.TSA_OHLC || !window.TSA_OHLC.loadManifest) return Promise.resolve(null);
    return window.TSA_OHLC.loadManifest(OHLC_BASE + 'manifest.json').then(function (m) {
      if (m) S.ohlcManifest = m;
      return m;
    });
  }

  function filterByLayer(rows, layerMode) {
    if (layerMode === 'ALL') return rows;
    if (layerMode === 'L1') return rows.filter(function (r) { return r.layer === 1; });
    if (layerMode === 'L2') return rows.filter(function (r) { return r.layer === 2; });
    if (layerMode === 'L3') return rows.filter(function (r) { return r.layer === 3; });
    if (layerMode === 'L4') return rows.filter(function (r) { return r.layer === 4; });
    if (layerMode === 'L5+') return rows.filter(function (r) { return r.layer >= 5; });
    return rows;
  }

  function rowHasRuleIndicators(r, rules) {
    if (!rules || !rules.length) return true;
    for (var i = 0; i < rules.length; i++) {
      var v = r.ind ? r.ind[rules[i].key] : null;
      if (v === null || v === undefined || !Number.isFinite(v)) return false;
    }
    return true;
  }

  function rowPassesRules(r, rules) {
    if (!rules || !rules.length) return true;
    for (var i = 0; i < rules.length; i++) {
      var rule = rules[i];
      var v = r.ind ? r.ind[rule.key] : null;
      if (v === null || v === undefined || !Number.isFinite(v)) return false;
      if (rule.op === '<=' && !(v <= rule.v1)) return false;
      if (rule.op === '>=' && !(v >= rule.v1)) return false;
      if (rule.op === 'between' && !(v >= rule.v1 && v <= rule.v2)) return false;
    }
    return true;
  }

  function isL1Mode() {
    return S.layer === 'L1' || S.layer === 'ALL';
  }

  // 在 ALL / L5+ 視角下按 basket_id 去重取每籃最小層代表，避免多層深套籃重複計數平方失真
  function dedupeByBasket(rows) {
    var map = {}, out = [];
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      var key = (r.basket_id !== null && r.basket_id !== undefined && String(r.basket_id) !== '')
        ? String(r.basket_id)
        : ('__row_' + i);
      var prev = map[key];
      if (!prev || r.layer < prev.layer) {
        map[key] = r;
      }
    }
    Object.keys(map).forEach(function (bid) { out.push(map[bid]); });
    return out;
  }

  function computeLayerStats(rows, l1Mode) {
    var workRows = (S.layer === 'ALL') ? dedupeByBasket(rows) : rows;
    var n = workRows.length;
    if (!n) {
      return { n: 0, goodCount: 0, badCount: 0, successRate: null, avgMaxLayer: null, totalNet: 0, worstMae: 0 };
    }
    var good = 0, bad = 0, sumMaxL = 0, totalNet = 0, worstMae = 0;
    var seenBasket = {};
    for (var i = 0; i < n; i++) {
      var r = workRows[i];
      sumMaxL += r.max_layer;
      if (l1Mode) {
        if (r.is_one_shot) good++;
        if (r.max_layer >= 4) bad++;
        totalNet += r.basket_net;
      } else {
        if (r.is_closing_success) good++;
        else bad++;
        totalNet += r.net_profit;
      }
      if (!seenBasket[r.basket_id]) {
        seenBasket[r.basket_id] = 1;
        var maeVal = r.basket_mae_money > 0 ? -r.basket_mae_money : r.basket_mae_money;
        if (maeVal < worstMae) worstMae = maeVal;
      }
    }
    return {
      n: n,
      goodCount: good,
      badCount: bad,
      successRate: good / n,
      avgMaxLayer: sumMaxL / n,
      totalNet: totalNet,
      worstMae: worstMae
    };
  }

  // ---------- 載入指定週期資料並計算全量入單快照（支援 paramsHash 快取） ----------
  function ensureAnalysis(rid, tf, paramsOverride) {
    var detail = window.BT_GET_RUN_DETAIL ? window.BT_GET_RUN_DETAIL(rid) : null;
    if (!detail || !detail.trades || !detail.trades.length) {
      return Promise.resolve({ emptyReason: 'no_detail' });
    }
    var sym = getRunSymbol(rid);
    if (!sym) return Promise.resolve({ emptyReason: 'no_symbol' });

    var p = window.TSA_OHLC.normalizeIndicatorParams(paramsOverride || getActiveParams()).params;
    var pHash = window.TSA_OHLC.buildParamsHash(p);
    var cacheKey = rid + '|' + tf + '|' + pHash;
    if (ANALYSIS_CACHE[cacheKey]) {
      return Promise.resolve({ analysis: ANALYSIS_CACHE[cacheKey], calcMs: 0 });
    }

    return loadOhlcManifest().then(function () {
      var hasM5 = hasOhlcEntry(sym, 'M5');
      var hasM1 = hasOhlcEntry(sym, 'M1');
      var hasD1 = window.TSA_OHLC.hasSharedD1(sym);

      if (tf === 'M1' && !hasM1) {
        return { emptyReason: 'no_m1', sym: sym };
      }
      if (tf !== 'D1' && tf !== 'M1' && !hasM5) {
        return { emptyReason: 'no_m5', sym: sym };
      }
      if (tf === 'D1' && !hasD1 && !hasM5) {
        return { emptyReason: 'no_m5', sym: sym };
      }

      var m5Entry = hasM5 ? S.ohlcManifest.entries[sym + '_M5'] : null;
      var m1Entry = hasM1 ? S.ohlcManifest.entries[sym + '_M1'] : null;
      var pM5 = m5Entry ? window.TSA_OHLC.loadSharedOHLC(OHLC_BASE + m5Entry.file) : Promise.resolve(null);
      var pM1 = (tf === 'M1' && m1Entry) ? window.TSA_OHLC.loadSharedOHLC(OHLC_BASE + m1Entry.file) : Promise.resolve(null);
      var pD1 = (tf === 'D1' && hasD1) ? window.TSA_OHLC.loadSharedD1(sym, D1_BASE) : Promise.resolve(null);

      return Promise.all([pM5, pM1, pD1]).then(function (stores) {
        var m5Store = stores[0];
        var m1Store = stores[1];
        var d1Store = stores[2];
        var tfStore = null;
        if (tf === 'M1') tfStore = m1Store;
        else if (tf === 'M5') tfStore = m5Store;
        else if (tf === 'D1') tfStore = window.TSA_OHLC.mergeD1WithM5(d1Store, m5Store);
        else tfStore = window.TSA_OHLC.resampleOHLC(m5Store, tf);

        if (!tfStore || !tfStore.n) {
          return { emptyReason: 'no_bars', sym: sym };
        }
        var t0 = performance.now();
        var analysis = window.TSA_OHLC.analyzeRunEntries({
          tfStore: tfStore,
          m5Store: m5Store,
          baskets: detail.baskets || [],
          trades: detail.trades || [],
          symbol: sym,
          tf: tf,
          params: p
        });
        var calcMs = performance.now() - t0;
        putAnalysisCache(cacheKey, analysis);
        return { analysis: analysis, calcMs: calcMs };
      });
    });
  }

  // ---------- 渲染區塊 ----------
  function renderToolbar() {
    var box = $('ea-toolbar');
    if (!box) return;
    var sym = getRunSymbol(S.run);
    var hasM1 = sym ? hasOhlcEntry(sym, 'M1') : false;

    var tfBtns = TFS.map(function (tf) {
      var disabled = (tf === 'M1' && !hasM1);
      var active = (S.tf === tf && !disabled);
      return '<button type="button" class="ea-seg-btn' + (active ? ' is-active' : '') + (disabled ? ' is-disabled' : '') +
        '" data-ea-tf="' + tf + '"' + (disabled ? ' aria-disabled="true" title="尚無 M1 庫（需從 MT5 匯入）"' : '') + '>' +
        tf + (disabled ? '（無庫）' : '') + '</button>';
    }).join('');

    var layerBtns = LAYERS.map(function (lv) {
      return '<button type="button" class="ea-seg-btn' + (S.layer === lv[0] ? ' is-active' : '') +
        '" data-ea-layer="' + lv[0] + '">' + esc(lv[1]) + '</button>';
    }).join('');

    var srcText = '待機中';
    if (S.analysis) {
      var srcTag = S.analysis.source === 'd1_file' || S.analysis.source === 'd1_merged'
        ? '📅 D1 完整暖機'
        : ('⚡ ' + S.analysis.tf + ' 共用庫');
      srcText = srcTag + ' · ' + S.analysis.bars.toLocaleString() + ' 根 · 覆蓋 ' +
        S.analysis.covered_trades + '/' + S.analysis.total_trades + ' 筆' +
        (S.calcMs > 0 ? (' · ' + S.calcMs.toFixed(1) + ' ms') : ' · 快取命中');
    }

    box.innerHTML =
      '<div class="ea-toolbar-row">' +
        '<span class="ea-ctrl-label">週期（Zero Lookahead 已收盤）</span>' +
        '<div class="ea-seg-row" role="group" aria-label="指標計算週期">' + tfBtns + '</div>' +
      '</div>' +
      '<div class="ea-toolbar-row">' +
        '<span class="ea-ctrl-label">層數視角</span>' +
        '<div class="ea-seg-row" role="group" aria-label="入單層數切換">' + layerBtns + '</div>' +
        '<span class="ea-src-pill">' + esc(srcText) + '</span>' +
      '</div>' +
      (S.notice ? '<div class="ea-inline-notice" role="status">' + esc(S.notice) + '</div>' : '');
  }

  function renderCohortSection(layerRows) {
    var box = $('ea-cohorts');
    if (!box) return;
    if (!layerRows.length) {
      box.innerHTML = '<div class="status">目前選擇嘅層數冇任何入單紀錄。</div>';
      return;
    }

    var l1Mode = isL1Mode();
    var statRows = (S.layer === 'ALL') ? dedupeByBasket(layerRows) : layerRows;
    var groups;
    if (l1Mode) {
      groups = [
        { key: 'one_shot', title: '一槍過（1 層獲利）', tone: 'good', rows: statRows.filter(function (r) { return r.l1_group === 'one_shot'; }) },
        { key: 'mild', title: '輕度補倉／單層止損（1–3 層）', tone: 'warn', rows: statRows.filter(function (r) { return r.l1_group === 'mild'; }) },
        { key: 'deep', title: '深套（4 層以上）', tone: 'bad', rows: statRows.filter(function (r) { return r.l1_group === 'deep'; }) }
      ];
    } else {
      groups = [
        { key: 'closer', title: '收尾成功（最後一層且獲利）', tone: 'good', rows: statRows.filter(function (r) { return r.l2_group === 'closer'; }) },
        { key: 'dragged', title: '繼續被拖入下一層／虧損', tone: 'bad', rows: statRows.filter(function (r) { return r.l2_group === 'dragged'; }) }
      ];
    }

    var total = statRows.length;
    var unitLabel = S.layer === 'ALL' ? '籃' : '筆';
    var cardsHtml = '<div class="ea-cohort-grid" data-mode="' + (l1Mode ? 'L1' : 'L2_PLUS') + '">' +
      groups.map(function (g) {
        var share = total ? (g.rows.length / total) : 0;
        var avgMfeP = mean(g.rows.map(function (r) { return r.mfe_pips; }));
        var avgMaeP = mean(g.rows.map(function (r) { return r.mae_pips; }));
        var avgMfeA = mean(g.rows.map(function (r) { return r.mfe_atr; }));
        var avgMaeA = mean(g.rows.map(function (r) { return r.mae_atr; }));
        var avgNet = mean(g.rows.map(function (r) { return l1Mode ? r.basket_net : r.net_profit; }));
        var avgDd = mean(g.rows.map(function (r) { return r.basket_mae_money; }));
        return '<div class="ea-cohort-card ea-tone-' + g.tone + '">' +
          '<div class="ea-cohort-head"><span class="ea-cohort-title">' + esc(g.title) + '</span>' +
          '<span class="ea-cohort-cnt">' + g.rows.length + ' ' + unitLabel + '（' + pct(share) + '）</span></div>' +
          '<div class="ea-cohort-kpis">' +
            '<div><small>MFE 均值</small><b>' + num(avgMfeP, 1) + ' pip · ' + num(avgMfeA, 2) + '×ATR</b></div>' +
            '<div><small>MAE 均值</small><b>' + num(avgMaeP, 1) + ' pip · ' + num(avgMaeA, 2) + '×ATR</b></div>' +
            '<div><small>平均淨利</small><b>' + num(avgNet, 2) + ' USD</b></div>' +
            '<div><small>均籃最大浮虧</small><b>' + num(avgDd, 2) + ' USD</b></div>' +
          '</div></div>';
      }).join('') + '</div>';

    // 各組指標均值／中位數對比表
    var statRowsHtml = IND_META.map(function (im) {
      var tds = groups.map(function (g) {
        var vals = g.rows.map(function (r) { return r.ind ? r.ind[im.key] : null; });
        var mn = mean(vals), md = median(vals);
        return '<td class="num">' + num(mn, im.nd) + ' <span class="ea-sub-val">/ ' + num(md, im.nd) + '</span></td>';
      }).join('');
      return '<tr><td>' + esc(im.label) + '</td>' + tds + '</tr>';
    }).join('');

    var indTableHtml =
      '<h4 class="ea-subhead">📊 各組開倉指標均值 ／ 中位數對比（' + esc(S.tf) + ' 已收盤 K 棒）</h4>' +
      '<div class="ea-table-wrap"><table class="t ea-table"><thead><tr><th>指標</th>' +
      groups.map(function (g) { return '<th class="num">' + esc(g.title) + '</th>'; }).join('') +
      '</tr></thead><tbody>' + statRowsHtml + '</tbody></table></div>';

    // 指標區間勝率／收尾成功率矩陣表（ALL 視角按籃去重統計）
    var bucketRowsHtml = '';
    BUCKET_DEFS.forEach(function (bd) {
      bd.bins.forEach(function (bin, idx) {
        var sub = statRows.filter(function (r) {
          var v = r.ind ? r.ind[bd.key] : null;
          return v !== null && v !== undefined && Number.isFinite(v) && bin.fn(v);
        });
        var sn = sub.length;
        var rate = sn ? (l1Mode
          ? sub.filter(function (r) { return r.is_one_shot; }).length / sn
          : sub.filter(function (r) { return r.is_closing_success; }).length / sn) : null;
        var deepRate = sn ? (sub.filter(function (r) { return r.max_layer >= 4; }).length / sn) : null;
        var avgL = mean(sub.map(function (r) { return r.max_layer; }));
        var avgN = mean(sub.map(function (r) { return l1Mode ? r.basket_net : r.net_profit; }));
        var rateCls = rate === null ? '' : (rate >= 0.65 ? ' val-pos' : (rate < 0.4 ? ' val-neg' : ''));
        var deepCls = deepRate !== null && deepRate >= 0.25 ? ' val-neg' : '';
        bucketRowsHtml += '<tr>' +
          '<td>' + (idx === 0 ? '<b>' + esc(bd.label) + '</b>' : '') + '</td>' +
          '<td>' + esc(bin.label) + '</td>' +
          '<td class="num">' + sn + '</td>' +
          '<td class="num' + rateCls + '">' + pct(rate) + '</td>' +
          (l1Mode ? '<td class="num' + deepCls + '">' + pct(deepRate) + '</td>' : '') +
          '<td class="num">' + num(avgL, 2) + '</td>' +
          '<td class="num">' + num(avgN, 2) + '</td>' +
          '</tr>';
      });
    });

    var bucketTableHtml =
      '<h4 class="ea-subhead">🎯 指標區間' + (l1Mode ? '一槍過率與深套率' : '收尾成功率') + '分佈</h4>' +
      '<div class="ea-table-wrap"><table class="t ea-table"><thead><tr><th>指標</th><th>區間</th><th class="num">筆數</th>' +
      '<th class="num">' + (l1Mode ? '一槍過率' : '收尾成功率') + '</th>' +
      (l1Mode ? '<th class="num">深套率 (4+層)</th>' : '') +
      '<th class="num">均最大層數</th><th class="num">均值淨利</th></tr></thead><tbody>' +
      bucketRowsHtml + '</tbody></table></div>';

    box.innerHTML = cardsHtml + indTableHtml + bucketTableHtml;
  }

  function renderWhatIfSection(baseRows, filteredRows, excludedNullCount) {
    var box = $('ea-whatif');
    if (!box) return;
    var l1Mode = isL1Mode();
    var base = computeLayerStats(baseRows, l1Mode);
    var after = computeLayerStats(filteredRows, l1Mode);
    var unitLbl = S.layer === 'ALL' ? '籃' : '筆';

    var keepRatio = base.n ? (after.n / base.n) : null;
    var blockedBad = Math.max(0, base.badCount - after.badCount);
    var killedGood = Math.max(0, base.goodCount - after.goodCount);
    var netDelta = after.totalNet - base.totalNet;

    var indOpts = IND_META.map(function (im) {
      return '<option value="' + im.key + '">' + esc(im.label) + '</option>';
    }).join('');

    var caveatParts = [];
    if (excludedNullCount > 0) {
      caveatParts.push('已排除無指標數據 ' + excludedNullCount + ' ' + unitLbl + '（原始與過濾組採同一有效母體，避免無數據假攔截）');
    }
    if (!l1Mode) {
      caveatParts.push('L2+ 過濾僅供該層條件收尾率診斷，實際籃總淨利與回撤須以 MT5 重跑為準');
    } else if (S.layer === 'ALL') {
      caveatParts.push('全部層數視角按籃去重，套用條件時以每籃 L1 頭單連帶篩選整組馬丁籃');
    }
    var caveatHtml = caveatParts.length ? '<p class="note">ℹ️ ' + esc(caveatParts.join('；')) + '。</p>' : '';

    var chipsHtml = S.rules.length
      ? '<div class="ea-rule-chips">' + S.rules.map(function (r, idx) {
          var meta = IND_META.filter(function (m) { return m.key === r.key; })[0];
          var lbl = meta ? meta.label : r.key;
          var desc = r.op === 'between' ? (lbl + ' 介於 ' + r.v1 + ' ~ ' + r.v2) : (lbl + ' ' + r.op + ' ' + r.v1);
          var extTag = r.external ? ' <span class="bt-ext-mini">🟣 外部模擬</span>' : '';
          return '<span class="ea-rule-chip">' + esc(desc) + extTag +
            ' <button type="button" class="ea-chip-rm" data-ea-rm="' + idx + '" aria-label="移除條件">✕</button></span>';
        }).join('') + '</div>'
      : '<p class="note">尚未加入過濾條件（目前顯示原始全量數據）。可加入一至多個條件即時模擬「濾網擋掉幾多壞單、誤殺幾多好單」。</p>';

    box.innerHTML =
      '<div class="ea-whatif-card">' +
        '<div class="ea-whatif-head"><h4>🧪 即時指標條件過濾模擬（What-if Filter）</h4>' +
          '<button type="button" class="btn-mini" id="ea-rule-clear"' + (S.rules.length ? '' : ' disabled') + '>↺ 清除全部條件</button>' +
        '</div>' +
        '<div class="ea-rule-form">' +
          '<select id="ea-rule-ind" aria-label="選擇指標">' + indOpts + '</select>' +
          '<select id="ea-rule-op" aria-label="選擇比較運算子">' +
            '<option value="<=">&lt;=</option>' +
            '<option value=">=">&gt;=</option>' +
            '<option value="between">介於</option>' +
          '</select>' +
          '<input id="ea-rule-v1" type="number" step="any" placeholder="門檻值（如 30）" aria-label="門檻下限或數值">' +
          '<input id="ea-rule-v2" type="number" step="any" placeholder="上限值" aria-label="門檻上限" style="display:none">' +
          '<button type="button" class="btn primary" id="ea-rule-add">＋ 新增條件</button>' +
        '</div>' +
        chipsHtml + caveatHtml +
        '<div class="ea-sim-metrics">' +
          '<div class="ea-sim-box"><small>保留' + unitLbl + '數</small><b>' + after.n + ' / ' + base.n + '</b><span>' + pct(keepRatio) + '</span></div>' +
          '<div class="ea-sim-box ea-tone-good"><small>擋掉壞單（' + (l1Mode ? '深套4+層' : '被拖入') + '）</small><b>' + blockedBad + ' ' + unitLbl + '</b><span>原 ' + base.badCount + ' → ' + after.badCount + '</span></div>' +
          '<div class="ea-sim-box ea-tone-warn"><small>誤殺好單（' + (l1Mode ? '一槍過' : '收尾成功') + '）</small><b>' + killedGood + ' ' + unitLbl + '</b><span>原 ' + base.goodCount + ' → ' + after.goodCount + '</span></div>' +
          '<div class="ea-sim-box"><small>' + (l1Mode ? '一槍過率' : '收尾成功率') + '</small><b>' + pct(base.successRate) + ' → ' + pct(after.successRate) + '</b></div>' +
          '<div class="ea-sim-box"><small>平均最大層數</small><b>' + num(base.avgMaxLayer, 2) + ' → ' + num(after.avgMaxLayer, 2) + '</b></div>' +
          '<div class="ea-sim-box"><small>最大單籃浮虧</small><b>' + num(base.worstMae, 1) + ' → ' + num(after.worstMae, 1) + '</b></div>' +
          '<div class="ea-sim-box ea-metric-hero' + (netDelta > 0 ? ' ea-tone-good' : (netDelta < 0 ? ' ea-tone-bad' : '')) + '"><small>總淨利對比（USD）</small><b>' + num(base.totalNet, 2) + ' → ' + num(after.totalNet, 2) + '</b><span>變化 ' + (netDelta >= 0 ? '+' : '') + num(netDelta, 2) + '</span></div>' +
        '</div>' +
      '</div>';

    var opSel = $('ea-rule-op'), v2Inp = $('ea-rule-v2');
    if (opSel && v2Inp) {
      opSel.addEventListener('change', function () {
        v2Inp.style.display = this.value === 'between' ? '' : 'none';
      });
    }
    var addBtn = $('ea-rule-add');
    if (addBtn) {
      addBtn.addEventListener('click', function () {
        var key = $('ea-rule-ind').value;
        var op = $('ea-rule-op').value;
        var v1 = parseFloat($('ea-rule-v1').value);
        var v2 = parseFloat($('ea-rule-v2').value);
        if (!Number.isFinite(v1)) {
          S.notice = '請輸入有效嘅數值門檻。';
          renderToolbar();
          return;
        }
        if (op === 'between') {
          if (!Number.isFinite(v2)) {
            S.notice = '「介於」條件需要同時輸入下限同上限。';
            renderToolbar();
            return;
          }
          if (v1 > v2) { var tmp = v1; v1 = v2; v2 = tmp; }
        }
        S.notice = '';
        S.rules.push({ key: key, op: op, v1: v1, v2: op === 'between' ? v2 : null });
        S.shown = PAGE_SIZE;
        renderAllViews();
      });
    }
    var clrBtn = $('ea-rule-clear');
    if (clrBtn) {
      clrBtn.addEventListener('click', function () {
        S.rules = [];
        S.appliedRecId = '';
        S.shown = PAGE_SIZE;
        renderAllViews();
      });
    }
    box.querySelectorAll('.ea-chip-rm').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var idx = Number(btn.getAttribute('data-ea-rm'));
        if (!isNaN(idx)) {
          S.rules.splice(idx, 1);
          if (!S.rules.length) S.appliedRecId = '';
          S.shown = PAGE_SIZE;
          renderAllViews();
        }
      });
    });
  }

  var SNAP_COLS = [
    ['order_no', '單號', 'num'],
    ['basket_id', '籃號', ''],
    ['layer', '層數', 'num'],
    ['direction', '方向', ''],
    ['open_time', '開倉時間', ''],
    ['_outcome', '診斷結果', ''],
    ['net_profit', '淨利', 'num'],
    ['mfe_pips', 'MFE (pip/ATR)', 'num'],
    ['mae_pips', 'MAE (pip/ATR)', 'num'],
    ['adx', 'ADX', 'num'],
    ['rsi', 'RSI', 'num'],
    ['stc_k', 'STC %K', 'num'],
    ['bb_pct_b', 'BB %B', 'num'],
    ['macd_hist', 'MACD Hist', 'num'],
    ['atr_pips', 'ATR pip', 'num'],
    ['ma_bias_pct', 'MA乖離%', 'num']
  ];

  function sortVal(r, k) {
    if (k === '_outcome') return r.max_layer;
    if (r.ind && Object.prototype.hasOwnProperty.call(r.ind, k)) return r.ind[k];
    return r[k];
  }

  function renderSnapshotTable(filteredRows) {
    var box = $('ea-table-box');
    if (!box) return;
    if (!filteredRows.length) {
      box.innerHTML = '<div class="status">目前條件下冇符合嘅入單快照。</div>';
      return;
    }

    var sorted = filteredRows.slice().sort(function (a, b) {
      var x = sortVal(a, S.sortKey), y = sortVal(b, S.sortKey);
      if (typeof x === 'string' || typeof y === 'string') {
        var sx = String(x || ''), sy = String(y || '');
        return sx < sy ? -S.sortDir : sx > sy ? S.sortDir : 0;
      }
      var nx = (x === null || x === undefined || isNaN(x)) ? -Infinity : Number(x);
      var ny = (y === null || y === undefined || isNaN(y)) ? -Infinity : Number(y);
      return (nx - ny) * S.sortDir;
    });

    var part = sorted.slice(0, S.shown);
    var l1Mode = isL1Mode();

    var thead = '<tr>' + SNAP_COLS.map(function (c) {
      var isCur = S.sortKey === c[0];
      return '<th class="' + c[2] + '" data-ea-sort="' + c[0] + '">' + esc(c[1]) +
        (isCur ? (S.sortDir > 0 ? ' ▲' : ' ▼') : '') + '</th>';
    }).join('') + '</tr>';

    var tbody = part.map(function (r) {
      var bShort = String(r.basket_id || '').replace(/^.*:/, '#');
      var outcomeHtml;
      if (l1Mode) {
        if (r.l1_group === 'one_shot') outcomeHtml = '<span class="badge ok">一槍過</span>';
        else if (r.max_layer === 1) outcomeHtml = '<span class="badge warn">單層止損</span>';
        else if (r.l1_group === 'mild') outcomeHtml = '<span class="badge warn">補倉 ' + r.max_layer + '層</span>';
        else outcomeHtml = '<span class="badge bad">深套 ' + r.max_layer + '層</span>';
      } else {
        outcomeHtml = r.is_closing_success
          ? '<span class="badge ok">收尾成功</span>'
          : '<span class="badge bad">被拖入 (' + r.max_layer + '層)</span>';
      }
      var ind = r.ind || {};
      var netCls = r.net_profit > 0 ? ' val-pos' : (r.net_profit < 0 ? ' val-neg' : '');
      return '<tr class="click" data-ea-basket="' + esc(r.basket_id) + '" title="點擊切換到 K 線圖表覆盤並定位此籃子">' +
        '<td class="num">' + esc(r.order_no) + '</td>' +
        '<td>' + esc(bShort) + '</td>' +
        '<td class="num">L' + r.layer + '/' + r.max_layer + '</td>' +
        '<td>' + esc(r.direction) + '</td>' +
        '<td>' + esc(r.open_time) + '</td>' +
        '<td>' + outcomeHtml + '</td>' +
        '<td class="num' + netCls + '">' + num(r.net_profit, 2) + '</td>' +
        '<td class="num">' + num(r.mfe_pips, 1) + ' <span class="ea-sub-val">(' + num(r.mfe_atr, 1) + '×)</span></td>' +
        '<td class="num">' + num(r.mae_pips, 1) + ' <span class="ea-sub-val">(' + num(r.mae_atr, 1) + '×)</span></td>' +
        '<td class="num">' + num(ind.adx, 1) + '</td>' +
        '<td class="num">' + num(ind.rsi, 1) + '</td>' +
        '<td class="num">' + num(ind.stc_k, 1) + '</td>' +
        '<td class="num">' + num(ind.bb_pct_b, 2) + '</td>' +
        '<td class="num">' + num(ind.macd_hist, 5) + '</td>' +
        '<td class="num">' + num(ind.atr_pips, 1) + '</td>' +
        '<td class="num">' + num(ind.ma_bias_pct, 3) + '</td>' +
        '</tr>';
    }).join('');

    var moreHtml = sorted.length > S.shown
      ? '<button type="button" class="btn more" id="ea-load-more">載入更多（仲有 ' + (sorted.length - S.shown) + ' 筆）</button>'
      : '';

    box.innerHTML =
      '<h4 class="ea-subhead">📋 全量入單指標快照表（符合 ' + sorted.length + ' 筆；點擊任一行直達 K 線覆盤）</h4>' +
      '<div class="ea-table-wrap"><table class="t ea-table" id="ea-snap-table"><thead>' + thead + '</thead><tbody>' + tbody + '</tbody></table></div>' +
      moreHtml;

    var tbl = $('ea-snap-table');
    if (tbl) {
      tbl.tHead.addEventListener('click', function (e) {
        var th = e.target.closest('th[data-ea-sort]');
        if (!th) return;
        var k = th.getAttribute('data-ea-sort');
        if (S.sortKey === k) S.sortDir = -S.sortDir;
        else { S.sortKey = k; S.sortDir = (k === 'order_no' || k === 'open_time' || k === 'basket_id') ? 1 : -1; }
        renderSnapshotTable(filteredRows);
      });
      tbl.tBodies[0].addEventListener('click', function (e) {
        var tr = e.target.closest('tr[data-ea-basket]');
        if (!tr) return;
        var bid = tr.getAttribute('data-ea-basket');
        if (bid && window.BT_OPEN_BASKET_CHART) {
          window.BT_OPEN_BASKET_CHART(bid);
        }
      });
    }
    var moreBtn = $('ea-load-more');
    if (moreBtn) {
      moreBtn.addEventListener('click', function () {
        S.shown += PAGE_SIZE;
        renderSnapshotTable(filteredRows);
      });
    }
  }

  function renderAllViews() {
    renderToolbar();
    renderParamPanel();
    if (!S.analysis) return;
    var layerRows = filterByLayer(S.analysis.rows, S.layer);
    var baseRows, filteredRows, excludedNull = 0;
    if (S.rules.length) {
      if (S.layer === 'ALL') {
        // ALL 視角按每籃 L1 頭單條件連帶篩選整籃，避免 L1 被擋卻保留 L2/L3
        var basketReps = dedupeByBasket(layerRows);
        var validReps = basketReps.filter(function (r) { return rowHasRuleIndicators(r, S.rules); });
        excludedNull = basketReps.length - validReps.length;
        var keptBasketIds = {};
        validReps.forEach(function (r) {
          if (rowPassesRules(r, S.rules)) keptBasketIds[r.basket_id] = 1;
        });
        baseRows = validReps;
        filteredRows = layerRows.filter(function (r) { return !!keptBasketIds[r.basket_id]; });
      } else {
        baseRows = layerRows.filter(function (r) { return rowHasRuleIndicators(r, S.rules); });
        excludedNull = layerRows.length - baseRows.length;
        filteredRows = baseRows.filter(function (r) { return rowPassesRules(r, S.rules); });
      }
    } else {
      baseRows = layerRows;
      filteredRows = layerRows;
    }
    renderMiningSection();
    renderCohortSection(layerRows);
    renderWhatIfSection(baseRows, filteredRows, excludedNull);
    renderSnapshotTable(filteredRows);
  }

  function refreshRunAndTf(rid, tf, syncSetOnInit) {
    S.run = rid;
    S.tf = tf;
    var mySeq = ++reqSeq;
    var statusEl = $('ea-status');
    if (statusEl) {
      statusEl.style.display = '';
      statusEl.className = 'status';
      statusEl.textContent = '正在載入共用 K 線並批次計算全量入單 ' + tf + ' 指標…';
    }
    renderToolbar();

    var capReady = syncSetOnInit
      ? detectEaCapabilities(rid).then(function (caps) {
          if (mySeq !== reqSeq) return;
          S.caps = caps;
          S.activeParams = caps.setParams || window.TSA_OHLC.DEFAULT_IND_PARAMS;
          S.activeParamsLabel = caps.hasSetOverrides ? '.set 同步' : '標準預設';
          broadcastActiveParams();
        })
      : Promise.resolve();

    return capReady.then(function () {
      if (mySeq !== reqSeq) return;
      return ensureAnalysis(rid, tf);
    }).then(function (res) {
      if (mySeq !== reqSeq || !res) return;
      if (res.emptyReason) {
        S.analysis = null;
        S.mining = null;
        if ($('ea-mining')) $('ea-mining').innerHTML = '';
        if ($('ea-cohorts')) $('ea-cohorts').innerHTML = '';
        if ($('ea-whatif')) $('ea-whatif').innerHTML = '';
        if ($('ea-table-box')) $('ea-table-box').innerHTML = '';
        if (statusEl) {
          statusEl.style.display = '';
          statusEl.className = 'status';
          if (res.emptyReason === 'no_detail') {
            statusEl.textContent = '呢個回測冇常駐逐筆明細，暫時未能執行全量入單指標診斷（請揀附有明細嘅觀察名單回測）。';
          } else if (res.emptyReason === 'no_m1') {
            statusEl.textContent = '品種 ' + (res.sym || '') + ' 尚無 M1 共用 K 線庫（需從 MT5 匯入），請切換 M5–D1 週期檢視。';
          } else {
            statusEl.textContent = '品種 ' + (res.sym || '') + ' 暫時未收錄喺共用 M5 K 線庫，未能即時計算入單指標。';
          }
        }
        renderToolbar();
        return;
      }
      S.analysis = res.analysis;
      S.calcMs = res.calcMs || 0;
      if (statusEl) statusEl.style.display = 'none';
      renderAllViews();
      runMultiTfMining(rid, S.layer);
    }).catch(function (err) {
      if (mySeq !== reqSeq) return;
      if (statusEl) {
        statusEl.style.display = '';
        statusEl.className = 'status err';
        statusEl.textContent = '入單指標診斷計算失敗：' + err.message;
      }
    });
  }

  function mount() {
    var host = $('analytics-body');
    if (!host || window.BT_ENTRY_ANALYTICS_MOUNTED) return;
    window.BT_ENTRY_ANALYTICS_MOUNTED = true;
    host.className = 'ea-root';
    host.innerHTML =
      '<div id="ea-toolbar" class="ea-toolbar"></div>' +
      '<div id="ea-params-box" class="ea-section"></div>' +
      '<div id="ea-status" class="status" role="status">未揀回測。</div>' +
      '<div id="ea-mining" class="ea-section"></div>' +
      '<div id="ea-cohorts" class="ea-section"></div>' +
      '<div id="ea-whatif" class="ea-section"></div>' +
      '<div id="ea-table-box" class="ea-section"></div>';

    host.addEventListener('click', function (e) {
      var modeBtn = e.target.closest('button[data-ea-mine-mode]');
      if (modeBtn) {
        var mm = modeBtn.getAttribute('data-ea-mine-mode');
        if (mm && mm !== S.mineMode) {
          S.mineMode = mm;
          S.mining = null;
          renderMiningSection();
          if (S.run && S.analysis) runMultiTfMining(S.run, S.layer);
        }
        return;
      }
      var recBtn = e.target.closest('button.bt-rec-cta[data-rec-tf]');
      if (recBtn) {
        var rTf = recBtn.getAttribute('data-rec-tf');
        var rKey = recBtn.getAttribute('data-rec-key');
        var rOp = recBtn.getAttribute('data-rec-op');
        var rV1 = parseFloat(recBtn.getAttribute('data-rec-v1'));
        var rV2Raw = recBtn.getAttribute('data-rec-v2');
        var rV2 = rV2Raw !== '' ? parseFloat(rV2Raw) : null;
        var rExt = recBtn.getAttribute('data-rec-ext') === '1';
        var rId = recBtn.getAttribute('data-rec-id') || '';
        var rPresetLabel = recBtn.getAttribute('data-rec-preset-label') || '推薦配方';
        var rParamsRaw = recBtn.getAttribute('data-rec-params');
        var paramsChanged = false;
        if (rParamsRaw) {
          try {
            var parsedP = JSON.parse(rParamsRaw);
            var normP = window.TSA_OHLC.normalizeIndicatorParams(parsedP).params;
            if (window.TSA_OHLC.buildParamsHash(normP) !== window.TSA_OHLC.buildParamsHash(getActiveParams())) {
              paramsChanged = true;
            }
            S.activeParams = normP;
            S.activeParamsLabel = rPresetLabel;
            broadcastActiveParams();
          } catch (err) {}
        }

        S.appliedRecId = rId;
        S.rules = [{ key: rKey, op: rOp, v1: rV1, v2: rOp === 'between' ? rV2 : null, external: rExt }];
        S.shown = PAGE_SIZE;

        var scrollToWhatIf = function () {
          var wi = $('ea-whatif');
          if (wi && wi.scrollIntoView) wi.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        };
        if ((rTf && rTf !== S.tf && S.run) || (paramsChanged && S.run)) {
          refreshRunAndTf(S.run, rTf || S.tf, false).then(scrollToWhatIf);
        } else {
          renderAllViews();
          scrollToWhatIf();
        }
        return;
      }
      var tfBtn = e.target.closest('button[data-ea-tf]');
      if (tfBtn) {
        var tf = tfBtn.getAttribute('data-ea-tf');
        if (tfBtn.classList.contains('is-disabled')) {
          S.notice = '尚無 M1 庫（需從 MT5 匯入），目前可使用 M5 / M15 / M30 / H1 / H4 / D1 週期進行零未來函數診斷。';
          renderToolbar();
          return;
        }
        if (tf && tf !== S.tf && S.run) {
          S.shown = PAGE_SIZE;
          refreshRunAndTf(S.run, tf);
        }
        return;
      }
      var lvBtn = e.target.closest('button[data-ea-layer]');
      if (lvBtn) {
        var lv = lvBtn.getAttribute('data-ea-layer');
        if (lv && lv !== S.layer) {
          S.layer = lv;
          S.appliedRecId = '';
          S.shown = PAGE_SIZE;
          var activeHash = window.TSA_OHLC.buildParamsHash(getActiveParams());
          S.mining = MINING_CACHE[S.run + '|' + lv + '|' + S.mineMode + '|' + activeHash] || null;
          renderAllViews();
          if (S.run && S.analysis) runMultiTfMining(S.run, lv);
        }
      }
    });
  }

  window.BT_ENTRY_ANALYTICS = {
    onRun: function (rid) {
      mount();
      if (!rid) return;
      var switchedRun = S.run !== rid;
      if (switchedRun) {
        S.shown = PAGE_SIZE;
        S.notice = '';
        S.appliedRecId = '';
        S.mining = null;
        S.caps = null;
        S.activeParams = null;
        S.activeParamsLabel = '標準預設';
        if (S.tf === 'M1') S.tf = 'M5';
      }
      return refreshRunAndTf(rid, S.tf, switchedRun || !S.activeParams);
    },
    getState: function () { return S; }
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
