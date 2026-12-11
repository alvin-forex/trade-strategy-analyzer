"""Card #5 契約層：``forex_positions.csv`` 讀取＋驗收（MT4 EA 匯出端的 Python 側）。

為咩要呢個模組
--------------
卡 #5 要 MT4 EA 每 15–30 分鐘寫一份未平倉持倉 CSV，落地後由 collector 自動入庫
（Supabase ``positions`` 表，前端 ``docs/supa_client.js`` 已留接口）。
EA 寫出嚟嘅檔冇人驗就會靜靜壞三種情況，而且三種都「睇落有數」：

1. **欄位漂移**：EA 改版加／減／重排欄，collector 位置對位就會把 `sl` 讀成 `tp`。
2. **跨帳戶污染**：#76／TD v1.53 嘅原話係「shared file 令上一個帳戶嘅行漏入下一個帳戶」。
   所以每行嘅 `account` 必須等於檔頭宣稱嘅帳戶，唔可以靠檔名。
3. **假數據**：冇持倉時寫一行 0，令 `positions` 表有行但係假嘅（卡面驗收 #2 明文禁止）。

呢個模組刻意**唔**做時間換算：`as_of` 係 MT4 伺服器時間嘅字面值，冇時區。
要判新鮮度就由呼叫方提供同一個框架嘅 ``now``（見 :func:`as_of_age_minutes`）；
提供唔到就報 ``age_minutes=None``，唔會假設 UTC。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Sequence, Tuple

#: EA 寫出嘅完整欄位（順序即契約）。前六欄係卡面「最少」要求。
COLUMNS: Tuple[str, ...] = (
    "as_of",
    "account",
    "symbol",
    "lots",
    "pnl",
    "open_time",
    "ticket",
    "type",
    "open_price",
    "current_price",
    "sl",
    "tp",
    "swap",
    "commission",
    "magic",
    "comment",
)

#: 卡面／前端接口真正會用嘅欄。缺任何一個即契約破裂。
REQUIRED_COLUMNS: Tuple[str, ...] = ("as_of", "account", "symbol", "lots", "pnl", "open_time")

#: 卡面要求 15–30 分鐘更新；判定「新鮮」用上限值。
DEFAULT_MAX_AGE_MINUTES = 30.0


class PositionsCsvError(ValueError):
    """CSV 結構不符契約（表頭、欄數、數值型別）。帶行號方便追。"""


@dataclass(frozen=True)
class PositionRow:
    as_of: str
    account: int
    symbol: str
    lots: float
    pnl: float
    open_time: str
    fields: Dict[str, str] = field(default_factory=dict, compare=False, repr=False)


@dataclass(frozen=True)
class ValidationReport:
    ok: bool
    reasons: Tuple[str, ...]
    n_rows: int
    accounts: Tuple[int, ...]
    as_of: Optional[str]
    age_minutes: Optional[float]
    notes: Tuple[str, ...] = ()

    def summary(self) -> str:
        bits = [f"rows={self.n_rows}", f"accounts={list(self.accounts)}", f"as_of={self.as_of}"]
        if self.age_minutes is not None:
            bits.append(f"age={self.age_minutes:.1f}min")
        bits.append("OK" if self.ok else "FAIL:" + ",".join(self.reasons))
        return " ".join(bits)


def _parse_as_of(raw: str) -> datetime:
    """接受 ``YYYY-MM-DD HH:MM[:SS]`` 或 MT4 嘅 ``YYYY.MM.DD HH:MM[:SS]``。

    兩種都係**伺服器時間字面值**，所以回傳 naive datetime；加時區只會製造假精度。
    """
    s = raw.strip().replace(".", "-")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise PositionsCsvError(f"as_of 格式無法解析：{raw!r}")


def read_positions_csv(path: str) -> List[PositionRow]:
    """讀一份 EA 匯出嘅持倉 CSV。

    表頭必須**逐字逐序**等於 :data:`COLUMNS`——容許重排等於放棄位置對位嘅保護。
    空白行跳過（EA 崩潰留尾行係常態）；任何一行欄數不符即拋錯並帶行號。
    冇持倉嘅帳戶回傳空 list（合法，唔係錯誤）。
    """
    rows: List[PositionRow] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        try:
            header = tuple(h.strip() for h in next(reader))
        except StopIteration:
            raise PositionsCsvError(f"{path}: 空檔（連表頭都冇）") from None
        if header != COLUMNS:
            missing = [c for c in REQUIRED_COLUMNS if c not in header]
            extra = [c for c in header if c not in COLUMNS]
            raise PositionsCsvError(
                f"{path}: 表頭不符契約（missing_required={missing} unexpected={extra}）；"
                f"期望 {list(COLUMNS)}，實得 {list(header)}"
            )
        idx = {name: i for i, name in enumerate(header)}
        for lineno, raw in enumerate(reader, start=2):
            if not raw or all(not c.strip() for c in raw):
                continue
            if len(raw) != len(COLUMNS):
                raise PositionsCsvError(f"{path}:{lineno}: 欄數 {len(raw)} ≠ {len(COLUMNS)}")
            rec = {name: raw[i].strip() for name, i in idx.items()}
            try:
                account = int(float(rec["account"]))
            except ValueError:
                raise PositionsCsvError(f"{path}:{lineno}: account 非數字 {rec['account']!r}") from None
            if account <= 0:
                raise PositionsCsvError(f"{path}:{lineno}: account 唔可以係 {account}（要可追溯來源帳戶）")
            try:
                lots = float(rec["lots"])
                pnl = float(rec["pnl"])
            except ValueError:
                raise PositionsCsvError(f"{path}:{lineno}: lots／pnl 非數字 {rec['lots']!r}/{rec['pnl']!r}") from None
            _parse_as_of(rec["as_of"])  # 只驗格式，唔改寫原字串
            rows.append(
                PositionRow(
                    as_of=rec["as_of"],
                    account=account,
                    symbol=rec["symbol"],
                    lots=lots,
                    pnl=pnl,
                    open_time=rec["open_time"],
                    fields=rec,
                )
            )
    return rows


def as_of_age_minutes(as_of: str, now: datetime) -> float:
    """``now`` 與 ``as_of`` 相差幾分鐘。兩者必須同一時間框架（都係伺服器時間）。"""
    return (now - _parse_as_of(as_of)).total_seconds() / 60.0


def validate_positions(
    rows: Sequence[PositionRow],
    *,
    expected_account: Optional[int] = None,
    max_age_minutes: float = DEFAULT_MAX_AGE_MINUTES,
    now: Optional[datetime] = None,
) -> ValidationReport:
    """按卡面驗收條件判一份匯出。

    - **空 list 係合格**（冇未平倉就 0 行，卡面 #2），只加 note ``no_positions``。
    - ``expected_account`` 有畀就逐行核；混帳戶即 fail（卡面 #3 可追溯）。
    - ``now`` 冇畀就跳過新鮮度檢查並標 ``age_unknown``——唔會假設／造一個 now 出嚟。
    """
    reasons: List[str] = []
    notes: List[str] = []
    accounts = tuple(sorted({r.account for r in rows}))

    if not rows:
        notes.append("no_positions")
        as_of = None
        age = None
    else:
        stamps = {r.as_of for r in rows}
        as_of = max(stamps, key=_parse_as_of)
        if len(stamps) > 1:
            notes.append(f"mixed_as_of={len(stamps)}（以最新為準）")
        if expected_account is not None and accounts != (expected_account,):
            reasons.append("account_mismatch")
        for r in rows:
            if r.lots <= 0:
                reasons.append("nonpositive_lots")
                break
        if now is None:
            age = None
            notes.append("age_unknown")
        else:
            age = as_of_age_minutes(as_of, now)
            if age < -1.0:
                reasons.append("as_of_in_future")
            elif age > max_age_minutes:
                reasons.append("stale")

    return ValidationReport(
        ok=not reasons,
        reasons=tuple(dict.fromkeys(reasons)),
        n_rows=len(rows),
        accounts=accounts,
        as_of=as_of,
        age_minutes=age,
        notes=tuple(notes),
    )


__all__ = [
    "COLUMNS",
    "REQUIRED_COLUMNS",
    "DEFAULT_MAX_AGE_MINUTES",
    "PositionsCsvError",
    "PositionRow",
    "ValidationReport",
    "as_of_age_minutes",
    "read_positions_csv",
    "validate_positions",
]
