/* ============================================================
   BT 研發檔案庫 — WP-BT3 前端（Vanilla ES2020，零依賴、零 CDN）
   數據一律 fetch() 自 ../data/bt_registry/，HTML 唔內嵌任何交易明細。
   四層：總覽（篩選＋KPI＋回測清單）→ 血統（#sec-lineage）→ 防禦（#sec-defense）
   ＋排行榜（#sec-indicators）→ 圖表覆盤掛點（#sec-chart）＋原始明細（#sec-raw）。
   URL state 契約（WP-BT4 共用）：
     ?run=<run_id>&basket=<basket_id>&family=<ea_family>&symbol=<SYM>&tf=<TF>&verdict=<V>#<sec-id>
   ============================================================ */
(function () {
  'use strict';

  var DATA = '../data/bt_registry/';
  var REDLINE = 20;                       // MaxDD 紅線（%），同 strategy_campaigns.risk_redline_dd_pct 預設一致
  var PAGE = 200;                         // 回測清單每次顯示行數
  var RAW_PAGE = 500;                     // 逐筆明細每次渲染行數

  var S = {                               // URL state（唯一真相）
    run: '', basket: '', family: '', symbol: '', tf: '', batch: '', verdict: ''
  };
  var D = {                               // 已載入數據
    index: null, runs: [], runsById: {}, setById: {}, campaignsById: {},
    sets: {},                              // sha12 -> groups json
    whatif: {}, board: {}, runDetail: {}
  };
  var sortKey = 'net_profit', sortDir = -1;
  var rawSortKey = 'order_no', rawSortDir = 1;
  var boardScope = 'L1';
  var boardGroup = '';
  var shown = PAGE;

  // ---------- 小工具 ----------
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function num(v, nd) {
    if (v === null || v === undefined || v === '' || isNaN(v)) return '—';
    return Number(v).toLocaleString(undefined, { minimumFractionDigits: nd === undefined ? 2 : nd, maximumFractionDigits: nd === undefined ? 2 : nd });
  }
  function int(v) { return (v === null || v === undefined || v === '') ? '—' : Number(v).toLocaleString(); }
  function esc(s) { return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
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
    return { entry_params: '入口', grid_lot_params: '網格手數', exit_risk_params: '出場風控', session_filter_params: '時段過濾', other_params: '其他' }[g] || g;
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
  function rowsOf(block) {                 // {"cols":[...],"rows":[[...]]} -> [{col: val}]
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
    n.className = 'status' + (isErr ? ' err' : '');
    n.textContent = text;
  }

  // ---------- URL state ----------
  function readState() {
    var q = new URLSearchParams(location.search);
    ['run', 'basket', 'family', 'symbol', 'tf', 'batch', 'verdict'].forEach(function (k) { S[k] = q.get(k) || ''; });
  }
  function writeState() {
    var q = new URLSearchParams(), k;
    for (k in S) if (S[k]) q.set(k, S[k]);
    var url = location.pathname + (q.toString() ? '?' + q.toString() : '') + location.hash;
    try { history.replaceState(null, '', url); } catch (e) { /* file:// 或者 embed 限制：維持現狀 */ }
  }

  // ---------- 載入 ----------
  function loadAll() {
    getJSON(DATA + 'index.json').then(function (idx) {
      D.index = idx;
      D.setById = {};
      idx.sets.forEach(function (s) { D.setById[s.sha12] = s; });
      D.campaignsById = {};
      rowsOf(idx.campaigns).forEach(function (c) { D.campaignsById[c.campaign_id] = c; });
      $('m-asof').textContent = (idx.meta.generated_at || '').slice(0, 10);
      $('m-sets').textContent = int(idx.meta.n_sets);
      $('m-batches').textContent = int(idx.batches.length);
      var jobs = [];
      idx.batches.forEach(function (b) { (b.files || [b.file]).forEach(function (f) { jobs.push(getJSON(DATA + f)); }); });
      return Promise.all(jobs);
    }).then(function (blocks) {
      D.runs = [];
      blocks.forEach(function (blk) { D.runs = D.runs.concat(rowsOf(blk)); });
      D.runsById = {};
      D.runs.forEach(function (r) { D.runsById[r.run_id] = r; });
      $('m-runs').textContent = int(D.runs.length);
      fillFilters();
      bindFilters();
      renderRunTable();
      renderBoardList();
      if (S.run && D.runsById[S.run]) selectRun(S.run, true);
      else if (S.run) setStatus('run-status', '網址指明嘅回測 ' + S.run + ' 唔喺公開層。', true);
      if (S.basket && D.runDetail[S.run]) selectBasket(S.basket, true);
    }).catch(function (e) {
      setStatus('run-status', '載入回測摘要失敗：' + e.message + '（請確認 docs/data/bt_registry/ 已匯出）', true);
    });
  }

  function fillFilters() {
    var fam = {}, sym = {}, tf = {}, bat = {};
    D.runs.forEach(function (r) { fam[r.ea_name] = 1; sym[r.symbol] = 1; tf[r.tf] = 1; bat[r.batch_id] = 1; });
    function fill(id, keys, cur) {
      var sel = $(id), arr = Object.keys(keys).sort();
      arr.forEach(function (k) { var o = el('option', '', k); o.value = k; sel.appendChild(o); });
      if (cur && arr.indexOf(cur) >= 0) sel.value = cur;
    }
    fill('f-family', fam, S.family); fill('f-symbol', sym, S.symbol); fill('f-tf', tf, S.tf); fill('f-batch', bat, S.batch);
    if (S.verdict) {
      var pills = document.querySelectorAll('#f-verdict .pill');
      for (var i = 0; i < pills.length; i++) pills[i].classList.toggle('active', pills[i].getAttribute('data-verdict') === S.verdict);
    }
  }

  function bindFilters() {
    [['f-family', 'family'], ['f-symbol', 'symbol'], ['f-tf', 'tf'], ['f-batch', 'batch']].forEach(function (p) {
      $(p[0]).addEventListener('change', function () { S[p[1]] = this.value; writeState(); refresh(); });
    });
    var pills = document.querySelectorAll('#f-verdict .pill');
    for (var i = 0; i < pills.length; i++) {
      pills[i].addEventListener('click', function () {
        for (var j = 0; j < pills.length; j++) pills[j].classList.toggle('active', pills[j] === this);
        S.verdict = this.getAttribute('data-verdict');
        writeState(); refresh();
      });
    }
    $('copy-link').addEventListener('click', copyLink);
  }

  function copyLink() {
    var url = location.href, done = function () { setStatus('run-status', '已複製視圖連結。'); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(done, function () { fallbackCopy(url, done); });
    } else fallbackCopy(url, done);
  }
  function fallbackCopy(text, done) {
    var ta = el('textarea'); ta.value = text; ta.setAttribute('readonly', '');
    ta.style.position = 'fixed'; ta.style.left = '-9999px';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); done(); } catch (e) { setStatus('run-status', '複製失敗，請手動複製網址列。', true); }
    document.body.removeChild(ta);
  }

  // ---------- 第 1 層：篩選＋KPI＋回測清單 ----------
  function matched(onlyWithTrades) {
    return D.runs.filter(function (r) {
      if (S.family && r.ea_name !== S.family) return false;
      if (S.symbol && r.symbol !== S.symbol) return false;
      if (S.tf && r.tf !== S.tf) return false;
      if (S.batch && r.batch_id !== S.batch) return false;
      if (S.verdict === 'TOP3') { if (!Number(r.top3_flag)) return false; }
      else if (S.verdict && String(r.verdict || '').indexOf(S.verdict) !== 0) return false;
      return !onlyWithTrades || Number(r.n_trades) > 0 || S.verdict === 'RETIRED';
    });
  }
  function filtered() { return matched(true); }
  function usd(v) {
    if (v === null || v === undefined || v === '' || isNaN(v)) return '—';
    return Math.abs(Number(v)) >= 1000 ? num(v, 0) : num(v, 2);
  }
  function sum(rows, k) { return rows.reduce(function (a, r) { var v = Number(r[k]); return a + (isNaN(v) ? 0 : v); }, 0); }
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
    ['run_id', '回測', 'sticky'], ['ea_name', 'EA 家族'], ['symbol', '品種'], ['tf', '週期'], ['verdict', '裁決'],
    ['n_trades', '交易', 'num'], ['net_profit', '淨利', 'num'], ['net_ex_top3', '剔除 Top 3', 'num'], ['profit_factor', 'PF', 'num'],
    ['max_dd_pct', 'MaxDD', 'num'], ['max_dd_duration_days', '最長水下日', 'num'], ['top3_flag', '極端', '']
  ];
  function renderRunTable() {
    var rows = filtered();
    renderKpis(rows);
    rows.sort(function (a, b) {
      var x = a[sortKey], y = b[sortKey];
      if (typeof x === 'string') return x < y ? -sortDir : x > y ? sortDir : 0;
      return ((Number(x) || 0) - (Number(y) || 0)) * sortDir;
    });
    $('run-table').tHead.innerHTML = '<tr>' + RUN_COLS.map(function (c) {
      return '<th class="' + c[2] + '" data-k="' + c[0] + '" aria-sort="' + (sortKey === c[0] ? (sortDir > 0 ? 'ascending' : 'descending') : 'none') + '">' + esc(c[1]) + (sortKey === c[0] ? (sortDir > 0 ? ' ▲' : ' ▼') : '') + '</th>';
    }).join('') + '</tr>';
    var body = $('run-table').tBodies[0];
    body.innerHTML = '';
    var part = rows.slice(0, shown);
    part.forEach(function (r) {
      var tr = el('tr', 'click' + (r.run_id === S.run ? ' sel' : ''));
      tr.setAttribute('data-run', r.run_id);
      tr.innerHTML = RUN_COLS.map(function (c) {
        var v = r[c[0]];
        if (c[0] === 'run_id') return '<td class="sticky wrap">' + esc(v) + '</td>';
        if (c[0] === 'verdict') return '<td>' + verdictBadge(v) + '</td>';
        if (c[0] === 'top3_flag') return '<td>' + (Number(v) ? badge('⚠️', 'warn') : '') + '</td>';
        if (c[0] === 'n_trades') return '<td class="num">' + int(v) + '</td>';
        if (c[0] === 'max_dd_pct') return '<td class="num">' + num(v) + '%' + (Number(v) > REDLINE ? ' ' + badge('超線', 'bad') : '') + '</td>';
        if (c[2] === 'num') return '<td class="num">' + num(v) + '</td>';
        return '<td>' + esc(v === null || v === undefined ? '' : v) + '</td>';
      }).join('');
      tr.addEventListener('click', function () { selectRun(r.run_id, false); });
      body.appendChild(tr);
    });
    var msg = rows.length ? '共 ' + rows.length + ' 個回測' + (rows.length > shown ? '，顯示首 ' + shown + ' 個' : '') + '；點欄位標題可排序。' : '冇符合篩選嘅回測。';
    if (S.run && D.runsById[S.run]) msg += ' 已揀回測：' + S.run + (rows.some(function (r) { return r.run_id === S.run; }) ? '' : '（唔喺目前清單嗰部分）');
    setStatus('run-status', msg);
    var old = $('more-runs');
    if (old) old.parentNode.removeChild(old);
    if (rows.length > shown) {
      var b = el('button', 'btn more', '載入更多（仲有 ' + (rows.length - shown) + ' 個）');
      b.id = 'more-runs';
      b.addEventListener('click', function () { shown += PAGE; renderRunTable(); });
      $('run-status').parentNode.insertBefore(b, $('run-status').nextSibling);
    }
  }
  $('run-table').tHead.addEventListener('click', function (e) {
    var th = e.target.closest('th[data-k]');
    if (!th) return;
    var k = th.getAttribute('data-k');
    if (sortKey === k) sortDir = -sortDir; else { sortKey = k; sortDir = (k === 'run_id' || k === 'ea_name' || k === 'symbol' || k === 'tf') ? 1 : -1; }
    renderRunTable();
  });

  function refresh() { shown = PAGE; renderRunTable(); }

  // ---------- 揀回測 ----------
  function selectRun(rid, fromUrl) {
    S.run = rid;
    if (!fromUrl) { S.basket = ''; writeState(); }
    renderRunTable();
    renderLineage(rid);
    renderDefense(rid);
    loadRunDetail(rid).then(function () { renderChart(rid); renderRaw(rid); if (S.basket) selectBasket(S.basket, true); });
  }
  function loadRunDetail(rid) {
    if (D.runDetail[rid]) return Promise.resolve(D.runDetail[rid]);
    return getJSON(DATA + 'runs/' + encodeURIComponent(rid) + '.json').then(function (head) {
      var trades = rowsOf(head.trades || { cols: head.trades_cols || [], rows: [] });
      var parts = head.trades_parts || [], jobs = parts.map(function (p) { return getJSON(DATA + p); });
      return Promise.all(jobs).then(function (blocks) {
        blocks.forEach(function (b) { trades = trades.concat(rowsOf(b)); });
        D.runDetail[rid] = { head: head, baskets: rowsOf(head.baskets), trades: trades };
        return D.runDetail[rid];
      });
    });
  }

  // ---------- 第 2 層：初心＋血統 ----------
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
        rows.push('<tr><td>' + esc(k) + '</td><td class="wrap">' + esc(cur[k]) + '</td>' + (parentGroups ? '<td class="wrap">' + (par[k] === undefined ? '<span class="chg">（新增）</span>' : esc(par[k])) + '</td>' : '') + '</tr>');
      });
      if (rows.length) { html += '<tr><td class="diff-group" colspan="' + (parentGroups ? 3 : 2) + '">' + esc(groupLabel(g)) + '</td></tr>' + rows.join(''); n += rows.length; }
    });
    if (!n) return '<p class="note">冇差異。</p>';
    return '<div class="tw"><table class="t"><thead><tr><th>參數</th><th class="wrap">這一版</th>' + (parentGroups ? '<th class="wrap">上一版</th>' : '') + '</tr></thead><tbody>' + html + '</tbody></table></div>';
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
      html += '<div class="card"><div class="k">這個回測用嘅 .set</div><div class="v">' + esc(meta.name || sha12) + '</div>' +
        '<p>指紋 ' + esc(sha12) + '；類型 ' + esc(meta.archetype) + '；首跑 ' + esc(meta.first_start || '—') + '</p>' +
        '<div class="actions"><a class="btn" href="' + DATA + 'sets/' + esc(sha12) + '.set" download="' + esc(sha12) + '.set">⬇ 下載原版 .set</a>' +
        '<button class="btn" type="button" id="copy-set">📋 複製標準化 .set</button></div></div>';
    }
    html += '</div><h3>血統樹</h3>';
    var chain = [], cur = meta, guard = 0;
    while (cur && guard++ < 30) { chain.unshift(cur); cur = cur.parent ? D.setById[cur.parent] : null; }
    var kids = D.index.sets.filter(function (s) { return s.parent === sha12; });
    html += '<ul class="tree">';
    chain.forEach(function (s, i) {
      html += '<li class="' + (i === 0 ? 'root ' : '') + (s.sha12 === sha12 ? 'cur' : '') + '"><a href="#" data-set="' + esc(s.sha12) + '">' + esc(s.name || s.sha12) + '</a> ' + badge(s.sha12, 'grey') + ' ' + esc(s.first_start || '') + '</li>';
    });
    kids.forEach(function (s) {
      html += '<li><a href="#" data-set="' + esc(s.sha12) + '">' + esc(s.name || s.sha12) + '</a> ' + badge(s.sha12, 'grey') + (s.first_start ? ' ' + esc(s.first_start) : '') + '</li>';
    });
    html += '</ul><div id="set-detail" class="status">正在載入參數…</div>';
    box.innerHTML = html;
    if (meta) {
      $('copy-set').addEventListener('click', function () {
        getText(DATA + 'sets/' + sha12 + '.set').then(function (t) { fallbackCopy(t.replace(/\r+\n/g, '\n'), function () { setStatus('set-detail', '已複製標準化 .set（換行統一）。'); }); })
          .catch(function (e) { setStatus('set-detail', '複製失敗：' + e.message, true); });
      });
      box.querySelectorAll('a[data-set]').forEach(function (a) {
        a.addEventListener('click', function (e) { e.preventDefault(); showSet(a.getAttribute('data-set'), sha12); });
      });
      showSet(sha12, sha12);
    } else setStatus('set-detail', '呢個回測冇 .set 指紋。', true);
  }
  function showSet(target, current) {
    var meta = D.setById[target];
    loadSet(target).then(function (g) {
      var parentSha = meta && meta.parent, pr = parentSha ? loadSet(parentSha) : Promise.resolve(null);
      return pr.then(function (pg) {
        var box = $('set-detail');
        box.className = '';
        var isCur = target === current;
        var html = '<h3>' + esc(meta.name || target) + (isCur ? '（這個回測用嘅版本）' : '（樹上其他版本）') + '</h3>';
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
        } else html += '<p class="note">呢個版本冇配到父代（冇同家族較早、參數差異細過 40% 嘅版本），或者本身就係第一版。</p>';
        html += '<div class="actions"><button class="btn" type="button" id="all-params">展開全量參數（五組）</button>' + (parentSha ? ' <span class="note">父代：' + esc(meta.parent) + '</span>' : '') + '</div><div id="all-params-box"></div>';
        box.innerHTML = html;
        $('all-params').addEventListener('click', function () {
          var b = $('all-params-box');
          if (b.innerHTML) { b.innerHTML = ''; return; }
          b.innerHTML = paramTable(g.groups, pg ? pg.groups : null, false);
        });
      });
    }).catch(function (e) { setStatus('set-detail', '載入參數失敗：' + e.message, true); });
  }

  // ---------- 第 3 層：防禦模擬 ----------
  var WI_ORDER = ['base', 'basket_sl', 'account_sl', 'lot_charge', 'hedge', 'cop', 'col'];
  var WI_LABEL = { base: '原始（Base）', basket_sl: '籃子止損', account_sl: '帳戶止損', lot_charge: '蓄力手數', hedge: 'Flash Pro 對沖', cop: '跟勝 CoP', col: '跟虧 CoL' };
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
    var box = $('defense-body');
    if (!D.runsById[rid]) { setStatus('defense-body', '未揀回測。'); return; }
    if ((D.index.whatif_runs || []).indexOf(rid) < 0) { setStatus('defense-body', '呢個回測未有防禦模擬結果（只有常駐嘅回測先有）。'); return; }
    setStatus('defense-body', '正在載入防禦模擬…');
    getJSON(DATA + 'whatif/' + encodeURIComponent(rid) + '.json').then(function (blk) {
      var rows = rowsOf(blk), by = {};
      rows.forEach(function (r) { (by[r.variant] = by[r.variant] || []).push(r); });
      var html = '', cards = '';
      WI_ORDER.forEach(function (v) {
        if (!by[v]) return;
        html += '<tr><td class="diff-group" colspan="8">' + esc(WI_LABEL[v] || v) + '</td></tr>';
        by[v].forEach(function (r) {
          var cells = [esc(wiRule(r)), num(r.net), num(r.pf), num(r.expectancy), num(r.max_dd_pct) + '%', int(r.n_trades), esc(wiNote(r)), coverBadge(r.bars_cover) + ' ' + esc(r.path_precision || '')];
          html += '<tr><td>' + cells.join('</td><td>') + '</td></tr>';
          cards += '<div class="card"><div class="k">' + esc(WI_LABEL[v] || v) + '</div><div class="v">' + esc(wiRule(r)) + '</div><p>淨利 ' + num(r.net) + '｜PF ' + num(r.pf) + '｜MaxDD ' + num(r.max_dd_pct) + '%｜' + int(r.n_trades) + ' 筆</p><p>' + esc(wiNote(r)) + '</p><p>' + coverBadge(r.bars_cover) + ' ' + esc(r.path_precision || '') + '</p></div>';
        });
      });
      $('defense-body').className = '';
      $('defense-body').innerHTML = '<div class="tw wide wi-table"><table class="t"><thead><tr><th>規則</th><th class="num">淨利</th><th class="num">PF</th><th class="num">Expectancy</th><th class="num">MaxDD</th><th class="num">筆數</th><th class="wrap">備註</th><th>K 線覆蓋</th></tr></thead><tbody>' + html + '</tbody></table></div><div class="wi-cards">' + cards + '</div>';
    }).catch(function (e) { setStatus('defense-body', '載入防禦模擬失敗：' + e.message, true); });
  }

  // ---------- 第 3 層：排行榜 ----------
  function renderBoardList() {
    var files = D.index.board_files || [], sel = $('board-group');
    if (!files.length) { setStatus('board-body', '未有排行榜數據。'); return; }
    sel.innerHTML = files.map(function (f) { return '<option value="' + esc(f.group_key) + '">' + esc(f.group_key) + '（' + int(f.n_rows) + ' 行）</option>'; }).join('');
    var biggest = files.slice().sort(function (x, y) { return y.n_rows - x.n_rows; })[0].group_key;
    var want = boardGroup || (S.run && D.runsById[S.run] ? D.runsById[S.run].ea_name : '') || biggest;
    if (!files.some(function (f) { return f.group_key === want; })) want = biggest;
    sel.value = want;
    boardGroup = want;
    loadBoard(boardScope);
  }
  function loadBoard(scope) {
    if (!D.index) return;
    var box = $('board-body'), f = (D.index.board_files || []).filter(function (x) { return x.group_key === boardGroup; })[0];
    if (!f) { setStatus('board-body', '未有排行榜數據。'); return; }
    setStatus('board-body', '正在載入排行榜…');
    var p = D.board[f.group_key] ? Promise.resolve(D.board[f.group_key]) : getJSON(DATA + f.file).then(function (b) { D.board[f.group_key] = rowsOf(b); return D.board[f.group_key]; });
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

  // ---------- 第 4 層：圖表覆盤掛點＋原始明細 ----------
  function basketLabel(b) { return String(b.basket_id || '').replace(/^.*:/, '#' ); }
  function renderChart(rid) {
    var d = D.runDetail[rid], box = $('chart-body');
    if (!d) { setStatus('chart-body', '這個回測冇常駐明細。'); return; }
    box.className = '';
    var html = '<div class="tw wide chart-basket-list"><table class="t"><thead><tr><th>籃</th><th>方向</th><th class="num">層數</th><th class="num">張</th><th>開倉</th><th>平倉</th><th class="num">淨利</th><th class="num">最大浮虧</th><th>路徑</th></tr></thead><tbody>';
    d.baskets.forEach(function (b) {
      html += '<tr class="click' + (b.basket_id === S.basket ? ' sel' : '') + '" data-basket="' + esc(b.basket_id) + '"><td>' + esc(basketLabel(b)) + '</td><td>' + esc(b.direction) + '</td><td class="num">' + int(b.max_layer) + '</td><td class="num">' + int(b.n_orders) + '</td><td>' + esc(b.open_time) + '</td><td>' + esc(b.close_time) + '</td><td class="num">' + num(b.net_profit) + '</td><td class="num">' + num(b.basket_mae_money) + '</td><td>' + esc(b.mfe_mae_source || '') + '</td></tr>';
    });
    html += '</tbody></table></div><div id="basket-pick" class="note" aria-live="polite">' + (S.basket ? '已揀籃子 ' + esc(S.basket) + '。' : '點一個籃子，網址會記住佢。') + 'K 線覆盤器由 WP-BT4 接入呢個位置，會直接用 ?run=…&basket=… 嘅網址參數開圖。</div>';
    box.innerHTML = html;
    box.querySelectorAll('tr[data-basket]').forEach(function (tr) {
      tr.addEventListener('click', function () { selectBasket(tr.getAttribute('data-basket'), false); });
    });
    if (window.BT_CHART && window.BT_CHART.onRun) window.BT_CHART.onRun(rid, S.basket);
  }
  function selectBasket(bid, fromUrl) {
    S.basket = bid;
    if (!fromUrl) writeState();
    if (window.BT_CHART && S.run) window.BT_CHART.show(S.run, bid);
    var box = $('chart-body');
    box.querySelectorAll('tr[data-basket]').forEach(function (tr) { tr.classList.toggle('sel', tr.getAttribute('data-basket') === bid); });
    var n = $('basket-pick');
    if (n) n.textContent = '已揀籃子 ' + bid + '。K 線覆盤器由 WP-BT4 接入呢個位置，會直接用 ?run=…&basket=… 嘅網址參數開圖。';
  }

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
  var rawShown = RAW_PAGE;
  function rawRows() {
    var d = D.runDetail[S.run];
    if (!d) return [];
    var kw = ($('raw-filter').value || '').trim().toLowerCase();
    var rows = d.trades.filter(function (t) {
      if (!kw) return true;
      return RAW_COLS.some(function (c) { return String(t[c[0]] === null || t[c[0]] === undefined ? '' : t[c[0]]).toLowerCase().indexOf(kw) >= 0; });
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
    if (!D.runDetail[rid]) { setStatus('raw-body', '這個回測冇常駐明細。'); $('raw-count').textContent = ''; return; }
    var rows = rawRows(), part = rows.slice(0, rawShown);
    var html = '<div class="tw wide"><table class="t" id="raw-table"><thead><tr>' + RAW_COLS.map(function (c) {
      return '<th data-k="' + c[0] + '" aria-sort="' + (rawSortKey === c[0] ? (rawSortDir > 0 ? 'ascending' : 'descending') : 'none') + '">' + esc(c[1]) + (rawSortKey === c[0] ? (rawSortDir > 0 ? ' ▲' : ' ▼') : '') + '</th>';
    }).join('') + '</tr></thead><tbody>';
    part.forEach(function (t) {
      html += '<tr>' + RAW_COLS.map(function (c) {
        var v = t[c[0]];
        if (c[0] === 'net_profit' || c[0] === 'profit_raw' || c[0] === 'balance_residual') return '<td class="num">' + num(v) + '</td>';
        if (c[0] === 'lots' || c[0] === 'open_price' || c[0] === 'close_price') return '<td class="num">' + (v === null || v === undefined ? '—' : String(v)) + '</td>';
        if (c[0] === 'macd_diff_inc') return '<td>' + (v === 1 || v === true ? badge('↑', 'ok') : v === 0 || v === false ? badge('↓', 'bad') : '—') + '</td>';
        if (c[0] === 'vlt_rising') return '<td>' + (v === 1 || v === true ? badge('升', 'warn') : v === 0 || v === false ? badge('跌', 'info') : '—') + '</td>';
        if (c[0] === 'tunnel_bull' || c[0] === 'tunnel_bear') return '<td>' + (v === 1 || v === true ? badge('是', 'ok') : v === 0 || v === false ? '—' : '—') + '</td>';
        if (c[0] === 'regime') return '<td>' + (v ? badge(v, v === 'strong_up' ? 'ok' : v === 'strong_down' ? 'bad' : '') : '—') + '</td>';
        if (c[0] === 'stc_k' || c[0] === 'stc_d' || c[0] === 'rsi' || c[0] === 'adx' || c[0] === 'di_diff' || c[0] === 'atr_points' || c[0] === 'hl_avg_points' || c[0] === 'bb_dist_upper_pips' || c[0] === 'bb_dist_lower_pips' || c[0] === 'bb_pos' || c[0] === 'nbar_hl_pips' || c[0] === 'ccy_base' || c[0] === 'ccy_quote' || c[0] === 'ccy_diff' || c[0] === 'corr' || c[0] === 'maxccy_count') return '<td class="num">' + (v === null || v === undefined ? '—' : num(v, 1)) + '</td>';
        return '<td>' + esc(v === null || v === undefined ? '' : v) + '</td>';
      }).join('') + '</tr>';
    });
    html += '</tbody></table></div>';
    box.className = '';
    box.innerHTML = html;
    $('raw-count').textContent = '符合 ' + rows.length + ' 筆' + (rows.length > rawShown ? '，顯示首 ' + rawShown + ' 筆' : '');
    var old = $('more-raw');
    if (old) old.parentNode.removeChild(old);
    if (rows.length > rawShown) {
      var b = el('button', 'btn more', '載入更多（仲有 ' + (rows.length - rawShown) + ' 筆）');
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
      var a = el('a'); a.href = URL.createObjectURL(blob); a.download = 'bt_trades_' + S.run + '.csv';
      document.body.appendChild(a); a.click();
      setTimeout(function () { URL.revokeObjectURL(a.href); a.parentNode.removeChild(a); }, 1000);
    });
  }

  // ---------- 章節列高亮 ----------
  function bindSecnav() {
    if (!('IntersectionObserver' in window)) return;
    var links = document.querySelectorAll('.secnav a[data-sec]');
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting) return;
        links.forEach(function (a) { a.removeAttribute('aria-current'); });
        var a = document.querySelector('.secnav a[data-sec="' + en.target.id + '"]');
        if (a) a.setAttribute('aria-current', 'true');
      });
    }, { rootMargin: '-40% 0px -55% 0px', threshold: 0 });
    document.querySelectorAll('.section[id]').forEach(function (s) { io.observe(s); });
  }

  // ---------- 主題（WP-BT4 直接訂閱） ----------
  var themeCbs = [];
  function onThemeChange(cb) { themeCbs.push(cb); return function () { themeCbs = themeCbs.filter(function (f) { return f !== cb; }); }; }
  function currentTheme() { return document.documentElement.getAttribute('data-theme') || 'dark'; }
  function fireTheme() { var t = currentTheme(); themeCbs.forEach(function (f) { try { f(t); } catch (e) { /* 一個訂閱者出錯唔影響其他 */ } }); }
  if ('MutationObserver' in window) {
    new MutationObserver(fireTheme).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  }
  window.addEventListener('tsa-theme-change', fireTheme);
  window.BT_ON_THEME_CHANGE = onThemeChange;     // WP-BT4 Canvas 重繪掛鈎
  window.BT_GET_INDEX = function () { return D.index; };
  window.BT_GET_RUN = function (rid) { return D.runsById[rid] || null; };
  window.BT_SELECT_BASKET = selectBasket;
  window.BT_STATE = S;

  // ---------- 啟動 ----------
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
  bindRaw();
  bindSecnav();
  bindBoardTabs();
  loadAll();
})();
