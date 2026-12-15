# Ultra rename map — 2026-12-15（老闆命名令）

老闆 2026-12-15：「叫 Ultra matinlage scanner 及 ultra ccy power 好了」
（原文串法 `matinlage` 係筆誤；落地用 **Ultra Martingale Scanner** / **Ultra CCY Power**，PascalCase 檔名跟 `BompBibala` 先例。）

| # | 舊 | 新 |
|---|---|---|
| 1 | `engine/CurrencyPower_count_v1.mq5` | `engine/UltraCCYPower.mq5` |
| 2 | `engine/martingale_scanner/MartingaleScanner_OrigClone.mq5` | `engine/martingale_scanner/UltraMartingaleScanner.mq5` |
| 3 | 指標 SHORTNAME `CCYPower Count v1.00` | `Ultra CCY Power v1.00` |
| 4 | 圖表物件前綴 `CPC1_` | `UCP1_` |
| 5 | 日誌前綴 `CP-CNT` | `UCP` |
| 6 | 面板標題 `CCY POWER CNT` | `ULTRA CCY POWER` |
| 7 | 警報前綴 `CCYPower Count v1:` | `Ultra CCY Power v1:` |
| 8 | 掃描器 SHORTNAME `Martingale Scanner (...)` | `Ultra Martingale Scanner (...)` |
| 9 | 面板標題 `Martingale Scanner Panel` | `Ultra Martingale Scanner Panel` |
| 10 | 圖表物件前綴 `MSC_` | `UMS_` |
| 11 | 日誌前綴 `MartingaleScanner:` | `UltraMartingaleScanner:` |

刻意保留（唔係漏）：

- Scanner `BuildLines()` / `scanner_orig.py::format_summary` 嘅第一行 `Martingale Scanner (12)(5)(3)(35%)` —— 係原裝 MT4 面板截圖嘅逐字真值，`test_scanner_orig.py` 釘死；改咗會打爛 26/26 對拍。
- 檔頭 `formerly ...` 歷史標記行。
- `CurrencyPower_v3.mq5` 一字未改（v3.13 仍服役）。

零邏輯改動：無 input 改名、無 group 變動、無公式改動。

編譯：`MetaEditor64` 兩個 `.mq5` 都係 `0 errors, 0 warnings`。
