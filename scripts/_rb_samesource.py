# -*- coding: utf-8 -*-
"""🔴 關鍵 sanity check：用**同一份 60d 資料**，只取 11-26 那些點，
重算 3 條 pair 的 cov。若 60d 資料在 11-26 子窗上給 +6.5（同 zip 一致），
就證明「cov 差異純粹係窗口效應」而唔係資料源差異。
"""
import csv
import datetime as dt
import io
import itertools
import zipfile

from engine.route_b_probe import covariance, load_m1_60d, load_truth_timeline, variance

M1 = "exchange/from_autoclaw/20261130_1730_[AC]M1補收＋H4D1真值收割/m1"
ZIP = ("exchange/from_autoclaw/20261130_2305_[AC]M1_36品種_11-26全日/"
       "AC_M1_20261126_UTC_all.zip")
OFF = 4
PAIRS3 = (("EURUSD", "q"), ("USDJPY", "b"), ("XAUUSD", "q"))


def load_zip():
    out = {}
    with zipfile.ZipFile(ZIP) as z:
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


def series(bk, inst, role, epochs):
    ks = sorted(bk[inst])
    idx = {k: i for i, k in enumerate(ks)}
    cs = [bk[inst][k] for k in ks]
    out = {}
    for e in epochs:
        i = idx.get(e)
        if i is None or i < 9:
            continue
        u = sum(1 for j in range(1, 10) if cs[i] > cs[i - j])
        out[e] = u if role == "b" else 9 - u
    return out


tmap = dict(load_truth_timeline("docs/ccy_power/timeline.json"))
b60 = {s: load_m1_60d(f"{M1}/{s}_M1_60d.csv.gz") for s, _ in PAIRS3}
bz = load_zip()
day = [int(dt.datetime.strptime(f"2026-11-26 {h}:00", "%Y-%m-%d %H:%M").replace(
    tzinfo=dt.timezone.utc).timestamp()) for h in range(13, 20)]

for tag, src in (("60d 資料", b60), ("zip 資料", bz)):
    cols = {i: series(src, i, r, day) for i, r in PAIRS3}
    names = [i for i, _ in PAIRS3]
    common = sorted(set.intersection(*[set(c) for c in cols.values()]))
    ser = {n: [cols[n][e] for e in common] for n in names}
    vs = {n: variance(ser[n]) for n in names}
    prs = list(itertools.combinations(names, 2))
    cs = [covariance(ser[a], ser[b]) for a, b in prs]
    v = sum(vs.values()) / len(vs)
    cov = sum(cs) / len(cs)
    print(f"{tag} 11-26 7 點：n={len(common)} 單pair var={v:6.3f} cov={cov:+7.3f} ρ={cov/v:+.3f}")
    print(f"   各 pair var: " + " ".join(f"{n}={vs[n]:.2f}" for n in names))
    print(f"   各 pair cov: " + " ".join(f"{a}×{b}={c:+.2f}" for (a, b), c in zip(prs, cs)))
