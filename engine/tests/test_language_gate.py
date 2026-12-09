"""守門測試：L23 語言閘的黑名單唔可以再吞掉繁體正字。

呢條測試放喺 `engine/tests/` 而唔係 `tests/`，唯一原因係 CI 同本機紀律都只跑
`python -m unittest discover -s engine/tests`——放去 `tests/` 就冇人自動跑，
等於冇守門。被測的仍然係 `tests/language_check.py`。

背景（2026-12-09）：`凶` 係繁體正字（`兇` 才係異體），但黑名單由
「OpenCC s2t(c) != c」機器生成，`s2t` 會把 `凶` 規格化成 `兇` ⇒ 被當成簡體。
AC 排程診斷報告寫「出稿邏輯（真凶）」屬完全正確的繁體，卻令 L23 由
2026-12-07 23:35 起連續紅 90+ 個 commit。假紅燈拖長會令真紅燈冇人理，
所以要有機器閘釘住「呢批字唔可以返去黑名單」。
"""
import unittest

from tests.language_check import BLACKLIST, DUAL_VALID, SIMPLIFIED_ONLY

#: 2026-12-09 由黑名單減走的 9 個字。頭一個有真實出處（`凶`），
#: 其餘 8 個同屬「s2t 改寫但繁體合法」，當時 docs/ 零出現，一併擋住同類誤報。
RESTORED_20261209 = "凶岳朴咸涌于云杰愿"

#: 真簡體字樣本——修完之後仍然要捉到，否則就係把閘整廢。
REAL_SIMPLIFIED = "为国产开关时间东报价单结经济"


class BlacklistShapeTests(unittest.TestCase):
    def test_blacklist_is_generated_minus_dual_valid(self):
        """黑名單必須真係「生成集 − 白名單」，唔可以各寫各。"""
        self.assertEqual(BLACKLIST, SIMPLIFIED_ONLY - DUAL_VALID)

    def test_dual_valid_is_a_subset_relation_not_a_copy(self):
        """白名單可以含本來就唔喺生成集嘅字（原有 17 個），但唔可以令黑名單變空。"""
        self.assertTrue(DUAL_VALID)
        self.assertGreater(len(BLACKLIST), 2000)


class RestoredTraditionalTests(unittest.TestCase):
    def test_the_nine_chars_are_no_longer_flagged(self):
        """2026-12-09 修的那 9 個字，逐個都唔可以再喺黑名單。"""
        for ch in RESTORED_20261209:
            with self.subTest(ch=ch):
                self.assertNotIn(ch, BLACKLIST)

    def test_xiong_is_still_in_the_generated_set(self):
        """關鍵前提：`凶` 仍然喺機器生成集內。

        如果日後有人重新生成黑名單而 `凶` 唔再出現（例如 OpenCC 版本變），
        呢條會紅——提醒要重新確認白名單仲有冇需要，而唔係靜靜過關。
        """
        self.assertIn("凶", SIMPLIFIED_ONLY)
        self.assertNotIn("凶", BLACKLIST)

    def test_the_real_culprit_sentence_passes(self):
        """原句逐字過閘——呢句就係令 CI 紅咗 90+ 次的句子。"""
        sentence = "出稿邏輯（真凶）"
        self.assertEqual([c for c in sentence if c in BLACKLIST], [])


class RealSimplifiedStillCaughtTests(unittest.TestCase):
    def test_common_simplified_chars_are_still_flagged(self):
        """正控：把閘修好唔等於把閘拆掉。"""
        hits = [c for c in REAL_SIMPLIFIED if c in BLACKLIST]
        self.assertEqual(hits, list(REAL_SIMPLIFIED))

    def test_one_char_is_enough_to_red_the_gate(self):
        """單一個簡體字就要命中——閘係逐字掃，唔係逐句。"""
        self.assertIn("国", BLACKLIST)


if __name__ == "__main__":
    unittest.main()
