"""Σ Power×N 結構不變量機器閘（2026-12-15，CCY 六步 第三步）。

背景（卡 #18 發現 5）：
  原作面板 `Power_c = 9·Σu_c/(9·N_c)`，每隻 instrument 貢獻去 base 同 quote
  ⇒ `Σ_c Power_c × N_c ≡ 9·K`（K = instrument 數：32 隻年代 288、33 隻年代 297）。
  呢條式係 `engine/panel_identity.py` 由 86,322 行真值反解、逐行 0 例外；
  `engine/ccy_power_health.py::check_values` 已用它判 `invariant_violation` + 容差
  `rounding_bound(den)`（2dp 四捨五入殘差上界）。

本測試把它釘成**對 repo 內公開資料的閘**：
  1. `docs/ccy_power/data.json` 四個 TF 的值全部要落任何一個 regime 的格
     （落格 ≠ 計法一致；違規即代表有人寫錯數或換咗模型）。
  2. `docs/ccy_power/index.html` inline `window.__CCY_POWER_DATA__` 同
     `data.json` 的 `data` 區塊必須逐位一致（防止 inline 舊快照同檔案脫節）。
  3. 故意改一隻幣的值要令 `check_values` 的 `fits` 變空（證明閘唔係空轉）。
  4. 容差係有上界的：偏差剛好超 `rounding_bound` 都要判違規。

容差 `rounding_bound(den)` = 0.5·10⁻²·ΣN_c：K=32 → 0.32、K=33 → 0.33。
真值對照（2026-12-12 實測 data.json）：
  D1  Σ(K32)=288.13  dev 0.13 ≤ 0.32  → fits (32,)
  H4  Σ(K33)=297.21  dev 0.21 ≤ 0.33  → fits (33,)
  H1  Σ(K33)=297.14  dev 0.14 ≤ 0.33  → fits (33,)
  M30 Σ(K32)=288.10  dev 0.10 ≤ 0.32  → fits (32,)
"""
import json
import os
import re
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.ccy_power_health import (  # noqa: E402
    ACTIVE_TIMEFRAMES,
    TIMEFRAMES,
    check_values,
    check_document,
    load_document,
)
from engine.panel_identity import CURRENCIES_9, rounding_bound, denominators  # noqa: E402

DATA_JSON = os.path.join(REPO_ROOT, "docs", "ccy_power", "data.json")
INDEX_HTML = os.path.join(REPO_ROOT, "docs", "ccy_power", "index.html")


def _inline_payload():
    with open(INDEX_HTML, "r", encoding="utf-8") as fh:
        html = fh.read()
    m = re.search(r"window\.__CCY_POWER_DATA__\s*=\s*(\{.*?\});</script>", html,
                  flags=re.DOTALL)
    if not m:
        return None
    return json.loads(m.group(1))


@unittest.skipUnless(os.path.exists(DATA_JSON), "docs/ccy_power/data.json 唔存在")
class CommittedDataInvariantTests(unittest.TestCase):
    """對 repo 內真 data.json 的閘——任何 TF 落唔到格即紅。"""

    @classmethod
    def setUpClass(cls):
        cls.doc = load_document(DATA_JSON)

    def _checked_tfs(self):
        """Active TFs must be present; a retired TF (M30) is allowed while the
        committed data.json still predates the 2026-12-15 retirement, but any
        extra key must be a known TF (no unknown TF sneaks in unchecked)."""
        data = self.doc.get("data") or {}
        self.assertTrue(set(ACTIVE_TIMEFRAMES) <= set(data),
                        "data.json 缺少 active TF: %s" % (set(ACTIVE_TIMEFRAMES) - set(data)))
        self.assertTrue(set(data) <= set(TIMEFRAMES),
                        "data.json 有未知 TF: %s" % (set(data) - set(TIMEFRAMES)))
        return sorted(data)

    def test_every_timeframe_lands_on_a_lattice(self):
        data = self.doc.get("data") or {}
        tfs = self._checked_tfs()
        for tf in tfs:
            vals = data[tf]
            self.assertEqual(set(vals), set(CURRENCIES_9), tf)
            verdict = check_values(vals)
            self.assertEqual(verdict["missing"], [], tf)
            self.assertTrue(verdict["fits"],
                            "%s ΣP×N 落唔到任何 regime: %s" % (tf, verdict["total"]))

    def test_deviation_is_within_rounding_bound_for_a_fitting_regime(self):
        data = self.doc.get("data") or {}
        for tf in self._checked_tfs():
            v = check_values(data[tf])
            ok = [k for k in v["fits"]
                  if v["deviation"][k] <= v["tolerance"][k] + 1e-9]
            self.assertTrue(ok, "%s fits=%s dev=%s tol=%s"
                            % (tf, v["fits"], v["deviation"], v["tolerance"]))

    def test_document_invariants_ok_for_every_timeframe(self):
        """唔理 staleness，『不變量』一欄必須全 True。"""
        report = check_document(self.doc)
        self.assertTrue(set(ACTIVE_TIMEFRAMES) <= set(report["timeframes"]))
        for tf, row in report["timeframes"].items():
            self.assertTrue(row["invariant_ok"], "%s: %s" % (tf, row["issues"]))
            self.assertNotIn("invariant_violation", row["issues"], tf)

    def test_inline_html_payload_matches_data_json(self):
        """inline 快照同 data.json 的 data 區塊要逐位一致（唔係就係舊快照）。"""
        payload = _inline_payload()
        self.assertIsNotNone(payload, "index.html 搵唔到 __CCY_POWER_DATA__")
        self.assertEqual(payload.get("data"), self.doc.get("data"))
        self.assertEqual(payload.get("data_timestamps"), self.doc.get("data_timestamps"))


class LatticeDetectsCorruptionTests(unittest.TestCase):
    """證明閘唔係空轉：改一隻幣就要捉到。"""

    def test_single_currency_corruption_is_caught(self):
        good = {c: 4.5 for c in CURRENCIES_9}          # Σ = 297
        self.assertTrue(check_values(good)["fits"])
        bad = dict(good)
        bad["USD"] = 5.0                                # +0.5×8 = +4.0 > 0.36
        v = check_values(bad)
        self.assertEqual(v["fits"], ())
        self.assertGreater(v["deviation"][33], v["tolerance"][33])

    def test_missing_currency_never_fits(self):
        good = {c: 4.5 for c in CURRENCIES_9}
        del good["XAU"]
        v = check_values(good)
        self.assertEqual(v["fits"], ())
        self.assertEqual(v["missing"], ["XAU"])

    def test_tolerance_is_the_rounding_bound(self):
        """容差由寫入精度推（2dp 四捨五入）：K=32 → 0.32、K=33 → 0.33。"""
        self.assertAlmostEqual(rounding_bound(denominators(32)), 0.32, places=3)
        self.assertAlmostEqual(rounding_bound(denominators(33)), 0.33, places=3)
        # 9 條線全部 4.5：Σ(K33)=297.0，dev 0.0 < tol
        v_ok = check_values({c: 4.5 for c in CURRENCIES_9})
        self.assertLess(v_ok["deviation"][33], v_ok["tolerance"][33])
        # 偏 0.50（> 0.33）→ 唔再落格
        shifted = {c: 4.5 for c in CURRENCIES_9}
        shifted["USD"] = 4.56   # +0.06×8 = +0.48 ⇒ Σ=297.48, dev 0.48 > 0.33
        v_bad = check_values(shifted)
        self.assertEqual(v_bad["fits"], ())

if __name__ == "__main__":
    unittest.main()
