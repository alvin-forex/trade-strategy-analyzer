"""Golden baseline 自動重凍（#23A，老闆 2026-12-01 19:10 裁決方案 A）。

背景
----
`tests/inputs/signals_input.json` 把 98 個信號 CSV 的 sha256 釘死。
AlgoForest 每日 04:41 同步新交易 ⇒ 輸入漂移 ⇒ `[L1]` 紅燈。
12-01 已經重演兩次（11-15 凍結撐到 11-30、11-30 重凍撐到 12-01 04:41）。

老闆裁決：由人手「受控重凍」改為**自動重凍**，但有一條紅線：

    「數據變」自動對錶；「程式變」照人手把關。

本模組就是那條紅線的實作 —— 引擎指紋不變才准自動重凍。

三種判定
--------
``DENY``    引擎 sha256 同 baseline 記錄唔一樣 ⇒ **唔准重凍**，紅燈保持＋警報
``REFREEZE`` 引擎不變、輸入有漂移 ⇒ 重凍，回傳要寫入的 metadata
``NOOP``    引擎不變、輸入無漂移 ⇒ 唔使做

為咩要獨立一個判斷層
--------------------
`freeze_baseline.mjs` 一跑就會覆寫 baseline，**冇任何守衛**。如果直接由
data sync 後自動跑它，引擎碼被改動時會靜靜把新引擎輸出凍結成新基準 ——
等於把「真回歸」認證成正常。所以必須先經過本模組的 `decide()`。

只用 Python 標準庫；唔 import 任何引擎 JS（判斷只需要 sha256）。
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Dict, List, Optional, Tuple

#: 凍結的引擎檔（`tests/freeze_baseline.mjs` 與 `golden.test.mjs` 都讀這個）
ENGINE_FILE = "martin_v4_engine.js"
#: 引擎第二份副本 —— OC 19:05 回批用「四向一致」核實，故一併檢查
ENGINE_MIRROR = os.path.join("docs", "martin_v4_engine.js")
INPUTS_FILE = os.path.join("tests", "inputs", "signals_input.json")
BASELINE_FILE = os.path.join("tests", "baseline", "baseline.json")

DENY = "DENY"
REFREEZE = "REFREEZE"
NOOP = "NOOP"


class GuardError(RuntimeError):
    """讀不到必要檔案（缺檔／JSON 壞）⇒ 唔准自動決策。"""


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: str) -> dict:
    if not os.path.isfile(path):
        raise GuardError(f"缺檔：{path}")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as e:
        raise GuardError(f"JSON 壞：{path}: {e}") from e


def engine_drift(root: str) -> Tuple[bool, Dict[str, Optional[str]]]:
    """回 ``(是否漂移, {檔案: 實際 sha})``；任何一份同 baseline 記錄不同即漂移。

    ⚠️ 兩份都要查：實測 `martin_v4_engine.js` 與 `docs/martin_v4_engine.js`
    目前 sha 相同（`c15b8652…`），但兩者是**獨立檔案**，只改其中一份
    `golden` 仍然綠（因為 `golden.test.mjs` 只 require root 那份）而
    docs 站上跑的是另一份 —— 靜默不一致。故本層兩份都比。
    """
    baseline = load_json(os.path.join(root, BASELINE_FILE))
    recorded = (baseline.get("engine_sha256") or "").strip()
    if not recorded:
        raise GuardError("baseline.json 冇 engine_sha256 記錄")
    actual: Dict[str, Optional[str]] = {}
    drifted = False
    for rel in (ENGINE_FILE, ENGINE_MIRROR):
        path = os.path.join(root, rel)
        got = sha256_file(path) if os.path.isfile(path) else None
        actual[rel] = got
        if got != recorded:
            drifted = True
    return drifted, actual


def input_drift(root: str) -> List[str]:
    """回傳 sha256 對唔上（或檔案消失）的信號 id 清單。

    `status == "no_csv"` 的信號跳過（同 `golden.test.mjs` 一致）。
    """
    inputs = load_json(os.path.join(root, INPUTS_FILE))
    drifted: List[str] = []
    for sig in inputs.get("signals", []):
        if sig.get("status") == "no_csv":
            continue
        rel = sig.get("csv") or ""
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            drifted.append(str(sig.get("id")))
            continue
        if sha256_file(path) != (sig.get("csv_sha256") or ""):
            drifted.append(str(sig.get("id")))
    return drifted


def decide(root: str) -> dict:
    """核心決策。**唔會改任何檔案。**

    回傳 ``{"action": DENY|REFREEZE|NOOP, "engine_drift": bool,
    "engine_sha": {...}, "input_drift": [...], "reason": "..."}``
    """
    drifted, actual = engine_drift(root)
    ids = input_drift(root)
    if drifted:
        return {
            "action": DENY,
            "engine_drift": True,
            "engine_sha": actual,
            "input_drift": ids,
            "reason": "引擎 sha256 同 baseline 記錄唔一致 —— 程式變，唔准自動重凍",
        }
    if ids:
        return {
            "action": REFREEZE,
            "engine_drift": False,
            "engine_sha": actual,
            "input_drift": ids,
            "reason": f"引擎不變、{len(ids)} 個 CSV 漂移 —— 數據變，准自動重凍",
        }
    return {
        "action": NOOP,
        "engine_drift": False,
        "engine_sha": actual,
        "input_drift": [],
        "reason": "引擎與輸入都不變，無需重凍",
    }


def log_entry(result: dict, source_commit: str, baseline_before: dict,
              now_iso: str) -> dict:
    """落 log 的一筆記錄（派工要求：觸發源 commit＋baseline 版本＋時間）。"""
    return {
        "at": now_iso,
        "source_commit": source_commit,
        "action": result["action"],
        "reason": result["reason"],
        "engine_sha256": result["engine_sha"].get(ENGINE_FILE),
        "baseline_before": {
            "frozen_at": baseline_before.get("frozen_at"),
            "git_commit": baseline_before.get("git_commit"),
            "signals_frozen": baseline_before.get("signals_frozen"),
        },
        "drifted_ids": list(result["input_drift"]),
    }


def append_log(log_path: str, entry: dict) -> None:
    """以 JSONL 追加（機器可讀、唔會撞格式）。"""
    os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
    with open(log_path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
