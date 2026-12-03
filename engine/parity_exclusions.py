"""對拍排除法：把「已否證的假設族」變成可重跑機檢，唔留喺對話。

## 為咩要有呢個模組

WP1 route-A 對拍卡喺 `hit 11/180`（mean_gap 0.7119）。偏差有系統性方向
（CAD 20/20 負、XAU 17/20 正、USD 19/20 負），所以一直有一組「貼合」假設：
改吓邊隻 instrument 嘅 base/quote 方向、或者當佢夥伴缺一隻，就會對得上。

呢類假設**可以窮舉**，唔需要用「擬合得好唔好」嚟判斷。本模組提供兩個
唔依賴任何行情數據嘅判據，令「查過唔得」變成一句可重現的機檢結論。

## 判據一：真值落唔落喺 k/N 晶格（`:func:`lattice_n`）

若真值係 `Power = c_sum / N` 再四捨五入到 2dp，則 `value × N` 必須係整數
（誤差 ≤ 0.005 N）。呢條只用真值本身，**完全唔碰 M1**。它同時釘死 N 同
證明「真值係計數比模型」而唔係 RSI/ATR 連續值——連續值唔會落格。

## 判據二：真值可唔可以寫成 k 條 leg 嘅和（`:func:`exact_leg_sum`）

每隻 instrument 有兩條 leg：base 側貢獻 `u`（0..c），quote 側貢獻 `c−u`。
於是「某幣嘅真值」若真係由若干隻 instrument 加總而成，就係一個
**子集和**問題：揀 k 條 leg，令 20 個時點同時相等。

因為每條 leg 都 ≥ 0 且 ≤ c，剪枝極強：`acc + c·剩餘 < obs` 或 `acc > obs`
即棄。實測 CAD（k=7、66 條 leg）122,929 個節點就窮舉完。

**呢個方法有一個關鍵優點**：它唔止否證「換邊」同「缺夥伴」，而係否證
**任何** 7 條 leg 的組合——包括我們未曾想到的配對。

## ⚠️ 正控制係必需嘅

「搵唔到解」同「搜尋器壞咗」出嚟嘅輸出**一模一樣**。所以每次負面結論都必須
配一個正控制：種一組已知可行嘅 leg，要求同一個搜尋器搵返佢。
`tests/test_parity_exclusions.py` 有對應測試；實測 k=2/3/4 及 k=7（CAD 名義腿）
全部搵返（k=7 用 840 個節點）。

## 2026-12-03 實測結論

* 晶格：CAD/CHF/NZD 完美落 k/7（worst 0.030 ≤ 0.035）；XAU 落 k/5（0.000）；
  USD/EUR/JPY/GBP/AUD 落 k/8（worst 0.040 == 上界 0.040，邊界）。
* 子集和：**CAD（k=7，窮舉 122,929 節點）同 XAU（k=5，5,271 節點）都冇解**
  ⇒ 「CAD 夥伴缺失／某隻方向反轉」整個假設族被否證，唔止個別組合。
* USD/JPY/GBP/AUD/CHF/NZD 撞到節點上限（400k）**未窮舉** ⇒ 對呢 6 個幣
  **唔可以**講「冇解」，只可以講「未搜完」。呢個區別要寫落報告。
* 配合 `c` 必須係 9 的倍數（由晶格推導）+ 時間軸平移掃描（CAD 最好 1/20）
  + 五種價格欄（close/open/hl2/hlc3/ohlc4 全部冇解）⇒ 剩下的可能唔係
  「配對錯」，而係**真值嗰邊用咗同我們手上 M1 唔同的數據**。
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Tuple

#: 一條 leg ＝ (instrument, "base"/"quote", 各時點的計數值)
Leg = Tuple[str, str, Tuple[int, ...]]


def lattice_residual(values: Sequence[float], n: int) -> float:
    """``max |v·n − round(v·n)|``——真值偏離 k/n 晶格幾多。"""
    if not values:
        return 0.0
    return max(abs(float(v) * n - round(float(v) * n)) for v in values)


def lattice_n(values: Sequence[float], candidates: Iterable[int] = range(3, 15),
              step: float = 0.005) -> List[Tuple[int, float, bool]]:
    """逐個候選 N 檢查晶格擬合，回傳 ``[(N, worst_residual, ok)]``（按 residual 升序）。

    ``ok`` 判據係 2dp 量化上界 ``step · N``——**用上界而唔用實測值**，
    免得把「我量到幾多」當成判據。注意 N 大時上界亦變鬆（0.005N），
    所以 N=14 會比 N=7 容易「通過」；判別力靠**同時**看多個幣的結果。
    """
    out = []
    for n in candidates:
        if n <= 0:
            continue
        worst = lattice_residual(values, n)
        out.append((n, worst, worst <= step * n + 1e-12))
    # 按 residual 排（唔係按 N）——否則「最好的 N」永遠係候選表第一個。
    out.sort(key=lambda row: (row[1], row[0]))
    return out


def build_legs(u_by_inst: Dict[str, Sequence[Optional[int]]],
               c: int) -> List[Leg]:
    """把 ``{instrument: [u_0, u_1, ...]}`` 展開成 base/quote 兩條 leg。

    任何時點 ``u`` 係 ``None``（資料不足）的 instrument 整隻跳過——
    **唔准**用 0 補，否則會靜靜造出一組假 leg，令子集和得出假解。
    """
    legs: List[Leg] = []
    for inst in sorted(u_by_inst):
        row = u_by_inst[inst]
        if not row or any(v is None for v in row):
            continue
        values = tuple(int(v) for v in row)
        legs.append((inst, "base", values))
        legs.append((inst, "quote", tuple(c - v for v in values)))
    return legs


def exact_leg_sum(legs: Sequence[Leg], k: int, obs: Sequence[int],
                  c: int = 9, max_nodes: int = 500_000,
                  limit: int = 2) -> Dict[str, object]:
    """揀 ``k`` 條 leg，令每個時點的和都等於 ``obs``（真實子集和）。

    回傳::

        {"solutions": [[leg_index, ...], ...],
         "nodes":     int,      # 實際展開節點數
         "exhaustive": bool}    # False ⇒ 撞到 max_nodes，未搜完

    ``exhaustive=False`` 時**唔可以**講「冇解」，只可以講「未搜完」。
    呢個 flag 係刻意嘅：一個 capped 搜尋同一個真窮舉輸出都係「空 solutions」，
    唔分開就會把「未搜完」誤報成「已否證」。
    """
    obs_t = tuple(int(v) for v in obs)
    n = len(obs_t)
    for leg in legs:
        if len(leg[2]) != n:
            raise ValueError("leg %s/%s 長度 %d 同 obs %d 唔一致"
                             % (leg[0], leg[1], len(leg[2]), n))
    if k < 0:
        raise ValueError("k 唔可以係負數")
    if k > len(legs):
        return {"solutions": [], "nodes": 0, "exhaustive": True}

    solutions: List[List[int]] = []
    nodes = [0]
    capped = [False]

    def walk(start: int, chosen: List[int], acc: Tuple[int, ...]) -> None:
        if capped[0]:
            return
        nodes[0] += 1
        if nodes[0] > max_nodes:
            capped[0] = True
            return
        depth = len(chosen)
        if depth == k:
            if acc == obs_t:
                solutions.append(list(chosen))
            return
        left = k - depth - 1
        for i in range(start, len(legs)):
            vals = legs[i][2]
            ok = True
            for a, x, o in zip(acc, vals, obs_t):
                nxt = a + x
                # 每條 leg 都喺 [0, c]，所以剩餘最多補 c·left
                if nxt > o or nxt + c * left < o:
                    ok = False
                    break
            if not ok:
                continue
            chosen.append(i)
            walk(i + 1, chosen, tuple(a + x for a, x in zip(acc, vals)))
            chosen.pop()
            if len(solutions) >= limit or capped[0]:
                return

    walk(0, [], tuple([0] * n))
    return {"solutions": solutions, "nodes": nodes[0],
            "exhaustive": not capped[0]}


def summarise(result: Dict[str, object], label: str = "") -> str:
    """一行摘要（信件／CI log 直接貼）。capped 會明講「未搜完」。"""
    sols = result["solutions"]
    prefix = ("%s: " % label) if label else ""
    if sols:
        return "%s有解 %d 組（節點 %d）" % (prefix, len(sols), result["nodes"])
    if not result["exhaustive"]:
        return ("%s**未搜完**（撞節點上限 %d）——唔可以當作已否證"
                % (prefix, result["nodes"]))
    return "%s窮舉 %d 節點，**冇解**" % (prefix, result["nodes"])


def up_tables(m1_dir: str, symbols: Sequence[str], truth_rows, tf: str = "H1",
              truth_offset_hours: int = 2, c: int = 9,
              include_forming: bool = True) -> Dict[str, List[Optional[int]]]:
    """由 M1 dump + 真值，砌出 ``{instrument: [u_0, ...]}``。

    刻意重用 `count_parity.fold_closes` ＋ `count_power.up_count`，唔另寫
    一份——之前試過自寫「快速版」把整條序列按桶索引，結果攞到「整點收盤」
    而唔係「target 一刻嘅 forming close」，令屋企同一小時內 5 個時點出同一個
    數，白白產生一批假結論。
    """
    from .clone_panel import load_m1_dir
    from .count_parity import _parse_truth_epoch, fold_closes
    from .count_power import up_count

    m1 = load_m1_dir(m1_dir, list(symbols), 0)
    targets = [_parse_truth_epoch(label, truth_offset_hours)
               for label, _ in truth_rows]
    out: Dict[str, List[Optional[int]]] = {}
    for inst in symbols:
        series = m1.get(inst)
        if not series:
            continue
        row: List[Optional[int]] = []
        for tgt in targets:
            try:
                closes = fold_closes(series, tf, tgt, include_forming)
            except Exception:
                row.append(None)
                continue
            row.append(up_count(closes, len(closes) - 1, c))
        out[inst] = row
    return out


def build_parser():
    import argparse

    p = argparse.ArgumentParser(
        prog="python -m engine.parity_exclusions",
        description="對拍排除法：真值晶格 + 精確子集和（含正控制）")
    p.add_argument("--m1-dir", required=True)
    p.add_argument("--truth", required=True,
                   help="真值 CSV（time/timestamp/server_time + 9 幣）")
    p.add_argument("--symbols", required=True, help="逗號分隔 instrument")
    p.add_argument("--tf", default="H1")
    p.add_argument("--truth-label-offset-hours", type=int, default=2)
    p.add_argument("--c", type=int, default=9)
    p.add_argument("--closed-only", action="store_true")
    p.add_argument("--max-nodes", type=int, default=500_000,
                   help="每幣的節點上限；撞到會標『未搜完』而唔會當冇解")
    p.add_argument("--n", default="",
                   help="逗號分隔 幣=N 指定分母（唔填就不做子集和）")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI：全部幣「有解或有明確結論」回 0；有幣撞節點上限回 1（要調 --max-nodes）。"""
    from .count_parity import read_truth

    args = build_parser().parse_args(argv)
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    truth = read_truth(args.truth)
    u_tab = up_tables(args.m1_dir, symbols, truth, tf=args.tf,
                      truth_offset_hours=args.truth_label_offset_hours,
                      c=args.c,
                      include_forming=not args.closed_only)
    if not u_tab:
        print("ERROR: M1 dump 冇任何 instrument 有足夠歷史")
        return 2

    # 1) lattice, per currency
    print("=== 真值晶格（唔碰 M1）===")
    for ccy in sorted({k for _, tv in truth for k in tv}):
        values = [tv[ccy] for _, tv in truth if ccy in tv]
        ranked = lattice_n(values, candidates=[5, 6, 7, 8])
        best = ranked[0]
        print("  %-4s 最佳 N=%d  殘差 %.4f  %s"
              % (ccy, best[0], best[1], "落格" if best[2] else "唔落格"))

    # 2) exact leg sum
    if not args.n:
        return 0
    print()
    print("=== 精確子集和（每條 leg = base u 或 quote c−u）===")
    legs = build_legs(u_tab, args.c)
    truth_by_ccy = {}
    for _, tv in truth:
        for ccy, v in tv.items():
            truth_by_ccy.setdefault(ccy, []).append(v)
    worst_rc = 0
    for spec in args.n.split(","):
        ccy, _, n_text = spec.partition("=")
        ccy, n = ccy.strip(), int(n_text)
        values = truth_by_ccy.get(ccy) or []
        if len(values) != len(truth):
            print("  %-4s 真值缺值，跳過" % ccy)
            continue
        obs = [int(round(v * n)) for v in values]
        res = exact_leg_sum(legs, n, obs, c=args.c, max_nodes=args.max_nodes)
        print("  " + summarise(res, ccy))
        if not res["exhaustive"] and not res["solutions"]:
            worst_rc = 1
    return worst_rc


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
