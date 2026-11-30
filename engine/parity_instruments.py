"""#79 H1 parity 前置：instrument 覆蓋 → 逐貨幣可算判定。

為咩需要呢個工具
----------------
CurrencyPower v3 白皮書（`ccy_backtest/ref/CurrencyPower_v3_WhitePaper.md` §3.3–§3.4）：

    pw[k] = 50 + c[k] / cnt[k]        # cnt = 該貨幣的有效對數

cnt 係**分母**。少一對，分母就細一，power 值必然唔同——所以 partial 覆蓋
**唔可以近似** full 覆蓋，唔可以「有幾多對用幾多對」當 parity 交數。

2026-11-30 AC 交付 M1 dump 只得 3 個 instrument（EURUSD／USDJPY／XAUUSD），
而公式要 36 個。本模組把「夠唔夠料」變成一行機器可重跑結論，
唔使人手數、唔使開 Excel。

用法
----
    >>> from engine.parity_instruments import coverage, summarise_line
    >>> summarise_line(coverage(["EURUSD", "USDJPY", "XAUUSD"]))
    '唔可以對拍：3 / 36 instrument，0 / 9 貨幣可完整計算（缺 AUD, CAD, CHF, GBP, NZD）'

與 `engine/parity_coverage.py` 分工
----------------------------------
  · `parity_coverage` = **時間窗口**夠唔夠（真值時點有冇落在 M1 覆蓋範圍內）
  · `parity_instruments` = **instrument** 夠唔夠（公式要的對有冇齊）
  兩層都過才叫「可以對拍」。
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Sequence

#: 白皮書 §3.1：28 個主要貨幣對。
MAJORS = (
    "AUDCAD", "AUDCHF", "AUDJPY", "AUDNZD", "AUDUSD",
    "CADCHF", "CADJPY", "CHFJPY",
    "EURAUD", "EURCAD", "EURCHF", "EURGBP", "EURJPY", "EURNZD", "EURUSD",
    "GBPAUD", "GBPCAD", "GBPCHF", "GBPJPY", "GBPNZD", "GBPUSD",
    "NZDCAD", "NZDCHF", "NZDJPY", "NZDUSD",
    "USDCAD", "USDCHF", "USDJPY",
)

#: 白皮書 §3.4：7 個黃金交叉盤（XAUUSD 另計，唔喺呢個 tuple）。
#:
#: ⚠️ 拼寫以 `ccy_backtest/universe.py: GOLD_CROSSES` 為準：**XAUGBP**（G-B-P）。
#: 本模組原本誤寫成 `XAUGPB`（字母對調），造成兩個靜默後果：
#:   ① `_contributors("XAUGPB")` 回 ["XAU","GPB"]——"GPB" 唔在 9 個貨幣內，
#:      靜靜消失，令 GBP 的 need 少算 1（報 7，引擎真實係 8）。
#:   ② `instruments_in_dir()` 只認白名單 ⇒ AC 照 broker 慣例交的
#:      `XAUGBP_M1_*.csv` 被當雜檔丟棄，永遠達不到 36/36。
#: 兩者都唔會報錯。守門測試：`test_whitelist_matches_engine_universe`
#: ＋`test_no_unknown_currency_in_contributors`。
XAU_CROSS = (
    "XAUEUR", "XAUGBP", "XAUAUD", "XAUJPY", "XAUCHF", "XAUCAD", "XAUNZD",
)

#: 全部 36 個 instrument（28 主要對 + XAUUSD + 7 黃金交叉盤）。
#:
#: 用途：**擋雜檔**（`instruments_in_dir()` 的白名單）＋向後兼容。
#: 對拍基準見 :data:`PARITY_UNIVERSE`。
INSTRUMENTS_36 = MAJORS + XAU_CROSS + ("XAUUSD",)

#: **對拍基準 universe ＝ 33 隻**（2026-12-01 01:01 老闆裁決方案 A）。
#:
#: 兩個獨立證據同向：
#:   ① 真值 180 格反解 `round_half_up(k/N, 2)` 命中 **180/180**，分母
#:      USD8/EUR8/JPY8/GBP8/AUD8/CAD7/CHF7/NZD7/XAU5，合計 66 ＝ 33×2。
#:      （見 exchange/from_zcode/20261201_0040_ZCODE_79全量parity阻塞_RSIwarmup_原料唔夠/）
#:   ② 老闆確認 Alpari 同 Vantage 兩個 broker 都冇 XAUCHF／XAUCAD／XAUNZD。
#:
#: ⇒ 覆蓋閘按 **33/33** 驗收；36 隻只保留作擋雜檔白名單。
PARITY_UNIVERSE = tuple(i for i in INSTRUMENTS_36
                        if i not in ("XAUCHF", "XAUCAD", "XAUNZD"))

#: 面板的 9 條線，按顯示次序（XAU 係黃金，唔係普通貨幣）。
CURRENCIES_9 = ("USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD", "XAU")


def _contributors(inst: str) -> List[str]:
    """一個 instrument 會計入邊幾個貨幣的 power。

    **語義對齊引擎** `ccy_backtest/core.py: compute_power_history` 的實際行為：
    用 `universe.parse_instrument()` 拆 base／quote 之後，**兩邊都累加**。

    ⚠️ 2026-12-01 更正：本函數原本把 XAUUSD 特例成「只計 XAU」，理由係白皮書
    §3.4 一句「全部計入 XAU」。但引擎 `parse_instrument("XAUUSD")` 回
    `("XAU", "USD")`、base/quote 兩邊都累加 ⇒ 真值 USD 分母係 **8**
    （7 個主對 + XAUUSD），唔係 7。真值 180/180 反解確認 USD=8。
    gate 若照舊報 USD need=7，33 隻齊都會判 USD 不可算 —— 假陰性。

    黃金交叉盤（XAUEUR 等）：base=XAU、quote=EUR ⇒ XAU 同 quote 各計一次。
    """
    if inst.startswith("XAU"):
        return ["XAU", inst[3:]]
    return [inst[:3], inst[3:]]


def _pairs_for(ccy: str, universe: Sequence[str] = PARITY_UNIVERSE) -> List[str]:
    """指定貨幣在指定 universe 入面，會計入其 power 的全部對。"""
    return [inst for inst in universe if ccy in _contributors(inst)]


class Coverage(dict):
    """``{ccy: {...}}`` 加上「呢次用了邊啲 instrument」的記錄。

    繼承 dict 係為了呼叫端照舊用 ``cov["USD"]["have"]``；
    額外的 ``instruments`` 屬性令 :func:`summarise_line` 唔使再要呼叫端重傳一次。
    """

    def __init__(self, instruments: Sequence[str]):
        super().__init__()
        self.instruments: List[str] = sorted({str(i).strip().upper() for i in instruments})


def coverage(instruments: Iterable[str],
             universe: Sequence[str] = PARITY_UNIVERSE) -> Coverage:
    """逐貨幣判定「呢個貨幣的 power 可否完整計出」。

    ``instruments`` 係手上真實有的 instrument 名（大小寫敏感，全大寫）。
    ``universe`` 係對拍基準（預設 :data:`PARITY_UNIVERSE` ＝ 33 隻）。
    回傳 ``{ccy: {need, have, missing, computable}}``，並附 ``.instruments``。

    判定標準係 **have == need**，唔係 have > 0——因為 cnt 係分母，
    少一對就算唔出同一個值。
    """
    have = {str(i).strip().upper() for i in instruments}
    out = Coverage(have)
    for ccy in CURRENCIES_9:
        need = _pairs_for(ccy, universe)
        got = [p for p in need if p in have]
        missing = [p for p in need if p not in have]
        out[ccy] = {
            "need": len(need),
            "have": len(got),
            "missing": missing,
            "computable": len(got) == len(need),
        }
    return out


def missing_instruments(instruments: Iterable[str],
                        universe: Sequence[str] = INSTRUMENTS_36) -> List[str]:
    """``universe`` 入面邊幾個未有（保持原次序）。

    預設用 36 隻白名單（擋雜檔／申報用途向後兼容）；對拍驗收請傳
    ``universe=PARITY_UNIVERSE``。
    """
    have = {str(i).strip().upper() for i in instruments}
    return [i for i in universe if i not in have]


def summarise_line(cov: Dict[str, dict], instruments: Sequence[str] = (),
                   universe: Sequence[str] = PARITY_UNIVERSE) -> str:
    """一行結論，直接寫得入信／PR body。

    ``instruments`` 可省——``coverage()`` 的回傳已自帶 ``.instruments``；
    顯式傳入時以呼叫端為準（例如只計「真的有檔案」的那批）。
    ``universe`` 係對拍基準（預設 33 隻）；要報 36 白名單口徑請顯式傳。
    """
    if not instruments:
        instruments = getattr(cov, "instruments", ())
    ok = [c for c in CURRENCIES_9 if cov[c]["computable"]]
    bad = [c for c in CURRENCIES_9 if not cov[c]["computable"]]
    head = "可以對拍：" if not bad else "唔可以對拍："
    parts = []
    if instruments:
        parts.append("%d / %d instrument" % (len(set(instruments) & set(universe)),
                                             len(universe)))
    parts.append("%d / %d 貨幣可完整計算" % (len(ok), len(CURRENCIES_9)))
    line = head + "，".join(parts)
    if bad:
        line += "（缺 %s）" % ", ".join(bad)
    return line


def instruments_in_dir(path: str,
                       suffixes: Sequence[str] = (),
                       pattern: str = r"^(?P<sym>[A-Z]{6})_M1_.*\.csv(?:\.gz)?$") -> List[str]:
    """由一個 dump 目錄掃出 instrument 名。

    認兩種命名（都是 AC 實際交過的）：
      · `<SYM>_M1_60d.csv[.gz]`            —— 11-24／11-30 1730 批（長格式，有 time 欄）
      · `<SYM>_M1_20261126UTC.csv`        —— 11-30 2305 批（單日格式，只有 iso_utc）

    只認 36 個白名單內的名字，其他檔（`ac_m1_all_report.csv`、`coverage.csv`、
    README）自動略過。``suffixes`` 保留給舊呼叫端，傳了就只認那幾個尾綴。
    """
    import os
    import re

    known = set(INSTRUMENTS_36)
    rx = re.compile(pattern)
    found = set()
    try:
        entries = os.listdir(path)
    except OSError:
        return []
    for name in entries:
        if suffixes:
            for suf in suffixes:
                if name.endswith(suf):
                    sym = name[: -len(suf)].upper()
                    if sym in known:
                        found.add(sym)
                    break
            continue
        m = rx.match(name)
        if m and m.group("sym") in known:
            found.add(m.group("sym"))
    return sorted(found)


def _main(argv: Sequence[str]) -> int:
    """CLI：``python -m engine.parity_instruments <m1-dump-dir> [--universe 33|36]``"""
    import sys

    args = [a for a in argv[1:] if not a.startswith("--")]
    uni = PARITY_UNIVERSE
    if "--universe" in argv:
        mode = argv[argv.index("--universe") + 1] if argv.index("--universe") + 1 < len(argv) else "33"
        args = [a for a in args if a != mode]
        uni = INSTRUMENTS_36 if mode == "36" else PARITY_UNIVERSE
    if len(args) != 1:
        print("用法：python -m engine.parity_instruments <m1-dump-dir> [--universe 33|36]",
              file=sys.stderr)
        return 2
    syms = instruments_in_dir(args[0])
    cov = coverage(syms, uni)
    print("有 %d / %d instrument：%s" % (len(syms), len(uni), ", ".join(syms) or "（無）"))
    print()
    print("%-5s %-5s %-5s %-6s %s" % ("貨幣", "需N", "有", "可算", "缺"))
    for c in CURRENCIES_9:
        r = cov[c]
        print("%-5s %-5d %-5d %-6s %s" % (c, r["need"], r["have"],
                                          "YES" if r["computable"] else "NO",
                                          "—" if r["computable"] else ", ".join(r["missing"])))
    print()
    print(summarise_line(cov, universe=uni))
    return 0 if all(cov[c]["computable"] for c in CURRENCIES_9) else 1


if __name__ == "__main__":
    import sys

    raise SystemExit(_main(sys.argv))
