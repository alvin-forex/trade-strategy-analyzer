# -*- coding: utf-8 -*-
"""🔴 決定性對照：同一批 3 條 USD pair，
   ①60d 批 161 點估 cov   ②11-26 單日 7 點估 cov
若兩者差很遠 ⇒ cov 估計受窗口支配，唔係「3 條 vs 8 條」問題。
"""
import csv
import datetime as dt
import io
import itertools
import zipfile

from engine.route_b_probe import (covariance, load_m1_60d, load_truth_timeline,
                                  variance)

M1 = "exchange/from_autoclaw/20261130_1730_[AC]M1補收＋H4D1真值收割/m1"
ZIP = ("exchange/from_autoclaw/20261130_2305_[AC]M1_36品種_11-26全日/"
       "AC_M1_20261126_UTC_all.zip")
OFF = 4
PAIRS = (("EURUSD", "q"), ("USDJPY", "b"), ("XAUUSD", "q"))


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


def contrib(bk, inst, role, epochs):
    ks = sorted(bk[inst])
    idx = {k: i for i, k in enumerate(ks)}
    cs = [bk[inst][k] for k in ks]
    out = []
    for e in epochs:
        i = idx.get(e)
        if i is None or i < 9:
            out.append(None)
            continue
        u = sum(1 for j in range(1, 10) if cs[i] > cs[i - j])
        out.append(u if role == "b" else 9 - u)
    return out


def stats(cols, names):
    ok = [i for i in range(len(cols[names[0]]))
          if all(cols[n][i] is not None for n in names)]
    ser = {n: [cols[n][i] for i in ok] for n in names}
    vs = {n: variance(ser[n]) for n in names}
    prs = list(itertools.combinations(names, 2))
    cs = [covariance(ser[a], ser[b]) for a, b in prs]
    return len(ok), sum(vs.values()) / len(vs), sum(cs) / len(cs), vs


b60 = {s: load_m1_60d(f"{M1}/{s}_M1_60d.csv.gz") for s, _ in PAIRS}
bz = load_zip()
tmap = dict(load_truth_timeline("docs/ccy_power/timeline.json"))

# ① 60d：用同 truth 時戳的 161 點
common60 = sorted(set.intersection(*[set(b) for b in b60.values()]))
c60 = {i: contrib(b60, i, r, common60) for i, r in PAIRS}
names = [i for i, _ in PAIRS]
n60, v60, cov60, vs60 = stats(c60, names)

# ② 11-26 單日：同樣 3 條 pair
common_z = sorted(set.intersection(*[set(bz[s]) for s, _ in PAIRS]))
pts = [e for i, e in enumerate(common_z) if i >= 9 and e in tmap]
cz = {i: contrib(bz, i, r, pts) for i, r in PAIRS}
nz, vz, covz, vsz = stats(cz, names)

print("同樣 3 條 pair（EURUSD-q / USDJPY-b / XAUUSD-q）")
print(f"① 60d 批  n={n60:3}  單pair var 平均={v60:7.3f}  平均 cov={cov60:+7.3f}  ρ={cov60/v60:+.3f}")
print(f"② 11-26  n={nz:3}  單pair var 平均={vz:7.3f}  平均 cov={covz:+7.3f}  ρ={covz/vz:+.3f}")
print()
print("⇒ 同一批 pair，換窗口 cov 由 %+.2f 變 %+.2f" % (cov60, covz))
