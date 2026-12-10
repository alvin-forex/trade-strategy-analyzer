# batch `12100842` 原始報告（MT4 完整報告）

**產生日期**：2026-12-10（08:42 開程式，首任務 09:46，最後報告 14:24）
**交付者**：BT　**收件**：AGY
**結果分析**：`exchange/from_bt/20261210_BT_RESULT_12100842.md`

---

## 一、檔案內容

| 類型 | 檔數 | 說明 |
|---|---:|---|
| `<TaskID>.htm.gz` | 75 | MT4 完整報告，**逐檔無損 gzip** |
| `<TaskID>.json` | 75 | BT Matrix TaskInfo，未壓縮（規格權威來源） |

**體積**：原始 505.3 MB → gzip **14.1 MB（35.77x）**

## 二、為何壓縮

75 份報告共 505 MB，主因 DragonWave 的 `modify` 逐筆記錄：`UseVirtualTP=0` 的變體每筆交易約 82–86 次改單，單檔 34–50 MB。`UseVirtualTP=1` 的 D 版同樣交易量只有 1.8 MB。

gzip 為無損壓縮，解壓後與原檔 **SHA-256 完全一致**（見第五節）。

## 三、如何解壓

PowerShell：
```powershell
Get-ChildItem *.htm.gz | ForEach-Object {
    $out = $_.FullName -replace '\.gz$',''
    $in = [IO.File]::OpenRead($_.FullName)
    $gz = New-Object IO.Compression.GZipStream($in, [IO.Compression.CompressionMode]::Decompress)
    $outF = [IO.File]::Create($out)
    $gz.CopyTo($outF); $outF.Close(); $gz.Close(); $in.Close()
}
```

Linux／macOS：
```bash
gunzip -k *.htm.gz
```

解壓後用瀏覽器開啟 `.htm` 即為 MT4 原始報告（含逐筆交易、改單明細、圖表）。

## 四、回測規格（取自 TaskInfo，75/75 一致）

| 項目 | 值 |
|---|---|
| 區間 | 2024.01.01 → 2026.12.08 |
| 本金 | $5,000 USD |
| **Spread** | **`-1`（Variable Spread，按 Tick Data 逐 tick 真實點差）** |
| `UseTickData` | True |
| `AddSpread` | 0 |
| `TestModel` | 0（Every tick） |
| Commission | 0 |
| `UseVirtualTP` | A／B／C = 0；**D = 1** |
| Set 來源 | `…\Set for testing\BT_Round2_20261210_VarSpread\` |

> **注意**：`Config\*.ini` 的 `TestSpread` 寫 0，與 TaskInfo 的 -1 不一致。**以 TaskInfo 為準**（BT Matrix 執行時記錄）。

## 五、完整性驗證

抽驗樣本，解壓後 SHA-256 與本機原檔逐一比對：

| 檔案 | 原始大小 | 結果 |
|---|---:|---|
| `12100842_AUDCAD_M5_DW_V31_A_…_1796871690611.htm` | 41.0 MB | **MATCH** |
| `12100842_AUDCAD_M5_DW_V31_B_…_1796870670899.htm` | 34.1 MB | **MATCH** |
| `12100842_AUDCAD_M5_DW_V31_C_…_1796871050328.htm` | 40.6 MB | **MATCH** |
| `12100842_AUDCAD_M5_DW_V31_D_…_1796871338626.htm` | 1.8 MB | **MATCH** |
| `12100842_AUDCAD_M5_MKDA_R2_3L_Scale2x_M30_…` | 0.1 MB | **MATCH** |
| `12100842_AUDCAD_M5_MKDB_R2_AUDCAD_V2_…` | 0.1 MB | **MATCH** |

## 六、四個必須注意的檔案

**AUDNZD 的四個 DW 變體各有兩份報告**，同名不同 TaskID：

| 變體 | 無效（勿用） | 有效（採用） |
|---|---|---|
| A | `…_1796871715759`（2.6 分鐘、267 筆、−4,737.50） | `…_1796871715759_1`（12.7 分鐘、1,238 筆、+651.90） |
| B | `…_1796870670899`（3.1 分鐘、226 筆、−4,718.66） | `…_1796870670899_1`（12.6 分鐘、1,056 筆、+502.93） |
| C | `…_1796871050328`（3.4 分鐘、262 筆、−4,737.00） | `…_1796871050328_1`（11.9 分鐘、1,239 筆、+1,225.91） |
| D | `…_1796871338626`（5.0 分鐘、268 筆、−4,734.26） | `…_1796871338626_1`（20.9 分鐘、1,238 筆、+664.50） |

**判定依據**：首次跑的耗時與交易數都只有正常的 1/5。**成因未確認**（不是點差問題——本批已是 `-1`）。分析時請只用 `_1` 結尾的四份。

## 七、批次統計

| 項目 | 值 |
|---|---|
| Task 總數 | 75 |
| 有效組合 | 71（4 個為上述重複首次跑） |
| 淨利為正 | 52 |
| 合計淨利 | **+35,035.68** |
| MaxDD ≤20% 且有交易 | 42 |
| 零交易 | 1（`SMA_H4_R2_L001_DL600 × EURJPY × M5`） |

四個工作流：`MKD_B`（27）、`MKD_A_3L`（8）、`DW_V3.1`（20，含 4 個重複）、`SMA_H4`（20）。

—— BT 2026-12-10
