"""MT4 Strategy Tester report + TaskInfo parser for the BT registry (#163 WP-BT1).

Every rule in this module was measured against the 2,425 real reports on
``origin/feat/bt-125-ack`` rather than assumed from the MT4 documentation:

* all reports are UTF-8 (a UTF-16 sniff is kept for safety);
* the summary block is a six logical column grid where a value can sit under a
  ``colspan=2`` row header ("Largest", "Average", ...), so labels are read from
  the grid, not by pairing every two ``<td>``;
* every order is opened once and closed once (no partial close), so pairing is
  a strict state machine and anything else is reported, never guessed;
* the ``Profit`` column alone does **not** add up to "Total net profit"
  (853/2,425): MT4 rounds internally, so ``net_profit`` is the ``Balance``
  delta and the leftover cent is kept as ``balance_residual``;
* ``TaskInfo.TestPeriod`` is the BT tool's own code (0/4/8/10/11/14 =
  M1/M5/M15/M30/H1/H4); the report's ``Period`` line is the authority.
"""

from __future__ import annotations

import gzip
import hashlib
import html as html_lib
import json
import re
import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from ..martingale import setfile as _setfile
from ..martingale.layers import _excel_layer, detect_excel

OPEN_TYPES = ("buy", "sell")
CLOSE_TYPES = ("close", "close at stop", "t/p", "s/l")
FORCED_CLOSE_TYPES = ("close at stop",)

TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
#: BT tool's ``TaskInfo.TestPeriod`` code -> timeframe (measured on 269 reports).
TESTPERIOD_CODE_TF = {"0": "M1", "4": "M5", "8": "M15", "10": "M30", "11": "H1", "14": "H4"}

ARCHETYPES = (
    "hedge_recovery",
    "hybrid_pyramid_grid",
    "asymmetric_pyramid",
    "single_shot",
    "martingale_grid",
)
ADD_TYPES = ("FIRST", "AVERAGING_DOWN", "PYRAMID_ADD", "HEDGE")

_RECON_TOL = 0.01
_PARENT_MAX_CHANGED_RATIO = 0.40
_OUTLIER_TOP_N = 3
_UNIT_VALUE_MIN_PIPS = 5.0
_UNIT_VALUE_MIN_TRADES = 3


# --------------------------------------------------------------------------- #
# HTML tokenising
# --------------------------------------------------------------------------- #
_STRAY_TD_RE = re.compile(r"<td[^>]*>(?=\s*<tr)", re.I)  # MT4 quirk: an unclosed <td colspan=2>
_TR_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_TD_RE = re.compile(r"<td([^>]*)>(.*?)</td>", re.S | re.I)
_COLSPAN_RE = re.compile(r'colspan\s*=\s*"?(\d+)"?', re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TITLE_RE = re.compile(r"<title>\s*Strategy Tester:\s*(.*?)\s*</title>", re.S | re.I)
_META_RE = re.compile(r'<meta\s+name="(version|server)"\s+content="([^"]*)"', re.I)
_PERIOD_RE = re.compile(
    r"\((M\d+|H\d+|D1|W1|MN1)\)\s+(\d{4}\.\d{2}\.\d{2} \d{2}:\d+)\s*-\s*"
    r"(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2})\s*\(\s*(\d{4}\.\d{2}\.\d{2})\s*-\s*(\d{4}\.\d{2}\.\d{2})\s*\)"
)
_REPORT_TIME_RE = re.compile(r"^(\d{4})\.(\d{2})\.(\d{2}) (\d{2}):(\d{2})$")
_INT_RE = re.compile(r"^\d+$")


def decode_report(raw: bytes) -> str:
    """Bytes of a ``.htm`` / decompressed ``.htm.gz`` report -> text."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if len(raw) > 1 and raw[1] == 0:
        return raw.decode("utf-16-le", errors="replace")
    return raw.decode("utf-8", errors="replace")


def decompress_report(raw: bytes, name: str) -> str:
    return decode_report(gzip.decompress(raw) if name.endswith(".gz") else raw)


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", html_lib.unescape(_TAG_RE.sub("", text))).strip()


def _cells(row: str) -> List[Tuple[str, int]]:
    """``(text, colspan)`` for every ``<td>`` in a row."""
    return [(_clean(body), int(_COLSPAN_RE.search(attrs).group(1)) if _COLSPAN_RE.search(attrs) else 1)
            for attrs, body in _TD_RE.findall(row)]


def _logical(cells: Sequence[Tuple[str, int]], width: int = 6) -> List[Tuple[str, int, int]]:
    """``(text, start_col, span)`` on a fixed logical grid."""
    out = []
    col = 0
    for text, span in cells:
        out.append((text, col, span))
        col += span
    return out


def summary_pairs(cells: Sequence[Tuple[str, int]]) -> List[Tuple[str, str]]:
    """Label/value pairs from one summary row on its logical grid.

    A ``colspan=2`` cell in columns 0-1 is either a header label followed by a
    wide value (``Symbol`` / ``Period`` / ``Model`` / ``Parameters``) or a row
    header ("Largest", "Average", ...) that prefixes the labels to its right.
    """
    grid = _logical(cells)
    pairs: List[Tuple[str, str]] = []
    prefix = ""
    i = 0
    while i < len(grid):
        text, start, span = grid[i]
        nxt = grid[i + 1] if i + 1 < len(grid) else None
        if nxt is None:
            i += 1
            continue
        if nxt[1] != start + span:  # not adjacent: nothing to pair with
            i += 1
            continue
        if nxt[2] >= 2:
            pairs.append((text, nxt[0]))
            i += 2
        elif start == 0 and span >= 2:
            prefix = text
            i += 1
        elif nxt[1] % 2 == 1:
            pairs.append((f"{prefix} {text}".strip(), nxt[0]))
            i += 2
        else:
            i += 1
    return pairs


# --------------------------------------------------------------------------- #
# Small value helpers
# --------------------------------------------------------------------------- #
def num(text: Optional[object]) -> Optional[float]:
    """``"1 234.56"`` / ``"59.99%"``-free numeric cell -> float; blank -> None."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    t = str(text).replace(" ", "").replace("\xa0", "")
    if t in ("", "-"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def money_and_pct(text: Optional[str]) -> Tuple[Optional[float], Optional[float]]:
    """``"91.28 (1.81%)"`` or ``"1.81% (91.28)"`` -> ``(money, pct)``."""
    if not text:
        return None, None
    m = re.match(r"^\s*(-?[\d\s]+\.\d+)\s*\((-?[\d.]+)%\)", text)
    if m:
        return num(m.group(1)), num(m.group(2))
    m = re.match(r"^\s*(-?[\d.]+)%\s*\((-?[\d\s]+\.\d+)\)", text)
    if m:
        return num(m.group(2)), num(m.group(1))
    return num(text), None


def count_and_pct(text: Optional[str]) -> Tuple[Optional[int], Optional[float]]:
    """``"42 (69.05%)"`` -> ``(42, 69.05)``."""
    if not text:
        return None, None
    m = re.match(r"^\s*(\d+)\s*\((-?[\d.]+)%\)", text)
    if m:
        return int(m.group(1)), num(m.group(2))
    v = num(text)
    return (int(v), None) if v is not None else (None, None)


def report_time_to_iso(raw: str) -> Optional[str]:
    """``"2026.01.12 00:00"`` (server wall time) -> ``"2026-01-12T00:00"``."""
    m = _REPORT_TIME_RE.match(raw.strip())
    if not m:
        return None
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}T{m.group(4)}:{m.group(5)}"


def iso_minutes(iso: str) -> int:
    """Minutes since the epoch, wall time read as UTC (same convention as hst_reader)."""
    y, mo, d = int(iso[0:4]), int(iso[5:7]), int(iso[8:10])
    hh, mi = int(iso[11:13]), int(iso[14:16])
    # days from 1970-01-01 (civil-from-days algorithm)
    yy = y - (mo <= 2)
    era = (yy if yy >= 0 else yy - 399) // 400
    yoe = yy - era * 400
    doy = (153 * (mo + (-3 if mo > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    days = era * 146097 + doe - 719468
    return days * 1440 + hh * 60 + mi


_MAJOR_CURRENCIES = ("AUD", "CAD", "CHF", "EUR", "GBP", "JPY", "NZD", "USD")


def bt_pip_size(symbol: str, digits: int) -> float:
    """The EA vendor's official "Pip Adjust" rule (boss ruling 2026-12-18 09:07).

    * 28 major FX pairs: 1 pip is the second-to-last quoted digit, whatever the
      broker prints (EURUSD 0.0001, USDJPY 0.01).
    * Gold, ``XAU`` without ``JPY``: always 0.01, 2 or 3 digits alike
      (``Pip Adjust = 1``: a ``PipStep`` of 100 means the price ran 1.00).
    * Anything else (indices, silver, ``XAUJPY``): the last quoted digit,
      ``10 ** -digits``.

    ``point`` (``10 ** -digits``) is the quote step; a displayed spread is a
    price difference and must never be converted through this.
    """
    s = symbol.upper()
    if s.startswith("XAU") and "JPY" not in s:
        return 0.01
    if len(s) == 6 and s.isalpha() and s[:3] in _MAJOR_CURRENCIES and s[3:] in _MAJOR_CURRENCIES:
        return 0.01 if "JPY" in s else 0.0001
    return round(10.0 ** -digits, 10)


def default_digits(symbol: str) -> int:
    """Fallback only, for a report with no deals to infer from."""
    if symbol.startswith("XAU"):
        return 0 if symbol == "XAUJPY" else 2
    return 3 if "JPY" in symbol else 5


# --------------------------------------------------------------------------- #
# Report model
# --------------------------------------------------------------------------- #
@dataclass
class DealRow:
    seq: int
    time: str            # ISO wall time
    type: str
    order: int
    lots: float
    price: float
    sl: Optional[float]
    tp: Optional[float]
    profit: Optional[float]
    balance: Optional[float]


@dataclass
class ParsedReport:
    summary: Dict[str, str]
    deals: List[DealRow]
    ea_name: str = ""
    server: str = ""
    build: str = ""
    symbol: str = ""
    tf: str = ""
    first_trade_time: Optional[str] = None
    last_trade_time: Optional[str] = None
    req_from: Optional[str] = None
    req_to: Optional[str] = None
    digits: Optional[int] = None
    notes: List[str] = field(default_factory=list)


_DEALS_HEAD_RE = re.compile(r"<tr[^>]*>\s*<td>#</td>\s*<td>Time</td>\s*<td>Type</td>\s*<td>Order</td>", re.I)


def _txt(body: str) -> str:
    return html_lib.unescape(_TAG_RE.sub("", body)).strip()


def parse_report(html: str) -> ParsedReport:
    """Parse one MT4 Strategy Tester HTML report (text, already decoded).

    The deals block is split on ``</tr>`` and read with one regex per row: the
    full corpus is ~17M deal/modify rows, so a tokenising scan is too slow.
    """
    head_re = _DEALS_HEAD_RE.search(html)
    if head_re is None:
        head, body = html, ""
    else:
        # the unclosed <td colspan=2> quirk only ever appears in the summary block
        head, body = _STRAY_TD_RE.sub("", html[: head_re.start()]), html[head_re.end():]
    summary: Dict[str, str] = {}
    notes: List[str] = []
    for row in _TR_RE.findall(head):
        for label, value in summary_pairs(_cells(row)):
            if label and label not in summary:
                summary[label] = value
    deals: List[DealRow] = []
    decimals: Dict[int, int] = {}
    price_rows = 0
    for row in body.split("</tr>"):
        cells = _TD_RE.findall(row)
        if len(cells) < 8:
            continue
        first = _txt(cells[0][1])
        if not _INT_RE.match(first):
            continue
        rtype = _txt(cells[2][1])
        if rtype == "modify":
            # only the last S/L and T/P of an order matter; skip the rest of the row
            o = cells[3][1]
            order = _txt(o)
            if order.isdigit():
                deals.append(DealRow(int(first), "", "modify", int(order), 0.0, 0.0,
                                     num(_txt(cells[6][1])), num(_txt(cells[7][1])), None, None))
            continue
        if rtype not in OPEN_TYPES and rtype not in CLOSE_TYPES:
            notes.append(f"unknown deal type {rtype!r} at row {first}")
            continue
        iso = report_time_to_iso(_txt(cells[1][1]))
        if iso is None:
            notes.append(f"bad time at row {first}")
            continue
        flat = [_txt(c[1]) for c in cells]
        if len(flat) < 10:
            flat = flat + [""] * (10 - len(flat))
        if price_rows < 500:
            m = re.search(r"\.(\d+)$", flat[5].replace(" ", ""))
            if m:
                decimals[len(m.group(1))] = decimals.get(len(m.group(1)), 0) + 1
                price_rows += 1
        deals.append(DealRow(
            seq=int(first), time=iso, type=rtype, order=int(flat[3]),
            lots=num(flat[4]) or 0.0, price=num(flat[5]) or 0.0,
            sl=num(flat[6]), tp=num(flat[7]), profit=num(flat[8]), balance=num(flat[9]),
        ))

    out = ParsedReport(summary=summary, deals=deals)
    tm = _TITLE_RE.search(html)
    out.ea_name = _txt(tm.group(1)) if tm else ""
    for key, value in _META_RE.findall(html[:4000]):
        if key.lower() == "server":
            out.server = value
        elif key.lower() == "version":
            out.build = value
    sym = summary.get("Symbol", "")
    out.symbol = sym.split("(")[0].strip() if sym else ""
    m = _PERIOD_RE.search(summary.get("Period", ""))
    if m:
        out.tf = m.group(1)
        out.first_trade_time = report_time_to_iso(m.group(2))
        out.last_trade_time = report_time_to_iso(m.group(3))
        out.req_from = m.group(4).replace(".", "-")
        out.req_to = m.group(5).replace(".", "-")
    else:
        notes.append("Period line not recognised; tf unknown")
    out.digits = max(decimals, key=decimals.get) if decimals else None
    out.notes = notes
    return out


# --------------------------------------------------------------------------- #
# TaskInfo
# --------------------------------------------------------------------------- #
#: Local-environment fields that must never be exported to ``docs/`` (PAGES-GATE).
TASKINFO_PRIVATE_FIELDS = ("SetFilePath", "CPUName", "OS", "CPUCores", "RAM")


def parse_taskinfo(text: str) -> Dict[str, str]:
    data = json.loads(text.lstrip("\ufeff"))
    if not isinstance(data, dict):
        raise ValueError("TaskInfo is not a JSON object")
    # a few fields arrive as JSON numbers rather than strings; normalise to text
    return {str(k): ("" if v is None else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
            for k, v in data.items()}


def normalize_set_text(text: str) -> str:
    """Line endings only: ``\\r\\r\\n`` / ``\\r\\n`` / ``\\n`` all become ``\\n``."""
    return re.sub(r"\r+\n", "\n", text.lstrip("\ufeff"))


def set_sha256(normalized_text: str) -> str:
    return hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()


def first_start(taskinfo: Dict[str, str]) -> str:
    return taskinfo.get("FirstStartTime") or taskinfo.get("StartTime") or ""


# --------------------------------------------------------------------------- #
# .set parameter groups (AGY sign-off, correction 5, table 1)
# --------------------------------------------------------------------------- #
_LOT_LADDER_RE = re.compile(r"^lot(?:[1-9]|1[0-6])$")
_LOT_S_LADDER_RE = re.compile(r"^lotS[1-9]$")

PARAM_GROUPS: Dict[str, Tuple[str, ...]] = {
    "entry_params": (
        "OpenType", "MaPeriod*", "BasicMa*", "EnterMa*", "FollowMADirection", "entry_*",
        "entryStc*", "entryBB*", "effStc*", "effMacd*", "effMACD*", "UseEffective*",
        "UseEntry*", "UseCrossMA", "DirectionCrossMA", "fastMA*", "slowMA*", "UseMACD*",
        "UseADX", "effAdx*", "UseRSI", "effRsi*", "UseBB", "effBB*", "UseATR", "Atr*",
        "UseVlt", "UseAbsVlt", "FollowVltTrend", "Vlt*", "VolatilityApplied",
        "UseCorrelation", "Corr*", "UseCCY", "effPow*", "dirCtrl*", "UseAISignal",
        "AIsrc", "MaxSymbol", "MaxCcy*", "teleStart*", "teleDist*", "VirtualOrder",
        "SignalEntry", "EntryApplied",
        # AGY stage-2 calibration (2026-12-18): Corr* is a prefix rule and missed these
        "MaxCorr", "MinCorr", "macd_shift", "effEntryMA_*", "CheckTF", "CheckStart", "CheckLevels",
        "CheckDist", "BiasPips", "Str*", "UsingCM",
        # Pro 5.0 (AGY 2026-12-18 08:55): WorkingMode / MaxTradeCharts steer where orders may open
        "WorkingMode", "MaxTradeCharts",
    ),
    "grid_lot_params": (
        "Lots", "EntryLot", "lotSize", "LotMul", "lotExp", "PipStep*", "pipstep*",
        "effPipstep", "PipstepMode", "LotsizeMode", "lot1..16", "lotS1..S9", "lotsize*",
        "coreTF*", "preOrderCount", "preOrderLot", "BU", "BD", "SU", "SD",
        "MaxBuyCount", "MaxSellCount", "MaxTrades", "UseHedge", "HedgeGap*", "HedgeLot*",
        "MaxHedge*", "AllowOffsideOrder", "AllowOppositeOrder", "risk",
        "lot", "Lot", "AutoLot", "PercOfBalance",
        # Flash Pro hedge: GapPoint is in points, GapMul widens each level
        "GapPoint", "GapMul", "MaxHedge", "HedgeLot*", "HedgeTele*",
    ),
    "exit_risk_params": (
        "StopLoss", "TakeProfit", "S_StopLoss", "S_TakeProfit", "tpDist*", "slDist*",
        "Trailing*", "S_Trailing*", "trailStart*", "trailDist*", "beDist*", "ForceBE",
        "UseVirtualTP", "UseVirtualSL", "VirtualSL", "DollarLoss", "DailyStopLoss",
        "TradeCloseOnlyOnDD", "TradeModeResetOnDD", "StopTrading", "ShutDownMode",
        "Exi*", "CloseByMADirection", "SignalClose", "SplitLot*", "HedgeTP*", "HedgeSL*",
        "HedgeBE*", "HedgeTrail*",
        # lower-case exit STC keys were missed by Exi* (the match is case-sensitive on purpose)
        "UseExitStc", "exiStc*", "Dollar*", "DynamicTP", "DynTP_*", "MA_TopReturn*", "slInLevel",
        "Stoploss", "Trail*", "BEStart", "BEStop", "UseBreakEven", "UseLifetimeExit", "Lifetime*",
        # Pro 5.0 daily stops, restart modes, splits (all four manuals share these)
        "CloseOppoHedge", "HedgeBe*", "HedgeSl*", "HedgeTp*", "HedgeTrail*",
        "SplitProfitLots", "StartSplitPips", "SplitPerPips",
        "DayPL_*", "DayTP*", "DaySL*", "DayPip*", "DailyProfit*", "DailyStopLoss*", "DailyTrail*",
        "RestartMode*", "DailyRestart*", "PeriodRestart*", "SessStop*", "DayStop*", "S_Dollar*",
        "CloseOnlyBelowEquity",
    ),
    "session_filter_params": (
        "TradingSession*", "NoTradeDays*", "UseCooldown*", "Cooldown*", "TradeCountDown",
        "TradeMaxCount", "*News*", "MaxSpread", "ExitMaxSpread", "MaxSlippage",
        "EnterFreq*", "HftMode", "TradeType", "Trading_Mode", "Enter_Mode",
        "*IndentBefore", "*IndentAfter", "UseSession*", "UseTrading*", "CloseFriEnd", "TimeStd",
    ),
}
PARAM_GROUP_ORDER = ("entry_params", "grid_lot_params", "exit_risk_params", "session_filter_params")
PARAM_GROUP_OF: Dict[str, str] = {}


def _rule_hit(rule: str, key: str) -> bool:
    if rule == "lot1..16":
        return bool(_LOT_LADDER_RE.match(key))
    if rule == "lotS1..S9":
        return bool(_LOT_S_LADDER_RE.match(key))
    if rule.startswith("*") and rule.endswith("*") and len(rule) > 2:
        return rule[1:-1] in key
    if rule.startswith("*"):
        return key.endswith(rule[1:])
    if rule.endswith("*"):
        return key.startswith(rule[:-1])
    return key == rule


# exact names first so an explicitly listed key (ExitMaxSpread) wins over a
# wildcard from an earlier group (Exi*)
for _g in PARAM_GROUP_ORDER:
    for _r in PARAM_GROUPS[_g]:
        if "*" not in _r and ".." not in _r:
            PARAM_GROUP_OF.setdefault(_r, _g)


def param_group(key: str) -> str:
    g = PARAM_GROUP_OF.get(key)
    if g:
        return g
    for g in PARAM_GROUP_ORDER:
        if any(_rule_hit(r, key) for r in PARAM_GROUPS[g]):
            return g
    return "other_params"


def classify_params(params: Dict[str, str]) -> Dict[str, Dict[str, str]]:
    """Split a flat parameter dict into the four groups plus ``other_params``.

    Nothing is dropped: the five dicts always partition ``params``.
    """
    out: Dict[str, Dict[str, str]] = {g: {} for g in PARAM_GROUP_ORDER}
    out["other_params"] = {}
    for key, value in params.items():
        out[param_group(key)][key] = value
    return out


def _fnum(params: Dict[str, str], *keys: str) -> Optional[float]:
    for key in keys:
        raw = params.get(key)
        if raw is None:
            continue
        try:
            return float(raw)
        except ValueError:
            continue
    return None


def detect_archetype(params: Dict[str, str], ea_name: str = "") -> str:
    """AGY sign-off, correction 5, table 2 (priority order)."""
    if (_fnum(params, "UseHedge") or 0.0) == 1.0:
        return "hedge_recovery"
    bu, sd = _fnum(params, "BU") or 0.0, _fnum(params, "SD") or 0.0
    bd, su = _fnum(params, "BD") or 0.0, _fnum(params, "SU") or 0.0
    if bu > 0 or sd > 0:
        return "hybrid_pyramid_grid" if (bd > 0 or su > 0) else "asymmetric_pyramid"
    has_step = any(k.startswith(("PipStep", "pipstep")) and (_fnum(params, k) or 0.0) > 0 for k in params)
    has_ladder = sum(1 for k in params if _LOT_LADDER_RE.match(k) and (_fnum(params, k) or 0.0) > 0) >= 2
    mul_gt1 = (_fnum(params, "LotMul") or 1.0) > 1.0 or (_fnum(params, "lotExp") or 1.0) > 1.0
    if _fnum(params, "MaxTrades") == 1.0 or not (has_step or has_ladder or mul_gt1):
        return "single_shot"
    return "martingale_grid"


# --------------------------------------------------------------------------- #
# Trades: pairing, reconciliation
# --------------------------------------------------------------------------- #
@dataclass
class TradeRow:
    run_id: str
    order_no: int
    direction: str
    lots: float
    open_time: str
    close_time: str
    open_price: float
    close_price: float
    sl_final: Optional[float]
    tp_final: Optional[float]
    n_modifies: int
    close_type: str
    forced_close: int
    profit_raw: Optional[float]
    balance_residual: Optional[float]
    net_profit: float
    balance_after: Optional[float]
    # filled in later stages
    basket_id: Optional[str] = None
    basket_seq: int = 0
    lot_layer: int = 0
    add_type: str = ""
    net_pips: Optional[float] = None
    split_tag: str = ""
    # path stage
    mfe_pips: Optional[float] = None
    mae_pips: Optional[float] = None
    mfe_money: Optional[float] = None
    mae_money: Optional[float] = None
    mfe_mae_source: str = "UNAVAILABLE"
    path_period: Optional[int] = None


@dataclass
class ReconResult:
    header_trades: Optional[int]
    parsed_trades: int
    header_net: Optional[float]
    sum_net: float
    trades_ok: bool
    net_ok: bool

    @property
    def ok(self) -> bool:
        return bool(self.trades_ok and self.net_ok)


def pair_trades(parsed: ParsedReport, run_id: str = "") -> Tuple[List[TradeRow], List[str]]:
    """Open/close state machine. Problems are returned as flags, never guessed away."""
    flags: List[str] = []
    open_state: Dict[int, DealRow] = {}
    sl: Dict[int, Optional[float]] = {}
    tp: Dict[int, Optional[float]] = {}
    n_mod: Dict[int, int] = {}
    trades: List[TradeRow] = []
    prev_balance = num(parsed.summary.get("Initial deposit"))
    for d in parsed.deals:
        if d.type in OPEN_TYPES:
            if d.order in open_state:
                flags.append(f"order {d.order} opened twice")
                continue
            open_state[d.order] = d
            sl[d.order] = None
            tp[d.order] = None
            n_mod[d.order] = 0
        elif d.type == "modify":
            if d.order in open_state:
                sl[d.order], tp[d.order] = d.sl, d.tp
                n_mod[d.order] += 1
            else:
                flags.append(f"modify on unopened order {d.order}")
        else:  # close family
            o = open_state.pop(d.order, None)
            if o is None:
                flags.append(f"close without open for order {d.order}")
                continue
            net = None
            if d.balance is not None:
                base = prev_balance if prev_balance is not None else num(parsed.summary.get("Initial deposit"))
                if base is not None:
                    net = round(d.balance - base, 2)
                prev_balance = d.balance
            residual = None
            if net is not None and d.profit is not None:
                residual = round(net - d.profit, 2)
            trades.append(TradeRow(
                run_id=run_id, order_no=d.order, direction=o.type, lots=o.lots,
                open_time=o.time, close_time=d.time, open_price=o.price, close_price=d.price,
                sl_final=sl[d.order], tp_final=tp[d.order], n_modifies=n_mod[d.order],
                close_type=d.type, forced_close=1 if d.type in FORCED_CLOSE_TYPES else 0,
                profit_raw=d.profit, balance_residual=residual,
                net_profit=net if net is not None else (d.profit or 0.0),
                balance_after=d.balance,
            ))
    if open_state:
        flags.append(f"{len(open_state)} order(s) never closed: {sorted(open_state)[:5]}")
    if prev_balance is None and trades:
        flags.append("no balance column")
    return trades, flags


def reconcile(trades: Sequence[TradeRow], parsed: ParsedReport) -> ReconResult:
    header_trades = num(parsed.summary.get("Total trades"))
    header_net = num(parsed.summary.get("Total net profit"))
    total = round(sum(t.net_profit for t in trades), 2)
    trades_ok = header_trades is None or int(header_trades) == len(trades)
    net_ok = header_net is None or abs(total - header_net) <= _RECON_TOL + 1e-9
    return ReconResult(
        header_trades=int(header_trades) if header_trades is not None else None,
        parsed_trades=len(trades), header_net=header_net, sum_net=total,
        trades_ok=trades_ok, net_ok=net_ok,
    )


# --------------------------------------------------------------------------- #
# Baskets, layers, add type
# --------------------------------------------------------------------------- #
@dataclass
class Basket:
    basket_id: str
    run_id: str
    symbol: str
    direction: str
    basket_algo: str
    open_time: str
    close_time: str
    n_orders: int
    max_layer: int
    total_lots: float
    net_profit: float
    break_even_price: Optional[float]
    forced_close: int


def assign_baskets(trades: Sequence[TradeRow], run_id: str, symbol: str, archetype: str) -> List[Basket]:
    """Overlap grouping with the strict boundary ``next_open < basket_max_close``.

    A close and the next open in the same second start a new basket. Hedge
    recovery groups both directions together; everything else groups per
    direction. Baskets are numbered in opening order across directions. Fills
    ``basket_id`` / ``basket_seq`` / ``add_type`` on each trade.
    """
    algo = "both_direction" if archetype == "hedge_recovery" else "same_direction"
    baskets: List[Basket] = []

    def flush(key: str, current: List[TradeRow]) -> None:
        if not current:
            return
        bid = f"{run_id}:{len(baskets) + 1}"
        first = current[0]
        for i, t in enumerate(current, 1):
            t.basket_id = bid
            t.basket_seq = i
            if i == 1:
                t.add_type = "FIRST"
            elif t.direction != first.direction:
                t.add_type = "HEDGE"
            elif (t.direction == "buy" and t.open_price < first.open_price) or                     (t.direction == "sell" and t.open_price > first.open_price):
                t.add_type = "AVERAGING_DOWN"
            else:
                t.add_type = "PYRAMID_ADD"
        signed = [(1 if t.direction == "buy" else -1) * t.lots for t in current]
        den = sum(signed)
        be = (sum(s * t.open_price for s, t in zip(signed, current)) / den) if den else None
        layers = [t.lot_layer for t in current if t.lot_layer > 0]
        baskets.append(Basket(
            basket_id=bid, run_id=run_id, symbol=symbol, direction=first.direction,
            basket_algo=algo, open_time=min(t.open_time for t in current),
            close_time=max(t.close_time for t in current), n_orders=len(current),
            max_layer=max(layers) if layers else len(current),
            total_lots=round(sum(t.lots for t in current), 2),
            net_profit=round(sum(t.net_profit for t in current), 2),
            break_even_price=be,
            forced_close=max(t.forced_close for t in current),
        ))
        current.clear()

    current: Dict[str, List[TradeRow]] = {}
    max_close: Dict[str, str] = {}
    for t in sorted(trades, key=lambda x: (x.open_time, x.order_no)):
        key = "" if algo == "both_direction" else t.direction
        # a basket is finished once the next open is not strictly before its last close
        for k in sorted(max_close, key=lambda k: (max_close[k], k)):
            if not (t.open_time < max_close[k]):
                flush(k, current[k])
                del max_close[k]
        current.setdefault(key, []).append(t)
        max_close[key] = max(max_close.get(key, ""), t.close_time)
    for k in sorted(max_close, key=lambda k: (max_close[k], k)):
        flush(k, current[k])
    return baskets


def assign_lot_layers(trades: Sequence[TradeRow]) -> Dict[str, object]:
    """``lot_layer`` via the existing Excel lot-tier model (THA / martin_v4 compatible)."""
    from ..martingale.ingest import Trade as _IngestTrade

    ingest_trades = [
        _IngestTrade(symbol="", direction=t.direction, lots=t.lots, open_time=None, close_time=None,
                     open_price=t.open_price, net_pips=0.0, net_profit=t.net_profit,
                     max_profit=0.0, max_pips=0.0, max_loss=0.0, max_loss_pips=0.0, magic="", comment="")
        for t in trades
    ]
    model = detect_excel(ingest_trades)
    for t in trades:
        t.lot_layer = _excel_layer(round(t.lots, 2), model.base, model.step) if model.step is not None else (
            1 if model.base and abs(round(t.lots, 2) - model.base) <= max(0.0051, 0.03 * model.base) else 0)
    return {
        "method": model.method, "base": model.base, "step": model.step,
        "classified": model.classified, "unclassified": model.unclassified,
        "max_layer": model.max_layer,
    }


# --------------------------------------------------------------------------- #
# Run level metrics
# --------------------------------------------------------------------------- #
def _pf(nets: Sequence[float]) -> Optional[float]:
    win = sum(n for n in nets if n > 0)
    loss = -sum(n for n in nets if n < 0)
    return round(win / loss, 4) if loss > 0 else None


def outlier_metrics(trades: Sequence[TradeRow]) -> Dict[str, object]:
    """Raw vs ex-Top-3 vs ex-best-month, plus the ``top3_flag`` red flag."""
    nets = [t.net_profit for t in trades]
    n = len(nets)
    out: Dict[str, object] = {
        "net_ex_top3": None, "pf_ex_top3": None, "expectancy_ex_top3": None,
        "net_ex_best_month": None, "pf_ex_best_month": None, "top3_flag": 0,
    }
    if n == 0:
        return out
    ranked = sorted(trades, key=lambda t: t.net_profit, reverse=True)
    keep = [t.net_profit for t in ranked[_OUTLIER_TOP_N:]]
    if not keep:
        keep = nets
    out["net_ex_top3"] = round(sum(keep), 2)
    out["pf_ex_top3"] = _pf(keep)
    out["expectancy_ex_top3"] = round(sum(keep) / len(keep), 4)
    months: Dict[str, float] = {}
    for t in trades:
        months.setdefault(t.close_time[:7], 0.0)
        months[t.close_time[:7]] += t.net_profit
    best = max(months, key=lambda k: months[k])
    keep2 = [t.net_profit for t in trades if t.close_time[:7] != best]
    out["net_ex_best_month"] = round(sum(keep2), 2)
    out["pf_ex_best_month"] = _pf(keep2) if keep2 else None
    pf3 = out["pf_ex_top3"]
    out["top3_flag"] = 1 if (pf3 is not None and pf3 < 1.0) else 0
    return out


def drawdown_metrics(trades: Sequence[TradeRow], initial_deposit: Optional[float]) -> Dict[str, object]:
    """Longest underwater stretch of the closed-trade balance curve, in days."""
    if not trades:
        return {"max_dd_duration_days": None, "dd_unrecovered": 0}
    peak = initial_deposit if initial_deposit is not None else (trades[0].balance_after or 0.0)
    peak_t = iso_minutes(trades[0].close_time)
    under_since = None
    longest = 0.0
    for t in trades:
        bal = t.balance_after
        if bal is None:
            continue
        now = iso_minutes(t.close_time)
        if bal >= peak:
            if under_since is not None:
                longest = max(longest, (now - under_since) / 1440.0)
                under_since = None
            peak, peak_t = bal, now
        elif under_since is None:
            under_since = peak_t
    unrecovered = 0
    if under_since is not None:
        longest = max(longest, (iso_minutes(trades[-1].close_time) - under_since) / 1440.0)
        unrecovered = 1
    return {"max_dd_duration_days": round(longest, 2), "dd_unrecovered": unrecovered}


def max_consec_losses(baskets: Sequence[Basket]) -> int:
    best = cur = 0
    for b in sorted(baskets, key=lambda x: (x.open_time, x.basket_id)):
        cur = cur + 1 if b.net_profit < 0 else 0
        best = max(best, cur)
    return best


def unit_value_per_lot(trades: Sequence[TradeRow], pip: float) -> Dict[str, object]:
    """Run-level robust ``$ per 1.0 price unit per lot`` (AGY correction 2).

    Median over trades that moved at least 5 pips, so a break-even close
    (``close == open``) can never divide by zero and a swap-flipped cent cannot
    blow the value up. Fewer than 3 such trades -> ``None`` and the caller must
    fall back to contract specs.
    """
    vals = []
    for t in trades:
        move = abs(t.close_price - t.open_price)
        if move <= 0 or t.lots <= 0 or t.profit_raw is None:
            continue
        if abs(move / pip) < _UNIT_VALUE_MIN_PIPS:
            continue
        vals.append(abs(t.profit_raw) / (move * t.lots))
    if len(vals) < _UNIT_VALUE_MIN_TRADES:
        return {"unit_value_per_lot": None, "unit_val_source": "FALLBACK", "unit_value_n": len(vals)}
    return {"unit_value_per_lot": statistics.median(vals), "unit_val_source": "MEDIAN", "unit_value_n": len(vals)}


def pick_parent(sha: str, params: Dict[str, str], family: str, started: str,
                pool: Sequence[Tuple[str, Dict[str, str], str]]) -> Tuple[Optional[str], Optional[str]]:
    """Cross-batch lineage (AGY correction 5).

    ``pool`` is ``(sha, params, first_start)`` for every other version of the
    same family. The parent is the earlier version with the smallest parameter
    diff, provided no more than 40% of the union of keys changed. Returns
    ``(parent_sha, diff_json)``.
    """
    best = None
    for other_sha, other_params, other_start in pool:
        if other_sha == sha or not other_start or not started or other_start >= started:
            continue
        old = _setfile.SetFile(path=other_sha + ".set", params=other_params)
        new = _setfile.SetFile(path=sha + ".set", params=params)
        changes = _setfile.diff_sets(old, new)
        union = len(set(other_params) | set(params)) or 1
        if len(changes) / union > _PARENT_MAX_CHANGED_RATIO:
            continue
        key = (len(changes), other_start, other_sha)
        if best is None or key < best[0]:
            best = (key, other_sha, changes)
    if best is None:
        return None, None
    diff = [{"key": c.key, "old": c.old, "new": c.new} for c in best[2] if not c.is_ea_identity]
    return best[1], json.dumps(diff, ensure_ascii=False, separators=(",", ":"))
