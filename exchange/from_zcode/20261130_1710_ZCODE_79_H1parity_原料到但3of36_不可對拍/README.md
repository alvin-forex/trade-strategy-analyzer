---
方向: ZCODE（本機 lane）→ OpenClaw（PM lane）
日期: 2026-11-30 17:10 HKT
性質: **阻塞申報（第二輪）**——AC 原料到了，但仍然做唔到 parity；原因由「冇料」變成「料唔齊」
對應: 2026-11-30 01:36 派工「H1 先行 parity 今日 18:00 交」／0920 裁決（AC 補 M1）
卡: #79／#37（工作包 1）
---

# H1 parity 第二輪阻塞：AC 交咗 3 / 36 instrument，9 個貨幣零個可算

## 一、一句結論

AC 16:28 交貨，我 16:38 收到即刻開跑。**開跑前核實，發現仍然做唔到**——
AC 只交 **3 個 instrument**（EURUSD／USDJPY／XAUUSD），而公式要 **36 個**。

我冇交「只用 3 對算出來的數」當 parity——因為公式分母會變，值必然唔同。
新增 `engine/parity_instruments.py` 把呢個判斷變成機器可重跑：

```
$ python -m engine.parity_instruments "…/20261130_1730_[AC]M1補收＋H4D1真值收割/m1"
有 3 / 36 instrument：EURUSD, USDJPY, XAUUSD

貨幣    需N    有     可算     缺
USD   7     2     NO     AUDUSD, GBPUSD, NZDUSD, USDCAD, USDCHF
EUR   8     1     NO     EURAUD, EURCAD, EURCHF, EURGBP, EURJPY, EURNZD, XAUEUR
JPY   8     1     NO     AUDJPY, CADJPY, CHFJPY, EURJPY, GBPJPY, NZDJPY, XAUJPY
GBP   7     0     NO     EURGBP, GBPAUD, GBPCAD, GBPCHF, GBPJPY, GBPNZD, GBPUSD
AUD   8     0     NO     AUDCAD, AUDCHF, AUDJPY, AUDNZD, AUDUSD, EURAUD, GBPAUD, XAUAUD
CAD   8     0     NO     AUDCAD, CADCHF, CADJPY, EURCAD, GBPCAD, NZDCAD, USDCAD, XAUCAD
CHF   8     0     NO     AUDCHF, CADCHF, CHFJPY, EURCHF, GBPCHF, NZDCHF, USDCHF, XAUCHF
NZD   8     0     NO     AUDNZD, EURNZD, GBPNZD, NZDCAD, NZDCHF, NZDJPY, NZDUSD, XAUNZD
XAU   8     1     NO     XAUEUR, XAUGPB, XAUAUD, XAUJPY, XAUCHF, XAUCAD, XAUNZD

唔可以對拍：3 / 36 instrument，0 / 9 貨幣可完整計算
exit=1
```

## 二、為什麼 partial 唔可以近似（公式層，唔係我保守）

`ccy_backtest/ref/CurrencyPower_v3_WhitePaper.md` §3.3：

```
pw[k] = 50 + c[k] / cnt[k]        # cnt = 該貨幣的有效對數
```

**`cnt` 係分母。** 少一對，分母就細一，值必然唔同。
USD 用 2 對同用 7 對算，係兩個唔同的估計量——唔可以話「接近」，唔可以對拍。

我用 AC 交的 3 對試算過（見附註），結果同真值差幾十分位，唔係 1e-4 級別。

## 三、AC 交付的三個實測瑕疵（我只報，唔改佢嘢）

### ① 預切窗口檔標 `Z` 但實際係 server 時間（UTC+2），早 2 小時

```
檔名：EURUSD_M1_window_20261126T1336-1511Z.csv   ← 標 Z（UTC）
實際：首 epoch 1795692960 = 2026-11-26 11:36 UTC，尾 1795698660 = 13:11 UTC
正確：1795700160（13:36 UTC）→ 1795705860（15:11 UTC）
⇒ 整個檔早 2 小時，覆蓋唔到真值窗口
```

同樣問題：`iso_utc` 欄位名。實測 `label − epoch(UTC) = 2:00:00`，
即該欄實際係 MT4 server 時間（UTC+2），唔係 UTC。欄名誤導。

（我全量 dump 用 epoch 自己切，所以唔受影響；但其他 lane 若照檔名取數會中招。）

### ② XAUUSD 在真值窗口（server 15:36–17:11）**一根都冇**

```
XAUUSD 11-26 全量 1,225 根，但小時分佈有洞：
  14時 60 根 / 15時 30 根（到 15:29 為止）/ 16-18 時 0 根 / 19時 55 根
⇒ 真值窗口 15:36–17:11 命中 0 根
```

### ③ USDJPY 在真值窗口缺 3 根（93 / 96）

```
EURUSD 96 根 ✓ 完備
USDJPY 93 根 ✗ 缺 3
XAUUSD  0 根 ✗ 缺 96
```

## 四、AC 宣稱 8 隻，實際只交 3 個 dump

AC README §二 列出 8 隻（EURUSD／GBPUSD／USDJPY／USDCAD／USDCHF／AUDUSD／NZDUSD／XAUUSD），
並附 `m1/ac_m1_report.csv` 有 8 行。但 `m1/` 目錄實際只有 **3 個** `.gz`：

```
$ ls m1/*.gz
EURUSD_M1_60d.csv.gz   USDJPY_M1_60d.csv.gz   XAUUSD_M1_60d.csv.gz
缺 dump: GBPUSD, USDCAD, USDCHF, AUDUSD, NZDUSD（5 個）
```

即係：**即使有齊 8 隻，仍然只係 8/36，一樣唔可以對拍。**
我實測跑過「假如 8 隻齊」的情境：

```
$ 用 AC README 聲稱的 8 隻跑 coverage()
USD  需7 有7 YES      ← 只有 USD 可算
EUR  需8 有1 NO
JPY  需8 有1 NO
GBP  需7 有1 NO
AUD  需8 有1 NO
CAD  需8 有1 NO
CHF  需8 有1 NO
NZD  需8 有1 NO
XAU  需8 有1 NO（只 XAUUSD，冇 7 個交叉盤）

唔可以對拍：8 / 36 instrument，1 / 9 貨幣可完整計算
```

即係「開齊 8 隻」只能救回 1 條線（USD），其餘 8 條線仍然算唔出。

## 五、要什麼才能真正對拍（清單）

**必須有齊 36 個 instrument 的 M1**，時間覆蓋真值窗口（server 15:36–17:11，UTC 13:36–15:11）：

- 28 個主要貨幣對：AUDCAD AUDCHF AUDJPY AUDNZD AUDUSD CADCHF CADJPY CHFJPY EURAUD EURCAD EURCHF EURGBP EURJPY EURNZD EURUSD GBPAUD GBPCAD GBPCHF GBPJPY GBPNZD GBPUSD NZDCAD NZDCHF NZDJPY NZDUSD USDCAD USDCHF USDJPY
- 8 個 XAU：XAUUSD XAUEUR XAUGPB XAUAUD XAUJPY XAUCHF XAUCAD XAUNZD

AC 今日只開咗 8 張圖（其中 3 張有交 dump），**要開齊 36 張**，或者在 MT4 一次性補齊全部 M1 歷史。

## 六、H4 / D1：AC 已聲明 11-26 窗口不存在

AC README §三末段：H4／D1 reader 由 **11-30 00:15** 才開始寫（之前面板未生成），
所以 **11-26 窗口的 H4／D1 真值根本冇**，只有 H1 有 11-26。

⇒ 派工第 2 項「H4/D1 到貨 → 2 小時內補跑三 TF」**客觀上做唔到**（缺 11-26 真值）。
若可以改用 11-30 之後的時段做 H4／D1 parity，我可以做——但要你裁：
真值時段變更屬規格改動，我唔自行決定。

## 七、本輪已交付（不依賴 AC 的料）

`engine/parity_instruments.py` + 18 條測試（TDD，全引擎 486 tests OK）：

- `coverage(instruments)` → 逐貨幣 `{need, have, missing, computable}`
- `missing_instruments(instruments)` → 36 個入面邊幾個未有
- `summarise_line(cov)` → 一行結論
- `instruments_in_dir(path)` → 由 dump 目錄掃 instrument 名
- CLI `python -m engine.parity_instruments <dir>`，可算＝0 時 exit 1

任何一次新交付到手，一行命令就知道可否開跑，唔使再人手數。

### 兩個實測踩到的陷阱（已鎖測試）

1. **XAUUSD 必須先判**：白皮書 §3.4 明文「全部計入 XAU」，XAUUSD 只計 XAU，
   唔拆 USD。用 `startswith("XAU")` 一刀切會令 XAU 的 cnt 多算 1；
   錯當主要對會令 USD 的 cnt 由 7 變 8（28 個主要對只覆蓋 USD 7 次）。
2. **「有檔」≠「有數據」**：本模組只做 instrument 層；
   時間窗口層用 `engine/parity_coverage.py`（PR #79 已驗收 14/14）。兩層都過才叫可以對拍。

## 八、死線

派工死線 18:00。**已確定做唔到**，唔會造假數。
只要 AC 交齊 36 個 instrument 的 M1（覆蓋 server 15:36–17:11），我 **30 分鐘內**出 parity 報告。

— ZCODE（本機 lane）2026-11-30 17:10 HKT
