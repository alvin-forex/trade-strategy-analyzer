"""真值守恆不變量機檢——唔靠對拍模型，獨立判斷「分母／宇宙／時間框架」對唔對。

## 點解要有呢個檢查

對拍（clone vs truth）有任何偏差，都可能來自三個完全唔同的地方：
公式錯、時間框架錯、分母（N）錯。三者混淆就會得出「模型唔準」的錯誤結論。

但原作 count 模型有一條**唔依賴任何行情數據**的代數恆等式：

    Power_c = 9 × Σup / (c × N_c)

每一隻 instrument 貢獻 +u 給 base、+(c−u) 給 quote，兩邊合計恆等 c。
33 隻 instrument ⇒ 全體加總恆等 33c。

    Σ_c Power_c × N_c  ≡  33 × c  =  297   （c = 9）

呢條式子只用到真值本身同分母，**完全唔碰 M1**。所以：

* 若 `Σ Power_c × N_c` 唔等於 297（超出 2dp 量化誤差 9×0.005×8 = 0.36）
  ⇒ 分母 N 錯，或者真值缺幣，或者真值本身被搬過時間軸（同一時點混了兩批）。
* 若恆等 ⇒ 分母層正確，對拍剩下的偏差只可能來自公式細節或行情數據。

2026-12-03 實測 7 個真值檔（B1 20 點、B2 三 TF 各 40 點、B3 三 TF 各 20 點），
全部 Σ ∈ [296.94, 297.25]，即 180 個時點全部通過 ⇒ 分母 8/8/8/8/8/7/7/7/5
（合計 66 = 33×2）由**第四條獨立路徑**再次證實。
"""
from __future__ import annotations

import csv
from typing import Dict, Iterable, List, Optional, Sequence

from .count_power import COMPARE_COUNT, CURRENCIES_9

#: 2dp 量化下每個幣的最大捨入誤差 × N 的上限；`c` 個幣加總的上限。
QUANT_STEP = 0.005


class InvariantError(ValueError):
    """真值檔結構問題（缺欄、缺值），唔係「唔守恆」。"""


def instrument_count(partners: Dict[str, int]) -> int:
    """由分母表反推 instrument 數：每隻貢獻 base＋quote 各 1 ⇒ ΣN = 2n。"""
    total = sum(partners.values())
    if total % 2 != 0:
        raise InvariantError("ΣN = %d 係奇數——每隻 instrument 貢獻 2，唔可能"
                             % total)
    return total // 2


def expected_total(partners: Dict[str, int], c: int = COMPARE_COUNT) -> int:
    """理論總和 = c × instrument 數。

    推導：每隻 instrument 貢獻 ``u`` 給 base、``c−u`` 給 quote，兩邊合計恆等
    ``c``。而 ``Power_c × N_c = c_sum_c``（c = 9 時 ``9·c_sum/(c·N) = c_sum/N``）
    ⇒ ``Σ_c Power_c × N_c = n_inst × c``。

    ⚠️ 唔係 ``c × ΣN``——``ΣN = 2·n_inst``，用錯會大一倍（實測踩過）。
    """
    return c * instrument_count(partners)


def tolerance(partners: Dict[str, int], c: int = COMPARE_COUNT,
              step: float = QUANT_STEP) -> float:
    """捨入誤差上限：每個幣的 |Δ| ≤ step，乘 N 後加總。

    ⚠️ 呢個係**上界**，唔係「正常誤差」。實測 180 個時點最大偏差 0.25，
    而上界 = 0.005 × 66 = 0.33。用上界而唔用實測值，係為咗唔把
    「我量到幾多」當成判據。
    """
    return step * sum(partners.values())


def check_row(values: Dict[str, float], partners: Dict[str, int],
              c: int = COMPARE_COUNT) -> Dict[str, object]:
    """檢查單一時點的守恆性。回傳含 ``ok`` / ``total`` / ``expected`` / ``missing``。"""
    missing = [ccy for ccy in CURRENCIES_9 if ccy not in values]
    total = sum(values[ccy] * partners[ccy]
                for ccy in CURRENCIES_9 if ccy in values)
    exp = expected_total(partners, c)
    tol = tolerance(partners, c)
    return {
        "total": total,
        "expected": exp,
        "deviation": abs(total - exp),
        "tolerance": tol,
        "missing": missing,
        "ok": (not missing) and abs(total - exp) <= tol + 1e-9,
    }


def check_file(path: str, partners: Dict[str, int],
               c: int = COMPARE_COUNT,
               time_columns: Sequence[str] = ("server_time", "time", "timestamp"),
               ) -> Dict[str, object]:
    """逐時點檢查一份真值 CSV。

    回傳 dict：
      ``n``        時點數
      ``passed``   通過數
      ``failed``   [{stamp, total, expected, deviation, missing}]
      ``min_total`` / ``max_total``
    """
    if not partners:
        raise InvariantError("partners 係空——冇分母就冇不變量可驗")
    rows: List[dict] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames or []
        tcol = next((x for x in time_columns if x in fields), None)
        if tcol is None:
            raise InvariantError(
                "真值檔冇時間欄（認 %s）：%s" % ("/".join(time_columns), path))
        for row in reader:
            stamp = (row.get(tcol) or "").strip()
            if not stamp:
                continue
            values: Dict[str, float] = {}
            for ccy in CURRENCIES_9:
                raw = (row.get(ccy) or "").strip()
                if raw:
                    values[ccy] = float(raw)
            got = check_row(values, partners, c)
            got["stamp"] = stamp
            rows.append(got)
    if not rows:
        raise InvariantError("真值檔冇任何時點：%s" % path)
    failed = [{k: r[k] for k in ("stamp", "total", "expected", "deviation", "missing")}
              for r in rows if not r["ok"]]
    totals = [r["total"] for r in rows]
    return {
        "n": len(rows),
        "passed": len(rows) - len(failed),
        "failed": failed,
        "min_total": min(totals),
        "max_total": max(totals),
        "expected": rows[0]["expected"],
        "tolerance": rows[0]["tolerance"],
    }


def format_result(name: str, result: Dict[str, object]) -> str:
    """一行摘要（信件／CI log 直接貼）。"""
    verdict = "PASS" if not result["failed"] else "FAIL"
    line = ("%s: %s  %d/%d 時點守恆  Σ∈[%.3f, %.3f]  理論 %.0f 容差 ±%.3f"
            % (name, verdict, result["passed"], result["n"],
               result["min_total"], result["max_total"],
               result["expected"], result["tolerance"]))
    if result["failed"]:
        first = result["failed"][0]
        line += "\n  首個失敗：%s Σ=%.3f（偏 %.3f）缺 %s" % (
            first["stamp"], first["total"], first["deviation"],
            ",".join(first["missing"]) or "無")
    return line


def build_parser():
    import argparse

    p = argparse.ArgumentParser(
        prog="python -m engine.truth_invariant",
        description="真值守恆不變量機檢：Σ Power_c × N_c 應恆等 c × instrument 數")
    p.add_argument("--truth", action="append", required=True,
                   help="真值 CSV（可重複）；格式 name=path")
    p.add_argument("--c", type=int, default=COMPARE_COUNT)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI：全部 PASS 回 0，任何一份 FAIL 回 1（可直接當 CI 閘）。"""
    from .parity_instruments import PARITY_UNIVERSE
    from .three_tf_parity import currency_partners

    args = build_parser().parse_args(argv)
    partners = currency_partners(PARITY_UNIVERSE)
    worst = 0
    for spec in args.truth:
        name, _, path = spec.rpartition("=")
        if not name:
            name, path = path, path
        try:
            result = check_file(path, partners, c=args.c)
        except (InvariantError, OSError) as exc:
            print("%s: ERROR  %s" % (name, exc))
            worst = 2
            continue
        print(format_result(name, result))
        if result["failed"]:
            worst = 1
    return worst

