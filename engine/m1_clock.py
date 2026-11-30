"""由經紀商物理不變量反推 M1 dump 的時間框架。

為咩要呢個模組
--------------
2026-11-30 我用「dump 的 `time` 欄 = 真 UTC」這個**未經驗證的假設**去切真值窗口，
得出「XAUUSD 窗內 0 根、USDJPY 缺 3 根、預切窗檔早 2 小時」三個結論——**全部係假象**。
真相：新批 dump 的 `time` 欄 = 真 UTC − 6h，`iso_utc` 欄 = 真 UTC − 4h（= server 時間 − 6h），
兩個欄都唔係 UTC。舊批（11-24）又係另一個框架（`iso_utc` 欄 = server 時間）。

**同一份數據集內不同批次可以有不同時間框架**，硬編碼一個 offset 一定錯一批。

做法：唔假設，反解
------------------
經紀商有兩個物理不變量，唔受 dump 寫法影響：

1. **每日維護停機**：每日同一個 wall-clock 時刻（主要外匯商 ≈ server 00:00），
   持續約 20 分鐘。呢個係全數據集最常見的短缺口。
2. **週末休市**：Fri 收 → Sun 開，長缺口 > 12 小時，真 UTC 22:00 附近。

由 (1) 得到「label 框架」，由 `time` 欄與 label 的差得到「epoch 框架」。
兩條不變量必須指向同一組 offset，否則 :class:`FrameUndetermined` ——唔准估。

用法
----
    >>> from engine.m1_clock import detect_label_offset_hours, label_to_real_utc
    >>> k = detect_label_offset_hours(rows)      # -4
    >>> label_to_real_utc(dt.datetime(2026,11,26,9,36), k)   # 13:36 真 UTC
"""
from __future__ import annotations

import datetime as dt
from collections import Counter
from typing import Iterable, Optional, Sequence, Tuple

#: 每日維護停機**前最後一根 bar** 的真 UTC 分鐘數。
#: 實測 Alpari ECN（server GMT+2）維護窗口 = server 23:54–00:15 ⇒ 真 UTC 21:54–22:15，
#: 故最後一根落喺 21:54。經紀商之間差幾分鐘（21:00–22:00 區間），
#: 所以判定時用 **±30 分鐘容差** 再四捨五入到整點小時——唔可以要求零殘差。
BREAK_LAST_BAR_REAL_UTC_MIN = 21 * 60 + 54

#: offset 判定容差（小時）。經紀商時區一律整小時，故 ±0.5h 內都可安全四捨五入。
OFFSET_TOLERANCE_HOURS = 0.5

#: 舊名保留（文件／外部引用用），語義同 :data:`BREAK_LAST_BAR_REAL_UTC_MIN`。
BREAK_REAL_UTC_MIN = BREAK_LAST_BAR_REAL_UTC_MIN

#: 每日維護缺口的合理長度（分鐘）。太短係數據稀疏，太長係週末。
_DAILY_GAP_MIN = (5, 240)

#: 週末長缺口門檻（小時）。
_WEEKEND_GAP_HOURS = 12


class FrameUndetermined(RuntimeError):
    """數據不足以定出時間框架——唔准估，直接報錯。"""


def _as_pairs(rows: Iterable[Tuple[int, dt.datetime]]) -> list:
    return [(int(e), l) for e, l in rows]


def detect_break_minute(rows: Iterable[Tuple[int, dt.datetime]]) -> int:
    """回傳每日維護缺口「前一根 bar」在 **label** 的分鐘數（0..1439）。

    用出現次數最多的短缺口（5–240 分鐘），忽略週末長缺口。
    同一時刻出現多次＝跨多日重複，正是每日維護的特徵。
    """
    pairs = _as_pairs(rows)
    if len(pairs) < 3:
        raise FrameUndetermined("資料太少，定唔到維護斷點")
    counter: Counter = Counter()
    for i in range(1, len(pairs)):
        gap_min = (pairs[i][0] - pairs[i - 1][0]) / 60.0
        if _DAILY_GAP_MIN[0] <= gap_min <= _DAILY_GAP_MIN[1]:
            lab = pairs[i - 1][1]
            counter[lab.hour * 60 + lab.minute] += 1
    if not counter:
        raise FrameUndetermined("搵唔到任何每日維護型缺口")
    # 取最高頻；同頻取**較早**者——維護缺口橫跨 00:00，前一根落在 23:5x，
    # 而下一根落在 00:0x；兩者頻次相同，取較早者才對得上「缺口起點」。
    best_n = max(counter.values())
    cands = [m for m, n in counter.items() if n == best_n]
    if len(cands) > 1 and best_n < 2:
        raise FrameUndetermined("每日斷點唔唯一（%s），資料不足" % sorted(cands))
    return min(cands)


def _normalise_hours(raw: float) -> float:
    """把小時差歸一化到 (-12, +12]。

    經紀商 server 時區同 UTC 相差唔會超過 12 小時。而「維護缺口前一根」可能落喺
    跨日位置：label 23:54 對真 UTC 21:54 係 −2h，但若同一缺口的前一根被取成
    00:00 那根，就會算成 −22h。歸一化後 −22h 同 +2h 係同一個答案。
    """
    return ((raw + 12.0) % 24.0) - 12.0


def detect_label_offset_hours(rows: Iterable[Tuple[int, dt.datetime]]) -> int:
    """label = 真 UTC + offset。回傳 offset（整數小時，已歸一化到 (-12, +12]）。

    以「每日維護斷點 label 時刻」對照 :data:`BREAK_LAST_BAR_REAL_UTC_MIN` 反解，
    並要求歸一化後落在整點（經紀商時區一律整小時——若出現非整點即報錯）。
    """
    brk = detect_break_minute(rows)
    raw = _normalise_hours((brk - BREAK_LAST_BAR_REAL_UTC_MIN) / 60.0)
    nearest = round(raw)
    if abs(raw - nearest) > OFFSET_TOLERANCE_HOURS:
        raise FrameUndetermined(
            "維護斷點 label %02d:%02d 對唔上整點時區（歸一化後 raw offset %+.4fh）——經紀商時區應為整小時"
            % (brk // 60, brk % 60, raw))
    return int(nearest)


def detect_epoch_offset_hours(rows: Iterable[Tuple[int, dt.datetime]]) -> int:
    """`time` 欄 = 真 UTC + offset。回傳 offset（整數小時）。

    由 label offset 與 `time`／label 的差推出，避免二次假設。
    """
    pairs = _as_pairs(rows)
    if not pairs:
        raise FrameUndetermined("冇資料")
    lab_off = detect_label_offset_hours(pairs)
    diffs = []
    for e, lab in pairs[:: max(1, len(pairs) // 200)]:
        rendered = dt.datetime.fromtimestamp(e, dt.timezone.utc).replace(tzinfo=None)
        diffs.append(round((rendered - lab).total_seconds() / 3600.0))
    c = Counter(diffs)
    if len(c) > 1:
        # 允許少數離群，但主導值要壓倒性
        top, n = c.most_common(1)[0]
        if n < 0.9 * len(diffs):
            raise FrameUndetermined("time 欄與 label 的差唔一致：%s" % dict(c))
    else:
        top = c.most_common(1)[0][0]
    return int(lab_off + top)


def label_to_real_utc(label: dt.datetime, label_offset_hours: int) -> dt.datetime:
    """把 label 轉成真 UTC（naive datetime）。"""
    return label - dt.timedelta(hours=label_offset_hours)


def weekend_bounds(rows: Iterable[Tuple[int, dt.datetime]]) -> Optional[Tuple[dt.datetime, dt.datetime]]:
    """回傳 (Fri 最後一根 label, Sun 第一根 label)；冇週末缺口就 None。"""
    pairs = _as_pairs(rows)
    for i in range(1, len(pairs)):
        if (pairs[i][0] - pairs[i - 1][0]) / 3600.0 > _WEEKEND_GAP_HOURS:
            return pairs[i - 1][1], pairs[i][1]
    return None


def verify_frames(rows: Iterable[Tuple[int, dt.datetime]]) -> dict:
    """回傳框架描述並做交叉驗證（週末不變量 vs 每日維護不變量）。

    兩條不變量指向唔同 offset ⇒ :class:`FrameUndetermined`。
    """
    pairs = _as_pairs(rows)
    lab_off = detect_label_offset_hours(pairs)
    ep_off = detect_epoch_offset_hours(pairs)
    out = {"label_offset_hours": lab_off, "epoch_offset_hours": ep_off}
    wb = weekend_bounds(pairs)
    if wb:
        close_label, open_label = wb
        close_utc = label_to_real_utc(close_label, lab_off)
        open_utc = label_to_real_utc(open_label, lab_off)
        out["weekend_close_utc"] = close_utc
        out["weekend_open_utc"] = open_utc
        # 週末收市應為 Fri 20:00–23:59 UTC；開市應為 Sun 20:00–23:59 UTC
        close_ok = close_utc.weekday() == 4 and 19 <= close_utc.hour <= 23
        open_ok = open_utc.weekday() == 6 and 19 <= open_utc.hour <= 23
        out["weekend_agrees"] = close_ok and open_ok
        if not out["weekend_agrees"]:
            raise FrameUndetermined(
                "兩條不變量唔一致：維護斷點推出 label offset %+dh，但週末換算成 %s(Fri?) / %s(Sun?)"
                % (lab_off, close_utc, open_utc))
    return out


def _main(argv: Sequence[str]) -> int:
    import csv
    import gzip
    import sys

    if len(argv) != 2:
        print("用法：python -m engine.m1_clock <M1_60d.csv[.gz]>", file=sys.stderr)
        return 2
    path = argv[1]
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        rows = [(int(r["time"]), dt.datetime.strptime(r["iso_utc"], "%Y-%m-%d %H:%M"))
                for r in csv.DictReader(fh)]
    try:
        info = verify_frames(rows)
    except FrameUndetermined as exc:
        print("❌ 框架唔能夠確定：%s" % exc, file=sys.stderr)
        return 1
    print("label_offset_hours = %+d  (label = 真UTC %+d)" % (info["label_offset_hours"], info["label_offset_hours"]))
    print("epoch_offset_hours = %+d  (time 欄 = 真UTC %+d)" % (info["epoch_offset_hours"], info["epoch_offset_hours"]))
    if "weekend_close_utc" in info:
        print("週末（換算成真 UTC）：收 %s / 開 %s  ⇒ 一致: %s" % (
            info["weekend_close_utc"], info["weekend_open_utc"], info["weekend_agrees"]))
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(_main(sys.argv))
