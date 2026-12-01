# -*- coding: utf-8 -*-
"""印出全宇宙 clone 與 truth 的原始序列（sanity check，唔准只信統計量）。"""
import csv
import datetime as dt
import io
import zipfile

from engine.route_b_probe import load_truth_timeline

ZIP = ("exchange/from_autoclaw/20261130_2305_[AC]M1_36品種_11-26全日/"
       "AC_M1_20261126_UTC_all.zip")
OFF = 4


def load(path):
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


def roles(s):
    if s.startswith("XAU"):
        return [("XAU", "b"), (s[3:], "q")]
    return [(s[:3], "b"), (s[3:], "q")]


bk = load(ZIP)
truth = load_truth_timeline("docs/ccy_power/timeline.json")
tmap = dict(truth)
common = sorted(set.intersection(*[set(b) for b in bk.values()]))
pts = [e for i, e in enumerate(common) if i >= 9 and e in tmap]
print(f"可用點 {len(pts)}：")
for e in pts:
    print("   ", dt.datetime.fromtimestamp(e, dt.timezone.utc).strftime("%m-%d %H:%M"),
          "(server", dt.datetime.fromtimestamp(e + 2 * 3600, dt.timezone.utc).strftime("%H:%M") + ")")

for ccy in ("USD", "XAU", "JPY"):
    pairs = [(s, r) for s in bk for c, r in roles(s) if c == ccy]
    print(f"\n--- {ccy}（{len(pairs)} 條 pair）---")
    print("時刻    | clone | truth | 差")
    for e in pts:
        tot = 0
        for s, r in pairs:
            ks = sorted(bk[s])
            i = ks.index(e)
            cs = [bk[s][k] for k in ks]
            u = sum(1 for j in range(1, 10) if cs[i] > cs[i - j])
            tot += u if r == "b" else 9 - u
        cl = 9.0 * tot / (9 * len(pairs))
        tv = tmap[e].get(ccy)
        st = dt.datetime.fromtimestamp(e, dt.timezone.utc).strftime("%H:%M")
        print(f"{st}    | {cl:5.2f} | {tv:5.2f} | {cl-(tv or 0):+.2f}")
