#!/usr/bin/env bash
# Golden baseline 自動重凍 —— cron／sync job 包裝（#23A）
#
# 用法（建議放喺 AlgoForest data sync 之後）：
#     bash scripts/golden_auto_refreeze_cron.sh            # 判斷→重凍→commit→push
#     bash scripts/golden_auto_refreeze_cron.sh --dry-run  # 只判斷
#
# 退出碼
#     0  綠（已重凍並 push，或本來就冇事）
#     1  引擎變 → 拒絕重凍（紅燈保持，已發警報）
#     2  判斷唔到（缺檔／JSON 壞）→ 已發警報
#     3  重凍後 golden 仍然紅 → 已發警報
#
# ⚠️ 紅線（老闆 12-01 19:10 裁決 A 的前提）
#     引擎 sha256 有變 = 程式變 ⇒ **唔准自動重凍**。呢個判斷喺
#     `engine/golden_auto_refreeze.py:decide()`，有 20 條測試鎖住。
#
# ⚠️ 真正送 TG（886／904）要由有 token 的環境接。本腳本會自動探測
#     `$TSA_TG_TOKEN_FILE`（預設 /home/z/my-project/.keys/tg_bot_token.txt）；
#     搵到就推 message_thread_id=904（告警 topic），搵唔到就只落檔＋stderr，
#     唔會假裝已推送。
set -uo pipefail
cd "$(dirname "$0")/.." || exit 2

PY="${PYTHON:-python3}"
DRY=""
[ "${1:-}" = "--dry-run" ] && DRY="--dry-run"

LOG="logs/golden_auto_refreeze.jsonl"
ALERT_LOG="logs/golden_auto_refreeze.alert.log"
TG_TOKEN_FILE="${TSA_TG_TOKEN_FILE:-/home/z/my-project/.keys/tg_bot_token.txt}"
TG_CHAT_ID="${TSA_TG_CHAT_ID:--1003661171194}"
TG_TOPIC_ALERT="${TSA_TG_TOPIC_ALERT:-904}"

mkdir -p logs

# ---- 1) 判斷（唔改任何嘢）----
PYTHONPATH=. "$PY" scripts/golden_auto_refreeze.py $DRY
RC=$?

case "$RC" in
  0)
    if [ -z "$DRY" ]; then
      # ---- 2) 只有真的改了產物才 commit＋push ----
      if ! git diff --quiet -- tests/inputs/signals_input.json \
              tests/baseline/baseline.json tests/baseline/rating_distribution.json; then
        SRC="$(git rev-parse --short HEAD)"
        git add tests/inputs/signals_input.json tests/baseline/baseline.json \
                tests/baseline/rating_distribution.json
        git commit -q -m "golden(auto-refreeze) 觸發源 ${SRC}" \
          -m "引擎 sha256 不變（數據變，非程式變）。詳見 ${LOG}。" \
          || { echo "[warn] commit 失敗（可能無嘢 staged）" >&2; }
        # push 失敗唔可以靜靜食咗 —— 重凍留在本機等於下輪 CI 仍然紅
        if ! git push origin HEAD:main; then
          echo "[ALERT] 自動重凍已 commit 但 push 失敗 —— 需要人手推" >&2
          echo "[ALERT $(date -u +%FT%TZ)] 重凍後 push 失敗" >> "$ALERT_LOG"
          exit 3
        fi
      fi
    fi
    ;;
esac

# ---- 3) 警報（DENY／判斷唔到／重凍後仍紅）----
if [ "$RC" -ne 0 ]; then
  MSG="Golden 自動重凍中止（rc=$RC）。$(tail -1 "$ALERT_LOG" 2>/dev/null | sed 's/^\[ALERT [^]]*\] //')"
  if [ -r "$TG_TOKEN_FILE" ]; then
    TOKEN="$(tr -d ' \r\n' < "$TG_TOKEN_FILE")"
    JSON="$("$PY" -c 'import json,sys;print(json.dumps({"chat_id":sys.argv[1],"message_thread_id":int(sys.argv[2]),"text":sys.argv[3]}))' \
            "$TG_CHAT_ID" "$TG_TOPIC_ALERT" "$MSG")"
    curl -sS --max-time 15 -X POST "https://api.telegram.org/bot${TOKEN}/sendMessage" \
      -H 'Content-Type: application/json' -d "$JSON" >/dev/null 2>&1 \
      && echo "[alert] 已推送 TG topic $TG_TOPIC_ALERT" \
      || echo "[alert] TG 推送失敗（已落 $ALERT_LOG）" >&2
  else
    echo "[alert] 無 TG token（$TG_TOKEN_FILE）⇒ 只落檔＋stderr" >&2
  fi
fi

exit "$RC"
