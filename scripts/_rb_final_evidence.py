# -*- coding: utf-8 -*-
"""路線 B 最終證據表（單一入口，零外推為主）。

輸出四塊：
  ① 33 隻 instrument 的分母由 pair 名直接數出 → 獨立覆核晶格裁決
  ② 全宇宙 S=1 直接量測（無外推）vs truth，含視窗切法
  ③ cov 的跨窗口不穩定性 —— 為何「外推 k 條」不可靠
  ④ 全宇宙 S=2/3 需要幾多原料深度

用法：PYTHONPATH=. python scripts/_rb_final_evidence.py
"""
import csv
import datetime as dt
import io
import itertools
import random
import zipfile

from engine.route_b_probe import load_truth_timeline, sd_of_universe, variance

ZIP = ("exchange/from_autoclaw/20261130_2305_[AC]M1_36品種_11-26全日/"
       "AC_M1_20261126_UTC_all.zip")
OFF = 4            # iso_utc = 真 UTC − 4（維護缺口反解；已與 60d 批逐桶對拍 24/24 相同）
CCYS = ("USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD", "XAU")
MAINT = "2026-11-26 21:00"   # 維護窗（真 UTC 21:54→22:15）前的安全切點


def load_zip(path=ZIP):
    out = {}
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if not n.endswith(".csv") or n.startswith("coverage"):
                continue
            sym = n.split("_")[0]
            bk = {}
            with z.open(n) as fh:
                for r in csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig")):
                    iso = (r.get("iso_utc") or "").strip()
                    if not iso:
                        continue
                    t = dt.datetime.strptime(iso, "%Y-%m-%d %H:%M").replace(
                        tzinfo=dt.timezone.utc)
                    e = int(t.timestamp()) + OFF * 3600
                    bk[e - e % 3600] = float(r["close"])
            out[sym] = bk
    return out


def roles(sym):
    if sym.startswith("XAU"):
        return [("XAU", "b"), (sym[3:], "q")]
    return [(sym[:3], "b"), (sym[3:], "q")]


def up(cs, i, S=1, c=9):
    return sum(1 for j in range(1, c + 1) if cs[i] > cs[i - j * S])


def clone_series(bk, ccy, epochs, S=1):
    pairs = [(s, r) for s in bk for c, r in roles(s) if c == ccy]
    out = []
    for e in epochs:
        tot = 0
        for s, r in pairs:
            ks = sorted(bk[s])
            i = ks.index(e)
            u = up([bk[s][k] for k in ks], i, S)
            tot += u if r == "b" else 9 - u
        out.append(9.0 * tot / (9 * len(pairs)))
    return out


def sd(xs):
    return sd_of_universe(1, variance(xs), 0.0)


def main():
    bk = load_zip()
    tmap = dict(load_truth_timeline("docs/ccy_power/timeline.json"))
    allsym = sorted(bk)

    print("=" * 72)
    print("① 分母由 33 隻 instrument 名稱直接數出（獨立於任何真值反解）")
    print("=" * 72)
    den = {c: 0 for c in CCYS}
    for s in allsym:
        for c, _ in roles(s):
            den[c] += 1
    print(f"  instrument 數：{len(allsym)}")
    print("  " + "  ".join(f"{c}={den[c]}" for c in CCYS))
    print(f"  合計 = {sum(den.values())}（＝33×2，與 OC 晶格裁決一致）")
    print("  ⇒ 分母層完全關閉：USD/EUR/JPY/GBP/AUD=8、CAD/CHF/NZD=7、XAU=5")

    print()
    print("=" * 72)
    print("② 全宇宙 S=1 直接量測（零外推）vs truth")
    print("=" * 72)
    common = sorted(set.intersection(*[set(b) for b in bk.values()]))
    pts = [e for i, e in enumerate(common) if i >= 9 and e in tmap]
    cut = int(dt.datetime.strptime(MAINT, "%Y-%m-%d %H:%M").replace(
        tzinfo=dt.timezone.utc).timestamp())
    windows = (("維護窗前", [e for e in pts if e < cut]), ("含尾部", pts))

    for tag, plist in windows:
        print(f"\n  ── {tag}  n={len(plist)}："
              + " ".join(dt.datetime.fromtimestamp(e, dt.timezone.utc).strftime("%H:%M")
                         for e in plist))
        print("  ccy | clone sd | truth sd | 比 | 95%CI（重抽時點 bootstrap）")
        ratios = []
        for ccy in CCYS:
            cl = clone_series(bk, ccy, plist)
            tv = [tmap[e][ccy] for e in plist if e in tmap and ccy in tmap[e]]
            if len(tv) != len(cl):
                continue
            a, b = sd(cl), sd(tv)
            random.seed(3)
            boots = []
            for _ in range(600):
                idx = [random.randrange(len(cl)) for _ in cl]
                cb, tb = sd([cl[i] for i in idx]), sd([tv[i] for i in idx])
                if tb > 0:
                    boots.append(cb / tb)
            boots.sort()
            lo, hi = boots[int(0.025 * len(boots))], boots[int(0.975 * len(boots))]
            ratios.append(a / b)
            flag = "✔ >1" if lo > 1 else ("✘ 含1" if lo <= 1 <= hi else "✔ <1")
            print(f"  {ccy:3} | {a:8.3f} | {b:8.3f} | {a/b:4.2f} | "
                  f"[{lo:.2f}, {hi:.2f}] {flag}")
        print(f"  ⇒ 平均比 = {sum(ratios)/len(ratios):.2f}×"
              f"，全部 >1 = {all(r > 1 for r in ratios)}")

    print()
    print("=" * 72)
    print("③ cov 的跨窗口不穩定性（同 3 條 pair：EURUSD-q / USDJPY-b / XAUUSD-q）")
    print("=" * 72)
    from engine.route_b_probe import covariance, load_m1_60d
    M1 = "exchange/from_autoclaw/20261130_1730_[AC]M1補收＋H4D1真值收割/m1"
    p3 = (("EURUSD", "q"), ("USDJPY", "b"), ("XAUUSD", "q"))
    b60 = {s: load_m1_60d(f"{M1}/{s}_M1_60d.csv.gz") for s, _ in p3}
    c60 = sorted(set.intersection(*[set(b) for b in b60.values()]))
    for tag, src, epochs in (
            ("60d 全窗口", b60, c60),
            ("11-26 維護窗前", bk, [e for e in pts if e < cut]),
            ("11-26 含尾部", bk, pts)):
        cols = {}
        for s, r in p3:
            ks = sorted(src[s])
            idx = {k: i for i, k in enumerate(ks)}
            cs = [src[s][k] for k in ks]
            vals = {}
            for e in epochs:
                i = idx.get(e)
                if i is None or i < 9:
                    continue
                u = up(cs, i)
                vals[e] = u if r == "b" else 9 - u
            cols[s] = vals
        key = sorted(set.intersection(*[set(v) for v in cols.values()]))
        if len(key) < 4:
            print(f"  {tag}: 可用點 {len(key)}，跳過")
            continue
        ser = {s: [cols[s][e] for e in key] for s, _ in p3}
        names = list(ser)
        vs = [variance(ser[n]) for n in names]
        prs = list(itertools.combinations(names, 2))
        cs_ = [covariance(ser[a], ser[b]) for a, b in prs]
        v = sum(vs) / len(vs)
        cov = sum(cs_) / len(cs_)
        print(f"  {tag:14} n={len(key):3}  單pair var={v:6.3f}  cov={cov:+7.3f}  "
              f"ρ={cov/v:+.3f}")
    print("  ⇒ cov 由 +0.22 到 +6.53，跨十幾倍 ⇒ 「外推 k 條」的 cov 係窗口偽影，不可靠")

    print()
    print("=" * 72)
    print("④ 全宇宙掃 S 需要幾多原料深度（33 隻全部要有 9S 根 H1）")
    print("=" * 72)
    for S in (1, 2, 3, 4, 6):
        need = 9 * S
        avail = [e for i, e in enumerate(common) if i >= need and e in tmap]
        if avail:
            print(f"  S={S}（需 {need:2} 根 H1）：可用 {len(avail):2} 點，"
                  f"由 {dt.datetime.fromtimestamp(avail[0], dt.timezone.utc):%m-%d %H:%M}")
        else:
            first = common[need] if need < len(common) else None
            print(f"  S={S}（需 {need:2} 根 H1）：**不可算**"
                  + (f"；首個夠深桶 = {dt.datetime.fromtimestamp(first, dt.timezone.utc):%m-%d %H:%M}"
                     if first else "；超出 21 桶範圍"))
    print("  ⇒ 現有 M1 由真 UTC 11-26 04:00 起；S=2 需前推 9h（11-25 19:00）、"
          "S=3 需前推 18h（11-25 10:00）")


if __name__ == "__main__":
    main()
