"""原作 CCY Power 計數比模型（count model）——TDD 第一版。

為咩要另開一個模型
------------------
`ccy_backtest/core.py` 用 **RSI−50 × ATR% 加權平均**（假設 A-3），
產出係**連續實數**。但 AC 交的原作真值唔可能係連續值：

    真值 180 格（9 幣 × 20 時點）只有 66 個 distinct 值，
    且 100% 落在 k/N 格點上（N = 該幣有效對數）。
    若係 RSI/ATR 連續值，2dp 下理論上應出 901 個 distinct 值。

⇒ 原作公式係**計數比**：

    Power_c = 9 × Σ(up) / (C × N)
      up ∈ 0..C 的整數（C = Period − 1）
      N  = 該幣此刻可用的夥伴數
      XAU 分母 = G（黃金交叉總數）

C = 9 已由 50 份 `.dat` 全量解碼證實**恆定**（唔係 Period−1 隨 Period 變）。

本模組只實作「最簡版」三個自由度選項（老闆 2026-12-01 08:01 選 a，
commit `4d4e772d3`；docstring 舊寫「12:xx」係時區誤讀，已更正）：

    (a) 比較對象：**收盤對收盤**（close[i] vs close[i−j]）
    (b) 用邊根 bar：**只用已收 bar**（target 那根當作形成中，唔計入）
    (c) 平盤處理：**當作唔升**（計 0）

⚠️ 呢三個選擇係**待驗假設**，唔係已證結論。若對拍落空，先換呢三格，
唔好改公式骨架（骨架已由五個獨立來源證實）。
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional, Sequence

#: 常數 C：比較次數。50 份 `.dat` 全量解碼證實恆定 9（與 Period 無關）。
COMPARE_COUNT = 9

#: 9 條貨幣線。
CURRENCIES_9 = ("USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD", "XAU")


def up_count(closes: Sequence[float], index: int,
             c: int = COMPARE_COUNT) -> Optional[int]:
    """``closes[index]`` 相對之前 ``c`` 根 close 的上升次數（0..c）。

    平盤（相等）計 0——按老闆選的假設 (c)。

    ``index < c`` 時無足夠歷史 ⇒ 回 ``None``（唔准用不足的樣本硬算）。
    """
    if index < c:
        return None
    cur = closes[index]
    n = 0
    for j in range(1, c + 1):
        if cur > closes[index - j]:
            n += 1
    return n


def up_series(closes: Sequence[float], c: int = COMPARE_COUNT) -> List[Optional[int]]:
    """整條序列的 up 計數；前 ``c`` 個為 ``None``。"""
    return [up_count(closes, i, c) for i in range(len(closes))]


def _contributors(inst: str) -> List[str]:
    """一個 instrument 計入邊幾個貨幣（對齊引擎 parse_instrument 語義）。

    - 主要對 ``EURUSD`` ⇒ ``["EUR", "USD"]``
    - 黃金交叉 ``XAUEUR`` ⇒ ``["XAU", "EUR"]``
    - ``XAUUSD`` ⇒ ``["XAU", "USD"]``（引擎 parse_instrument 兩邊都累加）

    ⚠️ 與 `engine/parity_instruments._contributors` 用同一套語義；
    ``XAUUSD`` 唔可以特例成只計 XAU（真值反解 USD 分母 = 8 已證）。
    """
    if inst.startswith("XAU"):
        return ["XAU", inst[3:]]
    return [inst[:3], inst[3:]]


def power_at(closes_by_inst: Dict[str, Sequence[float]],
             index_by_inst: Dict[str, int],
             instruments: Sequence[str],
             c: int = COMPARE_COUNT) -> Dict[str, Optional[float]]:
    """單一時點的 9 條 power 值（0..9；資料不足回 ``None``）。

    ``closes_by_inst``：``{instrument: [close, ...]}``（按時間升序，**只含已收 bar**）
    ``index_by_inst`` ：``{instrument: 該時點在各自序列的 index}``

    算法（原作骨架）：

        for 每個 instrument:
            u = up_count(closes[inst], index[inst], c)          # 0..c
            if u is None: 跳過（該對此刻無足夠歷史）
            base, quote = contributors(inst)
            c_sum[base]  += u        # base 升值 ⇒ base 強
            c_sum[quote] += (c − u)  # quote 貶值 ⇒ quote 弱
            cnt[base] += 1 ; cnt[quote] += 1
        Power[k] = 9 * c_sum[k] / (c * cnt[k])

    即 ``Power = (c_sum / cnt) × (9/c)``——``c_sum/cnt`` 係「平均上升次數」
    （0..c），乘 9/c 映射到 0..9 刻度。

    ``cnt == 0`` 的貨幣回 ``None``（唔准假造 4.5 中性值）。
    """
    c_sum: Dict[str, float] = {k: 0.0 for k in CURRENCIES_9}
    cnt: Dict[str, int] = {k: 0 for k in CURRENCIES_9}
    for inst in instruments:
        series = closes_by_inst.get(inst)
        if series is None:
            continue
        idx = index_by_inst.get(inst)
        if idx is None:
            continue
        u = up_count(series, idx, c)
        if u is None:
            continue
        for ccy in _contributors(inst):
            if ccy not in c_sum:
                continue
            if inst.startswith("XAU"):
                # XAU 開頭：base 恒為 XAU，quote 係對應法幣
                base_is_xau = True
            else:
                base_is_xau = False
            is_base = (ccy == ("XAU" if base_is_xau else inst[:3]))
            if is_base:
                c_sum[ccy] += u
            else:
                c_sum[ccy] += (c - u)
            cnt[ccy] += 1
    out: Dict[str, Optional[float]] = {}
    for k in CURRENCIES_9:
        out[k] = (9.0 * c_sum[k] / (c * cnt[k])) if cnt[k] > 0 else None
    return out


def quantise(value: Optional[float], ndigits: int = 2) -> Optional[float]:
    """報值前量化（真值係 2dp，對拍時 clone 亦要同口徑）。

    ⚠️ 對拍用 1e-4 容差而真值只報 2dp ⇒ clone 必須先量化到 2dp，
    否則 ``|round(x,2) − x|`` 本身可達 0.005（實測 57.8% 格數會假 FAIL）。

    ⚠️ **必須 half-up，唔可以用 Python 內建 ``round()``**：內建係
    banker's rounding（逢五取偶），``round(0.125, 2) == 0.12``；
    但真值係 half-up（``0.125 → 0.13``）。實測 k/N（N∈{5,7,8}）上
    有 **18 個格點**兩者分歧（k=1,5,9,… 配 N=8；k=… 配 N=5/7），
    真值 180 格實測亦有格受影響 ⇒ 用 ``round()`` 會製造假 FAIL。
    """
    if value is None:
        return None
    q = Decimal(repr(float(value)))
    return float(q.quantize(Decimal(1).scaleb(-ndigits), rounding=ROUND_HALF_UP))
