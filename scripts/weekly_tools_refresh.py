"""Weekly refresh of the two MT5-backed tool pages (#159 WP-I B) and publish.

Run from the repo root on the machine that has the MT5 terminal:

    python scripts/weekly_tools_refresh.py                 # regenerate only
    python scripts/weekly_tools_refresh.py --pr            # regenerate, then branch + commit + push + PR
    python scripts/weekly_tools_refresh.py --pr --dry-run  # only print what --pr would do
    python scripts/weekly_tools_refresh.py --log <file>    # also append the run to a log

OC ruling on #159 (2026-12-18 02:05): weekly, Saturday 08:05 HKT; the refresh
lands on ``main`` through a branch and a PR that OC accepts and merges (ZCODE
has no push right on ``main``).

Generation (both from the repo root, in order, one MT5 terminal):

* 波幅表: ``scripts/build_volatility_table_mt5.py --excel uploads/Volatility TableR1.xlsx``
  -- the Excel file is what keeps the live page's parity KPI (951 compared
  cells); without it the page silently loses that card's numbers.
* Pair DNA: ``scripts/build_pair_dna_seasonality.py``

The publish step keeps four rules: it never touches ``main``, never force-pushes,
never deletes anything, and stages only the two generated directories. It also
refuses to start on a worktree that is already dirty, so a half-finished manual
edit can never be swept into a data commit.
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARD = "159"
STAMP_RE = re.compile(r'id="data-as-of">([^<]*)<')
GENERATED = (os.path.join("docs", "volatility_table"), os.path.join("docs", "pair_dna"))
STEPS = (
    ("波幅表", [os.path.join("scripts", "build_volatility_table_mt5.py"),
             "--excel", os.path.join("uploads", "Volatility TableR1.xlsx")],
     os.path.join("docs", "volatility_table", "index.html")),
    ("Pair DNA", [os.path.join("scripts", "build_pair_dna_seasonality.py")],
     os.path.join("docs", "pair_dna", "index.html")),
)

_log_fh = None


def say(msg: str) -> None:
    print(msg, flush=True)
    if _log_fh is not None:
        _log_fh.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
        _log_fh.flush()


def _run(cmd, check: bool = True):
    return subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=check)


def git(*args: str, check: bool = True) -> str:
    proc = _run(["git", *args], check=check)
    if proc.returncode != 0:
        say(f"!! git {' '.join(args)} -> exit {proc.returncode}: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


def page_stamp(page: str) -> str:
    with open(os.path.join(REPO, page), encoding="utf-8") as fh:
        m = STAMP_RE.search(fh.read())
    return m.group(1) if m else ""


def refresh() -> bool:
    ok = True
    for name, cmd, page in STEPS:
        say(f"== {name}: {' '.join(cmd)}")
        proc = subprocess.run([sys.executable, *cmd], cwd=REPO)
        if proc.returncode != 0:
            say(f"!! {name}: exit {proc.returncode}")
            ok = False
        else:
            say(f"   {name} {page_stamp(page)}")
    return ok


def prepare() -> bool:
    """Start from a clean worktree parked on the latest ``origin/main``."""
    dirty = git("status", "--porcelain")
    if dirty:
        say("ABORT: worktree is dirty before the refresh, nothing was touched:\n" + dirty[:800])
        return False
    git("fetch", "origin", "main", "--prune")
    git("checkout", "-q", "--detach", "origin/main")
    say(f"worktree on origin/main {git('rev-parse', '--short', 'HEAD')}")
    return True


def _branch_exists(name: str) -> bool:
    return _run(["git", "show-ref", "--verify", "--quiet", f"refs/heads/{name}"], check=False).returncode == 0


def plan() -> dict:
    day = datetime.date.today().isoformat()
    branch = f"local/weekly-tools-{day.replace('-', '')}"
    n = 2
    while _branch_exists(branch):          # a re-run on the same day gets its own branch
        branch = f"local/weekly-tools-{day.replace('-', '')}-{n}"
        n += 1
    stamps = " / ".join(f"{name} {page_stamp(page)}" for name, _cmd, page in STEPS)
    return {
        "day": day, "branch": branch,
        "title": f"data: 波幅表＋Pair DNA 每週更新 {day}（{stamps}）",
        "stamps": stamps,
        "changed": git("status", "--porcelain", "--", *GENERATED).splitlines(),
    }


def publish(dry_run: bool, with_pr: bool = True) -> int:
    p = plan()
    if not p["changed"]:
        say(f"no data change this week ({p['stamps']}); nothing to publish")
        return 0
    say(f"{len(p['changed'])} file(s) changed; branch {p['branch']}")
    say(f"title: {p['title']}")
    if dry_run:
        return 0
    body = (
        f"每週自動跑批（#159 WP-I B，OC 12-18 02:05 裁決：星期六 08:05 HKT，branch＋PR 由 OC 驗收代併）。\n\n"
        f"數據截至：{p['stamps']}\n\n"
        "- 純數據重匯：波幅表（帶 `--excel`，保留 Excel 對照格）＋Pair DNA；冇改 generator、冇改版面。\n"
        f"- 跑批日期：{p['day']}；自動跑批腳本 `scripts/weekly_tools_refresh.py --pr`。\n"
        "- 請 OC 驗收後呈老闆 APPROVED 並代併（Tier 3）。\n"
    )
    git("checkout", "-q", "-b", p["branch"])
    git("add", "--", *GENERATED)
    git("commit", "-q", "-m", p["title"])
    git("push", "-q", "-u", "origin", p["branch"])
    say(f"pushed {p['branch']} ({git('rev-parse', '--short', 'HEAD')})")
    if not with_pr:
        return 0
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as fh:
        fh.write(body)
        body_path = fh.name
    proc = _run(["gh", "pr", "create", "--base", "main", "--head", p["branch"], "--title", p["title"],
                 "--body-file", body_path])
    os.unlink(body_path)
    url = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    if proc.returncode != 0 or not url.startswith("https://"):
        say(f"!! gh pr create failed: {proc.stderr.strip()[:300]} (branch {p['branch']} is pushed)")
        return 1
    say(f"PR: {url}")
    note = (f"每週自動跑批 {p['day']}：{url}（{p['stamps']}）。請 OC 驗收代併；#156 排程同每朝抽核照卡面 ③。")
    proc = _run(["gh", "issue", "comment", CARD, "--body", note])
    say("card comment: ok" if proc.returncode == 0 else f"!! card comment failed: {proc.stderr.strip()[:200]}")
    return 0


def main(argv=None) -> int:
    global _log_fh
    ap = argparse.ArgumentParser(description="TSA weekly tools refresh (#159 WP-I B)")
    ap.add_argument("--pr", action="store_true", help="after regenerating: branch + commit + push + PR")
    ap.add_argument("--dry-run", action="store_true", help="with --pr: only print the plan (no git changes, no refresh)")
    ap.add_argument("--no-pr", action="store_true", help="with --pr: push the branch but skip gh (tests)")
    ap.add_argument("--log", default="", help="append the run to this file as well")
    args = ap.parse_args(argv)
    if args.log:
        os.makedirs(os.path.dirname(os.path.abspath(args.log)), exist_ok=True)
        _log_fh = open(args.log, "a", encoding="utf-8", newline="\n")
    try:
        say(f"weekly tools refresh start ({'pr' if args.pr else 'refresh-only'})")
        if args.pr and args.dry_run:
            return publish(dry_run=True)
        if args.pr and not prepare():
            return 2
        if not refresh():
            say("weekly tools refresh: FAILED (generation)")
            return 1
        if args.pr:
            return publish(dry_run=False, with_pr=not args.no_pr)
        say("weekly tools refresh: OK")
        return 0
    finally:
        if _log_fh is not None:
            _log_fh.close()


if __name__ == "__main__":
    sys.exit(main())
