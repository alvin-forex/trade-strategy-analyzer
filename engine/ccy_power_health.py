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

## 判據的來源

* 分母表與恆等式：`engine/panel_identity.py`（2026-12-04 由 86,322 行真值反解，
  兩個 regime 逐行 0 例外）。
* 停更門檻 24h：卡 #18 任務 1 原文「任何 TF 的 `data_timestamps` 超過 24h」。
"""
from __future__ import annotations

from datetime import datetime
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

#: 面板顯示的四個時間框架（同 `scripts/update_ccy_power.py` 的 `tf_rows` 一致）。
TIMEFRAMES = ("D1", "H4", "H1", "M30")

#: 源時戳的寫法。`update_ccy_power.py` 用 `%Y.%m.%d %H:%M`；DB 側同一格式；
#: 另外接受 ISO（`2026-12-12T04:00`）以免上游換格式時靜靜讀成 0 行。
_STAMP_FORMATS = ("%Y.%m.%d %H:%M", "%Y.%m.%d %H:%M:%S",
                  "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M")


class HealthError(ValueError):
    """檔案結構壞到無法定義健康（缺 `data`、缺 9 幣），唔係「唔健康」。"""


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
                    ) -> Dict[str, object]:
    """單一 TF 的健康判定。

    `wall_clock` 係頂層 `timestamp` 的解析結果（`{"stamp": datetime, "text": str}`），
    用嚟判「扮新數」；`None` 即上游冇寫，唔判該條。
    """
    issues: List[str] = []
    stamp = parse_stamp(source_ts or "")
    stamp_text = (source_ts or "").strip()

    if values is None:
        return {
            "tf": tf, "source_ts": stamp_text, "age_hours": None,
            "stale": True, "era": era_for_stamp(stamp), "fits": (),
            "invariant_ok": False, "issues": ["missing_tf"],
            "total": {}, "expected": {}, "deviation": {}, "tolerance": {},
        }

    if not stamp_text:
        issues.append("no_timestamp")
    elif stamp is None:
        issues.append("unparseable_timestamp")

    age_hours: Optional[float] = None
    if stamp is not None:
        age_hours = (now - stamp).total_seconds() / 3600.0
        if age_hours > stale_hours:
            issues.append("stale")

    if wall_clock and stamp is not None:
        wc = wall_clock.get("stamp")
        if wc is not None and (wc - stamp).total_seconds() / 3600.0 > stale_hours:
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
        "age_hours": age_hours,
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
                   stale_hours: float = DEFAULT_STALE_HOURS) -> Dict[str, object]:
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
    for tf in TIMEFRAMES:
        values = data.get(tf) if isinstance(data, Mapping) else None
        per_tf[tf] = check_timeframe(
            tf,
            values if isinstance(values, Mapping) else None,
            stamps.get(tf) if isinstance(stamps, Mapping) else None,
            now, stale_hours, wall_clock,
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
    for tf in TIMEFRAMES:
        row = per_tf.get(tf) or {}
        age = row.get("age_hours")
        age_txt = "—" if age is None else "%.1fh" % age
        fits = row.get("fits") or ()
        fits_txt = "+".join(str(k) for k in fits) if fits else "none"
        marks = ",".join(row.get("issues") or ()) or "ok"
        lines.append("  %-3s ts=%-18s age=%-7s K=%s  %s"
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
                   help="停更門檻（小時），預設 %.0f" % DEFAULT_STALE_HOURS)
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
        report = check_document(doc, now=now, stale_hours=args.stale_hours)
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
