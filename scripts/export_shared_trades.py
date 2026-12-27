#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
方案 A：全量回測整數差值壓縮交易包匯出器（scripts/export_shared_trades.py）
從本機 data/bt_registry.db 讀取所有有交易的回測（bt_baskets + bt_trades），
按 batch_id 分包並以整數差值（Delta-Encoded JSON + Gzip level 9）輸出至
docs/data/bt_trades/，供前端瀏覽器以原生 DecompressionStream('gzip') 按需解壓。

用法：
  python scripts/export_shared_trades.py
  python scripts/export_shared_trades.py --max-pack-mb 1.8 --verify-samples 20
"""
from __future__ import annotations

import argparse
import datetime
import gzip
import json
import os
import pathlib
import re
import sqlite3
import sys
import time
from collections import defaultdict
from typing import Dict, List, Optional, Sequence, Tuple

REPO = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_DB = REPO / "data" / "bt_registry.db"
DEFAULT_OUT = REPO / "docs" / "data" / "bt_trades"

DIR_MAP = {"buy": 0, "sell": 1}
DIR_REV = ("buy", "sell")

ADD_TYPE_MAP = {
    "FIRST": 0,
    "AVERAGING_DOWN": 1,
    "PYRAMID_ADD": 2,
    "HEDGE": 3,
}
ADD_TYPE_REV = ("FIRST", "AVERAGING_DOWN", "PYRAMID_ADD", "HEDGE")

B_COLS = [
    "id_suf", "dir", "dt_open", "dur", "n_orders", "max_layer",
    "lots_x100", "net_x100", "be_xS", "mae_m_x100", "mae_p_x10",
]
T_COLS = [
    "b_idx", "order_no", "dir", "lots_x100", "dt_open", "dur",
    "dp_open", "dp_close", "net_x100", "b_seq", "add_code",
]

PRIVATE_MARKERS = (
    "SetFilePath", "CPUName", "CPUCores", "Intel(R) Core",
    "C:\\Users\\", "C:\\\\Users\\\\",
)
_SLUG_RE = re.compile(r"[^A-Za-z0-9]+")
_EPOCH_CACHE: Dict[str, int] = {}


def _slug(text: str) -> str:
    return _SLUG_RE.sub("-", text).strip("-").lower()


def iso_to_epoch_min(ts: str) -> int:
    v = _EPOCH_CACHE.get(ts)
    if v is not None:
        return v
    dt = datetime.datetime(
        int(ts[0:4]), int(ts[5:7]), int(ts[8:10]),
        int(ts[11:13]), int(ts[14:16]),
        tzinfo=datetime.timezone.utc,
    )
    v = int(dt.timestamp() // 60)
    _EPOCH_CACHE[ts] = v
    return v


def epoch_min_to_iso(m: int) -> str:
    dt = datetime.datetime.fromtimestamp(m * 60, tz=datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M")


def _assert_public(raw: bytes, name: str) -> None:
    text = raw.decode("utf-8", errors="replace")
    for marker in PRIVATE_MARKERS:
        if marker in text:
            raise ValueError(f"PAGES-GATE violation in {name}: found {marker!r}")


def _dump_compact(obj: object) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def encode_run(
    run_id: str,
    digits: int,
    baskets: Sequence[Tuple],
    trades: Sequence[Tuple],
) -> Dict[str, object]:
    """Encode one run's baskets and trades using integer delta encoding."""
    scale = 10 ** digits
    prefix_len = len(run_id) + 1  # "<run_id>:"

    b_rows: List[List[Optional[int]]] = []
    basket_idx_map: Dict[str, int] = {}
    bt0 = 0
    prev_b_open = 0

    for i, row in enumerate(baskets):
        (bid, direction, open_t, close_t, n_orders, max_layer,
         total_lots, net_profit, be_price, mae_money, mae_pips) = row
        basket_idx_map[bid] = i
        suf_str = bid[prefix_len:] if bid.startswith(run_id + ":") else bid
        id_suf = int(suf_str)
        d_code = DIR_MAP[direction]
        o_min = iso_to_epoch_min(open_t)
        c_min = iso_to_epoch_min(close_t)
        if i == 0:
            bt0 = o_min
            dt_open = 0
        else:
            dt_open = o_min - prev_b_open
        prev_b_open = o_min
        dur = c_min - o_min

        be_int = int(round(be_price * scale)) if be_price is not None else None
        mae_m_int = int(round(mae_money * 100)) if mae_money is not None else None
        mae_p_int = int(round(mae_pips * 10)) if mae_pips is not None else None

        b_rows.append([
            id_suf,
            d_code,
            dt_open,
            dur,
            int(n_orders),
            int(max_layer),
            int(round(total_lots * 100)),
            int(round(net_profit * 100)),
            be_int,
            mae_m_int,
            mae_p_int,
        ])

    t_rows: List[List[int]] = []
    tt0 = 0
    tp0 = 0
    prev_t_open = 0
    prev_p_open = 0

    for i, row in enumerate(trades):
        (bid, order_no, direction, lots, open_t, close_t,
         open_p, close_p, net_profit, b_seq, add_type) = row
        b_idx = basket_idx_map[bid]
        d_code = DIR_MAP[direction]
        o_min = iso_to_epoch_min(open_t)
        c_min = iso_to_epoch_min(close_t)
        p_open = int(round(open_p * scale))
        p_close = int(round(close_p * scale))

        if i == 0:
            tt0 = o_min
            tp0 = p_open
            dt_open = 0
            dp_open = 0
        else:
            dt_open = o_min - prev_t_open
            dp_open = p_open - prev_p_open
        prev_t_open = o_min
        prev_p_open = p_open

        dur = c_min - o_min
        dp_close = p_close - p_open
        add_code = ADD_TYPE_MAP.get(add_type or "FIRST", 0)

        t_rows.append([
            b_idx,
            int(order_no),
            d_code,
            int(round(lots * 100)),
            dt_open,
            dur,
            dp_open,
            dp_close,
            int(round(net_profit * 100)),
            int(b_seq),
            add_code,
        ])

    return {
        "s": scale,
        "bt0": bt0,
        "b": b_rows,
        "tt0": tt0,
        "tp0": tp0,
        "t": t_rows,
    }


def decode_run(run_id: str, enc: Dict[str, object]) -> Tuple[List[Dict[str, object]], List[Dict[str, object]]]:
    """Reference decoder (mirrors frontend JS) for round-trip parity verification."""
    scale = int(enc["s"])
    bt0 = int(enc["bt0"])
    b_rows = enc["b"]
    baskets: List[Dict[str, object]] = []
    cur_t = bt0
    for i, r in enumerate(b_rows):
        cur_t = bt0 if i == 0 else cur_t + r[2]
        bid = f"{run_id}:{r[0]}"
        baskets.append({
            "basket_id": bid,
            "direction": DIR_REV[r[1]],
            "open_time": epoch_min_to_iso(cur_t),
            "close_time": epoch_min_to_iso(cur_t + r[3]),
            "n_orders": r[4],
            "max_layer": r[5],
            "total_lots": r[6] / 100.0,
            "net_profit": r[7] / 100.0,
            "break_even_price": (r[8] / scale) if r[8] is not None else None,
            "basket_mae_money": (r[9] / 100.0) if r[9] is not None else None,
            "basket_mae_pips": (r[10] / 10.0) if r[10] is not None else None,
        })

    tt0 = int(enc["tt0"])
    tp0 = int(enc["tp0"])
    t_rows = enc["t"]
    trades: List[Dict[str, object]] = []
    cur_t = tt0
    cur_p = tp0
    for i, r in enumerate(t_rows):
        cur_t = tt0 if i == 0 else cur_t + r[4]
        cur_p = tp0 if i == 0 else cur_p + r[6]
        p_close = cur_p + r[7]
        trades.append({
            "basket_id": baskets[r[0]]["basket_id"],
            "order_no": r[1],
            "direction": DIR_REV[r[2]],
            "lots": r[3] / 100.0,
            "open_time": epoch_min_to_iso(cur_t),
            "close_time": epoch_min_to_iso(cur_t + r[5]),
            "open_price": cur_p / scale,
            "close_price": p_close / scale,
            "net_profit": r[8] / 100.0,
            "basket_seq": r[9],
            "add_type": ADD_TYPE_REV[r[10]],
        })
    return baskets, trades


def verify_run_parity(
    run_id: str,
    digits: int,
    orig_baskets: Sequence[Tuple],
    orig_trades: Sequence[Tuple],
    enc: Dict[str, object],
) -> None:
    """Assert zero-drift round-trip parity on a run."""
    dec_b, dec_t = decode_run(run_id, enc)
    scale = 10 ** digits
    assert len(dec_b) == len(orig_baskets), f"{run_id}: basket count mismatch"
    assert len(dec_t) == len(orig_trades), f"{run_id}: trade count mismatch"

    for i, (ob, db) in enumerate(zip(orig_baskets, dec_b)):
        assert db["basket_id"] == ob[0], f"{run_id} b[{i}] basket_id"
        assert db["direction"] == ob[1], f"{run_id} b[{i}] direction"
        assert db["open_time"] == ob[2], f"{run_id} b[{i}] open_time"
        assert db["close_time"] == ob[3], f"{run_id} b[{i}] close_time"
        assert db["n_orders"] == ob[4], f"{run_id} b[{i}] n_orders"
        assert db["max_layer"] == ob[5], f"{run_id} b[{i}] max_layer"
        assert abs(db["total_lots"] - ob[6]) < 1e-9, f"{run_id} b[{i}] total_lots"
        assert abs(db["net_profit"] - ob[7]) < 1e-9, f"{run_id} b[{i}] net_profit"
        if ob[8] is None:
            assert db["break_even_price"] is None
        else:
            assert abs(db["break_even_price"] - ob[8]) <= (0.5 / scale) + 1e-12, (
                f"{run_id} b[{i}] break_even_price: {db['break_even_price']} vs {ob[8]}"
            )
        if ob[9] is None:
            assert db["basket_mae_money"] is None
        else:
            assert abs(db["basket_mae_money"] - ob[9]) < 1e-9
        if ob[10] is None:
            assert db["basket_mae_pips"] is None
        else:
            assert abs(db["basket_mae_pips"] - ob[10]) < 1e-9

    for i, (ot, dt) in enumerate(zip(orig_trades, dec_t)):
        assert dt["basket_id"] == ot[0], f"{run_id} t[{i}] basket_id"
        assert dt["order_no"] == ot[1], f"{run_id} t[{i}] order_no"
        assert dt["direction"] == ot[2], f"{run_id} t[{i}] direction"
        assert abs(dt["lots"] - ot[3]) < 1e-9, f"{run_id} t[{i}] lots"
        assert dt["open_time"] == ot[4], f"{run_id} t[{i}] open_time"
        assert dt["close_time"] == ot[5], f"{run_id} t[{i}] close_time"
        assert abs(dt["open_price"] - ot[6]) < 1e-9, f"{run_id} t[{i}] open_price: {dt['open_price']} vs {ot[6]}"
        assert abs(dt["close_price"] - ot[7]) < 1e-9, f"{run_id} t[{i}] close_price: {dt['close_price']} vs {ot[7]}"
        assert abs(dt["net_profit"] - ot[8]) < 1e-9, f"{run_id} t[{i}] net_profit"
        assert dt["basket_seq"] == ot[9], f"{run_id} t[{i}] basket_seq"
        assert dt["add_type"] == (ot[10] or "FIRST"), f"{run_id} t[{i}] add_type"


def pack_batch(
    batch_id: str,
    run_items: List[Tuple[str, Dict[str, object]]],
    max_gz_bytes: int,
) -> List[Tuple[str, bytes, List[str]]]:
    """Pack a batch's encoded runs into 1 or more gzipped JSON files <= max_gz_bytes."""
    slug = _slug(batch_id)

    def _compress_slice(items: List[Tuple[str, Dict[str, object]]]) -> Tuple[bytes, bytes]:
        payload = {"v": 1, "batch_id": batch_id, "runs": {rid: data for rid, data in items}}
        raw = _dump_compact(payload)
        gz = gzip.compress(raw, compresslevel=9)
        return raw, gz

    # Fast path: try the whole batch as a single pack
    raw_all, gz_all = _compress_slice(run_items)
    if len(gz_all) <= max_gz_bytes or len(run_items) == 1:
        fname = f"{slug}.json.gz"
        _assert_public(raw_all, fname)
        return [(fname, gz_all, [rid for rid, _ in run_items])]

    # Split into parts: use raw JSON length as a proxy weighted by the batch's compression ratio
    ratio = len(gz_all) / max(1, len(raw_all))
    raw_sizes = [len(_dump_compact({rid: data})) for rid, data in run_items]
    # Aim slightly under max_gz_bytes (92%) to avoid re-compression retries
    target_raw = int((max_gz_bytes * 0.92) / max(ratio, 0.05))

    chunks: List[List[Tuple[str, Dict[str, object]]]] = []
    cur: List[Tuple[str, Dict[str, object]]] = []
    cur_raw = 0
    for item, rsz in zip(run_items, raw_sizes):
        if cur and cur_raw + rsz > target_raw:
            chunks.append(cur)
            cur = []
            cur_raw = 0
        cur.append(item)
        cur_raw += rsz
    if cur:
        chunks.append(cur)

    # Verify each chunk is <= max_gz_bytes; if any exceeds, split it in half
    final_chunks: List[Tuple[bytes, List[str]]] = []
    idx = 0
    while idx < len(chunks):
        ch = chunks[idx]
        raw_c, gz_c = _compress_slice(ch)
        if len(gz_c) > max_gz_bytes and len(ch) > 1:
            mid = len(ch) // 2
            chunks[idx:idx + 1] = [ch[:mid], ch[mid:]]
            continue
        _assert_public(raw_c, f"{slug}_p{len(final_chunks) + 1}.json.gz")
        final_chunks.append((gz_c, [rid for rid, _ in ch]))
        idx += 1

    out: List[Tuple[str, bytes, List[str]]] = []
    for part_no, (gz_c, rids) in enumerate(final_chunks, 1):
        fname = f"{slug}_p{part_no}.json.gz"
        out.append((fname, gz_c, rids))
    return out


def export_all(db_path: pathlib.Path, out_dir: pathlib.Path, max_pack_mb: float) -> Dict[str, object]:
    t0 = time.time()
    max_gz_bytes = int(max_pack_mb * 1_000_000)

    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()

    runs = cur.execute(
        "SELECT run_id, batch_id, symbol, digits, n_baskets, n_trades "
        "FROM bt_runs WHERE n_trades > 0 ORDER BY batch_id, run_id"
    ).fetchall()
    print(f"[INFO] Loaded {len(runs)} runs with trades from {db_path}", flush=True)

    # Group runs by batch_id
    by_batch: Dict[str, List[Tuple[str, str, int, int, int]]] = defaultdict(list)
    for rid, bid, sym, digits, nb, nt in runs:
        by_batch[str(bid)].append((str(rid), str(sym or ""), int(digits if digits is not None else 5), int(nb or 0), int(nt or 0)))

    # Clean old pack files in out_dir so no stale split files linger
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.json.gz"):
        old.unlink()

    files_list: List[str] = []
    run_to_file_idx: Dict[str, int] = {}
    file_stats: List[Dict[str, object]] = []
    total_gz_bytes = 0
    total_baskets = 0
    total_trades = 0

    for bid in sorted(by_batch):
        batch_runs = by_batch[bid]
        b_run_ids = [r[0] for r in batch_runs]
        digits_by_run = {r[0]: r[2] for r in batch_runs}

        # Bulk fetch baskets & trades for this batch (much faster than 4,799 separate queries)
        baskets_by_run: Dict[str, List[Tuple]] = defaultdict(list)
        for row in cur.execute(
            "SELECT b.run_id, b.basket_id, b.direction, b.open_time, b.close_time, "
            "       b.n_orders, b.max_layer, b.total_lots, b.net_profit, "
            "       b.break_even_price, b.basket_mae_money, b.basket_mae_pips "
            "FROM bt_baskets b JOIN bt_runs r ON r.run_id = b.run_id "
            "WHERE r.batch_id = ? AND r.n_trades > 0 "
            "ORDER BY b.run_id, b.open_time, LENGTH(b.basket_id), b.basket_id",
            (bid,),
        ):
            baskets_by_run[row[0]].append(row[1:])

        trades_by_run: Dict[str, List[Tuple]] = defaultdict(list)
        for row in cur.execute(
            "SELECT t.run_id, t.basket_id, t.order_no, t.direction, t.lots, "
            "       t.open_time, t.close_time, t.open_price, t.close_price, "
            "       t.net_profit, t.basket_seq, t.add_type "
            "FROM bt_trades t JOIN bt_runs r ON r.run_id = t.run_id "
            "WHERE r.batch_id = ? AND r.n_trades > 0 "
            "ORDER BY t.run_id, t.order_no",
            (bid,),
        ):
            trades_by_run[row[0]].append(row[1:])

        encoded_items: List[Tuple[str, Dict[str, object]]] = []
        for rid in b_run_ids:
            ob = baskets_by_run.get(rid, [])
            ot = trades_by_run.get(rid, [])
            enc = encode_run(rid, digits_by_run[rid], ob, ot)
            encoded_items.append((rid, enc))
            total_baskets += len(ob)
            total_trades += len(ot)

        packs = pack_batch(bid, encoded_items, max_gz_bytes)
        for fname, gz_bytes, rids in packs:
            (out_dir / fname).write_bytes(gz_bytes)
            f_idx = len(files_list)
            files_list.append(fname)
            for rid in rids:
                run_to_file_idx[rid] = f_idx
            total_gz_bytes += len(gz_bytes)
            file_stats.append({
                "file": fname,
                "batch_id": bid,
                "n_runs": len(rids),
                "gz_bytes": len(gz_bytes),
            })
            print(f"  [PACK] {fname:<24} | {len(rids):>4} runs | {len(gz_bytes)/1024:>7.1f} KB", flush=True)

    conn.close()

    manifest = {
        "v": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "n_batches": len(by_batch),
        "n_runs": len(run_to_file_idx),
        "n_baskets": total_baskets,
        "n_trades": total_trades,
        "n_files": len(files_list),
        "total_gz_bytes": total_gz_bytes,
        "schema": {
            "dir": list(DIR_REV),
            "add_type": list(ADD_TYPE_REV),
            "b_cols": B_COLS,
            "t_cols": T_COLS,
        },
        "files": files_list,
        "runs": run_to_file_idx,
    }
    manifest_raw = _dump_compact(manifest)
    _assert_public(manifest_raw, "manifest.json")
    (out_dir / "manifest.json").write_bytes(manifest_raw)

    dt = time.time() - t0
    print(
        f"[DONE] Exported {len(run_to_file_idx)} runs ({len(by_batch)} batches, "
        f"{total_baskets:,} baskets, {total_trades:,} trades) into {len(files_list)} packs, "
        f"total={total_gz_bytes/1e6:.2f} MB, manifest={len(manifest_raw)/1024:.1f} KB in {dt:.1f}s",
        flush=True,
    )
    return {"manifest": manifest, "file_stats": file_stats}


def verify_exported_packs(db_path: pathlib.Path, out_dir: pathlib.Path, sample_run_ids: Sequence[str]) -> int:
    """Read back gzipped packs from disk and verify exact 0-drift parity against SQLite."""
    manifest = json.loads((out_dir / "manifest.json").read_text("utf-8"))
    files = manifest["files"]
    runs_map = manifest["runs"]

    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()

    pack_cache: Dict[str, Dict[str, object]] = {}
    verified = 0
    for rid in sample_run_ids:
        assert rid in runs_map, f"Missing run_id in manifest: {rid}"
        fname = files[runs_map[rid]]
        if fname not in pack_cache:
            raw = gzip.decompress((out_dir / fname).read_bytes())
            pack_cache[fname] = json.loads(raw.decode("utf-8"))
        enc = pack_cache[fname]["runs"][rid]

        digits = cur.execute("SELECT digits FROM bt_runs WHERE run_id = ?", (rid,)).fetchone()[0]
        orig_b = cur.execute(
            "SELECT basket_id, direction, open_time, close_time, n_orders, max_layer, "
            "       total_lots, net_profit, break_even_price, basket_mae_money, basket_mae_pips "
            "FROM bt_baskets WHERE run_id = ? "
            "ORDER BY open_time, LENGTH(basket_id), basket_id",
            (rid,),
        ).fetchall()
        orig_t = cur.execute(
            "SELECT basket_id, order_no, direction, lots, open_time, close_time, "
            "       open_price, close_price, net_profit, basket_seq, add_type "
            "FROM bt_trades WHERE run_id = ? ORDER BY order_no",
            (rid,),
        ).fetchall()
        verify_run_parity(rid, int(digits), orig_b, orig_t, enc)
        verified += 1
        print(f"  [VERIFY OK] {rid} ({fname}) | {len(orig_b)} baskets, {len(orig_t)} trades -> 0 drift", flush=True)

    conn.close()
    return verified


def main() -> int:
    ap = argparse.ArgumentParser(description="Export all BT trades into delta-encoded gzip packs")
    ap.add_argument("--db", type=pathlib.Path, default=DEFAULT_DB)
    ap.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    ap.add_argument("--max-pack-mb", type=float, default=1.8, help="Max compressed pack size in MB")
    ap.add_argument("--verify-only", action="store_true", help="Only run parity verification")
    args = ap.parse_args()

    if not args.verify_only:
        export_all(args.db, args.out, args.max_pack_mb)

    # Select targeted round-trip samples: 202612082 GBPNZD, 202612221, 12241408, plus 1 from each batch
    conn = sqlite3.connect(str(args.db))
    cur = conn.cursor()
    samples: List[str] = []
    for sql in (
        "SELECT run_id FROM bt_runs WHERE batch_id='202612082' AND symbol='GBPNZD' AND n_trades > 0 ORDER BY n_trades DESC LIMIT 3",
        "SELECT run_id FROM bt_runs WHERE batch_id='202612221' AND n_trades > 0 ORDER BY n_trades DESC LIMIT 3",
        "SELECT run_id FROM bt_runs WHERE batch_id='12241408' AND n_trades > 0 ORDER BY n_trades DESC LIMIT 3",
        "SELECT run_id FROM bt_runs WHERE digits=2 AND n_trades > 0 ORDER BY n_trades DESC LIMIT 2",
        "SELECT run_id FROM bt_runs WHERE digits=3 AND n_trades > 0 ORDER BY n_trades DESC LIMIT 2",
        "SELECT run_id FROM bt_runs WHERE n_trades > 0 GROUP BY batch_id",
    ):
        for (rid,) in cur.execute(sql).fetchall():
            if rid not in samples:
                samples.append(rid)
    conn.close()

    print(f"[VERIFY] Running round-trip parity check on {len(samples)} runs...", flush=True)
    n_ok = verify_exported_packs(args.db, args.out, samples)
    print(f"[VERIFY DONE] {n_ok}/{len(samples)} runs passed with 0 drift.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
