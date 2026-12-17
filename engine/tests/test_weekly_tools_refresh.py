"""#159 WP-I B: the weekly refresh publisher (``scripts/weekly_tools_refresh.py``).

OC ruled (2026-12-18 02:05) that the weekly refresh lands on ``main`` through a
branch and a PR. The publisher therefore touches git from an unattended
scheduled task, so the rules that keep it safe are pinned here:

* a dirty worktree is refused before anything is regenerated;
* it parks on ``origin/main`` first, so the data commit never sits on a stale base;
* only the two generated directories are staged;
* ``main`` is never committed to, nothing is force-pushed, nothing is deleted;
* a re-run on the same day gets its own branch instead of failing.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "scripts", "weekly_tools_refresh.py")


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def _load(repo):
    spec = importlib.util.spec_from_file_location("weekly_tools_refresh", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.REPO = repo
    return mod


class TestWeeklyPublisher(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.base, True)   # git leaves read-only packs on Windows
        self.remote = os.path.join(self.base, "remote.git")
        os.makedirs(self.remote)
        _git(self.remote, "init", "-q", "--bare", "-b", "main")
        self.repo = os.path.join(self.base, "repo")
        os.makedirs(self.repo)
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "config", "user.name", "t")
        _git(self.repo, "config", "user.email", "t@example.invalid")
        for rel in ("docs/pair_dna/index.html", "docs/volatility_table/index.html", "docs/volatility_table/waves/AUDCAD.json"):
            os.makedirs(os.path.dirname(os.path.join(self.repo, rel)), exist_ok=True)
            with open(os.path.join(self.repo, rel), "w", encoding="utf-8", newline="\n") as fh:
                fh.write('<p class="asof" id="data-as-of">數據截至：2026-12-17</p>\n')
        with open(os.path.join(self.repo, "keep.txt"), "w", encoding="utf-8") as fh:
            fh.write("x")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "init")
        _git(self.repo, "remote", "add", "origin", self.remote)
        _git(self.repo, "push", "-q", "-u", "origin", "main")
        self.mod = _load(self.repo)

    def _refreshed(self):
        with open(os.path.join(self.repo, "docs/pair_dna/index.html"), "a", encoding="utf-8") as fh:
            fh.write("new")
        with open(os.path.join(self.repo, "docs/volatility_table/waves/AUDCAD.json"), "a", encoding="utf-8") as fh:
            fh.write(" ")
        with open(os.path.join(self.repo, "keep.txt"), "a", encoding="utf-8") as fh:
            fh.write("y")                       # must never be swept into the data commit

    def test_dirty_worktree_is_refused_before_anything_runs(self):
        self._refreshed()
        self.assertFalse(self.mod.prepare())
        self.assertEqual(_git(self.repo, "status", "--porcelain").count("\n"), 2)   # untouched

    def test_dry_run_changes_nothing(self):
        self._refreshed()
        self.assertEqual(self.mod.publish(dry_run=True), 0)
        self.assertEqual(_git(self.repo, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual(_git(self.repo, "status", "--porcelain").count("\n"), 2)

    def test_publish_branches_commits_and_pushes_only_the_generated_dirs(self):
        self._refreshed()
        self.assertEqual(self.mod.publish(dry_run=False, with_pr=False), 0)
        branch = _git(self.repo, "rev-parse", "--abbrev-ref", "HEAD")
        self.assertRegex(branch, r"^local/weekly-tools-\d{8}$")
        self.assertEqual(_git(self.repo, "status", "--porcelain").split("\n"), [" M keep.txt"])   # the manual edit stays local
        files = _git(self.repo, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertEqual(sorted(files), ["docs/pair_dna/index.html", "docs/volatility_table/waves/AUDCAD.json"])
        self.assertIn("數據截至：2026-12-17", _git(self.repo, "log", "-1", "--format=%s"))
        self.assertIn(branch, _git(self.remote, "branch", "--list").split())      # pushed
        self.assertEqual(_git(self.remote, "rev-parse", "--short", "main"), _git(self.repo, "rev-parse", "--short", "origin/main"))

    def test_rerun_on_the_same_day_gets_its_own_branch(self):
        self._refreshed()
        self.mod.publish(dry_run=False, with_pr=False)
        first = _git(self.repo, "rev-parse", "--abbrev-ref", "HEAD")
        self._refreshed()
        self.mod.publish(dry_run=False, with_pr=False)
        second = _git(self.repo, "rev-parse", "--abbrev-ref", "HEAD")
        self.assertEqual(second, first + "-2")

    def test_prepare_parks_on_origin_main(self):
        self.assertTrue(self.mod.prepare())
        self.assertEqual(_git(self.repo, "rev-parse", "--abbrev-ref", "HEAD"), "HEAD")   # detached
        self.assertEqual(_git(self.repo, "rev-parse", "--short", "HEAD"), _git(self.repo, "rev-parse", "--short", "origin/main"))


if __name__ == "__main__":
    unittest.main()
