"""L27 響應式靜態閘（卡 #147）——每個 tracked docs HTML 必須帶響應式注入。

背景：卡 #39(c) 用 `engine.responsive_fix` 一次性注入 149 頁；之後 11-30 起新增
37 頁全部漏注（卡 #147）。一次性注入唔會阻止新頁再漏，所以要有靜態閘：
逐頁查 `<style id="tsa-rt" data-v="2">`（`has_fix()`，唔用 regex 掃全文，避免
文字提及誤判），任何**新**未注入頁即紅燈。

豁免（結構上唔應該注入）：
  - StatiCrypt 密文殼（`is_encrypted()`）——密文不可改，屬既有 10 頁
  - 無 `</head>` 的碎片頁（KNOWN_REFUSED）——`docs/admin/bt/ac_bt_report_20261125.html`

Baseline：`engine/responsive_baseline.json`（ratchet 制，只准縮唔准加）。
收錄 2026-12-15 #147 之前已存在、唔屬原 149 溢出集既 555 頁歷史遺留（12-16 rebase 剔走 main 已刪 8 頁）；
新頁一律要求 generator 自帶注入，唔准再加 baseline。

CLI：
    python -m engine.responsive_gate --check --dir docs
離開碼：0 = 零新未注入頁；1 = 有新未注入頁（baseline 無記錄）。
"""
import json
import os
import subprocess
from typing import Dict, Iterable, List, Optional, Set

from engine.responsive_fix import (
    KNOWN_REFUSED,
    has_fix,
    is_encrypted,
)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_BASELINE = os.path.join(_REPO_ROOT, "engine", "responsive_baseline.json")


def _is_known_refused(rel: str) -> bool:
    norm = "docs/" + rel.lstrip("/").replace("\\", "/")
    return any(norm.endswith(k) for k in KNOWN_REFUSED)


def _tracked_pages(repo_root: str, docs_dir: str) -> List[str]:
    """Return docs-relative paths of tracked HTML under docs_dir."""
    docs_abs = os.path.abspath(docs_dir)
    try:
        out = subprocess.run(
            ["git", "ls-files", "--", docs_abs],
            cwd=repo_root, capture_output=True, text=True, check=True,
        ).stdout.splitlines()
    except Exception:
        out = []
    if out:
        rels = []
        for p in out:
            if p.lower().endswith(".html"):
                rel = os.path.relpath(os.path.join(repo_root, p), docs_abs)
                rels.append(rel.replace("\\", "/"))
        return sorted(rels)
    # Fallback: filesystem glob
    rels = []
    for base, _dirs, files in os.walk(docs_abs):
        for fn in files:
            if fn.lower().endswith(".html"):
                rels.append(os.path.relpath(os.path.join(base, fn), docs_abs).replace("\\", "/"))
    return sorted(rels)


def load_baseline(path: Optional[str] = None) -> Set[str]:
    path = path or DEFAULT_BASELINE
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return set()
    if isinstance(data, dict):
        return set(data.get("pages", []))
    return set(data)


def scan(docs_dir: str, repo_root: Optional[str] = None,
         baseline: Optional[Set[str]] = None) -> Dict:
    """Scan docs pages; returns counts and lists.

    Keys: total, fixed, exempt_encrypted, exempt_nohead,
          baseline_covered, new_unfixed (list), baseline_stale (list, optional)
    """
    repo_root = repo_root or _REPO_ROOT
    baseline = load_baseline() if baseline is None else set(baseline)
    rels = _tracked_pages(repo_root, docs_dir)
    fixed = 0
    exempt_encrypted = 0
    exempt_nohead = 0
    baseline_covered: List[str] = []
    new_unfixed: List[str] = []
    for rel in rels:
        path = os.path.join(docs_dir, rel)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                html = fh.read()
        except OSError:
            continue
        if has_fix(html):
            fixed += 1
            continue
        if is_encrypted(html):
            exempt_encrypted += 1
            continue
        if _is_known_refused(rel):
            exempt_nohead += 1
            continue
        if rel in baseline:
            baseline_covered.append(rel)
        else:
            new_unfixed.append(rel)
    return {
        "total": len(rels),
        "fixed": fixed,
        "exempt_encrypted": exempt_encrypted,
        "exempt_nohead": exempt_nohead,
        "baseline_covered": baseline_covered,
        "new_unfixed": new_unfixed,
        "baseline_stale": sorted(baseline - set(baseline_covered)),
    }


def main(argv=None) -> int:                       # pragma: no cover — CLI
    import argparse
    ap = argparse.ArgumentParser(description="L27 響應式靜態閘（卡 #147）")
    ap.add_argument("--check", action="store_true", help="只檢查（預設）")
    ap.add_argument("--dir", default="docs")
    ap.add_argument("--baseline", default=DEFAULT_BASELINE)
    args = ap.parse_args(argv)

    docs_dir = args.dir
    if not os.path.isdir(docs_dir):
        print(f"✗ docs dir 不存在：{docs_dir}")
        return 2
    result = scan(docs_dir, baseline=load_baseline(args.baseline))
    print(
        "L27 responsive gate: 掃 {total} 頁｜已注入 {fixed}｜密文豁免 {enc}｜"
        "無 </head> 豁免 {nh}｜baseline 已記 {bc}｜新未注入 {new}".format(
            total=result["total"], fixed=result["fixed"],
            enc=result["exempt_encrypted"], nh=result["exempt_nohead"],
            bc=len(result["baseline_covered"]), new=len(result["new_unfixed"]),
        )
    )
    if result["new_unfixed"]:
        print("\n✗ 新頁未帶響應式注入（baseline 無記錄）——禁止 merge main：")
        for rel in result["new_unfixed"]:
            print(f"  [responsive] docs/{rel}")
        print("\n處理：generator 接 `ensure_responsive()`（engine/responsive_fix.py）；"
              "或 `python -m engine.responsive_fix --apply --dir docs`。")
        return 1
    print("✓ 綠燈：零新未注入頁")
    return 0


if __name__ == "__main__":                        # pragma: no cover
    raise SystemExit(main())
