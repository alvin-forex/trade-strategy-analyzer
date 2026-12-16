#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BompBibala .set tools — card #41, O3 (parameter mapping) and A6 (.set loads,
values survive the rename).

Everything here is file-level: no Python can run MQL5, so the terminal half of
A6 (Expert properties -> Load) stays a human step (see
``ea_skeleton/DEPLOY_CHECKLIST.md``). What this module pins:

* ``parse_inputs()`` — every ``input`` declaration in ``ea_skeleton/BompBibala.mq5``
  (group, type, name, default, comment), in source order;
* ``parse_set()`` — an MT5 preset: ``Key=Value`` or ``Key=Value||start||step||stop||N``,
  ``;`` comment lines, order preserved;
* ``compare()`` — a .set against the source: missing keys, unknown keys,
  duplicate keys, type errors, value differences versus the source defaults;
* ``baseline()`` — the rename back-fill (ea-repo AGENTS.md section 5, step 3):
  the tester .set that AC's acceptance run saved on 2026.11.26 04:20:44 is kept
  verbatim in ``specs/BompBibala_values_before.md``. 31 lines stay byte-for-byte,
  the two identity values (``InpEaName`` / ``InpLogBaseName``) become
  ``BompBibala``. The result must compare clean against the source defaults or
  the function refuses to emit it.

Usage (repo root)::

    python -m engine.bompbibala_set check path/to/file.set [--strict]   # 0 = clean
    python -m engine.bompbibala_set baseline [--out PATH] [--print]

Exit codes (check): 0 clean | 1 differences only (``--strict`` turns this into 3)
| 3 missing / unknown / duplicate / type errors | 2 cannot read.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / 'ea_skeleton' / 'BompBibala.mq5'
VALUES_BEFORE = REPO / 'ea_skeleton' / 'specs' / 'BompBibala_values_before.md'
BASELINE = REPO / 'ea_skeleton' / 'sets' / 'BompBibala_baseline.set'

INPUT_RE = re.compile(
    r'^input\s+(?P<type>[A-Za-z_]\w*)\s+(?P<name>\w+)\s*=\s*(?P<default>[^;]+);\s*//\s*(?P<comment>.*)$')
GROUP_RE = re.compile(r'^input group "(?P<group>[^"]+)"')
VERSION_RE = re.compile(r'^#define EA_VERSION "(?P<version>[^"]+)"', re.M)
VALUES_BLOCK_RE = re.compile(r'## 二、.*?\n+```text\n(?P<body>.*?)```', re.S)
# The three header lines MT5 itself writes at the top of a tester .set
# ("; saved automatically on ...", "; this file contains last used ...", ";").
HEADER_RE = re.compile(r'^;\s*(saved automatically|this file contains)|^;\s*$')

# Rename back-fill: value changes only, key names never change
# (specs/BompBibala_rename_map.md section 2 and section 3 of values_before).
BACKFILL = {'InpEaName': 'BompBibala', 'InpLogBaseName': 'BompBibala'}

# ENUM_TIMEFRAMES as MT5 writes them into .set files (H1 / H4 / MN1 are
# corroborated by the 2026.11.26 tester .set: 16385 / 16388 / 49153).
TF_CONST = {
    'PERIOD_CURRENT': 0,
    'PERIOD_M1': 1, 'PERIOD_M2': 2, 'PERIOD_M3': 3, 'PERIOD_M4': 4, 'PERIOD_M5': 5,
    'PERIOD_M6': 6, 'PERIOD_M10': 10, 'PERIOD_M12': 12, 'PERIOD_M15': 15,
    'PERIOD_M20': 20, 'PERIOD_M30': 30,
    'PERIOD_H1': 16385, 'PERIOD_H2': 16386, 'PERIOD_H3': 16387, 'PERIOD_H4': 16388,
    'PERIOD_H6': 16390, 'PERIOD_H8': 16392, 'PERIOD_H12': 16396,
    'PERIOD_D1': 16408, 'PERIOD_W1': 32769, 'PERIOD_MN1': 49153,
}

INT_TYPES = {'int', 'long', 'uint', 'ulong', 'ENUM_TIMEFRAMES'}


class SetError(Exception):
    """Cannot read / cannot build — caller decides how to report."""


# ── source side ──────────────────────────────────────────────────────────

def read_source(src_path: Path = SRC) -> str:
    try:
        return src_path.read_text(encoding='utf-8')
    except OSError as e:
        raise SetError(f'cannot read {src_path}: {e}') from None


def source_version(src: str) -> str:
    m = VERSION_RE.search(src)
    if not m:
        raise SetError('source has no "#define EA_VERSION" line')
    return m.group('version')


def parse_inputs(src: str) -> list[dict]:
    """Every real ``input`` line, in source order, with its group."""
    out = []
    group = None
    for n, line in enumerate(src.splitlines(), 1):
        g = GROUP_RE.match(line)
        if g:
            group = g.group('group')
            continue
        m = INPUT_RE.match(line)
        if m:
            d = m.groupdict()
            d['line'] = n
            d['group'] = group
            d['default'] = d['default'].strip()
            out.append(d)
    return out


def typed(decl_type: str, raw: str):
    """Turn a source default or a .set value into a Python value.

    Raises ValueError on a type mismatch (the caller collects these).
    """
    v = raw.strip()
    if decl_type == 'string':
        if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
            return v[1:-1]
        return v
    if decl_type == 'bool':
        low = v.lower()
        if low in ('true', 'false'):
            return low == 'true'
        raise ValueError(f'not a bool: {raw!r}')
    if decl_type in INT_TYPES:
        if v in TF_CONST:
            return TF_CONST[v]
        return int(v)
    if decl_type == 'double' or decl_type == 'float':
        return float(v)
    # Unknown declared type: compare as text
    return v


# ── .set side ────────────────────────────────────────────────────────────

def parse_set(text: str) -> list[dict]:
    """Ordered entries: {'kind': 'comment'|'blank'|'param', 'raw', 'key', 'raw_value', 'value'}."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s:
            out.append({'kind': 'blank', 'raw': line})
            continue
        if s.startswith(';') or s.startswith('#'):
            out.append({'kind': 'comment', 'raw': line})
            continue
        key, sep, raw_value = s.partition('=')
        if not sep or not key.strip():
            raise SetError(f'line {n}: not Key=Value: {line!r}')
        out.append({'kind': 'param', 'raw': line, 'key': key.strip(),
                    'raw_value': raw_value.strip(),
                    'value': raw_value.split('||')[0].strip()})
    return out


def read_set_text(path: Path) -> str:
    """Read a .set the way MT5 writes them (UTF-16LE with BOM) or plain ANSI/UTF-8.

    MT5 itself saves presets as UTF-16LE; hand-made ones are usually ANSI. A
    wrong guess here would turn every key into garbage, so detect by BOM first.
    """
    raw = path.read_bytes()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16')
    if raw[:3] == b'\xef\xbb\xbf':
        return raw.decode('utf-8-sig')
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('cp1252', errors='replace')


def ascii_comment(line: str) -> str:
    """Comment lines in the baseline are kept ASCII-only.

    The 2026.11.26 tester .set was 3,166 bytes for 45 lines of roughly 1,500
    characters — about two bytes per character, i.e. UTF-16 as the terminal
    writes it (exact line endings not re-derived). How a terminal decodes a
    BOM-less .set is not verified here (no terminal in this lane), so the
    baseline carries no non-ASCII byte at all: ``; DD Guard — Account`` becomes
    ``; DD Guard - Account``. Parameter lines are ASCII by construction.
    """
    s = line.rstrip().replace('\u2014', '-').replace('\u2013', '-')
    return s.encode('ascii', errors='replace').decode('ascii')


def compare(inputs: list[dict], entries: list[dict]) -> dict:
    """A parsed .set against the parsed source defaults."""
    decl = {i['name']: i for i in inputs}
    params = [e for e in entries if e['kind'] == 'param']
    keys = [p['key'] for p in params]
    seen: dict[str, int] = {}
    dup = []
    for k in keys:
        if k in seen:
            dup.append(k)
        seen[k] = 1
    missing = [n for n in decl if n not in seen]
    unknown = [k for k in keys if k not in decl]
    type_errors = []
    diffs = []
    for p in params:
        d = decl.get(p['key'])
        if d is None:
            continue
        try:
            sv = typed(d['type'], p['value'])
        except ValueError as e:
            type_errors.append((p['key'], p['value'], str(e)))
            continue
        try:
            dv = typed(d['type'], d['default'])
        except ValueError as e:  # source default itself unparsable — a source bug
            type_errors.append((p['key'], '<source default>', str(e)))
            continue
        if isinstance(dv, float) or isinstance(sv, float):
            same = abs(float(dv) - float(sv)) <= 1e-9 * max(1.0, abs(float(dv)))
        else:
            same = dv == sv
        if not same:
            diffs.append((p['key'], d['default'], p['value']))
    return {'n_inputs': len(decl), 'n_params': len(params), 'missing': missing,
            'unknown': unknown, 'duplicate': dup, 'type_errors': type_errors,
            'diffs': diffs}


# ── baseline (rename back-fill) ──────────────────────────────────────────

def historical_set_text(md_path: Path = VALUES_BEFORE) -> str:
    """The verbatim tester .set quoted in specs/BompBibala_values_before.md, section 2."""
    try:
        md = md_path.read_text(encoding='utf-8')
    except OSError as e:
        raise SetError(f'cannot read {md_path}: {e}') from None
    m = VALUES_BLOCK_RE.search(md)
    if not m:
        raise SetError(f'{md_path.name}: section 2 text block not found')
    return m.group('body')


def baseline(src: str, hist: str) -> str:
    """Back-fill the historical tester .set for the current source."""
    version = source_version(src)
    inputs = parse_inputs(src)
    out = []
    started = False
    for e in parse_set(hist):
        if e['kind'] == 'param':
            started = True
            if e['key'] in BACKFILL:
                out.append(f"{e['key']}={BACKFILL[e['key']]}")
            else:
                out.append(e['raw'].rstrip())
        elif e['kind'] == 'comment':
            if not started and HEADER_RE.match(e['raw'].strip()):
                continue                 # MT5's own "saved automatically" header: replaced by ours
            out.append(ascii_comment(e['raw']))  # group headers stay, but ASCII-only (see below)
    text = '\n'.join(out) + '\n'
    rep = compare(inputs, parse_set(text))
    bad = {k: v for k, v in rep.items() if k in ('missing', 'unknown', 'duplicate',
                                                 'type_errors', 'diffs') and v}
    if bad:
        raise SetError(f'back-filled .set does not match the source: {bad}')
    header = [
        f'; BompBibala v{version} baseline .set (card #41 O3 / A6) - DO NOT EDIT BY HAND',
        '; source: ea_skeleton/specs/BompBibala_values_before.md section 2 (tester .set saved'
        ' 2026.11.26 04:20:44)',
        '; 31 lines verbatim; InpEaName / InpLogBaseName back-filled to BompBibala (rename map section 2)',
        '; regenerate: python -m engine.bompbibala_set baseline',
    ]
    return '\n'.join(header) + '\n' + text


# ── CLI ──────────────────────────────────────────────────────────────────

def _fmt(rep: dict) -> str:
    lines = [f"inputs in source: {rep['n_inputs']}   keys in .set: {rep['n_params']}"]
    for label, key in (('missing (in source, not in .set)', 'missing'),
                       ('unknown (in .set, not in source)', 'unknown'),
                       ('duplicate keys', 'duplicate')):
        lines.append(f'{label}: {len(rep[key])}' + (f'  {rep[key]}' if rep[key] else ''))
    if rep['type_errors']:
        lines.append(f"type errors: {len(rep['type_errors'])}")
        lines += [f'  {k}: {v!r} ({why})' for k, v, why in rep['type_errors']]
    lines.append(f"values differing from source defaults: {len(rep['diffs'])}")
    lines += [f'  {k}: source {d}  .set {v}' for k, d, v in rep['diffs']]
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog='engine.bompbibala_set', description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('check', help='compare a .set against the source inputs')
    c.add_argument('set_file', type=Path)
    c.add_argument('--source', type=Path, default=SRC)
    c.add_argument('--strict', action='store_true', help='value differences also fail')
    b = sub.add_parser('baseline', help='build the back-filled baseline .set')
    b.add_argument('--source', type=Path, default=SRC)
    b.add_argument('--out', type=Path, default=None, help='write here (default: print only)')
    b.add_argument('--print', action='store_true', help='also print to stdout')
    args = ap.parse_args(argv)
    try:
        src = read_source(args.source)
        if args.cmd == 'check':
            rep = compare(parse_inputs(src), parse_set(read_set_text(args.set_file)))
            print(f'== {args.set_file} (BompBibala v{source_version(src)} source) ==')
            print(_fmt(rep))
            structural = any(rep[k] for k in ('missing', 'unknown', 'duplicate', 'type_errors'))
            if structural:
                print('RESULT: FAIL (structural)')
                return 3
            if rep['diffs'] and args.strict:
                print('RESULT: FAIL (values differ, --strict)')
                return 1
            print('RESULT: PASS')
            return 0
        text = baseline(src, historical_set_text())
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with open(args.out, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(text)
            print(f'written: {args.out} ({len(text)} bytes)')
        if args.print or args.out is None:
            sys.stdout.write(text)
        return 0
    except (SetError, OSError, ValueError) as e:
        print(f'ERROR: {e}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
