# 批次 `12090828` 原始報告（2026-12-10）

**72 個 run 全部完成**，`terminal.exe` 已清零。

## 為何 .htm 是 .gz

MT4 原報告共 **1,996.5 MB**（72 個，中位數 36.5 MB，最大 94.2 MB）——因為 DW_V3 每組交易 1,300–3,700 筆，
報告內含完整逐筆交易明細。直接推 Git 會令 repo 永久膨脹 2 GB，且每次 clone 都要拉。

故以**逐檔無損 gzip**存放：**1,996.5 MB → 62.3 MB（32.0x）**。
解壓後與 MT4 原檔**完全一致**，無任何刪減或改寫。

## 檔案

- `<TaskID>.htm.gz` — MT4 完整報告，gzip 壓縮，解壓即原檔
- `<TaskID>.json` — BTMatrix 任務設定，未壓縮

## 解壓方法

PowerShell（Windows 內建，無需安裝）：

```powershell
Get-ChildItem *.htm.gz | ForEach-Object {
    $out = $_.FullName -replace '\.gz$', ''
    $in  = [IO.File]::OpenRead($_.FullName)
    $gz  = New-Object IO.Compression.GzipStream($in, [IO.Compression.CompressionMode]::Decompress)
    $outF = [IO.File]::Create($out)
    $gz.CopyTo($outF); $outF.Close(); $gz.Close(); $in.Close()
}
```

macOS / Linux：`gzip -d *.htm.gz`

## 規格

`2024.01.01 → 2026.12.08`、`$5,000`、`TestModel=0`（Every tick）、`TestSpread=29` 固定、圖表 M5、`.set` 內 `EA_PERIOD=60`。

## 讀數提醒

- MT4 報告欄序：`Short positions (won %)` 在前、`Long positions (won %)` 在後。
- **數字以本目錄原檔為準**，BT 彙整表僅作索引。

## 注意：大量重複 run

DW_V3 的 7 份 `.set` 實際只有 **3 個參數變體**（差別在 `VirtualOrder`／`Lots`／`LotMul`／`PipStepMul`），
故 42 個 DW run 之中 **24 個屬同變體重複**，實質只有 18 個結果。詳見 `#125` 交付說明。

—— BT 2026-12-10
