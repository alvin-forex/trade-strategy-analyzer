/**
 * TSA 數據庫瀏覽器——數據層（db-browser 死頁修復，ZCODE 2026-12-27）
 *
 * 點解有呢個檔，同埋點解唔再用 sql.js-httpvfs：
 *   舊版靠 sql.js-httpvfs 用 HEAD＋Range 逐段讀 data/tsa.db 嘅「原始位元組」。
 *   GitHub Pages 而家會對所有未壓縮檔做 gzip（db／wasm／js／csv／json 全部），
 *   瀏覽器收到嘅 HEAD 變成 Content-Encoding: gzip＋壓縮後嘅長度（2026-12-27 實測：
 *   原檔 561,152 位元組 → 152,151），worker 讀唔到檔案長度就報
 *   「Length of the file not known」，頁面即死；Range 亦會按壓縮後嘅位元組計。
 *   所以改做：開頁用一個普通 GET 成份下載（瀏覽器自動解壓，永遠係原始位元組），
 *   再用官方 sql.js 直接開。庫只有幾百 KB，之後所有查詢都喺本機做、唔上網。
 *
 * 呢個檔係明文（冇加密），所以本機測試可以真行：
 *   engine/tests/test_db_browser_db.py——用真 sql.js＋真 tsa.db 行晒下面全部查詢，
 *   同 Python sqlite3 逐個對拍。頁面（加密）只負責畫出嚟。
 *
 * 路徑一律相對於 docs/admin/db-browser.html（頁面喺 /admin/，檔案喺 /js/ 同 /data/）。
 */
(function (root, factory) {
    if (typeof module === 'object' && module.exports) module.exports = factory();
    else root.TsaDb = factory();
}(typeof self !== 'undefined' ? self : this, function (root) {
    'use strict';

    var SQLITE_HEADER = 'SQLite format 3';
    var DAY_MS = 24 * 60 * 60 * 1000;

    // 相對於 docs/admin/ 嘅頁面
    var PATHS = {
        dbUrl: '../data/tsa.db',
        wasmUrl: '../js/vendor/sql-wasm.wasm'
    };

    // 數據快照嘅最後分析日期超過幾多日，頁面就要提示「未更新」
    var STALE_AFTER_DAYS = 7;

    // 頁面用嘅全部查詢（喺呢度集中，測試先可以逐條對拍）
    var SQL_TEXT = {
        stats: [
            'SELECT',
            '  (SELECT COUNT(*) FROM dde_scores) as total_records,',
            '  (SELECT COUNT(DISTINCT signal_id) FROM dde_scores) as unique_signals,',
            '  (SELECT COUNT(DISTINCT symbol) FROM dde_scores) as unique_symbols,',
            '  (SELECT COUNT(*) FROM batch_runs) as total_batches,',
            '  (SELECT MAX(analysis_date) FROM dde_scores) as last_analysis'
        ].join('\n'),
        symbols: 'SELECT DISTINCT symbol FROM dde_scores ORDER BY symbol',
        symbolStats: [
            'SELECT symbol, COUNT(*) as cnt, AVG(dde_score) as avg_score,',
            '       MAX(dde_score) as max_score, AVG(win_rate) as avg_wr, AVG(profit_factor) as avg_pf',
            'FROM dde_scores WHERE strategy_version = \'v5\'',
            'GROUP BY symbol ORDER BY avg_score DESC'
        ].join('\n'),
        redCards: [
            'SELECT signal_id, symbol, dde_score, red_reasons, ea, lv',
            'FROM dde_scores WHERE red_card = 1 ORDER BY dde_score DESC LIMIT 100'
        ].join('\n'),
        search: [
            'SELECT signal_id, symbol, dde_score, win_rate, profit_factor, trades, ea, lv',
            'FROM dde_scores',
            'WHERE strategy_version = \'v5\'',
            '  AND (signal_id LIKE ? OR symbol LIKE ? OR ea LIKE ?)',
            'ORDER BY dde_score DESC LIMIT 50'
        ].join('\n')
    };

    function rankingSql(symbol, version, limit) {
        var sql = [
            'SELECT signal_id, symbol, dde_score, win_rate, profit_factor, trades,',
            '       total_net_pips, max_dd_pips, red_card, ea, lv',
            'FROM dde_scores',
            'WHERE strategy_version = ?'
        ].join('\n');
        var params = [version];
        if (symbol) {
            sql += ' AND symbol = ?';
            params.push(symbol);
        }
        sql += ' ORDER BY dde_score DESC LIMIT ?';
        params.push(limit);
        return { sql: sql, params: params };
    }

    function headerOf(bytes) {
        var text = '';
        for (var i = 0; i < SQLITE_HEADER.length && i < bytes.length; i++) {
            text += String.fromCharCode(bytes[i]);
        }
        return text;
    }

    /**
     * 成份下載數據庫並用 sql.js 開。
     * opts: { initSqlJs, fetchImpl, dbUrl, wasmUrl }——測試可以逐個注入；頁面唔傳就用預設。
     * 回傳 { db, bytes, close }。
     */
    async function open(opts) {
        opts = opts || {};
        var initSqlJs = opts.initSqlJs || (root && root.initSqlJs);
        var fetchImpl = opts.fetchImpl || (typeof fetch === 'function' ? fetch : null);
        var dbUrl = opts.dbUrl || PATHS.dbUrl;
        var wasmUrl = opts.wasmUrl || PATHS.wasmUrl;

        if (typeof initSqlJs !== 'function') {
            throw new Error('sql.js 未載入（js/vendor/sql-wasm.js）');
        }
        if (typeof fetchImpl !== 'function') {
            throw new Error('此瀏覽器不支援 fetch');
        }

        // wasm 同數據庫一齊載，唔使一個等一個
        var sqlPromise = Promise.resolve().then(function () {
            return initSqlJs({ locateFile: function () { return wasmUrl; } });
        });
        var response = await fetchImpl(dbUrl, { cache: 'no-cache' });
        if (!response.ok) {
            throw new Error('下載 ' + dbUrl + ' 失敗（HTTP ' + response.status + '）');
        }
        var bytes = new Uint8Array(await response.arrayBuffer());
        var header = headerOf(bytes);
        if (header !== SQLITE_HEADER) {
            throw new Error(dbUrl + ' 不是 SQLite 數據庫檔（檔頭：' + JSON.stringify(header) + '）');
        }

        var SQL = await sqlPromise;
        var db = new SQL.Database(bytes);
        return {
            db: db,
            bytes: bytes.length,
            close: function () { db.close(); }
        };
    }

    /** 行一條 SQL，回傳 { columns, rows }（同舊版頁面嘅 query 同一個形狀）。 */
    function query(db, sql, params) {
        if (!db) throw new Error('數據庫未初始化');
        var result = db.exec(sql, params || []);
        if (result.length === 0) return { columns: [], rows: [] };
        return { columns: result[0].columns, rows: result[0].values };
    }

    /**
     * 最後分析日期到而家相隔幾多日（整數）。日期讀唔到就回傳 null，唔扮新鮮。
     * lastAnalysis 係 YYYY-MM-DD（可帶時間），now 係毫秒時間戳。
     */
    function snapshotAgeDays(lastAnalysis, now) {
        if (!lastAnalysis) return null;
        var day = String(lastAnalysis).slice(0, 10);
        if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return null;
        return Math.floor(((now === undefined ? Date.now() : now) - Date.parse(day + 'T00:00:00Z')) / DAY_MS);
    }

    return {
        PATHS: PATHS,
        SQLITE_HEADER: SQLITE_HEADER,
        STALE_AFTER_DAYS: STALE_AFTER_DAYS,
        SQL_TEXT: SQL_TEXT,
        rankingSql: rankingSql,
        headerOf: headerOf,
        open: open,
        query: query,
        snapshotAgeDays: snapshotAgeDays
    };
}));
