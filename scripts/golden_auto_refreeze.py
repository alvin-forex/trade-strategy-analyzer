#!/usr/bin/env python3
"""Golden baseline 自動重凍 runner（#23A）。

用法
----
    python scripts/golden_auto_refreeze.py --dry-run          # 只判斷，唔改任何嘢
    python scripts/golden_auto_refreeze.py                    # 判斷→（准就）重凍→re-run→log
    python scripts/golden_auto_refreeze.py --alert-cmd '...'  # 自訂警報命令（DENY 時發）

判決邏輯在 `engine/golden_auto_refreeze.py`（有 20 條測試守住紅線）。
本檔負責副作用：刷新 inputs sha256、跑 `tests/freeze_baseline.mjs`、
re-run `tests/golden.test.mjs`、落 log、（可選）commit。

⚠️ 紅線（老闆 12-01 19:10 裁決 A 的前提，唔准省）
    引擎 sha256 有變 → **唔准自動重凍**。紅燈保持＋警報。
    「數據變」自動對錶；「程式變」照人手把關。

⚠️ 唔會自動 push。commit 由 `--commit` 開啟，push 留給觸發環境
    （本機 clone 被 policy 限制只可 push `refs/heads/local/*`）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.golden_auto_refreeze import (  # noqa: E402
    BASELINE_FILE,
    DENY,
    ENGINE_FILE,
    GuardError,
    INPUTS_FILE,
    NOOP,
    REFREEZE,
    append_log,
    decide,
    load_json,
    log_entry,
    sha256_file,
)

DEFAULT_LOG = os.path.join("logs", "golden_auto_refreeze.jsonl")
COMMIT_PREFIX = "golden(auto-refreeze)"


def _run(cmd, root, check=True):
    """跑子進程並回 (rc, stdout+stderr)。`check=True` 時 rc≠0 即 raise。"""
    proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True,
                          shell=isinstance(cmd, str))
    out = (proc.stdout or "") + (proc.stderr or "")
    if check and proc.returncode != 0:
        raise RuntimeError(f"命令失敗 rc={proc.returncode}: {cmd}\n{out}")
    return proc.returncode, out


def git_head(root: str) -> str:
    rc, out = _run(["git", "rev-parse", "HEAD"], root, check=False)
    return out.strip() if rc == 0 else "unknown"


def refresh_inputs(root: str) -> int:
    """把 `signals_input.json` 的 csv_sha256 更新到當前工作區實際值。

    ⚠️ 為何要自己刷新：`tests/freeze_baseline.mjs` 見到 `signals_input.json`
    已存在就**只讀不寫**（`main()` 內 `existsSync(INPUTS_PATH)` 分支），
    所以單跑重凍腳本 `[L1]` 永遠紅。11-30 那次已經踩過，這裡固定做。
    回傳更新了幾個。
    """
    path = os.path.join(root, INPUTS_FILE)
    with open(path, encoding="utf-8") as fh:
        blob = json.load(fh)
    changed = 0
    for sig in blob.get("signals", []):
        if sig.get("status") == "no_csv":
            continue
        csv_path = os.path.join(root, sig.get("csv") or "")
        if not os.path.isfile(csv_path):
            continue
        got = sha256_file(csv_path)
        if got != sig.get("csv_sha256"):
            sig["csv_sha256"] = got
            changed += 1
    if changed:
        blob["frozen_at"] = dt.datetime.now(dt.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.") + f"{dt.datetime.now(dt.timezone.utc).microsecond // 1000:03d}Z"
        blob["git_commit"] = git_head(root)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(blob, ensure_ascii=False, indent=2) + "\n")
    return changed


def run_freeze(root: str) -> str:
    rc, out = _run(["node", "tests/freeze_baseline.mjs"], root)
    return out


def run_golden(root: str) -> tuple[int, str]:
    return _run(["node", "tests/golden.test.mjs"], root, check=False)


def default_alert(msg: str, root: str) -> None:
    """預設警報：stderr ＋ `logs/golden_auto_refreeze.alert.log`。

    ⚠️ 真正送 TG（派工講的 886／904）要由有 `tg_bot_token.txt` 的環境接：
        --alert-cmd 'bash -c "echo \"$1\" | ..." _ {msg}'
    本機（Windows clone）冇 `/home/z/my-project/.keys/`，故預設只落檔＋stderr，
    確保**一定有人看得到**，但唔假裝已推 TG。
    """
    line = f"[ALERT {dt.datetime.now(dt.timezone.utc).isoformat()}] {msg}"
    print(line, file=sys.stderr, flush=True)
    path = os.path.join(root, "logs", "golden_auto_refreeze.alert.log")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scripts/golden_auto_refreeze.py")
    ap.add_argument("--root", default=".", help="repo 根（預設 cwd）")
    ap.add_argument("--dry-run", action="store_true", help="只判斷，唔改任何嘢")
    ap.add_argument("--log", default=DEFAULT_LOG, help="JSONL log 路徑（相對 root）")
    ap.add_argument("--source-commit", default="", help="觸發源 commit（預設 HEAD）")
    ap.add_argument("--commit", action="store_true", help="重凍成功後自動 commit")
    ap.add_argument("--alert-cmd", default="",
                    help="DENY 時額外執行的警報命令（可用 {msg} 佔位）")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    source = args.source_commit or git_head(root)

    try:
        result = decide(root)
    except GuardError as e:
        default_alert(f"Golden 自動重凍無法判斷：{e}（保持紅燈）", root)
        return 2

    print(f"[decide] action={result['action']}  {result['reason']}")
    if result["input_drift"]:
        print(f"[decide] 漂移 {len(result['input_drift'])} 個："
              f"{','.join(result['input_drift'][:12])}"
              + ("…" if len(result["input_drift"]) > 12 else ""))

    if result["action"] == DENY:
        msg = (f"引擎 sha256 已變，拒絕自動重凍（{result['reason']}）。"
               f"engine={result['engine_sha']}")
        default_alert(msg, root)
        if args.alert_cmd:
            _run(args.alert_cmd.replace("{msg}", msg), root, check=False)
        # 落 log 也要（紅燈事件本身要留痕）
        if not args.dry_run:
            entry = log_entry(result, source, _baseline_or_empty(root),
                              dt.datetime.now(dt.timezone.utc).isoformat())
            append_log(os.path.join(root, args.log), entry)
        return 1

    if result["action"] == NOOP:
        print("[noop] 唔使重凍")
        return 0

    # REFREEZE
    if args.dry_run:
        print("[dry-run] 唔改任何檔（依判斷會執行刷新→重凍→re-run）")
        return 0

    before = _baseline_or_empty(root)
    changed = refresh_inputs(root)
    print(f"[refreeze] inputs sha256 更新 {changed} 個")
    run_freeze(root)
    rc, out = run_golden(root)
    ok = rc == 0
    print(f"[refreeze] golden re-run rc={rc} ⇒ {'綠' if ok else '仍然紅'}")
    if not ok:
        print(out[-1500:])

    entry = log_entry(result, source, before,
                      dt.datetime.now(dt.timezone.utc).isoformat())
    entry["inputs_updated"] = changed
    entry["golden_after"] = "pass" if ok else "fail"
    entry["baseline_after"] = {
        "frozen_at": load_json(os.path.join(root, BASELINE_FILE)).get("frozen_at"),
        "engine_sha256": load_json(os.path.join(root, BASELINE_FILE)).get("engine_sha256"),
    }
    append_log(os.path.join(root, args.log), entry)

    if not ok:
        default_alert("自動重凍後 golden 仍然紅 —— 需要人手查（可能係真回歸）", root)
        return 1

    if args.commit:
        _run(["git", "add", INPUTS_FILE, BASELINE_FILE,
              os.path.join("tests", "baseline", "rating_distribution.json")], root)
        subject = f"{COMMIT_PREFIX} 觸發源 {source[:9]}：{changed} 個 CSV 漂移"
        body = (f"{result['reason']}\n\n"
                f"引擎 sha256（不變）：{result['engine_sha'].get(ENGINE_FILE)}\n"
                f"漂移信號：{','.join(result['input_drift'])}\n"
                f"golden re-run：pass\n")
        _run(["git", "commit", "-m", subject, "-m", body], root)
        print(f"[commit] {subject}")
    return 0


def _baseline_or_empty(root: str) -> dict:
    try:
        return load_json(os.path.join(root, BASELINE_FILE))
    except GuardError:
        return {}


if __name__ == "__main__":
    raise SystemExit(main())
