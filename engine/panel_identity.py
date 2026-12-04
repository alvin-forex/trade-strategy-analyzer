"""原版 CCY Power 面板真值的兩條結構不變量（機器可重跑，唔靠人手數）。

為咩需要呢個工具
----------------
WP1 對拍卡喺「clone 同真值差 ~1 個 power 單位」好耐。過去十幾輪都係逐族試
（常數偏移／翻轉／欄位排列／TF／價格欄／平滑…），全部否證。呢個模組唔再試
假設，而係**直接量真值自己嘅結構**，用兩條數學上必然成立的不變量做閘：

1. **晶格（denominator）**：原作 `Power_c = 9·Σu_c / (c·N_c)`，`Σu_c` 係整數
   ⇒ `Power_c × N_c` 必然係整數（或 2dp 四捨五入後殘差 ≤ `0.005·N_c`）。
   所以「邊個 N 令全部值都落格」可以直接由真值反解，唔使信任何文件。

2. **恆等式（instrument 數）**：每隻 instrument 貢獻 `u` 去 base、`c−u` 去 quote，
   兩邊都 `cnt++`，所以 `Σ_c Power_c × N_c ≡ 9·K`（K＝instrument 數）。
   呢條式把「面板當時用幾多隻 instrument」變成一個可量度嘅整數。

2026-12-04 實測（A06E reader csv，86,322 行全 TF 乾淨行）
----------------------------------------------------------
· **86,322 / 86,322 行**都符合 K=32 或 K=33 其中一個 regime，**零行兩邊都唔中**。
  （32=62,235、33=9,236、兩邊都落格分辨唔到=14,851）
· K=32 ↔ K=33 嘅切換發生喺 **2026.10.16 23:54–23:55 這一分鐘**：H1 最後一條只中 K=32
  同第一條只中 K=33 **都係 23:54**；H4／M30 到 23:55 才轉。分歧貨幣只有 GBP（N 7→8）
  同 XAU（N 4→5）⇒ 新加嘅係 **XAUGBP**（一隻同時加 GBP 同 XAU 分母的黃金交叉盤）。
  呢個唔係猜：33 隻 universe 逐隻試「抽走一隻」，**只有抽走 XAUGBP 才重現 K=32 的
  整張分母表**（`_contributors()` 實算，其餘 32 隻抽走都唔得）。
· 呢點對對拍有實質後果：**2026-10-16 之前嘅真值，用 33 隻 universe 結構上對唔上**，
  唔係「差少少」，係分母本身唔同。

⚠️ 唔好把 `PANEL_REGIMES` 當成「最新就係正確」：揀 regime 要用**真值行自己的
timestamp**，唔好用「跑嘅時候最新係邊個」。

⚠️ 呢兩條式只驗「面板嘅計數結構」，唔驗價格源、唔驗 up 定義。落格 ≠ 計法一致。
"""
from __future__ import annotations

import csv
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

#: 面板 9 條線的顯示次序（同 `engine.count_power.CURRENCIES_9` 一致）。
CURRENCIES_9 = ("USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD", "XAU")

#: `Power = 9·Σu / (c·N)` 入面嘅 c。恆等式右邊係 `c·K`，所以 c 會抵銷唔到——
#: 呢個常數要同 `engine.count_power.COMPARE_COUNT` 保持同一個值。
COMPARE_COUNT = 9


class PanelRegimeError(ValueError):
    """真值行兩條不變量都唔中——即係呢批值唔係同一個面板出來的。"""


#: 面板真值出現過的兩個 regime。
#:
#: key = instrument 數；value = 逐貨幣分母。
#: `since` 只係文件用嘅說明，**判斷要睇真值行自己嘅 timestamp**（見
#: :func:`classify_row` 同 :func:`classify_rows`）。
PANEL_REGIMES: Dict[int, Dict[str, object]] = {
    32: {
        "denominators": {"USD": 8, "EUR": 8, "JPY": 8, "GBP": 7, "AUD": 8,
                         "CAD": 7, "CHF": 7, "NZD": 7, "XAU": 4},
        "note": "2026-10-16 23:54 之前：33 隻 universe 但 broker 冇 XAUGBP",
    },
    33: {
        "denominators": {"USD": 8, "EUR": 8, "JPY": 8, "GBP": 8, "AUD": 8,
                         "CAD": 7, "CHF": 7, "NZD": 7, "XAU": 5},
        "note": "2026-10-16 23:54 之後：加咗 XAUGBP",
    },
}


def denominators(instrument_count: int) -> Dict[str, int]:
    """指定 regime 的逐貨幣分母（回傳 copy，唔好改到 module 常數）。"""
    try:
        return dict(PANEL_REGIMES[instrument_count]["denominators"])  # type: ignore[arg-type]
    except KeyError:
        raise PanelRegimeError(
            f"未知 regime：instrument 數 {instrument_count} 冇記錄過"
            f"（已知 {sorted(PANEL_REGIMES)}）")


def rounding_bound(denoms: Mapping[str, int], ndigits: int = 2) -> float:
    """`Σ_c Power_c × N_c` 的 2dp 捨入容差。

    每條線各自捨入到 2dp，誤差最多 `0.5·10^−ndigits`；乘 `N_c` 之後逐個累加
    ⇒ 總容差 = `0.5·10^−ndigits · Σ_c N_c`。K=32 時 0.32、K=33 時 0.33。
    """
    half_last_digit = 0.5 * 10.0 ** (-ndigits)
    return half_last_digit * sum(denoms.values())


def weighted_total(values: Mapping[str, float],
                   denoms: Mapping[str, int]) -> float:
    """`Σ_c Power_c × N_c`——恆等式左邊，單位係「count」。"""
    return sum(float(values[c]) * denoms[c] for c in CURRENCIES_9)


def expected_total(instrument_count: int,
                   compare_count: int = COMPARE_COUNT) -> float:
    """恆等式右邊 `c·K`。K=32→288、K=33→297。"""
    return float(compare_count * instrument_count)


def matches_regime(values: Mapping[str, float], instrument_count: int,
                   compare_count: int = COMPARE_COUNT,
                   ndigits: int = 2) -> bool:
    """呢一行值係唔係落喺指定 regime 的恆等式容差之內。"""
    denoms = denominators(instrument_count)
    total = weighted_total(values, denoms)
    return abs(total - expected_total(instrument_count, compare_count)) \
        <= rounding_bound(denoms, ndigits) + 1e-9


def classify_row(values: Mapping[str, float],
                 candidates: Iterable[int] = (32, 33),
                 compare_count: int = COMPARE_COUNT,
                 ndigits: int = 2) -> Tuple[int, ...]:
    """一行值符合邊幾個 regime。

    回傳 tuple：`(33,)` / `(32,)` / `(32, 33)`（兩個都中＝呢行分辨唔到 regime）；
    **空 tuple ＝ 兩邊都唔中，即係呢行唔係同一個面板出來的**。

    分辨唔到係常態而唔係錯誤：K=32 同 K=33 只在 GBP/XAU 兩條線上有分歧，
    當 `Power_GBP×8` 同 `Power_XAU×5` 恰好令兩邊都落格，就分唔開。
    """
    return tuple(k for k in sorted(candidates)
                 if matches_regime(values, k, compare_count, ndigits))


def lattice_denominators(values: Sequence[float],
                         candidates: Iterable[int] = range(2, 13),
                         ndigits: int = 2) -> List[int]:
    """邊幾個分母令**全部**值都落 `k/N` 晶格（殘差 ≤ `0.5·10^−ndigits · N`）。

    呢個係**唔使信任何文件**嘅反解：真值自己講出分母。
    實測 pre-switch：USD/EUR/JPY/AUD→[8]、GBP/CAD/CHF/NZD→[7]、XAU→[4, 8, 12]；
    post-switch：GBP→[8]、XAU→[5, 10]——同 :data:`PANEL_REGIMES` 逐個吻合。

    ⚠️ 分母越大越容易「落格」（`k/N` 格越密），所以細候選唔中、大候選中係假象。
    要判 N 就睇**最小**嗰個中嘅候選，唔好睇最大。
    """
    if not values:
        return []
    scale = 0.5 * 10.0 ** (-ndigits)
    out: List[int] = []
    for n in candidates:
        bound = scale * n
        if all(abs(float(v) * n - round(float(v) * n)) <= bound + 1e-9
               for v in values):
            out.append(n)
    return out


#: 真值 CSV 的時間欄寫法——AC 四批分別用過，只認一個會靜靜讀出 0 行。
#: `timestamp_srv` 係 2026-12-04 那批（`panel_truth_H1_last20.csv`、
#: `reader_panel_20261126_1536_1711.csv`）用的寫法，前綴同 reader 原生的
#: `timestamp` 唔同，漏咗會令整份檔案讀成 0 行而唔報錯。
_TIME_FIELDS = ("time", "timestamp", "server_time", "timestamp_srv", "time_srv")

#: reader 輸出（`CCYPowerReader_A06E.mq4`）的時間欄，同 AC 手抄檔唔同一個字。
_READER_TIME_FIELD = "timestamp"

#: reader 輸出的寬表欄名 pattern：`ccy1_name,ccy1_power,...,ccy9_name,ccy9_power`。
#: 呢個係 MQL4 `FileWrite` 逐欄寫出來的固定佈局，**唔係** wide（一幣一欄）。
_PAIR_INDEXES = tuple(range(1, COMPARE_COUNT + 1))


def _read_pair_rows(path: str) -> List[Tuple[str, Dict[str, float]]]:
    """讀 reader 的 `ccyN_name/ccyN_power` 成對佈局。

    呢個佈局有兩個坑，兩者都會令「同一行」被讀成合法值：

    1. **幣名可以係垃圾**——reader 讀唔到面板格就會寫空字串或 `BUY`／`SELL`
       （實測 95,478 行入面有）。呢類行必丟，唔可以靠位置補。
    2. **幣名可能重複或缺幣**——同一行寫兩次 USD 就唔再係 9 條線的截面。
       要 `set(names) == set(CURRENCIES_9)` 才算齊行。
    """
    out: List[Tuple[str, Dict[str, float]]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            label = (row.get(_READER_TIME_FIELD) or "").strip()
            if not label:
                continue
            values: Dict[str, float] = {}
            for i in _PAIR_INDEXES:
                name = (row.get(f"ccy{i}_name") or "").strip().upper()
                raw = (row.get(f"ccy{i}_power") or "").strip()
                if not name or not raw:
                    break
                if name not in CURRENCIES_9 or name in values:
                    break
                try:
                    values[name] = float(raw)
                except ValueError:
                    break
            if len(values) == len(CURRENCIES_9):
                out.append((label, values))
    return out


def read_panel_rows(path: str) -> List[Tuple[str, Dict[str, float]]]:
    """讀面板真值 CSV → `[(時間字串, {ccy: power})]`，只保留 9 幣齊的行。

    自動分辨兩種佈局（靠欄名，唔靠檔名）：

    · **wide**——一幣一欄（AC 手抄／手交的格式）
    · **pair**——`ccyN_name` / `ccyN_power` 成對（reader 直接輸出）

    同 `engine.count_parity.read_truth` 的分工：嗰邊係對拍入口（會做時區轉換），
    呢邊只做結構檢定，唔碰時間，所以原字串照傳出去。
    """
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        header = next(csv.reader(fh), [])
    if {"ccy1_name", "ccy1_power"} <= set(h.strip() for h in header):
        return _read_pair_rows(path)

    out: List[Tuple[str, Dict[str, float]]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            label = ""
            for field in _TIME_FIELDS:
                label = (row.get(field) or "").strip()
                if label:
                    break
            if not label:
                continue
            values: Dict[str, float] = {}
            for ccy in CURRENCIES_9:
                raw = (row.get(ccy) or "").strip()
                if not raw:
                    break
                values[ccy] = float(raw)
            if len(values) == len(CURRENCIES_9):
                out.append((label, values))
    return out


def classify_rows(rows: Sequence[Tuple[str, Dict[str, float]]],
                  ndigits: int = 2) -> Dict[str, object]:
    """成批真值行逐行分類 → regime 統計 ＋ 切換邊界。

    回傳 dict：

    ``counts``       ``{regime_key_string: 行數}``，key 係 ``"32"`` / ``"33"`` /
                     ``"32+33"``（分辨唔到）／``"none"``（兩邊都唔中）
    ``unexplained``  兩邊都唔中的行（`(label, weighted totals)`）——**唔係空就係紅燈**
    ``last_only``    逐 regime：最後一條「只中呢個 regime」的時間字串
    ``first_only``   逐 regime：第一條「只中呢個 regime」的時間字串
    """
    counts: Dict[str, int] = {}
    unexplained: List[Tuple[str, Dict[int, float]]] = []
    only: Dict[int, List[str]] = {k: [] for k in PANEL_REGIMES}
    for label, values in rows:
        hit = classify_row(values, ndigits=ndigits)
        if not hit:
            unexpected: Dict[int, float] = {}
            for k in PANEL_REGIMES:
                den = denominators(k)
                unexpected[k] = weighted_total(values, den) \
                    - expected_total(k)
            unexplained.append((label, unexpected))
            key = "none"
        elif len(hit) == 1:
            only[hit[0]].append(label)
            key = str(hit[0])
        else:
            key = "+".join(str(k) for k in hit)
        counts[key] = counts.get(key, 0) + 1
    return {
        "counts": counts,
        "unexplained": unexplained,
        "last_only": {k: (v[-1] if v else None) for k, v in only.items()},
        "first_only": {k: (v[0] if v else None) for k, v in only.items()},
    }


def summarise(result: Mapping[str, object], source: str = "") -> str:
    """一行式結論（報告／交付信直接引用，唔使人手抄數）。"""
    counts: Dict[str, int] = result["counts"]  # type: ignore[assignment]
    unexplained: List[Tuple[str, Dict[int, float]]] = result["unexplained"]  # type: ignore[assignment]
    total = sum(counts.values())
    parts = " ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    head = f"panel_identity{' (' + source + ')' if source else ''}：" \
           f"{total} 行（{parts}）"
    if unexplained:
        first = unexplained[0]
        return (f"{head} ⇒ **{len(unexplained)} 行兩邊 regime 都唔中**"
                f"（首條 {first[0]}，K32 偏 {first[1].get(32, 0):+.2f}、"
                f"K33 偏 {first[1].get(33, 0):+.2f}）——呢批值唔係同一個面板出來的")
    last = result["last_only"]  # type: ignore[assignment]
    first = result["first_only"]  # type: ignore[assignment]
    return (f"{head} ⇒ 全部落其中一個 regime；"
            f"K32 最後一條 {last.get(32)}、K33 第一條 {first.get(33)}")


def _main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="檢定面板真值的晶格與 instrument 數恆等式")
    parser.add_argument("--truth", required=True, nargs="+",
                        help="真值 CSV（可多個，逐個報）")
    parser.add_argument("--ndigits", type=int, default=2)
    parser.add_argument("--quiet", action="store_true",
                        help="只印一行結論")
    args = parser.parse_args(argv)

    rc = 0
    for path in args.truth:
        rows = read_panel_rows(path)
        if not rows:
            print(f"{path}：讀唔到任何 9 幣齊的行（時間欄認 "
                  f"{'/'.join(_TIME_FIELDS)}）")
            rc = 1
            continue
        result = classify_rows(rows, ndigits=args.ndigits)
        print(summarise(result, source=path.split("/")[-1]))
        if args.quiet:
            continue
        print("  counts:", result["counts"])
        print("  last_only:", result["last_only"])
        print("  first_only:", result["first_only"])
        for ccy in CURRENCIES_9:
            values = [v[ccy] for _l, v in rows]
            print(f"  {ccy:<4} lattice denominators: "
                  f"{lattice_denominators(values, ndigits=args.ndigits)}")
        if result["unexplained"]:
            rc = 1
    return rc


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main())
