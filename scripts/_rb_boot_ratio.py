# -*- coding: utf-8 -*-
"""全宇宙直接對比的不確定度：n=11 的 sd 比值可信嗎？
用 block bootstrap（重抽時點）估 ratio 的 95% 區間，並分開「維護窗前 7 點」。
"""
import csv
import datetime as dt
import io
import random
import zipfile

from engine.route_b_probe import (load_truth_timeline, sd_of_universe, variance)

ZIP = ("exchange/from_autoclaw/20261130_2305_[AC]M1_36品種_11-26全日/"
       "AC_M1_20261126_UTC_all.zip")
OFF = 4
CCYS = ("USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD", "XAU")


def load(p):
    out = {}
    with zipfile.ZipFile(p) as z:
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


def roles(s):
    if s.startswith("XAU"):
        return [("XAU", "b"), (s[3:], "q")]
    return [(s[:3], "b"), (s[3:], "q")]


bk = load(ZIP)
tmap = dict(load_truth_timeline("docs/ccy_power/timeline.json"))
common = sorted(set.intersection(*[set(b) for b in bk.values()]))
pts = [e for i, e in enumerate(common) if i >= 9 and e in tmap]
cut = int(dt.datetime.strptime("2026-11-26 21:00", "%Y-%m-%d %H:%M").replace(
    tzinfo=dt.timezone.utc).timestamp())
pre = [e for e in pts if e < cut]

cl, tv = {}, {}
for ccy in CCYS:
    pairs = [(s, r) for s in bk for c, r in roles(s) if c == ccy]
    cl[ccy], tv[ccy] = {}, {}
    for e in pts:
        tot = 0
        for s, r in pairs:
            ks = sorted(bk[s])
            i = ks.index(e)
            cs = [bk[s][k] for k in ks]
            u = sum(1 for j in range(1, 10) if cs[i] > cs[i - j])
            tot += u if r == "b" else 9 - u
        cl[ccy][e] = 9.0 * tot / (9 * len(pairs))
        tv[ccy][e] = tmap[e].get(ccy)

random.seed(3)


def ratio(sample):
    out = {}
    for ccy in CCYS:
        a = [cl[ccy][e] for e in sample if tv[ccy].get(e) is not None]
        b = [tv[ccy][e] for e in sample if tv[ccy].get(e) is not None]
        if len(a) < 4:
            continue
        d = sd_of_universe(1, variance(b), 0.0)
        out[ccy] = sd_of_universe(1, variance(a), 0.0) / d if d > 0 else float("nan")
    return out


for tag, pool in (("含尾部", pts), ("維護窗前", pre)):
    base = ratio(pool)
    print(f"\n=== {tag} n={len(pool)} ===")
    print("ccy  ratio  95%CI(bootstrap)")
    for ccy in CCYS:
        if ccy not in base:
            continue
        boots = []
        for _ in range(600):
            s = [random.choice(pool) for _ in pool]
            r = ratio(s).get(ccy)
            if r == r:
                boots.append(r)
        boots.sort()
        lo = boots[int(0.025 * len(boots))]
        hi = boots[int(0.975 * len(boots))]
        print(f"{ccy:3} {base[ccy]:6.2f}  [{lo:5.2f}, {hi:5.2f}]"
              f"  {'✔ >1' if lo > 1 else ('✘ 含1' if lo <= 1 <= hi else '✔ <1')}")
