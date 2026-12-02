"""CCY Power pair 對照表——由 EA／indicator 源碼直接推導（唔靠人手抄）。

用途：回答「33 隻 instrument 各自對邊兩個幣貢獻、貢獻符號同權重係點」。
真相來源係 indicator 源碼本身，以免口耳相傳出錯：

  * `engine/CurrencyPower_v3.mq5`（MT5 版，現行 v3.13）
  * `exchange/from_openclaw/20261106_1820_…/CurrencyPower_v3_MQ4.mq4`（MT4 原版）

兩份源碼嘅 `Pairs[28][2]` 同 `GoldQ[7]` 逐字相同（本模組有測試鎖住呢點）。

## 結構（源碼實際行為，非推測）

28 條 fiat 對：`base` 收 `+raw`、`quote` 收 `-raw`，各自 `cnt++`，
最後 `pw = 50 + c/cnt`。所以每個幣嘅分母＝「佢出現喺幾多條對」。

XAU 部分：
* `XAUUSD` 同 4 隻金交叉（broker 實際存在嘅）一齊計入 `gx`，`gn` 做分母
  ⇒ XAU 分母 = 1 + 實際存在嘅金交叉數。
* 每隻金交叉額外做 `c[quote] -= v*0.5; cnt[quote]++`——注意係 **0.5 權重**
  但分母照 `+1`。呢個唔對稱係源碼原樣，唔係我哋簡化。

`GoldQ[7]` 想要 7 隻金交叉，但 Alpari/Vantage 只有 `XAUEUR/XAUGBP/XAUAUD/XAUJPY`
⇒ `FindSym()` 返空、`gGoldN` 只加到 4、XAU 分母 = 5。呢個就係「分母 66 = 33×2」嘅
來源（8×5 ＋ 7×3 ＋ 5 = 66）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

CURRENCIES_9: Tuple[str, ...] = ("XAU", "USD", "EUR", "JPY", "GBP",
                                 "AUD", "CAD", "CHF", "NZD")

#: 源碼 `Pairs[28][2]`——順序即源碼順序，唔准重排（下游靠索引對齊）。
SOURCE_PAIRS: Tuple[Tuple[str, str], ...] = (
    ("EUR", "USD"), ("GBP", "USD"), ("AUD", "USD"), ("NZD", "USD"),
    ("USD", "JPY"), ("USD", "CHF"), ("USD", "CAD"),
    ("EUR", "GBP"), ("EUR", "JPY"), ("EUR", "CHF"), ("EUR", "AUD"),
    ("EUR", "CAD"), ("EUR", "NZD"),
    ("GBP", "JPY"), ("GBP", "CHF"), ("GBP", "AUD"), ("GBP", "CAD"),
    ("GBP", "NZD"),
    ("AUD", "JPY"), ("AUD", "CHF"), ("AUD", "CAD"), ("AUD", "NZD"),
    ("NZD", "JPY"), ("NZD", "CHF"), ("NZD", "CAD"),
    ("CAD", "JPY"), ("CAD", "CHF"), ("CHF", "JPY"),
)

#: 源碼 `GoldQ[7]`——想開 7 隻，broker 普遍只有 4 隻。
SOURCE_GOLD_Q: Tuple[str, ...] = ("EUR", "GBP", "AUD", "JPY", "CHF", "CAD", "NZD")

#: 實測 broker（Alpari-Pro.ECN-Demo／VantageMarkets）實際存在嘅金交叉。
BROKER_GOLD_CROSS: Tuple[str, ...] = ("XAUEUR", "XAUGBP", "XAUAUD", "XAUJPY")

#: 源碼想要但 broker 冇嘅三隻——`FindSym()` 返空即跳過。
MISSING_GOLD_CROSS: Tuple[str, ...] = tuple(
    "XAU" + q for q in SOURCE_GOLD_Q if "XAU" + q not in BROKER_GOLD_CROSS
)

GOLD_CROSS_HALF_WEIGHT = 0.5


class PairMapError(ValueError):
    """源碼解析失敗或結構同預期唔符。"""


@dataclass(frozen=True)
class Contribution:
    """一隻 instrument 對某個幣嘅一份貢獻。"""

    instrument: str
    ccy: str
    sign: int          # +1 / -1
    weight: float      # 1.0（fiat、XAUUSD）或 0.5（金交叉 quote 側）
    counts_denominator: bool  # 有冇令該幣分母 +1

    @property
    def label(self) -> str:
        return f"{self.instrument}:{self.ccy}{'+' if self.sign > 0 else '-'}" \
               f"{self.weight:g}"


def build_universe(broker_gold_cross: Sequence[str] = BROKER_GOLD_CROSS
                   ) -> List[str]:
    """由源碼結構砌出 instrument universe（28 fiat ＋ XAUUSD ＋ 實際金交叉）。"""
    gold = tuple(broker_gold_cross)
    # 驗證：每個金交叉都要係 "XAU" + GoldQ 內某幣（GoldQ 存嘅係 quote 幣名）
    bad = [g for g in gold if not g.startswith("XAU") or len(g) != 6]
    if bad:
        raise PairMapError(f"金交叉格式唔對: {bad}")
    unknown = [g for g in gold if g[3:] not in SOURCE_GOLD_Q]
    if unknown:
        raise PairMapError(f"金交叉嘅 quote 唔喺 GoldQ 內: {unknown}")
    if "XAUUSD" in gold:
        raise PairMapError("XAUUSD 唔應該當金交叉傳入（已獨立計）")
    univ = [b + q for b, q in SOURCE_PAIRS] + ["XAUUSD"] + list(gold)
    if len(set(univ)) != len(univ):
        raise PairMapError("universe 有重複 instrument")
    return univ


def contributions(broker_gold_cross: Sequence[str] = BROKER_GOLD_CROSS
                  ) -> List[Contribution]:
    """逐 instrument 列出佢對每個幣嘅貢獻（順序同源碼計算順序一致）。"""
    out: List[Contribution] = []
    for base, quote in SOURCE_PAIRS:
        inst = base + quote
        out.append(Contribution(inst, base, +1, 1.0, True))
        out.append(Contribution(inst, quote, -1, 1.0, True))
    out.append(Contribution("XAUUSD", "XAU", +1, 1.0, True))
    out.append(Contribution("XAUUSD", "USD", -1, 1.0, True))
    for sym in broker_gold_cross:
        q = sym[3:]
        if q not in CURRENCIES_9:
            raise PairMapError(f"{sym} 嘅 quote 唔係九幣之一")
        out.append(Contribution(sym, "XAU", +1, 1.0, True))
        out.append(Contribution(sym, q, -1, GOLD_CROSS_HALF_WEIGHT, True))
    return out


def denominators(broker_gold_cross: Sequence[str] = BROKER_GOLD_CROSS
                 ) -> Dict[str, int]:
    """每個幣嘅分母（＝`cnt[k]`，即 50 + c/cnt 嗰個 cnt）。"""
    cnt = {c: 0 for c in CURRENCIES_9}
    for item in contributions(broker_gold_cross):
        if item.counts_denominator:
            cnt[item.ccy] += 1
    return cnt


def denominator_total(broker_gold_cross: Sequence[str] = BROKER_GOLD_CROSS) -> int:
    return sum(denominators(broker_gold_cross).values())


def to_markdown_table(broker_gold_cross: Sequence[str] = BROKER_GOLD_CROSS
                      ) -> str:
    """33 隻 instrument 對照表（Markdown），可直接貼信。"""
    denom = denominators(broker_gold_cross)
    lines = [
        "| # | instrument | 類別 | 貢獻 | 分母受影響嘅幣 |",
        "|---|---|---|---|---|",
    ]
    by_inst: Dict[str, List[Contribution]] = {}
    for item in contributions(broker_gold_cross):
        by_inst.setdefault(item.instrument, []).append(item)
    for i, inst in enumerate(build_universe(broker_gold_cross), 1):
        items = by_inst[inst]
        if inst in ("XAUUSD",):
            kind = "gold"
        elif inst.startswith("XAU"):
            kind = "gold cross"
        else:
            kind = "fiat"
        parts = []
        for it in items:
            w = "" if it.weight == 1.0 else f"×{it.weight:g}"
            parts.append(f"{it.ccy}{'+' if it.sign > 0 else '-'}{w}")
        touched = "、".join(sorted({it.ccy for it in items}))
        lines.append(f"| {i} | {inst} | {kind} | {' / '.join(parts)} | {touched} |")
    lines.append("")
    lines.append("分母：" + "、".join(f"{c}={denom[c]}" for c in CURRENCIES_9) +
                 f"（合計 {sum(denom.values())}）")
    if MISSING_GOLD_CROSS:
        lines.append("源碼想要但 broker 冇（`FindSym` 返空即跳過）：" +
                     "、".join(MISSING_GOLD_CROSS))
    return "\n".join(lines)


_PAIRS_RE = re.compile(r"string\s+Pairs\s*\[\s*28\s*\]\s*\[\s*2\s*\]\s*=\s*\{(.*?)\}\s*;", re.S)
_GOLDQ_RE = re.compile(r"string\s+GoldQ\s*\[\s*7\s*\]\s*=\s*\{(.*?)\}\s*;", re.S)
_PAIR_ITEM_RE = re.compile(r'\{\s*"([A-Z]{3})"\s*,\s*"([A-Z]{3})"\s*\}')
_CCY_ITEM_RE = re.compile(r'"([A-Z]{3})"')


def parse_source(text: str) -> Tuple[Tuple[Tuple[str, str], ...], Tuple[str, ...]]:
    """由 MQL4／MQL5 源碼文字抽出 `Pairs` 同 `GoldQ`。"""
    mp = _PAIRS_RE.search(text)
    mg = _GOLDQ_RE.search(text)
    if not mp or not mg:
        raise PairMapError("搵唔到 Pairs[28][2] 或 GoldQ[7] 宣告")
    pairs = tuple(_PAIR_ITEM_RE.findall(mp.group(1)))
    goldq = tuple(_CCY_ITEM_RE.findall(mg.group(1)))
    if len(pairs) != 28:
        raise PairMapError(f"Pairs 解析出 {len(pairs)} 條，預期 28")
    if len(goldq) != 7:
        raise PairMapError(f"GoldQ 解析出 {len(goldq)} 隻，預期 7")
    return pairs, goldq


def verify_against_source(paths: Sequence[str]) -> List[str]:
    """逐個源碼驗證常數同源碼一致；回傳不一致描述（空 list = 全中）。"""
    problems: List[str] = []
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as exc:                       # pragma: no cover - IO
            problems.append(f"{path}: 讀取失敗 {exc}")
            continue
        try:
            pairs, goldq = parse_source(text)
        except PairMapError as exc:
            problems.append(f"{path}: {exc}")
            continue
        if pairs != SOURCE_PAIRS:
            problems.append(f"{path}: Pairs 同常數唔一致")
        if goldq != SOURCE_GOLD_Q:
            problems.append(f"{path}: GoldQ 同常數唔一致")
    return problems
