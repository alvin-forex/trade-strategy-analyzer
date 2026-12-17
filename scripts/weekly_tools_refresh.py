"""Weekly refresh of the two MT5-backed tool pages (#159 WP-I B).

Runs, in order, both generators from the repo root on the machine that has the
MT5 terminal:

    python scripts/weekly_tools_refresh.py

* 波幅表: ``scripts/build_volatility_table_mt5.py --excel uploads/Volatility TableR1.xlsx``
  -- the Excel file is what keeps the live page's parity KPI (951 compared
  cells); without it the page silently loses that card's numbers.
* Pair DNA: ``scripts/build_pair_dna_seasonality.py``

Git is deliberately not touched here. Whether a weekly refresh lands on
``main`` through a PR or a direct push is an OC decision (#159 / #156), so this
script only writes the files and reports the two "數據截至" stamps.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAMP_RE = re.compile(r'id="data-as-of">([^<]*)<')
STEPS = (
    ("波幅表", [os.path.join("scripts", "build_volatility_table_mt5.py"),
             "--excel", os.path.join("uploads", "Volatility TableR1.xlsx")],
     os.path.join("docs", "volatility_table", "index.html")),
    ("Pair DNA", [os.path.join("scripts", "build_pair_dna_seasonality.py")],
     os.path.join("docs", "pair_dna", "index.html")),
)


def run_step(name: str, cmd: list, page: str) -> bool:
    print(f"== {name}: {' '.join(cmd)}", flush=True)
    proc = subprocess.run([sys.executable, *cmd], cwd=REPO)
    if proc.returncode != 0:
        print(f"!! {name}: exit {proc.returncode}", flush=True)
        return False
    with open(os.path.join(REPO, page), encoding="utf-8") as fh:
        m = STAMP_RE.search(fh.read())
    print(f"   {name} {m.group(1) if m else '（搵唔到數據截至 stamp）'}", flush=True)
    return True


def main() -> int:
    ok = True
    for name, cmd, page in STEPS:
        ok = run_step(name, list(cmd), page) and ok
    print("weekly tools refresh:", "OK" if ok else "FAILED", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
