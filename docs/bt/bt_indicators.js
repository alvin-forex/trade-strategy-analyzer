/* ============================================================
   TSA 方案 A：共用純數字 K 線解壓、多週期聚合與前端即時指標運算引擎（Zero Dependencies）
   - 解壓 scripts/export_shared_ohlc.py 產出之 Delta-Encoded Columnar .json.gz
   - 使用瀏覽器原生 DecompressionStream('gzip')（零外部函式庫）
   - 支援 In-Flight Promise 去重與 LRU 記憶體上限
   - 支援 7 大週期（M1/M5/M15/M30/H1/H4/D1）無損聚合、D1 完整暖機雙源拼接、
     嚴格零未來函數（Zero Lookahead）已收盤 K 棒索引對齊、MFE/MAE 實算，
     以及全量入單 8 大指標（SMA20/50、BB、RSI、MACD、ADX/+DI/-DI、ATR、STC）批次診斷
   ============================================================ */
(function (global) {
  'use strict';

  var MAX_OHLC_CACHE = 6;
  var MAX_SERIES_CACHE = 8;
  var OHLC_CACHE = {};         // url -> decoded store
  var OHLC_ORDER = [];         // LRU order (oldest first)
  var INFLIGHT = {};           // url -> Promise
  var MANIFEST_CACHE = {};     // url -> manifest object
  var MANIFEST_INFLIGHT = {};
  var D1_CACHE = {};           // sym -> d1 store
  var D1_INFLIGHT = {};
  var SERIES_CACHE = {};       // key -> full indicator series
  var SERIES_ORDER = [];

  var DEFAULT_IND_PARAMS = Object.freeze({
    maFast: 20,
    maSlow: 50,
    bbPeriod: 20,
    bbDev: 2.0,
    rsiPeriod: 14,
    macdFast: 12,
    macdSlow: 26,
    macdSig: 9,
    adxPeriod: 14,
    atrPeriod: 14,
    stcLen: 10,
    stcFast: 23,
    stcSlow: 50,
    stcSig: 3
  });

  var PARAM_PRESETS = Object.freeze({
    fast: Object.freeze({
      id: 'fast', label: '短線快反應',
      params: Object.freeze({
        maFast: 9, maSlow: 21, bbPeriod: 14, bbDev: 2.0, rsiPeriod: 7,
        macdFast: 8, macdSlow: 17, macdSig: 9, adxPeriod: 7, atrPeriod: 7,
        stcLen: 5, stcFast: 12, stcSlow: 26, stcSig: 3
      })
    }),
    slow: Object.freeze({
      id: 'slow', label: '長線平緩',
      params: Object.freeze({
        maFast: 50, maSlow: 200, bbPeriod: 50, bbDev: 2.5, rsiPeriod: 21,
        macdFast: 19, macdSlow: 39, macdSig: 9, adxPeriod: 21, atrPeriod: 21,
        stcLen: 14, stcFast: 30, stcSlow: 60, stcSig: 3
      })
    })
  });

  function clampInt(val, fallback, min, max) {
    var n = Number(val);
    if (!Number.isFinite(n)) return fallback;
    var r = Math.round(n);
    if (r < min) return min;
    if (r > max) return max;
    return r;
  }

  function clampFloat2(val, fallback, min, max) {
    var n = Number(val);
    if (!Number.isFinite(n)) return fallback;
    var c = Math.min(max, Math.max(min, n));
    return Math.round(c * 100) / 100;
  }

  function normalizeIndicatorParams(raw) {
    var src = (raw && typeof raw === 'object') ? raw : {};
    var D = DEFAULT_IND_PARAMS;
    var warnings = [];

    var maFast = clampInt(src.maFast, D.maFast, 2, 499);
    var maSlow = clampInt(src.maSlow, D.maSlow, 3, 500);
    if (maFast >= maSlow) {
      maSlow = Math.min(500, maFast + 1);
      if (maFast >= maSlow) maFast = maSlow - 1;
      warnings.push('MA 快線須小於慢線，已自動調整為 ' + maFast + '/' + maSlow);
    }

    var bbPeriod = clampInt(src.bbPeriod, D.bbPeriod, 2, 500);
    var bbDev = clampFloat2(src.bbDev, D.bbDev, 0.1, 10.0);
    var rsiPeriod = clampInt(src.rsiPeriod, D.rsiPeriod, 2, 500);

    var macdFast = clampInt(src.macdFast, D.macdFast, 2, 499);
    var macdSlow = clampInt(src.macdSlow, D.macdSlow, 3, 500);
    if (macdFast >= macdSlow) {
      macdSlow = Math.min(500, macdFast + 1);
      if (macdFast >= macdSlow) macdFast = macdSlow - 1;
      warnings.push('MACD 快線須小於慢線，已自動調整為 ' + macdFast + '/' + macdSlow);
    }
    var macdSig = clampInt(src.macdSig, D.macdSig, 2, 200);

    var adxPeriod = clampInt(src.adxPeriod, D.adxPeriod, 2, 500);
    var atrPeriod = clampInt(src.atrPeriod, D.atrPeriod, 2, 500);

    var stcLen = clampInt(src.stcLen, D.stcLen, 2, 200);
    var stcFast = clampInt(src.stcFast, D.stcFast, 2, 499);
    var stcSlow = clampInt(src.stcSlow, D.stcSlow, 3, 500);
    if (stcFast >= stcSlow) {
      stcSlow = Math.min(500, stcFast + 1);
      if (stcFast >= stcSlow) stcFast = stcSlow - 1;
      warnings.push('STC 快線須小於慢線，已自動調整為 ' + stcFast + '/' + stcSlow);
    }
    var stcSig = clampInt(src.stcSig, D.stcSig, 1, 50);

    return {
      params: Object.freeze({
        maFast: maFast, maSlow: maSlow,
        bbPeriod: bbPeriod, bbDev: bbDev,
        rsiPeriod: rsiPeriod,
        macdFast: macdFast, macdSlow: macdSlow, macdSig: macdSig,
        adxPeriod: adxPeriod, atrPeriod: atrPeriod,
        stcLen: stcLen, stcFast: stcFast, stcSlow: stcSlow, stcSig: stcSig
      }),
      warnings: warnings
    };
  }

  function buildParamsHash(raw) {
    var p = normalizeIndicatorParams(raw).params;
    return [
      p.maFast, p.maSlow, p.bbPeriod, p.bbDev.toFixed(2), p.rsiPeriod,
      p.macdFast, p.macdSlow, p.macdSig, p.adxPeriod, p.atrPeriod,
      p.stcLen, p.stcFast, p.stcSlow, p.stcSig
    ].join(',');
  }

  function extractParamsFromSet(setObj, eaName) {
    var base = Object.assign({}, DEFAULT_IND_PARAMS);
    var fromSetKeys = {};
    if (!setObj || !setObj.groups) {
      return { params: DEFAULT_IND_PARAMS, fromSetKeys: fromSetKeys, hasSetOverrides: false };
    }
    var flat = {};
    Object.keys(setObj.groups).forEach(function (grp) {
      var obj = setObj.groups[grp] || {};
      Object.keys(obj).forEach(function (k) {
        flat[k.toLowerCase()] = obj[k];
      });
    });
    var eaLow = String(eaName || '').toLowerCase();
    var isDW = eaLow.indexOf('dragon') >= 0;

    var pickNum = function (keys) {
      for (var i = 0; i < keys.length; i++) {
        var v = flat[keys[i]];
        if (v !== undefined && v !== null && v !== '') {
          var n = Number(v);
          if (Number.isFinite(n) && n > 0) return n;
        }
      }
      return null;
    };

    var atrP = pickNum(['atrperiod', 'atr_period']);
    if (atrP !== null) { base.atrPeriod = atrP; fromSetKeys.atrPeriod = true; }

    var bbP = pickNum(['effbb_period', 'bandperiod', 'bb_period']);
    if (bbP !== null) { base.bbPeriod = bbP; fromSetKeys.bbPeriod = true; }
    var bbD = pickNum(['effbb_deviation', 'banddeviation', 'bb_dev']);
    if (bbD !== null) { base.bbDev = bbD; fromSetKeys.bbDev = true; }

    var rsiP = pickNum(['effrsi_period', 'rsiperiod', 'rsi_period']);
    if (rsiP !== null) { base.rsiPeriod = rsiP; fromSetKeys.rsiPeriod = true; }

    var adxP = pickNum(['adxperiod', 'adx_period']);
    if (adxP !== null) { base.adxPeriod = adxP; fromSetKeys.adxPeriod = true; }

    var mFast = pickNum(['effmacd_fast', 'macd_fast']);
    var mSlow = pickNum(['effmacd_slow', 'macd_slow']);
    var mSig = pickNum(['effmacd_signal', 'macd_signal']);
    if (mFast !== null) { base.macdFast = mFast; fromSetKeys.macdFast = true; }
    if (mSlow !== null) { base.macdSlow = mSlow; fromSetKeys.macdSlow = true; }
    if (mSig !== null) { base.macdSig = mSig; fromSetKeys.macdSig = true; }

    if (!isDW) {
      var maPairs = [
        ['fastma_period', 'slowma_period'],
        ['basicmaline6_period', 'basicmaline345_period'],
        ['ma_topreturnperiod1', 'ma_topreturnperiod2']
      ];
      for (var mp = 0; mp < maPairs.length; mp++) {
        var fMa = pickNum([maPairs[mp][0]]);
        var sMa = pickNum([maPairs[mp][1]]);
        if (fMa !== null && sMa !== null && fMa < sMa) {
          base.maFast = fMa; fromSetKeys.maFast = true;
          base.maSlow = sMa; fromSetKeys.maSlow = true;
          break;
        }
      }
    }

    var norm = normalizeIndicatorParams(base);
    return {
      params: norm.params,
      fromSetKeys: fromSetKeys,
      hasSetOverrides: Object.keys(fromSetKeys).length > 0
    };
  }

  function formatIndicatorFormula(indKey, rawParams) {
    var p = normalizeIndicatorParams(rawParams).params;
    if (indKey === 'ma_bias_pct') return 'MA(' + p.maFast + '/' + p.maSlow + ')';
    if (indKey === 'bb_pct_b') return 'BB(' + p.bbPeriod + ', ' + p.bbDev.toFixed(1) + ')';
    if (indKey === 'rsi') return 'RSI(' + p.rsiPeriod + ')';
    if (indKey === 'macd_hist') return 'MACD(' + p.macdFast + ',' + p.macdSlow + ',' + p.macdSig + ')';
    if (indKey === 'adx') return 'ADX(' + p.adxPeriod + ')';
    if (indKey === 'atr_pips') return 'ATR(' + p.atrPeriod + ')';
    if (indKey === 'stc_k') return 'STC %K(' + p.stcLen + ',' + p.stcFast + ',' + p.stcSlow + ')';
    if (indKey === 'stc_d') return 'STC %D(' + p.stcLen + ',' + p.stcFast + ',' + p.stcSlow + ')';
    return indKey;
  }

  // docs/data/<SYM>_D1.json 已確認白名單（零 404 閘門）
  var D1_AVAILABLE = {
    AUDCAD: 1, AUDCHF: 1, AUDJPY: 1, AUDNZD: 1, AUDUSD: 1, BTCUSD: 1,
    CADCHF: 1, CADJPY: 1, CHFJPY: 1, EURAUD: 1, EURCAD: 1, EURCHF: 1,
    EURGBP: 1, EURJPY: 1, EURNZD: 1, EURUSD: 1, GBPAUD: 1, GBPCAD: 1,
    GBPCHF: 1, GBPJPY: 1, GBPNZD: 1, GBPUSD: 1, NZDCAD: 1, NZDCHF: 1,
    NZDJPY: 1, NZDUSD: 1, USDCAD: 1, USDCHF: 1, USDJPY: 1,
    XAGUSD: 1, XAUAUD: 1, XAUEUR: 1, XAUJPY: 1, XAUUSD: 1
  };

  function touchLru(url) {
    var idx = OHLC_ORDER.indexOf(url);
    if (idx >= 0) OHLC_ORDER.splice(idx, 1);
    OHLC_ORDER.push(url);
    while (OHLC_ORDER.length > MAX_OHLC_CACHE) {
      var evict = OHLC_ORDER.shift();
      delete OHLC_CACHE[evict];
    }
  }

  function touchSeriesLru(key) {
    var idx = SERIES_ORDER.indexOf(key);
    if (idx >= 0) SERIES_ORDER.splice(idx, 1);
    SERIES_ORDER.push(key);
    while (SERIES_ORDER.length > MAX_SERIES_CACHE) {
      var evict = SERIES_ORDER.shift();
      delete SERIES_CACHE[evict];
    }
  }

  function normalizeSymbol(raw) {
    if (!raw) return '';
    var s = String(raw).trim().toUpperCase();
    // 剝離常見經紀商後綴（如 .r, .pro, .raw, .ecn, #, +, _SB, m）
    s = s.replace(/[.#+_-].*$/, '');
    if (s.length === 7 && s.charAt(6) === 'M') s = s.slice(0, 6);
    return s;
  }

  function parseTfMin(tf, fallbackMin) {
    var s = String(tf || '').trim().toUpperCase();
    var m = /^([MHDW])(\d+)$/.exec(s);
    if (m) {
      var n = Number(m[2]) || 1;
      if (m[1] === 'M') return n;
      if (m[1] === 'H') return n * 60;
      if (m[1] === 'D') return n * 1440;
      if (m[1] === 'W') return n * 10080;
    }
    if (fallbackMin && Number.isFinite(Number(fallbackMin)) && Number(fallbackMin) > 0) {
      return Number(fallbackMin);
    }
    return 5;
  }

  // Pip 換算跟 EA 官方規則：外匯 1 pip＝小數倒數第二位；黃金一律 0.01（XAUJPY 1）；其他用最後一位
  function pipSizeForSymbol(sym, digits) {
    var s = normalizeSymbol(sym);
    if (s === 'XAUJPY') return 1;
    if (s.indexOf('XAU') === 0) return 0.01;
    if (s.indexOf('JPY') >= 0) return 0.01;
    if (digits !== null && digits !== undefined && !isNaN(digits)) {
      var d = Number(digits);
      if (d === 5 || d === 4) return 0.0001;
      if (d === 3 || d === 2) return 0.01;
      return Math.pow(10, -d);
    }
    return 0.0001;
  }

  function normalizeTfLabel(tf, fallbackMin) {
    var s = String(tf === null || tf === undefined ? '' : tf).trim().toUpperCase();
    if (/^[MHDW]\d+$/.test(s)) return s;
    var m = Number(s || fallbackMin);
    if (m === 1) return 'M1';
    if (m === 5) return 'M5';
    if (m === 15) return 'M15';
    if (m === 30) return 'M30';
    if (m === 60) return 'H1';
    if (m === 240) return 'H4';
    if (m === 1440) return 'D1';
    return 'M5';
  }

  function decodeColumnar(payload) {
    var tfLabel = normalizeTfLabel(payload && payload.tf, payload && payload.tf_min);
    var tfMin = parseTfMin(tfLabel, payload && payload.tf_min);
    if (!payload || !payload.n || payload.n <= 0) {
      return {
        sym: (payload && payload.sym) || '',
        tf: tfLabel,
        tf_min: tfMin,
        digits: (payload && payload.digits) || 5,
        scale: (payload && payload.scale) || 100000,
        n: 0,
        times: new Int32Array(0),
        opens: new Float64Array(0),
        highs: new Float64Array(0),
        lows: new Float64Array(0),
        closes: new Float64Array(0)
      };
    }
    var n = payload.n;
    var scale = payload.scale;
    var dt = payload.dt, dO = payload.do, dH = payload.dh, dL = payload.dl, dC = payload.dc;
    var times = new Int32Array(n);
    var opens = new Float64Array(n);
    var highs = new Float64Array(n);
    var lows = new Float64Array(n);
    var closes = new Float64Array(n);

    var curT = payload.t0;
    var curC = payload.o0;
    for (var i = 0; i < n; i++) {
      if (i > 0) curT += dt[i];
      var o = (i === 0) ? payload.o0 : (curC + dO[i]);
      var c = o + dC[i];
      var top = o > c ? o : c;
      var bot = o < c ? o : c;
      var h = top + dH[i];
      var l = bot - dL[i];
      times[i] = curT;
      opens[i] = o / scale;
      highs[i] = h / scale;
      lows[i] = l / scale;
      closes[i] = c / scale;
      curC = c;
    }
    return {
      sym: payload.sym,
      tf: tfLabel,
      tf_min: tfMin,
      digits: payload.digits,
      scale: scale,
      n: n,
      times: times,
      opens: opens,
      highs: highs,
      lows: lows,
      closes: closes
    };
  }

  function loadManifest(url) {
    if (MANIFEST_CACHE[url]) return Promise.resolve(MANIFEST_CACHE[url]);
    if (MANIFEST_INFLIGHT[url]) return MANIFEST_INFLIGHT[url];
    var p = fetch(url, { cache: 'no-cache' })
      .then(function (r) {
        if (!r.ok) return null;
        return r.json();
      })
      .then(function (data) {
        delete MANIFEST_INFLIGHT[url];
        if (data) MANIFEST_CACHE[url] = data;
        return data;
      })
      .catch(function () {
        delete MANIFEST_INFLIGHT[url];
        return null;
      });
    MANIFEST_INFLIGHT[url] = p;
    return p;
  }

  function loadSharedOHLC(url) {
    if (OHLC_CACHE[url]) {
      touchLru(url);
      return Promise.resolve(OHLC_CACHE[url]);
    }
    if (INFLIGHT[url]) return INFLIGHT[url];

    var isGz = /\.gz($|[?#])/i.test(url);
    var p = fetch(url, { cache: 'force-cache' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status + ' 載入失敗：' + url);
        if (isGz) {
          if (typeof DecompressionStream === 'undefined') {
            throw new Error('此瀏覽器不支援原生 DecompressionStream(gzip) 解壓');
          }
          var ds = new DecompressionStream('gzip');
          return new Response(r.body.pipeThrough(ds)).json();
        }
        return r.json();
      })
      .then(function (payload) {
        var decoded = decodeColumnar(payload);
        delete INFLIGHT[url];
        OHLC_CACHE[url] = decoded;
        touchLru(url);
        return decoded;
      })
      .catch(function (err) {
        delete INFLIGHT[url];
        throw err;
      });

    INFLIGHT[url] = p;
    return p;
  }

  function hasSharedD1(sym) {
    var norm = normalizeSymbol(sym);
    return !!(norm && D1_AVAILABLE[norm]);
  }

  function loadSharedD1(sym, baseDir) {
    var norm = normalizeSymbol(sym);
    if (!norm || !D1_AVAILABLE[norm]) return Promise.resolve(null);
    if (D1_CACHE[norm]) return Promise.resolve(D1_CACHE[norm]);
    if (D1_INFLIGHT[norm]) return D1_INFLIGHT[norm];
    var dir = baseDir || '../data/';
    var url = dir + norm + '_D1.json';
    var p = fetch(url, { cache: 'force-cache' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (payload) {
        delete D1_INFLIGHT[norm];
        if (!payload || !Array.isArray(payload.bars) || !payload.bars.length) return null;
        var bars = payload.bars;
        var n = bars.length;
        var times = new Int32Array(n);
        var opens = new Float64Array(n);
        var highs = new Float64Array(n);
        var lows = new Float64Array(n);
        var closes = new Float64Array(n);
        var valid = 0;
        for (var i = 0; i < n; i++) {
          var b = bars[i];
          var tm = isoToEpochMin(b.d);
          if (tm === null) continue;
          times[valid] = tm;
          opens[valid] = Number(b.o);
          highs[valid] = Number(b.h);
          lows[valid] = Number(b.l);
          closes[valid] = Number(b.c);
          valid++;
        }
        var digits = norm === 'XAUJPY' ? 0 : (norm.indexOf('XAU') === 0 ? 2 : (norm.indexOf('JPY') >= 0 ? 3 : 5));
        var store = {
          sym: norm,
          tf: 'D1',
          tf_min: 1440,
          digits: digits,
          scale: Math.pow(10, digits),
          n: valid,
          source: 'd1_file',
          times: times.subarray(0, valid),
          opens: opens.subarray(0, valid),
          highs: highs.subarray(0, valid),
          lows: lows.subarray(0, valid),
          closes: closes.subarray(0, valid)
        };
        D1_CACHE[norm] = store;
        return store;
      })
      .catch(function () {
        delete D1_INFLIGHT[norm];
        return null;
      });
    D1_INFLIGHT[norm] = p;
    return p;
  }

  // ---------- 無損多週期聚合（M5 -> M15/M30/H1/H4/D1）與 D1 雙源拼接 ----------
  function resampleOHLC(store, targetTf) {
    if (!store || !store.n) return store;
    var tf = String(targetTf || 'M5').toUpperCase();
    var targetMin = parseTfMin(tf, 5);
    var srcMin = store.tf_min || parseTfMin(store.tf, 5);
    if (targetMin === srcMin) return store;
    if (targetMin < srcMin) return null; // 無法從低解析度細分至高解析度

    var n = store.n;
    var times = store.times, opens = store.opens, highs = store.highs, lows = store.lows, closes = store.closes;
    var outT = [], outO = [], outH = [], outL = [], outC = [];
    var curBucket = -1, bo = 0, bh = -Infinity, bl = Infinity, bc = 0;

    for (var i = 0; i < n; i++) {
      var bk = Math.floor(times[i] / targetMin) * targetMin;
      if (bk !== curBucket) {
        if (curBucket >= 0) {
          outT.push(curBucket);
          outO.push(bo);
          outH.push(bh);
          outL.push(bl);
          outC.push(bc);
        }
        curBucket = bk;
        bo = opens[i];
        bh = highs[i];
        bl = lows[i];
        bc = closes[i];
      } else {
        if (highs[i] > bh) bh = highs[i];
        if (lows[i] < bl) bl = lows[i];
        bc = closes[i];
      }
    }
    if (curBucket >= 0) {
      outT.push(curBucket);
      outO.push(bo);
      outH.push(bh);
      outL.push(bl);
      outC.push(bc);
    }

    var m = outT.length;
    return {
      sym: store.sym,
      tf: tf,
      tf_min: targetMin,
      digits: store.digits,
      scale: store.scale,
      n: m,
      source: 'resampled_' + store.tf,
      times: Int32Array.from(outT),
      opens: Float64Array.from(outO),
      highs: Float64Array.from(outH),
      lows: Float64Array.from(outL),
      closes: Float64Array.from(outC)
    };
  }

  function mergeD1WithM5(d1Store, m5Store) {
    if (!d1Store || !d1Store.n) return m5Store ? resampleOHLC(m5Store, 'D1') : null;
    if (!m5Store || !m5Store.n) return d1Store;
    var lastD1 = d1Store.times[d1Store.n - 1];
    var m5D1 = resampleOHLC(m5Store, 'D1');
    if (!m5D1 || !m5D1.n) return d1Store;

    var extraIdx = upperBound(m5D1.times, lastD1);
    if (extraIdx >= m5D1.n) return d1Store;

    var extraN = m5D1.n - extraIdx;
    var total = d1Store.n + extraN;
    var times = new Int32Array(total);
    var opens = new Float64Array(total);
    var highs = new Float64Array(total);
    var lows = new Float64Array(total);
    var closes = new Float64Array(total);

    times.set(d1Store.times, 0);
    opens.set(d1Store.opens, 0);
    highs.set(d1Store.highs, 0);
    lows.set(d1Store.lows, 0);
    closes.set(d1Store.closes, 0);

    for (var i = 0; i < extraN; i++) {
      var di = d1Store.n + i;
      var si = extraIdx + i;
      times[di] = m5D1.times[si];
      opens[di] = m5D1.opens[si];
      highs[di] = m5D1.highs[si];
      lows[di] = m5D1.lows[si];
      closes[di] = m5D1.closes[si];
    }
    return {
      sym: d1Store.sym,
      tf: 'D1',
      tf_min: 1440,
      digits: d1Store.digits,
      scale: d1Store.scale,
      n: total,
      source: 'd1_merged',
      times: times,
      opens: opens,
      highs: highs,
      lows: lows,
      closes: closes
    };
  }

  function lowerBound(arr, target) {
    var lo = 0, hi = arr.length;
    while (lo < hi) {
      var mid = (lo + hi) >> 1;
      if (arr[mid] < target) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  function upperBound(arr, target) {
    var lo = 0, hi = arr.length;
    while (lo < hi) {
      var mid = (lo + hi) >> 1;
      if (arr[mid] <= target) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  // 嚴格防未來函數（Zero Lookahead）＋ 末端陳舊 K 棒／逾 5 天斷檔防護
  function lookupClosedBarIndex(timesMin, tfMin, entryMin, rawEndMin) {
    if (!timesMin || !timesMin.length || entryMin === null || entryMin === undefined || !Number.isFinite(entryMin)) {
      return -1;
    }
    if (rawEndMin !== null && rawEndMin !== undefined && Number.isFinite(rawEndMin) && entryMin > rawEndMin) {
      return -1;
    }
    var maxOpen = entryMin - tfMin;
    if (maxOpen < timesMin[0]) return -1;
    var idx = upperBound(timesMin, maxOpen) - 1;
    if (idx < 0) return -1;
    var maxGap = Math.max(7200, tfMin * 5);
    if (maxOpen - timesMin[idx] > maxGap) return -1;
    return idx;
  }

  function isoToEpochMin(isoStr) {
    if (isoStr === null || isoStr === undefined) return null;
    var s = String(isoStr).trim();
    if (!s) return null;
    s = s.replace(' ', 'T');
    if (s.length === 10) s += 'T00:00:00Z';
    else if (s.length === 16) s += ':00Z';
    else if (!/(Z|[+-]\d{2}:?\d{2})$/i.test(s)) s += 'Z';
    var ms = Date.parse(s);
    if (!Number.isFinite(ms)) return null;
    return Math.floor(ms / 60000);
  }

  function smaArr(src, period) {
    var n = src.length;
    if (!n || period <= 0) return [];
    var out = new Array(n);
    var sum = 0, validCnt = 0;
    for (var i = 0; i < n; i++) {
      var v = src[i];
      if (v !== null && v !== undefined && Number.isFinite(v)) {
        sum += v;
        validCnt++;
      }
      if (i >= period) {
        var old = src[i - period];
        if (old !== null && old !== undefined && Number.isFinite(old)) {
          sum -= old;
          validCnt--;
        }
      }
      out[i] = (i >= period - 1 && validCnt === period) ? (sum / period) : null;
    }
    return out;
  }

  function emaArr(src, period) {
    var n = src.length;
    if (!n || period <= 0) return [];
    var out = new Array(n);
    var k = 2 / (period + 1);
    var prev = null;
    var seedSum = 0, seedCnt = 0;
    for (var i = 0; i < n; i++) {
      var v = src[i];
      if (v === null || v === undefined || !Number.isFinite(v)) {
        out[i] = null;
        continue;
      }
      if (prev === null) {
        seedSum += v;
        seedCnt++;
        if (seedCnt < period) {
          out[i] = null;
        } else {
          prev = seedSum / period;
          out[i] = prev;
        }
      } else {
        prev = v * k + prev * (1 - k);
        out[i] = prev;
      }
    }
    return out;
  }

  function bbArr(src, period, mult) {
    var n = src.length;
    if (!n) return { upper: [], basis: [], lower: [] };
    var upper = new Array(n), basis = new Array(n), lower = new Array(n);
    for (var i = 0; i < n; i++) {
      if (i < period - 1) {
        upper[i] = basis[i] = lower[i] = null;
        continue;
      }
      var sum = 0, ok = true;
      for (var j = i - period + 1; j <= i; j++) {
        var v = src[j];
        if (v === null || v === undefined || !Number.isFinite(v)) { ok = false; break; }
        sum += v;
      }
      if (!ok) { upper[i] = basis[i] = lower[i] = null; continue; }
      var mean = sum / period;
      var sq = 0;
      for (var j2 = i - period + 1; j2 <= i; j2++) {
        var d = src[j2] - mean;
        sq += d * d;
      }
      var sd = Math.sqrt(sq / period);
      basis[i] = mean;
      upper[i] = mean + mult * sd;
      lower[i] = mean - mult * sd;
    }
    return { upper: upper, basis: basis, lower: lower };
  }

  function rsiArr(src, period) {
    var n = src.length;
    if (!n) return [];
    var out = new Array(n);
    out[0] = null;
    var avgG = 0, avgL = 0;
    for (var i = 1; i < n; i++) {
      var diff = src[i] - src[i - 1];
      var g = diff > 0 ? diff : 0;
      var l = diff < 0 ? -diff : 0;
      if (i <= period) {
        avgG += g;
        avgL += l;
        if (i === period) {
          avgG /= period;
          avgL /= period;
          out[i] = avgL === 0 ? (avgG === 0 ? 50 : 100) : (100 - 100 / (1 + avgG / avgL));
        } else {
          out[i] = null;
        }
      } else {
        avgG = (avgG * (period - 1) + g) / period;
        avgL = (avgL * (period - 1) + l) / period;
        out[i] = avgL === 0 ? (avgG === 0 ? 50 : 100) : (100 - 100 / (1 + avgG / avgL));
      }
    }
    return out;
  }

  function macdArr(src, fast, slow, sig) {
    var n = src.length;
    if (!n) return { macd: [], signal: [] };
    var ef = emaArr(src, fast), es = emaArr(src, slow);
    var macd = new Array(n);
    for (var i = 0; i < n; i++) {
      macd[i] = (ef[i] !== null && es[i] !== null) ? (ef[i] - es[i]) : null;
    }
    var signal = emaArr(macd, sig);
    return { macd: macd, signal: signal };
  }

  function atrAndAdxArr(highs, lows, closes, period) {
    var n = closes.length;
    if (!n) return { atr: [], adx: [], plus_di: [], minus_di: [] };
    var atr = new Array(n), adx = new Array(n), pdi = new Array(n), mdi = new Array(n);
    var trArr = new Array(n), pdm = new Array(n), mdm = new Array(n);
    trArr[0] = highs[0] - lows[0];
    pdm[0] = 0;
    mdm[0] = 0;
    for (var i = 1; i < n; i++) {
      var up = highs[i] - highs[i - 1];
      var dn = lows[i - 1] - lows[i];
      pdm[i] = (up > dn && up > 0) ? up : 0;
      mdm[i] = (dn > up && dn > 0) ? dn : 0;
      var t1 = highs[i] - lows[i];
      var t2 = Math.abs(highs[i] - closes[i - 1]);
      var t3 = Math.abs(lows[i] - closes[i - 1]);
      trArr[i] = Math.max(t1, t2, t3);
    }
    var smTR = 0, smP = 0, smM = 0;
    var dx = new Array(n);
    atr[0] = pdi[0] = mdi[0] = dx[0] = adx[0] = null;
    for (var j = 1; j < n; j++) {
      if (j <= period) {
        smTR += trArr[j];
        smP += pdm[j];
        smM += mdm[j];
        atr[j] = pdi[j] = mdi[j] = dx[j] = adx[j] = null;
        if (j === period) {
          atr[j] = smTR / period;
          pdi[j] = smTR > 0 ? (100 * smP / smTR) : 0;
          mdi[j] = smTR > 0 ? (100 * smM / smTR) : 0;
          var sumD = pdi[j] + mdi[j];
          dx[j] = sumD > 0 ? (100 * Math.abs(pdi[j] - mdi[j]) / sumD) : 0;
        }
      } else {
        smTR = smTR - smTR / period + trArr[j];
        smP = smP - smP / period + pdm[j];
        smM = smM - smM / period + mdm[j];
        atr[j] = smTR / period;
        pdi[j] = smTR > 0 ? (100 * smP / smTR) : 0;
        mdi[j] = smTR > 0 ? (100 * smM / smTR) : 0;
        var sumD2 = pdi[j] + mdi[j];
        dx[j] = sumD2 > 0 ? (100 * Math.abs(pdi[j] - mdi[j]) / sumD2) : 0;
      }
    }
    var smADX = 0, adxCnt = 0;
    for (var k = 0; k < n; k++) {
      if (dx[k] === null) { adx[k] = null; continue; }
      if (adxCnt < period) {
        smADX += dx[k];
        adxCnt++;
        if (adxCnt === period) {
          smADX /= period;
          adx[k] = smADX;
        } else {
          adx[k] = null;
        }
      } else {
        smADX = (smADX * (period - 1) + dx[k]) / period;
        adx[k] = smADX;
      }
    }
    return { atr: atr, adx: adx, plus_di: pdi, minus_di: mdi };
  }

  function stcArr(closes, tcLen, fast, slow, sigLen) {
    var n = closes.length;
    if (!n) return { stc_k: [], stc_d: [] };
    var ef = emaArr(closes, fast), es = emaArr(closes, slow);
    var macd = new Array(n);
    for (var i = 0; i < n; i++) {
      macd[i] = (ef[i] !== null && es[i] !== null) ? (ef[i] - es[i]) : null;
    }
    var pf = new Array(n), f1 = null;
    for (var j = 0; j < n; j++) {
      if (macd[j] === null) { pf[j] = null; continue; }
      var s = Math.max(0, j - tcLen + 1), mn = Infinity, mx = -Infinity;
      for (var u = s; u <= j; u++) {
        if (macd[u] === null) continue;
        if (macd[u] < mn) mn = macd[u];
        if (macd[u] > mx) mx = macd[u];
      }
      var raw = (mx - mn) > 1e-12 ? (100 * (macd[j] - mn) / (mx - mn)) : (f1 !== null ? f1 : 50);
      f1 = f1 === null ? raw : (f1 + 0.5 * (raw - f1));
      pf[j] = f1;
    }
    var stc = new Array(n), f2 = null;
    for (var k = 0; k < n; k++) {
      if (pf[k] === null) { stc[k] = null; continue; }
      var s2 = Math.max(0, k - tcLen + 1), mn2 = Infinity, mx2 = -Infinity;
      for (var u2 = s2; u2 <= k; u2++) {
        if (pf[u2] === null) continue;
        if (pf[u2] < mn2) mn2 = pf[u2];
        if (pf[u2] > mx2) mx2 = pf[u2];
      }
      var raw2 = (mx2 - mn2) > 1e-12 ? (100 * (pf[k] - mn2) / (mx2 - mn2)) : (f2 !== null ? f2 : 50);
      f2 = f2 === null ? raw2 : (f2 + 0.5 * (raw2 - f2));
      stc[k] = f2;
    }
    var stcD = smaArr(stc, sigLen || 3);
    return { stc_k: stc, stc_d: stcD };
  }

  function parseDir(raw) {
    var s = String(raw === null || raw === undefined ? '' : raw).trim().toLowerCase();
    if (s === 'buy' || s === 'long' || s === '0') return 1;
    if (s === 'sell' || s === 'short' || s === '1' || s === '-1') return -1;
    return 1;
  }

  // ---------- Tier-1 全陣列指標快取計算（納入 paramsHash 防撞快取） ----------
  function computeFullIndicators(store, rawParams) {
    if (!store || !store.n) return null;
    var n = store.n;
    var p = normalizeIndicatorParams(rawParams).params;
    var pHash = buildParamsHash(p);
    var key = (store.sym || '') + '|' + (store.tf || '') + '|' + n + '|' + store.times[0] + '|' + store.times[n - 1] + '|' + pHash;
    if (SERIES_CACHE[key]) {
      touchSeriesLru(key);
      return SERIES_CACHE[key];
    }

    var closes = store.closes, highs = store.highs, lows = store.lows;
    var maFast = smaArr(closes, p.maFast);
    var maSlow = smaArr(closes, p.maSlow);
    var bb = bbArr(closes, p.bbPeriod, p.bbDev);
    var rsi = rsiArr(closes, p.rsiPeriod);
    var mc = macdArr(closes, p.macdFast, p.macdSlow, p.macdSig);
    var dxAdx = atrAndAdxArr(highs, lows, closes, p.adxPeriod);
    var atrSeries = (p.atrPeriod === p.adxPeriod) ? dxAdx.atr : atrAndAdxArr(highs, lows, closes, p.atrPeriod).atr;
    var stc = stcArr(closes, p.stcLen, p.stcFast, p.stcSlow, p.stcSig);

    var macdHist = new Array(n);
    var bbPctB = new Array(n);
    var maBiasPct = new Array(n);
    for (var i = 0; i < n; i++) {
      macdHist[i] = (mc.macd[i] !== null && mc.signal[i] !== null) ? (mc.macd[i] - mc.signal[i]) : null;
      if (bb.upper[i] !== null && bb.lower[i] !== null) {
        var bw = bb.upper[i] - bb.lower[i];
        bbPctB[i] = bw > 1e-12 ? ((closes[i] - bb.lower[i]) / bw) : null;
      } else {
        bbPctB[i] = null;
      }
      maBiasPct[i] = (maFast[i] !== null && maSlow[i] !== null && Math.abs(maSlow[i]) > 1e-12)
        ? ((maFast[i] - maSlow[i]) / maSlow[i] * 100)
        : null;
    }

    var res = {
      n: n,
      tf: store.tf,
      tf_min: store.tf_min || parseTfMin(store.tf, 5),
      params: p,
      paramsHash: pHash,
      ma_fast: maFast,
      ma_slow: maSlow,
      ma_bias_pct: maBiasPct,
      bb_upper: bb.upper,
      bb_basis: bb.basis,
      bb_lower: bb.lower,
      bb_pct_b: bbPctB,
      rsi: rsi,
      macd: mc.macd,
      macd_signal: mc.signal,
      macd_hist: macdHist,
      adx: dxAdx.adx,
      plus_di: dxAdx.plus_di,
      minus_di: dxAdx.minus_di,
      atr: atrSeries,
      stc_k: stc.stc_k,
      stc_d: stc.stc_d
    };
    SERIES_CACHE[key] = res;
    touchSeriesLru(key);
    return res;
  }

  // ---------- 單筆 MFE / MAE 高效掃描（基於 M5 K 線） ----------
  function computeTradeExcursion(m5Store, trade, entryAtr, pipSize) {
    if (!m5Store || !m5Store.n || !trade) return null;
    var tOpen = isoToEpochMin(trade.open_time);
    var tCloseParsed = isoToEpochMin(trade.close_time);
    var openPrice = Number(trade.open_price);
    var closePrice = Number(trade.close_price);
    if (tOpen === null || !Number.isFinite(openPrice) || openPrice <= 0) return null;
    var tClose = tCloseParsed !== null ? tCloseParsed : m5Store.times[m5Store.n - 1];
    if (tClose < tOpen) return null;

    var minT = m5Store.times[0];
    var maxT = m5Store.times[m5Store.n - 1];
    var m5Min = m5Store.tf_min || 5;
    if (tClose < minT || tOpen >= maxT + m5Min) return null;

    var startIdx = upperBound(m5Store.times, tOpen) - 1;
    if (startIdx < 0) startIdx = 0;
    // 平倉壓在整點（如 10:00）時嚴格排除 [10:00, 10:05) K 棒；若同分鐘快進快出（endIdx < startIdx）僅用開平倉價計算
    var endIdx = lowerBound(m5Store.times, tClose) - 1;
    if (endIdx >= m5Store.n) endIdx = m5Store.n - 1;

    var maxH = Number.isFinite(closePrice) && closePrice > 0 ? Math.max(openPrice, closePrice) : openPrice;
    var minL = Number.isFinite(closePrice) && closePrice > 0 ? Math.min(openPrice, closePrice) : openPrice;
    if (endIdx >= startIdx) {
      var highs = m5Store.highs, lows = m5Store.lows;
      for (var i = startIdx; i <= endIdx; i++) {
        if (highs[i] > maxH) maxH = highs[i];
        if (lows[i] < minL) minL = lows[i];
      }
    }

    var dir = parseDir(trade.direction);
    var mfePrice = dir > 0 ? Math.max(0, maxH - openPrice) : Math.max(0, openPrice - minL);
    var maePrice = dir > 0 ? Math.max(0, openPrice - minL) : Math.max(0, maxH - openPrice);
    var ps = (pipSize && pipSize > 0) ? pipSize : 0.0001;
    var hasAtr = entryAtr !== null && entryAtr !== undefined && Number.isFinite(entryAtr) && entryAtr > 1e-12;

    return {
      mfe_pips: mfePrice / ps,
      mae_pips: maePrice / ps,
      mfe_atr: hasAtr ? (mfePrice / entryAtr) : null,
      mae_atr: hasAtr ? (maePrice / entryAtr) : null
    };
  }

  // ---------- 全量入單批次診斷引擎（供 entry_analytics.js 使用） ----------
  function analyzeRunEntries(opts) {
    var tfStore = opts && opts.tfStore;
    var m5Store = opts && opts.m5Store;
    var baskets = (opts && opts.baskets) || [];
    var trades = (opts && opts.trades) || [];
    var symbol = (opts && opts.symbol) || (tfStore && tfStore.sym) || '';
    if (!tfStore || !tfStore.n) return null;

    var p = normalizeIndicatorParams(opts && opts.params).params;
    var series = computeFullIndicators(tfStore, p);
    var tfMin = tfStore.tf_min || parseTfMin(tfStore.tf, 5);
    var rawEndMin = tfStore.times[tfStore.n - 1] + tfMin;
    if (m5Store && m5Store.n && tfStore.tf !== 'D1') {
      var m5End = m5Store.times[m5Store.n - 1] + (m5Store.tf_min || 5);
      if (m5End < rawEndMin) rawEndMin = m5End;
    }
    var pipSize = pipSizeForSymbol(symbol, tfStore.digits);

    var basketMap = {};
    for (var bi = 0; bi < baskets.length; bi++) {
      var b = baskets[bi];
      basketMap[b.basket_id] = b;
    }

    // 若 basket.max_layer 缺失，則由 trades 自動補算每籃最大層數
    var maxLayerByBasket = {};
    for (var ti0 = 0; ti0 < trades.length; ti0++) {
      var tr0 = trades[ti0];
      var bid0 = tr0.basket_id || '';
      var seq0 = Number(tr0.basket_seq);
      if (!Number.isFinite(seq0) || seq0 <= 0) seq0 = 1;
      if (!maxLayerByBasket[bid0] || seq0 > maxLayerByBasket[bid0]) {
        maxLayerByBasket[bid0] = seq0;
      }
    }

    var rows = [];
    var coveredCount = 0;
    for (var ti = 0; ti < trades.length; ti++) {
      var tr = trades[ti];
      var bid = tr.basket_id || '';
      var bMeta = basketMap[bid] || null;
      var layer = Number(tr.basket_seq);
      if (!Number.isFinite(layer) || layer <= 0) layer = 1;
      var maxLayer = (bMeta && Number(bMeta.max_layer) > 0)
        ? Number(bMeta.max_layer)
        : (maxLayerByBasket[bid] || layer);

      var tOpen = isoToEpochMin(tr.open_time);
      var barIdx = lookupClosedBarIndex(tfStore.times, tfMin, tOpen, rawEndMin);
      var ind = {
        stc_k: null, stc_d: null, rsi: null,
        macd: null, macd_signal: null, macd_hist: null,
        adx: null, plus_di: null, minus_di: null,
        atr: null, atr_pips: null, bb_pct_b: null, ma_bias_pct: null
      };
      if (barIdx >= 0 && series) {
        coveredCount++;
        ind.stc_k = series.stc_k[barIdx];
        ind.stc_d = series.stc_d[barIdx];
        ind.rsi = series.rsi[barIdx];
        ind.macd = series.macd[barIdx];
        ind.macd_signal = series.macd_signal[barIdx];
        ind.macd_hist = series.macd_hist[barIdx];
        ind.adx = series.adx[barIdx];
        ind.plus_di = series.plus_di[barIdx];
        ind.minus_di = series.minus_di[barIdx];
        ind.atr = series.atr[barIdx];
        ind.atr_pips = ind.atr !== null ? (ind.atr / pipSize) : null;
        ind.bb_pct_b = series.bb_pct_b[barIdx];
        ind.ma_bias_pct = series.ma_bias_pct[barIdx];
      }

      // MFE/MAE 一律基於 M5 實算，ATR 倍數嚴格使用當前週期 ATR（絕不跨週期混用 M5 ATR）
      var exc = m5Store ? computeTradeExcursion(m5Store, tr, ind.atr, pipSize) : null;

      var netProfit = Number(tr.net_profit);
      if (!Number.isFinite(netProfit)) netProfit = 0;
      var basketNet = bMeta && Number.isFinite(Number(bMeta.net_profit)) ? Number(bMeta.net_profit) : netProfit;
      var rawMae = bMeta && Number.isFinite(Number(bMeta.basket_mae_money)) ? Number(bMeta.basket_mae_money) : 0;
      var basketMae = rawMae > 0 ? -rawMae : rawMae;

      // 一槍過定義：單層且獲利平倉（單層虧損止損不歸為一槍過好單）
      var isOneShot = (maxLayer === 1 && basketNet >= 0);
      var l1Group = isOneShot ? 'one_shot' : (maxLayer <= 3 ? 'mild' : 'deep');
      var isLastLayer = layer === maxLayer;
      // L2+ 收尾成功定義：加倉後成為最後一層且該籃最終獲利（>= 0）平倉
      var isClosingSuccess = isLastLayer && basketNet >= 0;
      var l2Group = isClosingSuccess ? 'closer' : 'dragged';

      rows.push({
        order_no: tr.order_no,
        basket_id: bid,
        layer: layer,
        max_layer: maxLayer,
        direction: tr.direction || '',
        dir: parseDir(tr.direction),
        lots: Number(tr.lots) || 0,
        open_time: tr.open_time || '',
        close_time: tr.close_time || '',
        open_price: Number(tr.open_price) || 0,
        net_profit: netProfit,
        basket_net: basketNet,
        basket_mae_money: basketMae,
        is_one_shot: isOneShot,
        l1_group: l1Group,
        is_last_layer: isLastLayer,
        is_closing_success: isClosingSuccess,
        l2_group: l2Group,
        has_ind: barIdx >= 0,
        mfe_pips: exc ? exc.mfe_pips : null,
        mae_pips: exc ? exc.mae_pips : null,
        mfe_atr: exc ? exc.mfe_atr : null,
        mae_atr: exc ? exc.mae_atr : null,
        ind: ind
      });
    }

    return {
      symbol: normalizeSymbol(symbol),
      tf: tfStore.tf,
      tf_min: tfMin,
      bars: tfStore.n,
      source: tfStore.source || 'm5_gz',
      params: p,
      paramsHash: buildParamsHash(p),
      total_trades: rows.length,
      covered_trades: coveredCount,
      rows: rows
    };
  }

  /* 根據籃子起訖時間擷取視窗（支援自訂指標參數並自動調整暖機根數） */
  function buildBasketSlice(store, openIso, closeIso, orders, padBefore, padAfter, rawParams) {
    if (!store || !store.n) return null;
    var p = normalizeIndicatorParams(rawParams).params;
    var tOpen = isoToEpochMin(openIso);
    if (tOpen === null) return null;
    var tCloseParsed = isoToEpochMin(closeIso);
    var tClose = tCloseParsed !== null ? tCloseParsed : store.times[store.n - 1];
    if (tClose < tOpen) return null;

    var minT = store.times[0];
    var maxT = store.times[store.n - 1];
    var tfMin = store.tf_min || parseTfMin(store.tf, 5);
    if (tClose < minT || tOpen > maxT + tfMin) {
      return null; // 完全超出共用 K 線庫涵蓋區間
    }

    var iOpen = upperBound(store.times, tOpen) - 1;
    if (iOpen < 0) iOpen = 0;
    var iClose = upperBound(store.times, tClose) - 1;
    if (iClose < iOpen) iClose = iOpen;
    if (iClose >= store.n) iClose = store.n - 1;

    // 放寬跨連假門檻至 7200 分鐘（5 天）
    if (Math.abs(store.times[iOpen] - tOpen) > 7200 && tOpen < minT) {
      return null;
    }

    var warmup = Math.max(350, p.maSlow * 3, p.bbPeriod * 3, p.stcSlow * 5, p.macdSlow * 5);
    var bef = padBefore === undefined ? 45 : padBefore;
    var aft = padAfter === undefined ? 25 : padAfter;
    var wStart = Math.max(0, iOpen - bef - warmup);
    var vStart = Math.max(0, iOpen - bef);
    var vEnd = Math.min(store.n - 1, iClose + aft);
    var sliceLen = vEnd - wStart + 1;
    if (sliceLen <= 0) return null;

    var partial = (tOpen < minT) || (tClose > maxT + tfMin) || ((vStart - wStart) < Math.max(120, Math.floor(warmup * 0.5)));

    var highs = new Array(sliceLen), lows = new Array(sliceLen), closes = new Array(sliceLen);
    for (var i = 0; i < sliceLen; i++) {
      highs[i] = store.highs[wStart + i];
      lows[i] = store.lows[wStart + i];
      closes[i] = store.closes[wStart + i];
    }

    var maFast = smaArr(closes, p.maFast);
    var maSlow = smaArr(closes, p.maSlow);
    var bb = bbArr(closes, p.bbPeriod, p.bbDev);
    var rsi = rsiArr(closes, p.rsiPeriod);
    var mc = macdArr(closes, p.macdFast, p.macdSlow, p.macdSig);
    var dxAdx = atrAndAdxArr(highs, lows, closes, p.adxPeriod);
    var atrSeries = (p.atrPeriod === p.adxPeriod) ? dxAdx.atr : atrAndAdxArr(highs, lows, closes, p.atrPeriod).atr;
    var stc = stcArr(closes, p.stcLen, p.stcFast, p.stcSlow, p.stcSig);

    var off = vStart - wStart;
    var visN = vEnd - vStart + 1;
    var bars = new Array(visN);
    var outTimes = new Array(visN);
    var outOv = { ov_ma_fast: [], ov_ma_slow: [], ov_bb_upper: [], ov_bb_basis: [], ov_bb_lower: [] };
    var outSubs = { rsi: [], macd: [], macd_signal: [], adx: [], plus_di: [], minus_di: [], atr: [], stc_k: [], stc_d: [] };

    for (var k = 0; k < visN; k++) {
      var gi = vStart + k, li = off + k;
      var tSec = store.times[gi] * 60;
      outTimes[k] = store.times[gi];
      bars[k] = { time: tSec, open: store.opens[gi], high: store.highs[gi], low: store.lows[gi], close: store.closes[gi] };
      if (maFast[li] !== null) outOv.ov_ma_fast.push({ time: tSec, value: maFast[li] });
      if (maSlow[li] !== null) outOv.ov_ma_slow.push({ time: tSec, value: maSlow[li] });
      if (bb.upper[li] !== null) outOv.ov_bb_upper.push({ time: tSec, value: bb.upper[li] });
      if (bb.basis[li] !== null) outOv.ov_bb_basis.push({ time: tSec, value: bb.basis[li] });
      if (bb.lower[li] !== null) outOv.ov_bb_lower.push({ time: tSec, value: bb.lower[li] });

      if (rsi[li] !== null) outSubs.rsi.push({ time: tSec, value: rsi[li] });
      if (mc.macd[li] !== null) outSubs.macd.push({ time: tSec, value: mc.macd[li] });
      if (mc.signal[li] !== null) outSubs.macd_signal.push({ time: tSec, value: mc.signal[li] });
      if (dxAdx.adx[li] !== null) outSubs.adx.push({ time: tSec, value: dxAdx.adx[li] });
      if (dxAdx.plus_di[li] !== null) outSubs.plus_di.push({ time: tSec, value: dxAdx.plus_di[li] });
      if (dxAdx.minus_di[li] !== null) outSubs.minus_di.push({ time: tSec, value: dxAdx.minus_di[li] });
      if (atrSeries[li] !== null) outSubs.atr.push({ time: tSec, value: atrSeries[li] });
      if (stc.stc_k[li] !== null) outSubs.stc_k.push({ time: tSec, value: stc.stc_k[li] });
      if (stc.stc_d[li] !== null) outSubs.stc_d.push({ time: tSec, value: stc.stc_d[li] });
    }

    // 解析與防呆驗證子單（避免 NaN / 0 手 / 缺失開倉價污染圖表）
    var parsedOrders = [];
    (orders || []).forEach(function (o, idx) {
      var tO = isoToEpochMin(o.open_time);
      var tC = isoToEpochMin(o.close_time);
      var pO = Number(o.open_price);
      var pC = Number(o.close_price);
      var rawLots = Number(o.lots);
      if (tO === null || !Number.isFinite(pO) || pO <= 0 || !Number.isFinite(rawLots) || rawLots === 0) {
        return;
      }
      var dir = parseDir(o.direction);
      var lots = Math.abs(rawLots);
      var seq = (o.basket_seq !== null && o.basket_seq !== undefined && !isNaN(Number(o.basket_seq)))
        ? Number(o.basket_seq)
        : (idx + 1);
      parsedOrders.push({
        seq: seq,
        add_type: o.add_type || (seq === 1 ? 'FIRST' : 'ADD'),
        dir: dir,
        lots: lots,
        tOpen: tO,
        tClose: tC !== null ? tC : Infinity,
        pOpen: pO,
        pClose: Number.isFinite(pC) ? pC : null,
        netProfit: Number.isFinite(Number(o.net_profit)) ? Number(o.net_profit) : null
      });
    });

    // 動態計算逐根淨持倉 BE 打和價線（含買賣方向與鎖倉淨零防護、M5 區間對齊）
    var beLine = [];
    for (var b = 0; b < visN; b++) {
      var bt = outTimes[b];
      var netVal = 0, netLots = 0;
      for (var oi = 0; oi < parsedOrders.length; oi++) {
        var od = parsedOrders[oi];
        if (od.tOpen < bt + tfMin && od.tClose >= bt) {
          netVal += od.dir * od.lots * od.pOpen;
          netLots += od.dir * od.lots;
        }
      }
      if (Math.abs(netLots) > 1e-9) {
        var beVal = netVal / netLots;
        if (Number.isFinite(beVal) && beVal > 0) {
          beLine.push({ time: bars[b].time, value: beVal });
        }
      }
    }

    // 產出與 K 棒區間精準對齊的開平倉事件（色彩交由 chart_inspector.js 依主題變數渲染）
    var winStartT = outTimes[0];
    var winEndT = outTimes[visN - 1] + tfMin;
    var orderMarkers = [];
    var markers = [];
    parsedOrders.forEach(function (od) {
      var openTimeSec = null, closeTimeSec = null;
      if (od.tOpen >= winStartT && od.tOpen < winEndT) {
        var idxO = upperBound(outTimes, od.tOpen) - 1;
        if (idxO >= 0 && idxO < visN) {
          openTimeSec = bars[idxO].time;
          markers.push({
            time: openTimeSec,
            position: od.dir > 0 ? 'belowBar' : 'aboveBar',
            shape: od.dir > 0 ? 'arrowUp' : 'arrowDown',
            text: (od.add_type === 'FIRST' || od.seq === 1 ? 'L1' : 'L' + od.seq) + ' ' + od.lots
          });
        }
      }
      if (Number.isFinite(od.tClose) && od.tClose >= winStartT && od.tClose < winEndT) {
        var idxC = upperBound(outTimes, od.tClose) - 1;
        if (idxC >= 0 && idxC < visN) {
          closeTimeSec = bars[idxC].time;
        }
      }
      orderMarkers.push({
        seq: od.seq,
        add_type: od.add_type,
        dir: od.dir,
        lots: od.lots,
        net: od.netProfit,
        openTime: openTimeSec,
        closeTime: closeTimeSec
      });
    });
    markers.sort(function (a, b) { return a.time - b.time; });

    return {
      digits: store.digits,
      tf_min: tfMin,
      partial: partial,
      params: p,
      paramsHash: buildParamsHash(p),
      bars: bars,
      overlays: outOv,
      subs: outSubs,
      beLine: beLine,
      markers: markers,
      orderMarkers: orderMarkers,
      orders: parsedOrders
    };
  }

  // ---------- 全週期單表指標勝率挖掘引擎（O(N log N) 前綴和 ＋ 經驗貝葉斯防過擬合） ----------
  var MINE_ANCHORS = {
    adx: { anchors: [15, 18, 20, 22, 25, 28, 30, 35, 40], nd: 1, bands: [] },
    rsi: { anchors: [25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75], nd: 1, bands: [[30, 70], [35, 65], [25, 75]] },
    stc_k: { anchors: [15, 20, 25, 30, 50, 70, 75, 80, 85], nd: 1, bands: [[20, 80], [25, 75]] },
    stc_d: { anchors: [15, 20, 25, 30, 50, 70, 75, 80, 85], nd: 1, bands: [[20, 80], [25, 75]] },
    bb_pct_b: { anchors: [0.1, 0.2, 0.3, 0.5, 0.7, 0.8, 0.9], nd: 2, bands: [[0.2, 0.8], [0.15, 0.85]] },
    atr_pips: { anchors: [], nd: 1, bands: [] },
    macd_hist: { anchors: [0], nd: 5, bands: [] },
    ma_bias_pct: { anchors: [0], nd: 3, bands: [] }
  };

  function roundTo(v, nd) {
    var p = Math.pow(10, nd);
    return Math.round(v * p) / p;
  }

  function mineIndicatorsForRows(rows, opts) {
    var tf = (opts && opts.tf) || 'M5';
    var l1Mode = !opts || opts.l1Mode !== false;
    var strictMultiTest = !!(opts && opts.strictMultiTest);
    var presetId = (opts && opts.presetId) || 'base';
    var presetLabel = (opts && opts.presetLabel) || '基準參數';
    var paramsObj = normalizeIndicatorParams(opts && opts.params).params;
    var pHash = buildParamsHash(paramsObj);
    var indKeys = (opts && opts.indKeys) || ['adx', 'rsi', 'stc_k', 'stc_d', 'bb_pct_b', 'atr_pips', 'macd_hist', 'ma_bias_pct'];
    var out = [];
    if (!rows || rows.length < 20) return out;

    for (var ik = 0; ik < indKeys.length; ik++) {
      var key = indKeys[ik];
      var cfg = MINE_ANCHORS[key] || { anchors: [], nd: 2, bands: [] };
      var valid = [];
      for (var i = 0; i < rows.length; i++) {
        var r = rows[i];
        var v = r.ind ? r.ind[key] : null;
        if (v !== null && v !== undefined && Number.isFinite(v)) {
          valid.push({ v: v, r: r });
        }
      }
      var N = valid.length;
      if (N < 20) continue;
      var minKept = Math.max(15, Math.ceil(N * 0.25));
      if (N - minKept < 5) continue;

      valid.sort(function (a, b) { return a.v - b.v; });

      var vals = new Float64Array(N);
      var prefGood = new Int32Array(N + 1);
      var prefBad = new Int32Array(N + 1);
      var prefMaxL = new Float64Array(N + 1);
      var prefNet = new Float64Array(N + 1);
      var baseWorstMae = 0;

      for (var j = 0; j < N; j++) {
        var item = valid[j];
        var row = item.r;
        vals[j] = item.v;
        var isGood = l1Mode ? (row.is_one_shot ? 1 : 0) : (row.is_closing_success ? 1 : 0);
        var isBad = l1Mode ? (row.max_layer >= 4 ? 1 : 0) : (row.is_closing_success ? 0 : 1);
        var rawPnl = l1Mode ? row.basket_net : row.net_profit;
        var pnl = Number.isFinite(Number(rawPnl)) ? Number(rawPnl) : 0;
        var maxL = Number.isFinite(Number(row.max_layer)) ? Number(row.max_layer) : 1;
        prefGood[j + 1] = prefGood[j] + isGood;
        prefBad[j + 1] = prefBad[j] + isBad;
        prefMaxL[j + 1] = prefMaxL[j] + maxL;
        prefNet[j + 1] = prefNet[j] + pnl;
        var mae = Number.isFinite(Number(row.basket_mae_money))
          ? (row.basket_mae_money > 0 ? -row.basket_mae_money : row.basket_mae_money)
          : 0;
        if (mae < baseWorstMae) baseWorstMae = mae;
      }

      // 預計算時間軸中位數（用於 N >= 40 之前後半段雙區間同向防過擬合驗證）
      var midTime = null;
      if (N >= 40) {
        var tList = [];
        for (var ti = 0; ti < N; ti++) {
          var tm = isoToEpochMin(valid[ti].r.open_time);
          if (tm !== null) tList.push(tm);
        }
        if (tList.length >= 40) {
          tList.sort(function (a, b) { return a - b; });
          midTime = tList[tList.length >> 1];
        }
      }

      var baseGood = prefGood[N];
      var baseBad = prefBad[N];
      var baseWinRate = baseGood / N;
      var baseTrapRate = baseBad / N;
      var baseAvgMaxL = prefMaxL[N] / N;
      var baseNet = prefNet[N];
      var baseAvgPnl = baseNet / N;

      // 建立候選門檻（領域標準錨點 ＋ 經驗分位數 10%..90%）
      var candMap = {};
      var anchorSet = {};
      for (var a = 0; a < cfg.anchors.length; a++) {
        var av = roundTo(cfg.anchors[a], cfg.nd);
        candMap[av] = av;
        anchorSet[av] = 1;
      }
      var quants = [0.1, 0.2, 0.25, 0.33, 0.4, 0.5, 0.6, 0.67, 0.75, 0.8, 0.9];
      for (var q = 0; q < quants.length; q++) {
        var qv = roundTo(vals[Math.min(N - 1, Math.floor(N * quants[q]))], cfg.nd);
        candMap[qv] = qv;
      }
      var cands = Object.keys(candMap).map(function (k) { return candMap[k]; });

      var bestByOp = {};

      var evalRange = function (lo, hi, op, v1, v2, isAnchor) {
        var kept = hi - lo;
        var blocked = N - kept;
        if (kept < minKept || blocked < 5) return;

        var kGood = prefGood[hi] - prefGood[lo];
        var kBad = prefBad[hi] - prefBad[lo];
        var kNet = prefNet[hi] - prefNet[lo];
        var kAvgMaxL = (prefMaxL[hi] - prefMaxL[lo]) / kept;
        var newWinRate = kGood / kept;
        var newTrapRate = kBad / kept;
        var winLift = newWinRate - baseWinRate;
        var trapDrop = baseTrapRate - newTrapRate;

        // 硬約束：勝率淨提升 >= +2.0% 或（L1 模式下）深套率下降 >= 2.0%，且禁止惡化另一指標
        if (l1Mode) {
          if (winLift < 0.02 - 1e-9 && trapDrop < 0.02 - 1e-9) return;
          if (winLift < -0.005 || trapDrop < -0.005) return;
        } else {
          if (winLift < 0.02 - 1e-9) return;
        }

        // 經驗貝葉斯收縮（單組 m = 20；多參數多重檢定 m = 30）＋ 樣本覆蓋權重 ＋ 期望值護欄
        var mPrior = strictMultiTest ? 30 : 20;
        var postWin = (kGood + mPrior * baseWinRate) / (kept + mPrior);
        var postTrap = (kBad + mPrior * baseTrapRate) / (kept + mPrior);
        var winLiftBay = postWin - baseWinRate;
        var trapDropBay = baseTrapRate - postTrap;
        if (strictMultiTest) {
          if (midTime === null) return; // 禁止 N < 40 繞過多檔位前後雙區間檢定
          if (l1Mode ? (winLiftBay < 0.015 && trapDropBay < 0.015) : (winLiftBay < 0.015)) return;
        }
        var omega = Math.sqrt(kept / (kept + 20)) * (0.75 + 0.25 * (kept / N));
        var kAvgPnl = kNet / kept;
        var gammaEv = kAvgPnl < baseAvgPnl ? 0.65 : 1.0;
        var gammaAnc = isAnchor ? 1.03 : 1.0;

        var score;
        if (l1Mode) {
          score = 100 * (0.45 * winLiftBay + 0.55 * trapDropBay) * omega * gammaEv * gammaAnc;
        } else {
          var pnlBonus = Math.max(-0.03, Math.min(0.045, (kAvgPnl - baseAvgPnl) / (Math.abs(baseAvgPnl) + 10) * 0.05));
          score = 100 * (0.85 * winLiftBay + pnlBonus) * omega * gammaEv * gammaAnc;
        }
        if (score <= 0) return;

        var prev = bestByOp[op];
        if (!prev || score > prev.score) {
          // 時間軸前後半段雙區間同向護欄（防多重檢定假陽性）
          var oosStable = false;
          if (midTime !== null) {
            var h1BaseN = 0, h1BaseG = 0, h2BaseN = 0, h2BaseG = 0;
            var h1KeptN = 0, h1KeptG = 0, h2KeptN = 0, h2KeptG = 0;
            for (var sIdx = 0; sIdx < N; sIdx++) {
              var sRow = valid[sIdx].r;
              var sTm = isoToEpochMin(sRow.open_time);
              if (sTm === null) continue;
              var sGood = l1Mode ? (sRow.is_one_shot ? 1 : 0) : (sRow.is_closing_success ? 1 : 0);
              var inKept = (sIdx >= lo && sIdx < hi);
              if (sTm <= midTime) {
                h1BaseN++; h1BaseG += sGood;
                if (inKept) { h1KeptN++; h1KeptG += sGood; }
              } else {
                h2BaseN++; h2BaseG += sGood;
                if (inKept) { h2KeptN++; h2KeptG += sGood; }
              }
            }
            if (h1KeptN >= 5 && h2KeptN >= 5 && h1BaseN > 0 && h2BaseN > 0) {
              var l1Half = (h1KeptG / h1KeptN) - (h1BaseG / h1BaseN);
              var l2Half = (h2KeptG / h2KeptN) - (h2BaseG / h2BaseN);
              if (strictMultiTest) {
                // 多參數檔位多重檢定：強制要求前後半段皆同向正向才可入榜
                if (l1Half < 0 || l2Half < 0) return;
              } else {
                if (l1Half < -0.02 || l2Half < -0.02) return;
              }
              oosStable = (l1Half >= 0 && l2Half >= 0);
            } else if (strictMultiTest) {
              return;
            }
          }

          // 僅對勝出候選計算 newWorstMae，省去無效掃描
          var newWorstMae = 0;
          for (var u = lo; u < hi; u++) {
            var rm = valid[u].r.basket_mae_money;
            var mv = Number.isFinite(Number(rm)) ? (rm > 0 ? -rm : rm) : 0;
            if (mv < newWorstMae) newWorstMae = mv;
          }
          bestByOp[op] = {
            tf: tf,
            key: key,
            op: op,
            v1: v1,
            v2: v2,
            presetId: presetId,
            presetLabel: presetLabel,
            params: paramsObj,
            paramsHash: pHash,
            strictMultiTest: strictMultiTest,
            score: score,
            oosStable: oosStable,
            covered: N,
            kept: kept,
            blocked: blocked,
            blockedBad: baseBad - kBad,
            killedGood: baseGood - kGood,
            baseWinRate: baseWinRate,
            newWinRate: newWinRate,
            winLift: winLift,
            baseTrapRate: baseTrapRate,
            newTrapRate: newTrapRate,
            trapDrop: trapDrop,
            baseAvgMaxL: baseAvgMaxL,
            newAvgMaxL: kAvgMaxL,
            baseNet: baseNet,
            newNet: kNet,
            baseWorstMae: baseWorstMae,
            newWorstMae: newWorstMae
          };
        }
      };

      for (var c = 0; c < cands.length; c++) {
        var thr = cands[c];
        var isAnc = !!anchorSet[thr];
        // <= thr: [0, upperBound(vals, thr))
        var hiLe = upperBound(vals, thr);
        evalRange(0, hiLe, '<=', thr, null, isAnc);
        // >= thr: [lowerBound(vals, thr), N)
        var loGe = lowerBound(vals, thr);
        evalRange(loGe, N, '>=', thr, null, isAnc);
      }
      for (var b = 0; b < cfg.bands.length; b++) {
        var bLo = cfg.bands[b][0], bHi = cfg.bands[b][1];
        evalRange(lowerBound(vals, bLo), upperBound(vals, bHi), 'between', bLo, bHi, true);
      }

      Object.keys(bestByOp).forEach(function (opKey) {
        out.push(bestByOp[opKey]);
      });
    }
    return out;
  }

  function getCacheStats() {
    var keys = OHLC_ORDER.slice();
    var bars = 0;
    keys.forEach(function (k) { if (OHLC_CACHE[k]) bars += OHLC_CACHE[k].n; });
    return {
      entries: keys.length,
      maxEntries: MAX_OHLC_CACHE,
      urls: keys,
      totalBars: bars,
      seriesEntries: SERIES_ORDER.length
    };
  }

  global.TSA_OHLC = {
    DEFAULT_IND_PARAMS: DEFAULT_IND_PARAMS,
    PARAM_PRESETS: PARAM_PRESETS,
    normalizeIndicatorParams: normalizeIndicatorParams,
    buildParamsHash: buildParamsHash,
    extractParamsFromSet: extractParamsFromSet,
    formatIndicatorFormula: formatIndicatorFormula,
    loadManifest: loadManifest,
    loadSharedOHLC: loadSharedOHLC,
    hasSharedD1: hasSharedD1,
    loadSharedD1: loadSharedD1,
    resampleOHLC: resampleOHLC,
    mergeD1WithM5: mergeD1WithM5,
    lookupClosedBarIndex: lookupClosedBarIndex,
    computeFullIndicators: computeFullIndicators,
    computeTradeExcursion: computeTradeExcursion,
    analyzeRunEntries: analyzeRunEntries,
    mineIndicatorsForRows: mineIndicatorsForRows,
    buildBasketSlice: buildBasketSlice,
    isoToEpochMin: isoToEpochMin,
    normalizeSymbol: normalizeSymbol,
    pipSizeForSymbol: pipSizeForSymbol,
    getCacheStats: getCacheStats
  };
})(window);
