"""Parity 原料覆蓋查核（卡 #30/#37，OC 2026-11-30 01:36 派工）

## 為何要有呢個工具

Parity 對拍要**兩邊同一時點**：
  · 真值 = 原版指標面板讀數（`ccy_power_reader.csv` 的 `timestamp`）
  · 重製值 = 由 M1 原料聚合出來的同一個 H1 bucket

2026-11-30 派工叫我用 `panel_truth_H1_last20.csv`（2026-11-26 15:36–17:11 server）
跑 H1 parity。我實測本機 **冇任何 M1/H1 原料覆蓋到嗰個時段**：

```
真值窗口（server GMT+2）  2026-11-26 15:36 → 17:11
真值窗口（UTC）           2026-11-26 13:36 → 15:11
本機 MT4 M1 最新 K 線     2026-11-19 05:37
本機 MT4 H1 最新 K 線     2026-11-19 05:00
AC M1 dump 最新          2026-11-18 14:18（XAUUSD）／11-19 04:44（EURUSD）
MT5 ticks 最新            2026-11-26 05:08
```

而 **原版面板 reader CSV 覆蓋 2026-11-20 14:46 → 11-27 23:54**，
同 M1 原料（→ 11-19）**完全零重疊**。即係話：本機唔存在任何一個時點，
兩邊都有數據。

呢個工具就係把呢件事變成一句話講得出嘅機器報告，而唔係憑「我覺得冇」。

## 三種狀態（唔可以混淆）

  · `COVERED`   —— 該真值時點喺 M1 原料範圍內，可以真正對拍
  · `NO_M1`     —— M1 覆蓋範圍內但對應 symbol 缺檔／缺該分鐘
  · `OUT_OF_M1` —— 該時點喺 M1 原料範圍外（要重新 dump）

`OUT_OF_M1` 絕對唔可以當 `COVERED`——`engine.clone_panel` 亦會拒絕並
拋 `TargetOutsideM1Error`（`refusing to fabricate a clone`）。
"""
import csv
import datetime as dt
import gzip
import os
from typing import Dict, List, Optional, Sequence, Tuple

# 注意（OC 2026-11-30 19:40 新規）：**本模組唔准有預設 offset**。
# dump 時間欄語義隨批次變（實測舊批 11-24 label=真UTC+2、新批 11-30 label=真UTC−4），
# 任何切窗／對時都必須先用 `engine.m1_clock` 偵測框架，再顯式傳入。
# 硬編碼一個「預設值」等於鼓勵靜靜雞用錯框架——呢個正是我 2026-11-30 犯過的錯。


def read_truth_stamps(path: str) -> List[str]:
    """由真值 CSV 讀時間欄（保持原字串，唔做時區換算）。

    認三個欄名：`time` / `timestamp` / `server_time`。AC 三批交付用過三種寫法
    （11-26 批 `time`、11-30 批同 12-01 批 `server_time`）——只認頭兩個會令
    後兩批靜靜回空 list，把「有料讀唔到」誤報成「冇料」。
    """
    if not os.path.exists(path):
        raise FileNotFoundError("真值檔唔存在：%s" % path)
    out: List[str] = []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            ts = (row.get("time") or row.get("timestamp")
                  or row.get("server_time") or "").strip()
            if ts:
                out.append(ts)
    return out


def detect_label_offset_from_dump(dump_dir: str,
                                  symbols: Sequence[str] = ()) -> int:
    """由 dump 目錄自動偵測 label offset（小時）——唔使人手寫、唔准硬編碼。

    揀目錄內第一個可解析的 `*_M1_60d.csv.gz`（或 `*_M1_60d.csv`），
    讀 `time` / `iso_utc` 兩欄，交給 :mod:`engine.m1_clock` 用經紀商
    物理不變量（每日維護停機＋週末休市）反解。

    兩條不變量不一致時 `m1_clock` 會拋 `FrameUndetermined`——照樣傳上去，
    唔准喺呢度 catch 完再估一個值。
    """
    from .m1_clock import detect_label_offset_hours

    if not os.path.isdir(dump_dir):
        raise FileNotFoundError("dump 目錄唔存在：%s" % dump_dir)
    cands = []
    for name in sorted(os.listdir(dump_dir)):
        if symbols and not any(name.startswith(s + "_M1_60d") for s in symbols):
            continue
        if name.endswith("_M1_60d.csv.gz") or name.endswith("_M1_60d.csv"):
            cands.append(os.path.join(dump_dir, name))
    if not cands:
        raise FileNotFoundError(
            "目錄內冇 *_M1_60d.csv[.gz]：%s（有冇交錯目錄？）" % dump_dir)
    rows = []
    for path in cands:
        opener = gzip.open if path.endswith(".gz") else open
        try:
            with opener(path, "rt", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    lab = (r.get("iso_utc") or r.get("time_label") or "").strip()
                    raw = (r.get("time") or "").strip()
                    if not lab or not raw:
                        continue
                    try:
                        rows.append((int(raw), dt.datetime.strptime(lab, "%Y-%m-%d %H:%M")))
                    except ValueError:
                        continue
        except OSError:
            continue
        if len(rows) >= 200:
            break
    if len(rows) < 200:
        raise ValueError("可解析的 M1 行數不足（%d < 200），定唔到框架：%s" % (len(rows), dump_dir))
    return detect_label_offset_hours(rows)


def parse_stamp(ts: str) -> dt.datetime:
    """`2026.11.26 15:36` → datetime（naive，代表所屬時區的牆上時間）。"""
    return dt.datetime.strptime(ts.strip(), "%Y.%m.%d %H:%M")


def _dump_bounds(path: str) -> Optional[Tuple[int, int]]:
    """回傳 `<SYM>_M1_60d.csv.gz` 的 (first_epoch, last_epoch)；壞檔回 None。"""
    try:
        with gzip.open(path, "rt", encoding="utf-8-sig") as fh:
            r = csv.reader(fh)
            header = next(r, None)
            if not header:
                return None
            first_row = next(r, None)
            if not first_row:
                return None
            first = int(first_row[0])
            last = first
            for row in r:
                if row and row[0].strip():
                    last = int(row[0])
        return first, last
    except (OSError, ValueError):
        return None


def dump_bounds(m1_dir: str, symbols: Sequence[str]) -> Dict[str, Tuple[int, int]]:
    """逐 symbol 讀 M1 dump 覆蓋範圍（只回傳存在的檔）。"""
    out: Dict[str, Tuple[int, int]] = {}
    for sym in symbols:
        p = os.path.join(m1_dir, "%s_M1_60d.csv.gz" % sym)
        b = _dump_bounds(p)
        if b is not None:
            out[sym] = b
    return out


def classify(truth_stamps: Sequence[str],
             bounds: Dict[str, Tuple[int, int]],
             symbols: Sequence[str],
             label_offset_hours: int) -> Dict:
    """把每個真值時點歸類，並回報整體可行性。

    ⚠️ 時區換算用 `calendar.timegm`（把牆上時間當 UTC 再減 offset），
    **唔用 `time.mktime`**——後者跟本機時區走，同一份資料在 UTC+8 同 UTC+0
    兩部機器會算出唔同 epoch，令「有冇覆蓋」嘅結論隨機器漂移。

    回傳 dict：
      stamps    : [{stamp, epoch_utc, state, covered_symbols, missing_symbols}]
      covered   : 全 9 幣都有 M1 的時點數
      no_m1     : M1 窗口內但缺幣（或完全冇 dump）
      out_of_m1 : 完全喺 M1 窗口外
      verdict   : "RUNNABLE" | "NO_OVERLAP" | "PARTIAL"
      m1_window : 全體 dump 的最早／最新 epoch（冇 dump 就 None）
    """
    import calendar

    rows = []
    for ts in truth_stamps:
        wall = parse_stamp(ts)
        epoch = calendar.timegm(wall.timetuple()) - label_offset_hours * 3600
        have, miss = [], []
        for sym in symbols:
            b = bounds.get(sym)
            if b is None:
                miss.append(sym)
            elif b[0] <= epoch <= b[1]:
                have.append(sym)
            else:
                miss.append(sym)
        if not bounds:
            state = "OUT_OF_M1"
        elif len(have) == len(symbols):
            state = "COVERED"
        elif have:
            state = "NO_M1"          # M1 窗口內但唔齊幣
        else:
            state = "OUT_OF_M1"      # 完全喺窗口外
        rows.append({"stamp": ts, "epoch_utc": epoch, "state": state,
                     "covered_symbols": have, "missing_symbols": miss})

    covered = sum(1 for r in rows if r["state"] == "COVERED")
    no_m1 = sum(1 for r in rows if r["state"] == "NO_M1")
    out_of = sum(1 for r in rows if r["state"] == "OUT_OF_M1")

    if bounds:
        m1_window = (min(b[0] for b in bounds.values()),
                     max(b[1] for b in bounds.values()))
    else:
        m1_window = None

    if covered == 0 and no_m1 == 0:
        verdict = "NO_OVERLAP"
    elif covered == len(rows):
        verdict = "RUNNABLE"
    else:
        verdict = "PARTIAL"

    return {"stamps": rows, "covered": covered, "no_m1": no_m1,
            "out_of_m1": out_of, "verdict": verdict, "m1_window": m1_window}


def summarise_line(result: Dict) -> str:
    """一句話講清可行性（畀信件／CI log 直接用）。"""
    v = result["verdict"]
    n = len(result["stamps"])
    if v == "RUNNABLE":
        return "可以對拍：%d/%d 個真值時點全部有 M1 原料" % (result["covered"], n)
    if v == "NO_OVERLAP":
        w = result["m1_window"]
        win = ("M1 原料窗口 %s → %s" % (
            dt.datetime.fromtimestamp(w[0], dt.UTC).strftime("%Y-%m-%d %H:%M"),
            dt.datetime.fromtimestamp(w[1], dt.UTC).strftime("%Y-%m-%d %H:%M"))
            if w else "冇任何 M1 dump")
        return ("唔可以對拍：%d 個真值時點全部喺 M1 原料範圍外（%s）"
                % (n, win))
    return ("只可以部分對拍：%d/%d 有齊 M1、%d 個缺幣、%d 個喺範圍外"
            % (result["covered"], n, result["no_m1"], result["out_of_m1"]))
