#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1 對拍執行器：engine/zigzag.py（正典模組）vs MT4 ZigZag dump（B 參考輸出）。
料源：TSA repo engine/evidence/a1/（mt4_EURUSD_H1_bars.csv 2049 燭 + mt4_zigzag_dump.csv）。
合格線：pivot 序列全等率 100%（time+kind+price 三元組逐點全等）。
"""
import csv, sys, os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from engine.zigzag import zigzag          # noqa: E402
from engine.bar import load_bars_csv      # noqa: E402

EVID = os.path.join(REPO, "engine/evidence/a1")
bars = load_bars_csv(os.path.join(EVID, "mt4_EURUSD_H1_bars.csv"))
print(f"輸入燭數: {len(bars)} ｜ 首 {bars[0].time_label} ｜ 尾 {bars[-1].time_label}")

mod_piv = zigzag(bars)   # Depth=12 / Deviation=5 / Backstep=3 預設
print(f"模組 pivot 數: {len(mod_piv)}")

# 解析 MT4 dump：zz≠0 行＝pivot；kind 以該行 zz==high 判 H、zz==low 判 L
mt4 = []
with open(os.path.join(EVID, "mt4_zigzag_dump.csv")) as f:
    for row in csv.DictReader(f):
        zz = float(row["zz"])
        if zz == 0.0:
            continue
        t = row["time"].replace(".", "-")
        if " " in t:
            d, _, c = t.partition(" ")
            t = f"{d}T{c[:5]}"
        hi, lo = float(row["high"]), float(row["low"])
        kind = "H" if abs(zz - hi) < 1e-9 else ("L" if abs(zz - lo) < 1e-9 else "?")
        mt4.append((t, kind, round(zz, 10)))
mt4.sort(key=lambda x: x[0])   # dump 原生 shift 序（新→舊），轉時間升序
print(f"MT4 dump pivot 數: {len(mt4)}")

mod = [(p.time_label, p.kind, round(p.price, 10)) for p in mod_piv]
n = max(len(mod), len(mt4))
hit = sum(1 for i in range(n) if i < len(mod) and i < len(mt4) and mod[i] == mt4[i])
rate = round(100.0 * hit / n, 2) if n else 100.0
print(f"P1 對拍全等率 = {rate}% （三元組 time/kind/price，含順序）")
if rate < 100.0:
    for i in range(n):
        a = mod[i] if i < len(mod) else None
        b = mt4[i] if i < len(mt4) else None
        if a != b:
            print(f"首分歧 #{i}: 模組={a}  MT4={b}")
            break

# ---- 深度核驗：dump 首行係 bars 檔外嘅額外燭（shift 0＝19:00，bars 檔尾 18:00）。
# ZigZag 重繪特性：新燭更高 H 會替換上一個未確認 H。補建該燭（模組只用 H/L，O/C 取窗中值）
# 重跑——同輸入下應 100% 全等，實證零演算法分歧。
extra_row = None
with open(os.path.join(EVID, "mt4_zigzag_dump.csv")) as f:
    row0 = next(csv.DictReader(f))
extra_row = row0  # shift 0
if extra_row and extra_row["time"].replace(".", "-") not in {b.time_label.replace("T", " ")[:10] + " " + b.time_label[11:] for b in bars}:
    t0 = extra_row["time"].replace(".", "-")
    d, _, c = t0.partition(" ")
    lab = f"{d}T{c[:5]}"
    hi0, lo0 = float(extra_row["high"]), float(extra_row["low"])
    from engine.bar import Bar
    if all(b.time_label != lab for b in bars):
        bars2 = bars + [Bar(lab, (hi0 + lo0) / 2, hi0, lo0, (hi0 + lo0) / 2)]
        bars2.sort(key=lambda b: b.time_label)
        piv2 = zigzag(bars2)
        mod2 = [(p.time_label, p.kind, round(p.price, 10)) for p in piv2]
        n2 = max(len(mod2), len(mt4))
        hit2 = sum(1 for i in range(n2) if i < len(mod2) and i < len(mt4) and mod2[i] == mt4[i])
        rate2 = round(100.0 * hit2 / n2, 2) if n2 else 100.0
        print(f"補建 19:00 燭後（同輸入 {len(bars2)} 燭）全等率 = {rate2}% ｜ 模組 {len(mod2)} 點 vs MT4 {len(mt4)} 點")
        if rate2 < 100.0:
            for i in range(n2):
                a = mod2[i] if i < len(mod2) else None
                b = mt4[i] if i < len(mt4) else None
                if a != b:
                    print(f"首分歧 #{i}: 模組={a}  MT4={b}")
                    break
        FINAL = rate2
    else:
        FINAL = rate
else:
    FINAL = rate
print(f"P1 終判 = {FINAL}%")
sys.exit(0 if FINAL == 100.0 else 4)
