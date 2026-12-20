"""#152 WP-A1 tests: stale-data banner pinned into the two StatiCrypt ranking shells.

Card #152 (老闆 12-16 08:54 批覆, OC 12-20 指示即刻動工): the ranking score has
been frozen since 2026-11-14 and the pages fake-refresh daily. Until the scoring
pipeline resumes, both ranking pages must show a top banner
「數據截至 2026-11-14」driven by ``health.json.ranking_fresh.last_batch_date``.

The pages are StatiCrypt static shells, so the fix lives in the shell HTML:

* a static banner div right after ``<body class="staticrypt-body">`` (visible on
  the password page),
* a ``replaceHtmlCallback`` that re-injects the banner after decryption, reading
  the date from ``health.json`` (never hardcoded — when the pipeline resumes and
  ``last_batch_date`` moves, the banner text follows automatically).

The cipher block itself must remain untouched (encryption gate).
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGES = ("docs/signal_ranking.html", "docs/ccy_ranking.html")


class TestRankingStaleBanner(unittest.TestCase):
    def test_both_shells_have_static_banner_before_password_form(self):
        for f in PAGES:
            s = (ROOT / f).read_text(encoding="utf-8")
            self.assertIn('<div id="ranking-stale-banner"', s, f)
            self.assertIn("數據截至 2026-11-14", s, f)
            # banner must sit in the shell before the cipher payload (page-top, above password form)
            self.assertLess(s.find('id="ranking-stale-banner"'), _cipher_span(s)[0], f)

    def test_replace_html_callback_reinjects_banner_after_decrypt(self):
        for f in PAGES:
            s = (ROOT / f).read_text(encoding="utf-8")
            self.assertNotIn("replaceHtmlCallback: null", s, f)
            self.assertIn("replaceHtmlCallback: function (plainHTML)", s, f)
            self.assertIn("data/home/health.json", s, f)
            self.assertIn("ranking_fresh.last_batch_date", s, f)
            self.assertIn("排名評分自該日凍結", s, f)
            # the callback must keep StatiCrypt's own document.write flow intact
            self.assertIn("document.write(plainHTML)", s, f)

    def test_cipher_block_untouched(self):
        """The edit may only touch the shell: the StatiCrypt cipher payload must stay byte-identical to main."""
        import subprocess
        for f in PAGES:
            cur = (ROOT / f).read_text(encoding="utf-8")
            m_cur = _cipher_span(cur)
            self.assertIsNotNone(m_cur, f)
            blob = subprocess.run(
                ["git", "show", f"origin/main:{f}"], capture_output=True, cwd=ROOT, check=True
            ).stdout.decode("utf-8")
            m_old = _cipher_span(blob)
            self.assertIsNotNone(m_old, f)
            self.assertEqual(cur[m_cur[0]:m_cur[1]], blob[m_old[0]:m_old[1]], f)

    def test_both_shells_read_the_real_health_json_path(self):
        # health.json: 頂層 ranking_fresh 係 bool 燈；日期喺 _meta.detail.ranking_fresh.last_batch_date
        h = json.loads((ROOT / "docs/home/health.json").read_text(encoding="utf-8"))
        d = h["_meta"]["detail"]["ranking_fresh"]["last_batch_date"]
        self.assertEqual(d, "2026-11-14")
        for f in PAGES:
            s = (ROOT / f).read_text(encoding="utf-8")
            self.assertIn("h._meta.detail.ranking_fresh", s, f)
            self.assertNotIn("h.ranking_fresh && h.ranking_fresh.last_batch_date", s, f)


def _cipher_span(s: str):
    """Locate the StatiCrypt cipher payload span (the long hex literal)."""
    import re
    for m in re.finditer(r'"([0-9a-f]{500,})"', s):
        return m.span(1)
    return None


if __name__ == "__main__":
    unittest.main()
