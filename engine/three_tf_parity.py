"""三 TF 對拍批量入口（WP1；OC 2026-12-02 23:00 夜間信：「三 TF 全綠對拍聽日 18:00 死線，ZCODE 主跑」）。

為咩要另開一層
--------------
`engine.count_parity` 一次只跑**一個** TF、一個真值檔。WP1 要三個 TF
（H1／H4／D1）一齊交，而三個 TF 各自的真值檔可能嚟自不同批次、覆蓋窗口亦
可能唔同。逐個手動跑有三個坑：

1. **漏跑**：跑完 H1 以為交齊，H4／D1 冇人記得。
2. **假綠**：真值窗口同 M1 原料零重疊時，`evaluate` 會回 `hits 0 / total 0`，
   睇落似「跑完但零命中」，實際上係**冇跑**。呢兩件事一定要分開講。
3. **問錯料**：要 AC 補料時講唔出具體窗口，變成「請補多啲 M1」。

本模組把三件事釘死：逐 TF 出狀態（`RUNNABLE` / `NO_MATERIAL` / `PARTIAL` /
`MISSING_TRUTH`），`NO_MATERIAL` 一律**唔跑**並回 `None`（唔會扮 0/0），
同時計出「要補邊段」嘅真 UTC 窗口。

口徑（同 `count_parity`、`parity_coverage` 一致，全部必填冇預設）
----------------------------------------------------------------
`label_offset_hours`
    兩個來源共用一個 label 框架：M1 dump 的時間欄同真值牆上時間都係
    「真 UTC + offset」減去同一個 offset，才落到同一個 epoch 軸。
    實測 AC 33 隻 `iso_utc` 批 = 真 UTC − 4；真值 server 冬令 = 真 UTC + 2。
    ⚠️ 呢兩個 offset **唔一定相等**，所以本模組分開兩個參數收
    （`dump_label_offset_hours` / `truth_label_offset_hours`）。
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import os
from typing import Dict, List, Optional, Sequence, Tuple

from .count_parity import (
    TF_MINUTES,
    evaluate,
    read_truth,
    summarise,
)
from .count_power import COMPARE_COUNT, CURRENCIES_9
from .parity_coverage import classify, read_truth_stamps

#: WP1 要求的三個 TF，次序即報告次序。
TF_SLOTS: Tuple[str, ...] = ("H1", "H4", "D1")

#: 逐 TF 狀態
RUNNABLE = "RUNNABLE"
NO_MATERIAL = "NO_MATERIAL"      # 真值窗口同 M1 原料零重疊
PARTIAL = "PARTIAL"              # 有重疊但唔齊幣／部分時點喺窗口外
NO_BARS_AT_TARGET = "NO_BARS_AT_TARGET"  # 首尾範圍覆蓋，但 target 桶內冇真 bar（中間有洞）
NO_WARMUP = "NO_WARMUP"          # 時點喺窗口內，但前面歷史根數唔夠做 c 次比較
MISSING_TRUTH = "MISSING_TRUTH"  # 真值檔本身唔存在
TRUTH_BROKEN = "TRUTH_BROKEN"    # 真值本身唔守恆（分母／缺幣／時間軸混批）⇒ 跑都無意義


class ThreeTfError(ValueError):
    """輸入層錯誤（唔係「冇料」，係叫錯方法）。"""


def _label_epoch(label: str, offset_hours: int) -> int:
    """牆上時間字串 -> epoch（= 牆上時間 − offset）。"""
    import calendar
    s = label.strip().replace(".", "-")[:16]
    wall = dt.datetime.strptime(s, "%Y-%m-%d %H:%M")
    return calendar.timegm(wall.timetuple()) - int(offset_hours) * 3600


def _read_dump_labels(path: str) -> Optional[Tuple[str, str]]:
    """回傳 dump 的 (第一行標籤, 最後一行標籤)；壞檔回 None。

    ⚠️ 一定要食得住 `.csv.gz`：AC 主力的 60 日 dump 全部係 gzip
    （`<SYM>_M1_60d.csv.gz`）。只認 `.csv` 會令工具對主力原料完全失明，
    而失明嘅表現係「M1 窗口」細到只有旁邊幾個小窗檔嘅範圍——睇落似
    「冇料」，實際係「有料但讀唔到」。
    """
    try:
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            fields = reader.fieldnames or []
            col = "iso_utc" if "iso_utc" in fields else (
                "time_label" if "time_label" in fields else (
                    "time" if "time" in fields else (fields[0] if fields else None)))
            if col is None:
                return None
            first = last = None
            for row in reader:
                raw = (row.get(col) or "").strip()
                if not raw or len(raw) != 16 or raw[4] != "-":
                    continue
                if first is None:
                    first = raw
                last = raw
        if first is None:
            return None
        return first, last
    except (OSError, csv.Error, UnicodeDecodeError):
        return None


def dump_bounds_labels(m1_dir: str, symbols: Sequence[str]) -> Dict[str, Tuple[str, str]]:
    """逐 symbol 讀 M1 dump 標籤範圍。

    認 `<SYM>_M1_*.csv` 各種命名（單日 `_YYYYMMDDUTC`、區間 `_YYYYMMDD-YYYYMMDD`）。
    同一 symbol 有多個檔時取**聯集**（最早起、最晚止）——因為對拍只需要
    「該時點有冇 bar」，唔需要同一份檔連續。
    """
    if not os.path.isdir(m1_dir):
        raise ThreeTfError("M1 dump 目錄唔存在：%s" % m1_dir)
    names = sorted(os.listdir(m1_dir))
    out: Dict[str, Tuple[str, str]] = {}
    for sym in symbols:
        prefix = sym + "_M1_"
        first = last = None
        for name in names:
            if not name.startswith(prefix):
                continue
            if not (name.endswith(".csv") or name.endswith(".csv.gz")):
                continue
            got = _read_dump_labels(os.path.join(m1_dir, name))
            if got is None:
                continue
            a, b = got
            if first is None or a < first:
                first = a
            if last is None or b > last:
                last = b
        if first is not None:
            out[sym] = (first, last)
    return out


def _bounds_to_epochs(bounds: Dict[str, Tuple[str, str]],
                      label_offset_hours: int) -> Dict[str, Tuple[int, int]]:
    return {sym: (_label_epoch(a, label_offset_hours),
                  _label_epoch(b, label_offset_hours))
            for sym, (a, b) in bounds.items()}


def _read_dump_epochs(path: str, offset_hours: int) -> Optional[List[int]]:
    """讀一份 dump 的全部標籤 epoch（升序、去重）；壞檔回 None。

    同 :func:`_read_dump_labels` 用同一個欄位優先序，確保「範圍」同「逐點
    有冇 bar」兩件事係同一個時間軸，唔會一個用 label offset、另一個用 epoch。
    """
    try:
        opener = gzip.open if path.endswith(".gz") else open
        out: List[int] = []
        with opener(path, "rt", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            fields = reader.fieldnames or []
            col = "iso_utc" if "iso_utc" in fields else (
                "time_label" if "time_label" in fields else (
                    "time" if "time" in fields else (fields[0] if fields else None)))
            if col is None:
                return None
            for row in reader:
                raw = (row.get(col) or "").strip()
                if not raw or len(raw) != 16 or raw[4] != "-":
                    continue
                out.append(_label_epoch(raw, offset_hours))
        if not out:
            return None
        out.sort()
        dedup: List[int] = [out[0]]
        for e in out[1:]:
            if e != dedup[-1]:
                dedup.append(e)
        return dedup
    except (OSError, csv.Error, UnicodeDecodeError):
        return None


def dump_bar_epochs(m1_dir: str, symbols: Sequence[str],
                    label_offset_hours: int) -> Dict[str, List[int]]:
    """逐 symbol 收集**實際存在**的 M1 bar epoch（聯集，升序去重）。

    同 :func:`dump_bounds_labels` 的分工：
      · `dump_bounds_labels` 只答「首尾範圍」——快，但中間有洞睇唔出；
      · 本函數答「呢一刻真係有冇 bar」——慢（要掃全檔），但係判可跑性唯一
        可信的依據。

    dump 目錄可以同時有幾個不連續的小檔（11-19 一段、11-26 一段），首尾範圍
    會包住中間一大段空白。只靠範圍判 RUNNABLE ⇒ `fold_closes` 逐時點拋
    `FoldError` ⇒ `hits 0/0`，報告印「hit 0/0」，睇落似「跑完零命中」。
    """
    if not os.path.isdir(m1_dir):
        raise ThreeTfError("M1 dump 目錄唔存在：%s" % m1_dir)
    names = sorted(os.listdir(m1_dir))
    out: Dict[str, List[int]] = {}
    for sym in symbols:
        prefix = sym + "_M1_"
        merged: Optional[List[int]] = None
        for name in names:
            if not name.startswith(prefix):
                continue
            if not (name.endswith(".csv") or name.endswith(".csv.gz")):
                continue
            got = _read_dump_epochs(os.path.join(m1_dir, name), label_offset_hours)
            if got is None:
                continue
            merged = got if merged is None else sorted(set(merged) | set(got))
        if merged:
            out[sym] = merged
    return out


def warmup_symbols(bounds: Dict[str, Tuple[int, int]], tf: str,
                   target_utc: int, c: int,
                   bar_epochs: Optional[Dict[str, Sequence[int]]] = None,
                   include_forming: bool = True) -> List[str]:
    """喺 ``target_utc`` 呢一刻，邊幾個 symbol 攞得到 ``c+1`` 個 TF 桶。

    `up_count` 要 ``index >= c``，即 target 所在桶之前最少要有 ``c+1`` 個桶。
    D1 用 c=9 就等於**要 10 日 M1 歷史**——呢個唔係「補幾個鐘」補得到嘅，
    所以要在 plan 階段就講，唔好等跑完出 `hit 0/0`。

    ⚠️ 只靠 ``bounds`` 首尾算桶數係**上界**，假設範圍內無缺口。一旦 dump
    由幾個稀疏小檔併成（11-19 兩根、11-26 兩根），首尾跨度 7 日 ⇒ 帳面
    168 個 H1 桶 ⇒ 判「夠 warmup」，實際 `fold_closes` 只摺出 2 個桶
    ⇒ `up_count` 全部回 None ⇒ `hits 0/0` 假綠。

    所以傳 `bar_epochs`（逐 symbol 真 bar epoch）時改用**實際桶數**；
    唔傳就退化為 bounds 上界（只作粗略預檢，唔應該用來決定跑唔跑）。
    """
    minutes = TF_MINUTES.get(tf.upper())
    if minutes is None:
        raise ThreeTfError("唔識嘅 TF：%r" % tf)
    width = minutes * 60
    target_bucket = target_utc - target_utc % width
    limit = target_utc if include_forming else target_bucket - 1
    ok: List[str] = []
    for sym, (lo, _hi) in bounds.items():
        series = (bar_epochs or {}).get(sym)
        if bar_epochs is not None and series is not None:
            buckets = {e - e % width for e in series if e <= limit}
            n_buckets = len(buckets)
        elif bar_epochs is not None:
            # 有範圍但讀唔到真 bar ⇒ 唔可以靠上界假設，當唔夠
            n_buckets = 0
        else:
            first_bucket = lo - lo % width
            n_buckets = (target_bucket - first_bucket) // width + 1
        if n_buckets >= c + 1:
            ok.append(sym)
    return sorted(ok)


def _check_truth_invariant(path: str, symbols: Sequence[str], c: int):
    """真值守恆機檢（只在「33 隻完整宇宙」時有意義）。

    守恆式 ``Σ Power_c × N_c ≡ c × n_inst`` 成立的**前提**係真值由整個宇宙
    計出。交 3 隻 symbol 時真值仍然是 33 隻的產物，但我們手上的 partners
    只剩 3 隻 ⇒ 式子必然唔成立。所以只有 symbols 覆蓋完整宇宙才驗。

    回傳 ``{"ok": bool, "reason": str}``；唔適用時回 ``None``。
    """
    from .parity_instruments import PARITY_UNIVERSE
    from .truth_invariant import check_file

    if set(symbols) != set(PARITY_UNIVERSE):
        return None
    partners = currency_partners(PARITY_UNIVERSE)
    try:
        res = check_file(path, partners, c=c)
    except (ValueError, OSError) as exc:
        return {"ok": False, "reason": "真值檔讀唔到／格式唔對：%s" % exc}
    if not res["failed"]:
        return {"ok": True, "reason": ""}
    first = res["failed"][0]
    return {"ok": False, "reason": (
        "真值唔守恆：Σ Power×N 應恆等 %d，%s 得 %.3f（偏 %.3f）；"
        "缺幣 %s ⇒ 分母／宇宙／時間軸有問題，跑落去只會誤導成「模型差」"
        % (res["expected"], first["stamp"], first["total"],
           first["deviation"], ",".join(first["missing"]) or "無"))}


def plan(m1_dir: str,
         truth_by_tf: Dict[str, str],
         symbols: Sequence[str],
         dump_label_offset_hours: int,
         truth_label_offset_hours: int,
         c: int = COMPARE_COUNT) -> Dict[str, object]:
    """逐 TF 判可行性，唔跑數。

    回傳：
      slots  : {tf: {tf, truth_path, state, covered, no_m1, out_of_m1,
                     n_truth, truth_window_utc, m1_window_utc, gap_utc,
                     warmup_ok, warmup_need}}
      runnable : 可以即刻跑的 TF 清單（保持 TF_SLOTS 次序）
      overall  : "RUNNABLE" | "PARTIAL" | "BLOCKED"
      needed_m1_window_utc : 若要全部可跑，M1 至少要覆蓋嘅 (起, 止)；
                             `None` 表示冇任何因缺料而被卡嘅 TF
    """
    unknown = [tf for tf in truth_by_tf if tf not in TF_MINUTES]
    if unknown:
        raise ThreeTfError("唔識嘅 TF：%s；已知：%s"
                           % (", ".join(unknown), ", ".join(sorted(TF_MINUTES))))

    bounds = _bounds_to_epochs(
        dump_bounds_labels(m1_dir, symbols), dump_label_offset_hours)
    # 逐點 bar 存在性：bounds 只答首尾範圍，中間的洞要靠呢個先睇得出。
    # 唔做呢一步 ⇒ 洞內時點照判 RUNNABLE ⇒ evaluate 回 hit 0/0（假綠）。
    bar_epochs = dump_bar_epochs(m1_dir, symbols, dump_label_offset_hours)

    slots: Dict[str, dict] = {}
    needed_lo: Optional[int] = None
    needed_hi: Optional[int] = None

    for tf in TF_SLOTS:
        path = truth_by_tf.get(tf)
        if path is None:
            slots[tf] = {"tf": tf, "truth_path": None, "state": MISSING_TRUTH,
                         "reason": "冇提供此 TF 嘅真值檔"}
            continue
        if not os.path.exists(path):
            slots[tf] = {"tf": tf, "truth_path": path, "state": MISSING_TRUTH,
                         "reason": "真值檔唔存在：%s" % path}
            continue
        stamps = read_truth_stamps(path)
        if not stamps:
            slots[tf] = {"tf": tf, "truth_path": path, "state": MISSING_TRUTH,
                         "reason": "真值檔冇任何時點：%s" % path}
            continue

        # 先驗真值本身：唔守恆 ⇒ 分母／缺幣／時間軸混批，跑落去只會得出
        # 一堆無意義的命中率（而且會誤導成「模型差」）。
        inv = _check_truth_invariant(path, symbols, c)
        if inv is not None and not inv["ok"]:
            slots[tf] = {"tf": tf, "truth_path": path, "state": TRUTH_BROKEN,
                         "reason": inv["reason"]}
            continue

        result = classify(stamps, bounds, list(symbols), truth_label_offset_hours,
                          bar_epochs=bar_epochs,
                          bar_width_seconds=TF_MINUTES[tf] * 60)
        if result["verdict"] == "RUNNABLE":
            state = RUNNABLE
        elif result["verdict"] == "NO_OVERLAP":
            state = NO_MATERIAL
        elif result["verdict"] == "NO_BARS_AT_TARGET":
            state = NO_BARS_AT_TARGET
        else:
            state = PARTIAL

        tw = (_label_epoch(stamps[0], truth_label_offset_hours),
              _label_epoch(stamps[-1], truth_label_offset_hours))
        m1w = result["m1_window"]
        gap = None
        if state == NO_BARS_AT_TARGET:
            # 首尾範圍包住真值窗口，但窗口內冇真 bar ⇒ 「缺口」就係整段真值窗口
            # （洞喺中間，用單一窗口表達唔到；唔可以報 0 h 令人以為補齊）
            gap = tw[1] - tw[0]
        elif state != RUNNABLE and m1w is not None:
            # 真值窗口 vs M1 窗口嘅缺口（正數 = 要補嘅長度，負數 = 已覆蓋）
            gap = (max(0, m1w[0] - tw[0]) + max(0, tw[1] - m1w[1]))
            if gap == 0 and state == PARTIAL:
                # 時間上冇缺口，問題係「部分 symbol 冇覆蓋」——報 0 h 會令人
                # 以為唔使補料。改報 None（報告印「—」）＋另行點名缺料 symbol。
                gap = None
        elif state != RUNNABLE:
            gap = tw[1] - tw[0]

        # 覆蓋只講「有冇 bar」；warmup 講「夠唔夠 10 根做 c 次比較」。兩者要分開：
        # 有料但唔夠歷史，跑落去只會每個時點都 `index < c` ⇒ 靜靜回 0/0。
        warm_ok = warmup_symbols(bounds, tf, tw[1], c, bar_epochs=bar_epochs)
        warm_need = c + 1
        if state in (RUNNABLE, PARTIAL) and len(warm_ok) < len(symbols):
            state = NO_WARMUP
        # ⚠️ NO_BARS_AT_TARGET 唔可以降級成 NO_WARMUP：後者的 reason 會叫對方
        # 「由 X 開始補 M1」，但 X 可能已經喺 dump 範圍之內——真正問題係中間
        # 有洞，叫人由 X 補起會補錯位置。
        slots[tf] = {
            "tf": tf,
            "truth_path": path,
            "state": state,
            "n_truth": len(stamps),
            "covered": result["covered"],
            "no_m1": result["no_m1"],
            "no_bars": result["no_bars"],
            "no_data_symbols": result["no_data_symbols"],
            "out_of_m1": result["out_of_m1"],
            "truth_window_utc": tw,
            "m1_window_utc": m1w,
            "gap_seconds": gap,
            "warmup_ok": len(warm_ok),
            "warmup_need": warm_need,
        }

        # 「要補邊段」按狀態分開算——NO_WARMUP 同 NO_MATERIAL 要嘅係唔同嘅嘢：
        #   NO_WARMUP：時點有 bar 但前面歷史短 ⇒ 要覆蓋到 target 桶往前 c 個桶
        #   NO_MATERIAL／PARTIAL：真值時點本身冇 bar ⇒ 覆蓋 tw；
        #     但若該 TF 用 c 次比較，只補 tw 仍然唔夠（補完會變 NO_WARMUP）⇒
        #     要連 warmup 歷史一齊講，否則會叫 AC 補完一次再補第二次。
        width = TF_MINUTES[tf] * 60
        target_bucket = tw[1] - tw[1] % width
        warm_from = target_bucket - c * width
        if state == NO_WARMUP:
            lo_tf, hi_tf = warm_from, tw[1]
            # 兩端都要講：只講「最早由 X 開始」會令補料方 dump 到 X 之後就收工，
            # 而真正缺嘅可能係後半段（例如 30 隻 dump 止於 11-27、真值落 11-30）。
            slots[tf]["reason"] = (
                "覆蓋夠但歷史根數唔夠：%s 要 %d 根（c=%d ＋ 1），"
                "只有 %d/%d 隻達標；每隻都要由 %s 起連續有 M1 到 %s"
                % (tf, warm_need, c, len(warm_ok), len(symbols),
                   _fmt_utc(lo_tf), _fmt_utc(hi_tf)))
        elif state == NO_BARS_AT_TARGET:
            # 洞喺中間：用單一窗口表達唔到，所以直接講「這一段冇 bar、要重 dump
            # 覆蓋整個真值窗口」，唔好叫人由 warm_from 補起（嗰度可能已有料）。
            lo_tf, hi_tf = tw[0], tw[1]
            slots[tf]["reason"] = (
                "首尾範圍覆蓋但真值時點冇 bar：%d/%d 個時點全部落喺 M1 空白段"
                "（dump 的首尾包住，但中間有洞）⇒ 要重 dump 覆蓋 %s → %s"
                % (result["no_bars"], len(stamps),
                   _fmt_utc(lo_tf), _fmt_utc(hi_tf)))
        elif state in (NO_MATERIAL, PARTIAL):
            lo_tf, hi_tf = min(tw[0], warm_from), tw[1]
            if state == NO_MATERIAL:
                slots[tf]["reason"] = (
                    "真值窗口同 M1 原料零重疊：真值喺 %s → %s，M1 只到 %s"
                    % (_fmt_utc(tw[0]), _fmt_utc(tw[1]),
                       _fmt_utc(m1w[1]) if m1w else "（冇任何 M1）"))
            else:
                slots[tf]["reason"] = (
                    "部分重疊：%d/%d 個時點有齊 %d 隻幣，"
                    "其餘 %d 個缺幣／喺窗口外、%d 個範圍內但該時點冇 bar"
                    % (result["covered"], len(stamps), len(symbols),
                       result["no_m1"], result["no_bars"]))
        else:
            lo_tf = hi_tf = None
        if lo_tf is not None:
            slots[tf]["needed_m1_window_utc"] = (lo_tf, hi_tf)
            needed_lo = lo_tf if needed_lo is None else min(needed_lo, lo_tf)
            needed_hi = hi_tf if needed_hi is None else max(needed_hi, hi_tf)

    runnable = [tf for tf in TF_SLOTS if slots.get(tf, {}).get("state") == RUNNABLE]
    if not slots:
        overall = "BLOCKED"
    elif len(runnable) == len([tf for tf in TF_SLOTS if tf in slots]) and runnable:
        overall = "RUNNABLE"
    elif runnable:
        overall = "PARTIAL"
    else:
        overall = "BLOCKED"

    # ⚠️ 唔可以寫成 `None if not runnable`：零可跑（例如三批真值全部喺 M1 窗口外）
    # 正正係最需要講「要補邊段」嘅情形。`needed_lo is None` 只表示**冇任何
    # 帶真值窗口而被卡住嘅 TF**（全部可跑，或全部缺真值檔——後者補 M1 解決唔到）。
    needed = (needed_lo, needed_hi) if needed_lo is not None else None
    partners = currency_partners(symbols)
    starved = sorted(ccy for ccy, n in partners.items() if n < 2)
    return {
        "slots": slots,
        "runnable": runnable,
        "overall": overall,
        "needed_m1_window_utc": needed,
        "currency_partners": partners,
        "starved_currencies": starved,
        "n_symbols": len(symbols),
    }


def run(m1: Dict[str, Sequence[tuple]],
        truth_by_tf: Dict[str, str],
        symbols: Sequence[str],
        dump_label_offset_hours: int,
        truth_label_offset_hours: int,
        m1_dir: str,
        c: int = COMPARE_COUNT,
        include_forming: bool = True) -> Dict[str, object]:
    """先 plan 再跑可以跑嘅 TF。

    **唔可以跑嘅 TF 一律唔跑**，`result` 留 `None`——唔准用 `hits=0/total=0`
    冒充「跑過」。
    """
    p = plan(m1_dir, truth_by_tf, symbols,
             dump_label_offset_hours, truth_label_offset_hours, c=c)
    for tf in TF_SLOTS:
        slot = p["slots"].get(tf)
        if slot is None or slot["state"] != RUNNABLE:
            if slot is not None:
                slot["result"] = None
            continue
        truth_rows = read_truth(slot["truth_path"])
        slot["result"] = evaluate(
            m1, truth_rows, list(symbols), truth_label_offset_hours,
            tf=tf, c=c, include_forming=include_forming)
        slot["summary"] = summarise(slot["result"], dump_label_offset_hours, None,
                                    tf, c, include_forming)
    return p


def currency_partners(symbols: Sequence[str]) -> Dict[str, int]:
    """每個貨幣喺呢批 instrument 之下有幾多個夥伴（= power 公式嘅 N）。

    `power_at` 用 ``N = 該幣可用夥伴數`` 做分母。只交 3 隻 symbol 就只得
    USD／EUR／JPY／XAU 有份，其餘 5 幣 N=0（算唔出），而 EUR／JPY／XAU 只有
    N=1 ⇒ 值只會落喺 ``k/1`` 兩格，真值卻係 ``k/7``、``k/8`` 嘅細格。
    呢種情況勉強跑落去一定係 `hit 0/x`，但**唔係**公式錯——係分母缺人。
    所以 plan 階段要講清楚，否則會把「料唔齊」誤讀成「模型錯」。
    """
    counts = {ccy: 0 for ccy in CURRENCIES_9}
    for inst in symbols:
        if inst.startswith("XAU"):
            parts = ["XAU", inst[3:]]
        else:
            parts = [inst[:3], inst[3:]]
        for ccy in parts:
            if ccy in counts:
                counts[ccy] += 1
    return counts


def _fmt_utc(epoch: Optional[int]) -> str:
    if epoch is None:
        return "—"
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def _abbrev(symbols: Sequence[str], limit: int = 6) -> str:
    """長清單截短（報告一行內要讀得完），餘數寫「另 N 隻」。"""
    items = list(symbols)
    if len(items) <= limit:
        return ", ".join(items)
    return "%s 另 %d 隻" % (", ".join(items[:limit]), len(items) - limit)


def build_report(plan_result: Dict[str, object]) -> str:
    """人可讀報告（信件／CI log 直接貼）。"""
    lines: List[str] = []
    overall = plan_result["overall"]
    lines.append("三 TF 對拍狀態：%s（可跑 %d/%d）"
                 % (overall, len(plan_result["runnable"]),
                    len(plan_result["slots"])))
    lines.append("")
    lines.append("| TF | 狀態 | 真值時點 | 真值窗口 (真UTC) | M1 窗口 (真UTC) | 缺口 |")
    lines.append("|---|---|---|---|---|---|")
    for tf in TF_SLOTS:
        slot = plan_result["slots"].get(tf)
        if slot is None:
            lines.append("| %s | 未提供 | — | — | — | — |" % tf)
            continue
        tw = slot.get("truth_window_utc")
        m1w = slot.get("m1_window_utc")
        gap = slot.get("gap_seconds")
        gap_s = "%d h" % round(gap / 3600.0) if gap is not None else "—"
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            tf, slot["state"],
            slot.get("n_truth", "—"),
            "%s → %s" % (_fmt_utc(tw[0]), _fmt_utc(tw[1])) if tw else "—",
            "%s → %s" % (_fmt_utc(m1w[0]), _fmt_utc(m1w[1])) if m1w else "無 M1",
            gap_s))
    lines.append("")
    # 逐 TF 補料方向的判別：時間缺口 vs symbol 缺口係兩種唔同功課，
    # 「補一段窗口」同「叫某幾隻重 dump」唔可以混。
    for tf in TF_SLOTS:
        slot = plan_result["slots"].get(tf) or {}
        if slot.get("state") in (PARTIAL, NO_BARS_AT_TARGET):
            if slot.get("no_data_symbols"):
                lines.append("  · %s：%d 隻完全冇覆蓋（%s），時間窗口本身冇缺口"
                             % (tf, len(slot["no_data_symbols"]),
                                _abbrev(slot["no_data_symbols"])))
    need = plan_result.get("needed_m1_window_utc")
    blocked_missing = [tf for tf in TF_SLOTS
                       if plan_result["slots"].get(tf, {}).get("state") == MISSING_TRUTH]
    lines.append("")
    # 點名「完全冇覆蓋」的 symbol：呢批要重 dump，唔係「補一段窗口」補得到。
    # 唔點名 ⇒ 補料方只會見到「30 隻缺幣」而唔知補邊隻。
    no_data: List[str] = []
    for tf in TF_SLOTS:
        slot = plan_result["slots"].get(tf) or {}
        for sym in slot.get("no_data_symbols") or ():
            if sym not in no_data:
                no_data.append(sym)
    if no_data:
        lines.append("完全冇覆蓋嘅 symbol（%d/%d 隻，要重 dump 而唔係補窗口）：%s"
                     % (len(no_data), plan_result.get("n_symbols", 0),
                        ", ".join(no_data)))
    if need is not None:
        lines.append("要補嘅 M1 窗口（真 UTC）：%s → %s"
                     % (_fmt_utc(need[0]), _fmt_utc(need[1])))
        # 逐 TF 再列一次：三個 TF 要嘅窗口唔一樣（D1 要 10 日歷史、H1 要 10 個鐘），
        # 只講聯集會令補料方以為補一條長窗就三個都搞定。
        for tf in TF_SLOTS:
            slot = plan_result["slots"].get(tf)
            w = slot.get("needed_m1_window_utc") if slot else None
            if w:
                lines.append("  · %s 需要：%s → %s（%d 根歷史 ＋ 時點）"
                             % (tf, _fmt_utc(w[0]), _fmt_utc(w[1]),
                                slot.get("warmup_need", 0) - 1))
    elif blocked_missing:
        # 冇帶真值窗口嘅卡 TF ⇒ 補 M1 冇用，要補真值檔
        lines.append("冇 M1 可補嘅項目；%s 缺真值檔，補 M1 解決唔到。"
                     % "／".join(blocked_missing))
    else:
        lines.append("三個 TF 全部可跑，唔需要補料。")
    starved = plan_result.get("starved_currencies") or []
    if starved:
        # 分母缺人 ≠ 模型錯。只交 3 隻 symbol 時 5 個幣 N=0、3 個幣 N=1，
        # 跑出嚟 hit 接近 0 只反映「沒有夥伴」，唔可以用嚟判公式生死。
        partners = plan_result.get("currency_partners") or {}
        lines.append("")
        lines.append("⚠️ 分母不足：只交 %d 隻 symbol，%s 嘅夥伴數 < 2（%s）"
                     "——呢個情況嘅命中率唔可以用嚟評價公式。"
                     % (plan_result.get("n_symbols", 0),
                        "／".join(starved),
                        ", ".join("%s=%d" % (c, partners.get(c, 0))
                                  for c in starved)))
    for tf in TF_SLOTS:
        slot = plan_result["slots"].get(tf)
        if slot is None:
            continue
        res = slot.get("result")
        if res is not None:
            lines.append("")
            lines.append("%s 實跑：" % tf)
            lines.append("  " + slot.get("summary", ""))
        elif slot["state"] != RUNNABLE:
            lines.append("")
            lines.append("%s 冇跑：%s" % (tf, slot.get("reason") or
                                          "真值窗口同 M1 原料零重疊／部分重疊（見上表）"))
    return "\n".join(lines)


def build_parser():
    import argparse
    p = argparse.ArgumentParser(
        prog="python -m engine.three_tf_parity",
        description="WP1 三 TF 對拍批量入口（逐 TF 判料，冇料唔跑）")
    p.add_argument("--m1-dir", required=True, help="M1 dump 目錄")
    p.add_argument("--truth-h1", required=True, help="H1 真值 CSV")
    p.add_argument("--truth-h4", default="", help="H4 真值 CSV（可選）")
    p.add_argument("--truth-d1", default="", help="D1 真值 CSV（可選）")
    p.add_argument("--symbols", required=True, help="逗號分隔 33 隻 instrument")
    p.add_argument("--dump-label-offset-hours", type=int, required=True,
                   help="M1 的 iso_utc 標籤 = 真UTC + offset（AC 33 隻批實測 −4）")
    p.add_argument("--dump-epoch-offset-hours", type=int, default=None,
                   help="M1 的 time（epoch）欄 = 真UTC + offset。"
                        "⚠️ 60d 批實測同標籤**唔一致**（標籤 −4、epoch −6）；"
                        "唔填就當同標籤一樣")
    p.add_argument("--truth-label-offset-hours", type=int, required=True,
                   help="真值牆上時間 = 真UTC + offset（MT4 server 冬令 +2）")
    p.add_argument("--c", type=int, default=9, help="比較次數（.dat 證實恆定 9）")
    p.add_argument("--closed-only", action="store_true",
                   help="只用 target 之前完整結束的桶（預設含 forming bar）")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    from .clone_panel import load_m1_dir

    args = build_parser().parse_args(argv)
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        print("ERROR: --symbols 唔可以留空", file=__import__("sys").stderr)
        return 2
    truth_by_tf = {}
    for tf, path in (("H1", args.truth_h1), ("H4", args.truth_h4),
                     ("D1", args.truth_d1)):
        if path:
            truth_by_tf[tf] = path

    epoch_off = (args.dump_label_offset_hours
                 if args.dump_epoch_offset_hours is None
                 else args.dump_epoch_offset_hours)
    m1 = load_m1_dir(args.m1_dir, symbols, epoch_off)
    result = run(m1, truth_by_tf, symbols,
                 args.dump_label_offset_hours, args.truth_label_offset_hours,
                 args.m1_dir, c=args.c, include_forming=not args.closed_only)
    print(build_report(result))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
