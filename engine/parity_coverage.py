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

#: MT4 伺服器時間 vs UTC 偏移（Alpari GMT+2 冬季）。真值 CSV 用伺服器時間。
DEFAULT_SERVER_OFFSET_HOURS = 2


def read_truth_stamps(path: str) -> List[str]:
    """由真值 CSV 讀 `time` / `timestamp` 欄（保持原字串，唔做時區換算）。"""
    if not os.path.exists(path):
        raise FileNotFoundError("真值檔唔存在：%s" % path)
    out: List[str] = []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            ts = (row.get("time") or row.get("timestamp") or "").strip()
            if ts:
                out.append(ts)
    return out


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
             server_offset_hours: int = DEFAULT_SERVER_OFFSET_HOURS) -> Dict:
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
        epoch = calendar.timegm(wall.timetuple()) - server_offset_hours * 3600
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
