"""`docs/ccy_power/data.json` 的健康閘——卡 #18 的機器可重跑判據。

## 為咩要有呢個模組

`docs/ccy_power/data.json` 每小時照樣 commit，頂層 `timestamp` 用
`datetime.now()` 寫（`scripts/update_ccy_power.py` L147），所以**commit 標題永遠
睇落新鮮**，但入面四個 TF 的數可能停更幾百日。2026-12-12 實測：

    D1   源時戳 2026.06.12 15:17   停更 182.7 日
    M30  源時戳 2026.10.19 11:27   停更 53.8 日（實際數據再舊 3 日，見下）
    H4/H1 正常（每小時更新）

單靠「有冇 commit」睇唔出呢件事，單靠頂層 `timestamp` 更會得出相反結論。
所以呢個模組只用檔案自身內容做三條判據，全部唔靠行情數據、唔靠對拍模型：

1. **AGES**——`data_timestamps[tf]` 同參考時刻比較，超過門檻即 `stale`。
2. **FAKE_REFRESH**——頂層 `timestamp`（wall clock）比某 TF 的源時戳新過門檻
   ⇒ 頁面頂部展示「新鮮」，但該 TF 是舊數。呢個係「扮新數」的形式化定義。
3. **REGIME**——`Σ Power_c × N_c ≡ 9K`（K = instrument 數，32 或 33）。
   真值屬邊個 regime 由**該 TF 自己的源時戳**決定（2026-10-16 23:54 由 32 轉 33），
   而值本身會講出它實際落邊個 regime。兩者不一致即 `regime_contradiction`。
   2026-12-12 實測 M30 正是此類：時戳寫 2026.10.19（已是 33 隻年代），
   但值只滿足 K=32（Σ=288.10 對 288），當 33 隻數則 Σ=300.28 偏 3.28。

⚠️ 呢個模組**唔改** `data.json`、唔改 `scripts/`。它只出判據，接線由 `scripts/`
   或 CI 做（`scripts/` 唔在本 lane 授權內）。

## 兩個校準——唔校準就會日日假紅（2026-12-13 實測）

第一版閘直接拿 `now` 減源時戳，結果**星期日一定紅**，而且每個鐘次都虛報 6 小時。
兩個都是量測偽影，唔係管道故障：

1. **時區差 6 小時**。源時戳由 MT4 的 `TimeCurrent()` 寫，係 **broker 伺服器時間**
   （EET，冬季 UTC+2）；`now` 係 **HKT**（UTC+8）。實測 160 個開市鐘次，
   `commit 時刻 − 源時戳` 全部落在 6.0–6.2h（`Counter{6: 160}`，無一個例外）
   ⇒ 純時區位移，唔係停更。唔扣的話 24h 門檻實際只有 18h，H4/H1 每個鐘次
   都會「差 6 小時」，一有風吹草動就紅。
   夏季 broker 轉 EEST（UTC+3）時位移變 5h；差 1h 對 24h 門檻可接受，
   需要精確時用 `--broker-offset-hours` 覆寫。

2. **冇休市日曆**。管道本身有休市判斷（`scripts/update_ccy_power.py` L19-33：
   週六 05:00 → 週一 08:00 HKT 正常 `sys.exit(0)` 唔出稿）。所以週末源時戳
   **本來就應該**停在週五收市，用 wall-clock 小時數去量必然超 24h。
   實測 921 小時窗口：缺槽 330 個，其中 **255 個屬休市時段**（正常）、
   75 個屬開市（真故障）；**休市時段卻有 commit：0 個** ⇒ 日曆規矩同實際
   完全吻合，可以直接拿來當豁免依據。

所以停更判據改用**開市小時數**（trading hours）而唔係 wall-clock：把
`[源時戳 + broker 位移, now]` 之間只計市場開市的部分。每週開市 117h
（168 − 週六 19h − 週日 24h − 週一 8h）。副作用要講明：休市期間撞正死管道，
閘會寬容到約一個交易日才報——呢個正係卡 #18 的 24h 門檻本身的意思，
唔係漏洞。

## 判據的來源

* 分母表與恆等式：`engine/panel_identity.py`（2026-12-04 由 86,322 行真值反解，
  兩個 regime 逐行 0 例外）。
* 停更門檻 24h：卡 #18 任務 1 原文「任何 TF 的 `data_timestamps` 超過 24h」。
* 休市時段：`scripts/update_ccy_power.py::is_market_closed`（同一個規矩，
  本模組重寫一份而唔 import，因為 `scripts/` 唔在授權內、亦唔應該由 `engine/`
  依賴 `scripts/`）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .panel_identity import (
    COMPARE_COUNT,
    CURRENCIES_9,
    PANEL_REGIMES,
    classify_row,
    denominators,
    expected_total,
    rounding_bound,
)

#: 卡 #18 任務 1 的門檻：源時戳超過幾多小時算停更。
DEFAULT_STALE_HOURS = 24.0

#: 32 隻 → 33 隻 universe 的切換時刻（`engine/panel_identity.py` 實測：
#: H1 最後一條只中 K=32 同第一條只中 K=33 都在這一分鐘）。
REGIME_SWITCH = datetime(2026, 10, 16, 23, 54)

#: 管道現時輸出嘅時間框架（同 `scripts/update_ccy_power.py` 的
#: `ACTIVE_TIMEFRAMES` 一致）。
ACTIVE_TIMEFRAMES = ("D1", "H4", "H1")

#: 歷史文件可能仍然帶住嘅 TF（連退休 TF），用嚟固定報告順序。
TIMEFRAMES = ("D1", "H4", "H1", "M30")

#: Retired TFs（2026-12-15 CCY 六步第四步）：reader EA 從來冇導出 M30，
#: 最後一條有效 M30 行係 2026.10.16 17:56，之後 167 行全部係壞行。
#: 新管道輸出唔會再帶 M30；舊文件若仍有 M30 就照舊檢查（唔靜靜放過），
#: 但文件冇咗 M30 就唔可以報 `missing_tf`（係停用，唔係壞咗）。
RETIRED_TIMEFRAMES = ("M30",)

#: 源時戳的寫法。`update_ccy_power.py` 用 `%Y.%m.%d %H:%M`；DB 側同一格式；
#: 另外接受 ISO（`2026-12-12T04:00`）以免上游換格式時靜靜讀成 0 行。
_STAMP_FORMATS = ("%Y.%m.%d %H:%M", "%Y.%m.%d %H:%M:%S",
                  "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M")

#: 源時戳 ∈ broker 伺服器時間（EET＝UTC+2，冬季）；`now` ∈ HKT（UTC+8）。
#: 位移 6 小時，由 160 個開市鐘次實測 `commit − 源時戳` 全部 6.0–6.2h 反解。
#: 夏季 broker 轉 EEST（UTC+3）⇒ 真實位移 5h，差 1h 對 24h 門檻可接受。
BROKER_TO_HKT_HOURS = 6.0

#: 每週開市小時數：168 − 週六 19h（05:00–24:00）− 週日 24h − 週一 8h = 117。
OPEN_HOURS_PER_WEEK = 117.0

#: `trading_hours_between` 的步長（分鐘）。24h 門檻用 15 分鐘粒度，
#: 邊界誤差 ≤ 0.25h；唔用 1 小時是因為長跨度（D1 182 日）累積誤差會上到 ±1h。
_STEP_MINUTES = 15


class HealthError(ValueError):
    """檔案結構壞到無法定義健康（缺 `data`、缺 9 幣），唔係「唔健康」。"""


def is_market_closed(moment: datetime) -> bool:
    """HKT 的休市判斷——同 `scripts/update_ccy_power.py::is_market_closed` 同一規矩。

    週六 05:00（紐約週五收市）→ 週一 08:00（悉尼週一開市）。
    實測 921 小時窗口內「休市時段卻有 commit」＝0 個，所以呢條規矩同實際管道吻合。
    """
    weekday, hour = moment.weekday(), moment.hour   # 0=Mon, 5=Sat, 6=Sun
    if weekday == 5 and hour >= 5:
        return True
    if weekday == 6:
        return True
    if weekday == 0 and hour < 8:
        return True
    return False


def trading_hours_between(start: datetime, end: datetime) -> float:
    """`[start, end]` 之間市場開市的小時數（按 HKT 日曆）。

    `end <= start` 回 0.0。用中點分類每個步長，所以邊界精度 = `_STEP_MINUTES`。
    """
    if end <= start:
        return 0.0
    step = timedelta(minutes=_STEP_MINUTES)
    total = 0.0
    cursor = start
    while cursor < end:
        nxt = min(cursor + step, end)
        mid = cursor + (nxt - cursor) / 2
        if not is_market_closed(mid):
            total += (nxt - cursor).total_seconds() / 3600.0
        cursor = nxt
    return total


def to_hkt(stamp: Optional[datetime],
           broker_offset_hours: float = BROKER_TO_HKT_HOURS) -> Optional[datetime]:
    """源時戳（broker 時間）換成 HKT；`None` 原樣回 `None`。"""
    if stamp is None:
        return None
    return stamp + timedelta(hours=broker_offset_hours)


def parse_stamp(text: str) -> Optional[datetime]:
    """解析源時戳；唔認得就回 `None`（**唔准**靜靜當成「新鮮」）。"""
    raw = (text or "").strip()
    if not raw:
        return None
    for fmt in _STAMP_FORMATS:
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def era_for_stamp(stamp: Optional[datetime]) -> Optional[int]:
    """源時戳屬邊個 regime：切換前 32、切換後 33；解析唔到回 `None`。"""
    if stamp is None:
        return None
    return 32 if stamp < REGIME_SWITCH else 33


def check_values(values: Mapping[str, float]) -> Dict[str, object]:
    """一條 TF 的截面值落邊個 regime，同每個 regime 的偏離。

    回傳：`fits`（符合的 regime tuple）、`total` / `expected` / `deviation` /
    `tolerance`（逐 regime 的 dict）、`missing`（缺幣）。
    """
    missing = [c for c in CURRENCIES_9 if c not in values]
    totals: Dict[int, float] = {}
    expected: Dict[int, int] = {}
    deviation: Dict[int, float] = {}
    tolerance: Dict[int, float] = {}
    present = {c: float(values[c]) for c in CURRENCIES_9 if c in values}
    for k in sorted(PANEL_REGIMES):
        den = denominators(k)
        # 缺幣唔准當 0 補（會令 Σ 偏低而「看似」落另一個 regime），
        # 所以只加在場嘅幣，並由 `missing` 非空去否決 fits。
        totals[k] = sum(present[c] * den[c] for c in present)
        expected[k] = expected_total(k)
        deviation[k] = abs(totals[k] - expected[k])
        tolerance[k] = rounding_bound(den)
    return {
        "fits": () if missing else classify_row(present),
        "total": totals,
        "expected": expected,
        "deviation": deviation,
        "tolerance": tolerance,
        "missing": missing,
    }


def check_timeframe(tf: str, values: Optional[Mapping[str, float]],
                    source_ts: Optional[str], now: datetime,
                    stale_hours: float = DEFAULT_STALE_HOURS,
                    wall_clock: Optional[dict] = None,
                    broker_offset_hours: float = BROKER_TO_HKT_HOURS,
                    ) -> Dict[str, object]:
    """單一 TF 的健康判定。

    `wall_clock` 係頂層 `timestamp` 的解析結果（`{"stamp": datetime, "text": str}`），
    用嚟判「扮新數」；`None` 即上游冇寫，唔判該條。

    年齡計**開市小時數**（`trading_hours_between`）而唔係 wall-clock：週末管道
    按設計停寫，用 wall-clock 量必然假紅（見模組 docstring 的校準 2）。
    回傳的 `age_hours` 有兩個 key 的意思：
      * `age_hours`     —— 開市小時數（判 stale 用呢個）
      * `wall_hours`    —— 扣時區後的 wall-clock 小時數（畀人睇）
    """
    issues: List[str] = []
    stamp = parse_stamp(source_ts or "")
    stamp_text = (source_ts or "").strip()

    if values is None:
        return {
            "tf": tf, "source_ts": stamp_text, "age_hours": None,
            "wall_hours": None, "source_hkt": None,
            "stale": True, "era": era_for_stamp(stamp), "fits": (),
            "invariant_ok": False, "issues": ["missing_tf"],
            "total": {}, "expected": {}, "deviation": {}, "tolerance": {},
            "missing": list(CURRENCIES_9),
        }

    if not stamp_text:
        issues.append("no_timestamp")
    elif stamp is None:
        issues.append("unparseable_timestamp")

    source_hkt = to_hkt(stamp, broker_offset_hours)
    age_hours: Optional[float] = None
    wall_hours: Optional[float] = None
    if source_hkt is not None:
        wall_hours = (now - source_hkt).total_seconds() / 3600.0
        age_hours = trading_hours_between(source_hkt, now)
        if age_hours > stale_hours:
            issues.append("stale")

    if wall_clock and source_hkt is not None:
        wc = wall_clock.get("stamp")
        # 扮新數：wall clock 同源時戳都換成 HKT 再比，而且同樣只計開市小時，
        # 否則週末的 wall clock 會令任何 TF 都被判 fake_refresh。
        if wc is not None and trading_hours_between(source_hkt, wc) > stale_hours:
            issues.append("fake_refresh")

    verdict = check_values(values) if values else {
        "fits": (), "total": {}, "expected": {}, "deviation": {},
        "tolerance": {}, "missing": list(CURRENCIES_9)}

    fits: Tuple[int, ...] = verdict["fits"]  # type: ignore[assignment]
    era = era_for_stamp(stamp)
    if not fits:
        issues.append("invariant_violation")
    elif era is not None and len(fits) == 1 and fits[0] != era:
        # 時戳講嘅年代同值實際落嘅年代相反 ⇒ 時戳不可信（M30 的形態）
        issues.append("regime_contradiction")

    return {
        "tf": tf,
        "source_ts": stamp_text,
        "source_hkt": source_hkt,
        "age_hours": age_hours,
        "wall_hours": wall_hours,
        "stale": "stale" in issues or "no_timestamp" in issues
                 or "unparseable_timestamp" in issues,
        "era": era,
        "fits": fits,
        "invariant_ok": bool(fits),
        "issues": issues,
        "total": verdict["total"],
        "expected": verdict["expected"],
        "deviation": verdict["deviation"],
        "tolerance": verdict["tolerance"],
        "missing": verdict["missing"],
    }


def check_document(doc: Mapping[str, object], now: Optional[datetime] = None,
                   stale_hours: float = DEFAULT_STALE_HOURS,
                   broker_offset_hours: float = BROKER_TO_HKT_HOURS,
                   ) -> Dict[str, object]:
    """整份 `data.json` 的健康報告。

    回傳 `{"ok", "now", "wall_clock", "timeframes": {tf: 判定}, "issues", "summary"}`。
    `ok` 係「零 issue」的同義詞——任何一條 issue 都令閘轉紅。
    """
    if "data" not in doc or not isinstance(doc.get("data"), Mapping):
        raise HealthError("data.json 缺 `data` 物件")

    now = now or datetime.now()
    raw_wall = str(doc.get("timestamp") or "").strip()
    wall_stamp = parse_stamp(raw_wall)
    wall_clock = {"text": raw_wall, "stamp": wall_stamp} if raw_wall else {}

    stamps = doc.get("data_timestamps")
    stamps = stamps if isinstance(stamps, Mapping) else {}
    data = doc["data"]  # type: ignore[index]

    per_tf: Dict[str, Dict[str, object]] = {}
    # Known TFs in canonical order, then any extra TF keys present in the doc.
    # A retired TF that is absent from both `data` and `data_timestamps` is
    # simply skipped (retired != broken); if it is still present it is checked
    # as before so old documents cannot hide a stale M30.
    order = list(TIMEFRAMES)
    if isinstance(data, Mapping):
        order += sorted(k for k in data if k not in TIMEFRAMES)
    for tf in order:
        values = data.get(tf) if isinstance(data, Mapping) else None
        stamp = stamps.get(tf) if isinstance(stamps, Mapping) else None
        if values is None and stamp is None and tf in RETIRED_TIMEFRAMES:
            continue
        per_tf[tf] = check_timeframe(
            tf,
            values if isinstance(values, Mapping) else None,
            stamp,
            now, stale_hours, wall_clock, broker_offset_hours,
        )

    doc_issues: List[str] = []
    if raw_wall and wall_stamp is None:
        doc_issues.append("unparseable_wall_clock")
    for tf, row in per_tf.items():
        for issue in row["issues"]:  # type: ignore[union-attr]
            doc_issues.append("%s:%s" % (tf, issue))

    return {
        "ok": not doc_issues,
        "now": now,
        "wall_clock": wall_clock,
        "stale_hours": stale_hours,
        "broker_offset_hours": broker_offset_hours,
        "timeframes": per_tf,
        "issues": doc_issues,
        "summary": summarise({"timeframes": per_tf, "issues": doc_issues,
                              "wall_clock": wall_clock}),
    }


def summarise(report: Mapping[str, object]) -> str:
    """一段可直接貼入信件／CI log 的結論（唔使人手抄數）。"""
    wall = report.get("wall_clock") or {}
    per_tf: Mapping[str, Mapping[str, object]] = report["timeframes"]  # type: ignore[assignment]
    issues: Sequence[str] = report["issues"]  # type: ignore[assignment]

    head = "ccy_power_health：%s" % ("PASS" if not issues else "FAIL")
    if wall.get("text"):
        head += "（頂層 timestamp=%s）" % wall["text"]

    lines = [head]
    for tf, row in per_tf.items():
        age = row.get("age_hours")
        wall = row.get("wall_hours")
        # age=開市小時（判 stale 用）；wall=扣 6h 時區差後的實際鐘錶時間，畀人對數
        age_txt = "—" if age is None else "%.1f/%.1f" % (age, wall or 0.0)
        fits = row.get("fits") or ()
        fits_txt = "+".join(str(k) for k in fits) if fits else "none"
        marks = ",".join(row.get("issues") or ()) or "ok"
        lines.append("  %-3s ts=%-18s open/wall=%-13s K=%s  %s"
                     % (tf, row.get("source_ts") or "—", age_txt, fits_txt, marks))
    return "\n".join(lines)


def load_document(path: str) -> Dict[str, object]:
    """讀 `data.json`。壞 JSON 直接拋錯，唔准當成「健康」。"""
    import json

    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def build_parser():
    import argparse

    p = argparse.ArgumentParser(
        prog="python -m engine.ccy_power_health",
        description="CCY Power data.json 健康閘（停更＋扮新數＋regime 矛盾）")
    p.add_argument("--data", default="docs/ccy_power/data.json",
                   help="data.json 路徑（預設 docs/ccy_power/data.json）")
    p.add_argument("--now", default=None,
                   help="參考時刻（ISO 或 %%Y.%%m.%%d %%H:%%M）；唔給就用系統時間")
    p.add_argument("--stale-hours", type=float, default=DEFAULT_STALE_HOURS,
                   help="停更門檻（開市小時數），預設 %.0f" % DEFAULT_STALE_HOURS)
    p.add_argument("--broker-offset-hours", type=float,
                   default=BROKER_TO_HKT_HOURS,
                   help="broker 伺服器時間 → HKT 的位移小時，預設 %.0f"
                        "（夏季 EEST 為 5）" % BROKER_TO_HKT_HOURS)
    p.add_argument("--json", action="store_true", help="輸出 JSON（供 CI 解析）")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI：健康回 0，任何 issue 回 1（可直接當 CI 閘）。"""
    import json

    args = build_parser().parse_args(argv)
    now = datetime.now()
    if args.now:
        parsed = parse_stamp(args.now)
        if parsed is None:
            print("ERROR: 認唔到 --now：%s" % args.now)
            return 2
        now = parsed
    try:
        doc = load_document(args.data)
        report = check_document(doc, now=now, stale_hours=args.stale_hours,
                                broker_offset_hours=args.broker_offset_hours)
    except (HealthError, OSError, ValueError) as exc:
        print("ERROR: %s" % exc)
        return 2

    if args.json:
        payload = dict(report)
        payload["now"] = now.isoformat()
        payload["wall_clock"] = {
            "text": (report["wall_clock"] or {}).get("text", ""),
            "stamp": ((report["wall_clock"] or {}).get("stamp") or None)
                     and (report["wall_clock"]["stamp"]).isoformat(),
        }
        payload["timeframes"] = {
            tf: {k: (v.isoformat() if isinstance(v, datetime) else v)
                 for k, v in row.items()}
            for tf, row in report["timeframes"].items()  # type: ignore[union-attr]
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print(report["summary"])
    return 0 if report["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
