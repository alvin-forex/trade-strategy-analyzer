#!/usr/bin/env python3
"""Site-wide dead-link gate (L21 / P1-fast).

Scans every HTML file under docs/ (the GitHub Pages site root) and verifies
that every internal href/src resolves to a real file, using Pages semantics:
  - docs/ is the site root (docs/.nojekyll present)
  - any ../ that escapes docs/ means the live URL 404s
  - ${...} template literals are dynamic and skipped
Exits 1 if any dead link is found. CI gate for the regression workflow.
"""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse, unquote

REPO = Path(__file__).resolve().parent.parent
DOCS = REPO / 'docs'

ATTR_RE = re.compile(r'(?:href|src)\s*=\s*["\']([^"\']+)["\']', re.I)


def normalize(url: str) -> str | None:
    url = url.strip()
    if not url:
        return None
    if '${' in url or url.startswith('javascript:'):
        return None  # JS template literal - resolved at runtime
    parsed = urlparse(url)
    if parsed.scheme in ('http', 'https', 'mailto', 'javascript', 'data'):
        return None
    path = unquote(parsed.path)
    if not path or path.startswith('#'):
        return None
    return path


def build_real_files() -> set[str]:
    """docs-相對可達目標集：全部檔案＋有 index.html 嘅目錄（Pages 目錄 URL 語義）。

    一律用 `/`：連結目標係 URL 路徑。用 ``str(Path)`` 喺 Windows 會變反斜線，令所有指去
    子目錄嘅連結喺 Windows 本機誤報死鏈（Linux CI 睇唔到呢個問題，所以本機同 CI 結果唔一致）。
    """
    real = {p.relative_to(DOCS).as_posix() for p in DOCS.rglob('*') if p.is_file()}
    real |= {p.parent.relative_to(DOCS).as_posix() for p in DOCS.rglob('index.html')}
    return real


def resolve_check(rel_dir: str, tgt: str, real_files: set[str]) -> str | None:
    """Return failure reason for resolved target, or None if it resolves.

    rel_dir = page dir relative to docs/ ('.' for root pages); tgt = normalized
    link target; real_files = docs-relative set of existing files."""
    resolved = (Path(rel_dir) / tgt).as_posix() if rel_dir != '.' else tgt
    escaped_root = False
    parts: list[str] = []
    for seg in resolved.split('/'):
        if seg == '..':
            if parts:
                parts.pop()
            else:
                escaped_root = True
        elif seg in ('.', ''):
            continue
        else:
            parts.append(seg)
    if escaped_root:
        return 'ESCAPED_SITE_ROOT'
    resolved = '/'.join(parts)
    if resolved not in real_files:
        return resolved
    return None


MANIFEST_ENTRY_RE = re.compile(r'[A-Za-z0-9._-]+\.html')


def check_forex_manifest(docs: Path = DOCS) -> list[str]:
    """#154: forex_reports/manifest.json（generator 契約 v1）要存在、parse 到、而且零死鏈。

    forex_news.html 而家靠呢份 manifest 砌報告清單（掃 index.html＋HEAD 只係後備），所以
    manifest 入面每一個 reports[].file 都一定要係 docs/forex_reports/ 下嘅真檔。絕對網址
    欄位（url／base_url）唔查——頁面用相對路徑載入。
    """
    mp = docs / 'forex_reports' / 'manifest.json'
    if not mp.is_file():
        return ['forex_reports/manifest.json MISSING (#154 contract: the report generator must write it)']
    try:
        m = json.loads(mp.read_text(encoding='utf-8'))
        reports = m['reports']
        if not isinstance(reports, list):
            raise TypeError('reports is %s, not a list' % type(reports).__name__)
    except (ValueError, KeyError, TypeError) as e:
        return [f'forex_reports/manifest.json INVALID: {e!r}']
    if not reports:
        return ['forex_reports/manifest.json EMPTY: reports[] has no entries']
    bad = []
    for e in reports:
        f = str((e or {}).get('file', ''))
        if not MANIFEST_ENTRY_RE.fullmatch(f):
            bad.append(f'forex_reports/manifest.json BAD ENTRY: {f!r}')
        elif not (mp.parent / f).is_file():
            bad.append(f'forex_reports/manifest.json DEAD LINK: {f}')
    return bad


def main() -> int:
    html_files = sorted(DOCS.rglob('*.html'))
    real_files = build_real_files()

    dead = []
    checked = 0
    for f in html_files:
        rel_dir = f.parent.relative_to(DOCS).as_posix()
        text = f.read_text(encoding='utf-8', errors='replace')
        for m in ATTR_RE.finditer(text):
            tgt = normalize(m.group(1))
            if tgt is None:
                continue
            checked += 1
            reason = resolve_check(rel_dir, tgt, real_files)
            if reason is not None:
                dead.append((f.relative_to(REPO), m.group(1), reason))

    print(f'[link-check] html files: {len(html_files)}  internal links: {checked}  dead: {len(dead)}')
    for src, raw, res in dead[:30]:
        print(f'[link-check] DEAD  {src}  ->  {raw}  ({res})')
    if len(dead) > 30:
        print(f'[link-check] ... and {len(dead) - 30} more')
    manifest_bad = check_forex_manifest()
    for r in manifest_bad:
        print(f'[link-check] MANIFEST  {r}')
    print(f'[link-check] forex_reports manifest: {"PASS" if not manifest_bad else "FAIL (" + str(len(manifest_bad)) + ")"}')
    if dead or manifest_bad:
        print('[link-check] FAIL: dead links detected' if dead else '[link-check] FAIL: forex_reports manifest')
        return 1
    print('[link-check] PASS: no dead links')
    return 0


if __name__ == '__main__':
    sys.exit(main())
