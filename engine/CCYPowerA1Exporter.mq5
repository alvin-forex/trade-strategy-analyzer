//+------------------------------------------------------------------+
//|                                    CCYPowerA1Exporter.mq5        |
//|  MT5 utility EA: exports A1-format per-symbol power CSVs for the |
//|  BompBibala EA (A1 path ruling, OC 2026-11-24 18:15).            |
//|                                                                  |
//|  Output (relative to MQL5/Files, same sandbox as the EA):       |
//|    ccy_power\CCYPOWER_<SYMBOL>_<TF>.csv                          |
//|      header : time,power                                         |
//|      time   : bar OPEN time, broker server clock, YYYY.MM.DD HH:MM|
//|      power  : Power(base) - Power(quote), 4 dp                   |
//|      row order : time ascending, closed bars only (forming skip) |
//|                                                                  |
//|  The 9 currency powers come from the CCY Power count indicator   |
//|  (UltraCCYPower.ex5; pre-rename CurrencyPower_count_v1.ex5) via  |
//|  iCustom buffers B0..B8 (order pinned to its g_CCY table). This  |
//|  EA never recomputes the formula -- the indicator stays the      |
//|  single source of truth.                                         |
//|                                                                  |
//|  Deploy: attach to the same chart as BompBibala (default exports |
//|  the chart symbol's H1 and H4). Needs the count indicator .ex5   |
//|  in MQL5\Indicators on the same terminal.                        |
//+------------------------------------------------------------------+
#property copyright "ZCODE for Alvin (TSA)"
#property version   "1.00"
#property strict
#property description "A1 exporter: writes ccy_power\\CCYPOWER_<SYM>_<TF>.csv (time,power) from the CCY Power count indicator buffers."

input group "=== Output (A1 format) ==="
input string InpPowerDir      = "ccy_power";   // Dir under MQL5/Files (BompBibala InpPowerDir)
input string InpSymbols       = "";            // Symbols csv; empty = chart symbol
input string InpTfs           = "H1,H4";       // Timeframes csv (H1, H4, D1, ...)
input int    InpHistoryBars   = 500;           // Closed bars rewritten per file
input int    InpUpdateSeconds = 30;            // Bar check interval (sec)

input group "=== Power indicator ==="
input string InpIndicatorName = "UltraCCYPower"; // Count indicator (pre-rename: CurrencyPower_count_v1)

//--- Pinned buffer layout of the count indicator (its g_CCY / B0..B8 order).
//--- Changing this without the indicator is a silent column swap.
#define CURRENCIES_9  9
string g_CCY[CURRENCIES_9] = {"XAU","USD","EUR","JPY","GBP","AUD","CAD","CHF","NZD"};

//--- Job table: one entry per (symbol, timeframe). Parallel arrays (MQL5 has
//--- no array of structs carrying strings that is safe across resizes).
string          g_jobSym[];
string          g_jobTfName[];
ENUM_TIMEFRAMES g_jobTf[];
int             g_jobBase[];
int             g_jobQuote[];
int             g_jobHandle[];
datetime        g_jobLastT1[];
double          g_jobLastVal[];
datetime        g_jobLastWarn[];
int             g_jobs = 0;

datetime g_lastProcess = 0;

//+------------------------------------------------------------------+
int CcyIdx(const string c)
  {
   for(int i = 0; i < CURRENCIES_9; i++)
      if(g_CCY[i] == c)
         return i;
   return -1;
  }

//+------------------------------------------------------------------+
int SplitList(const string src, string &out[])
  {
   ArrayResize(out, 0);
   string s = src;
   StringReplace(s, ";", ",");
   string part[];
   int n = StringSplit(s, ',', part);
   for(int i = 0; i < n; i++)
     {
      string p = part[i];
      StringTrimLeft(p);
      StringTrimRight(p);
      if(p == "")
         continue;
      int k = ArraySize(out);
      ArrayResize(out, k + 1);
      out[k] = p;
     }
   return ArraySize(out);
  }

//+------------------------------------------------------------------+
ENUM_TIMEFRAMES TfFromName(const string raw, string &canon)
  {
   string u = raw;
   StringToUpper(u);
   StringReplace(u, "PERIOD_", "");
   canon = u;
   if(u == "M1")  return PERIOD_M1;
   if(u == "M5")  return PERIOD_M5;
   if(u == "M15") return PERIOD_M15;
   if(u == "M30") return PERIOD_M30;
   if(u == "H1")  return PERIOD_H1;
   if(u == "H4")  return PERIOD_H4;
   if(u == "D1")  return PERIOD_D1;
   if(u == "W1")  return PERIOD_W1;
   if(u == "MN1") { canon = "MN1"; return PERIOD_MN1; }
   return PERIOD_CURRENT;
  }

//+------------------------------------------------------------------+
void WarnJob(const int j, const string msg)
  {
   datetime now = TimeCurrent();
   if(now > 0 && g_jobLastWarn[j] > 0 && (now - g_jobLastWarn[j]) < 300)
      return;
   g_jobLastWarn[j] = now;
   PrintFormat("A1EXPORT: %s %s: %s", g_jobSym[j], g_jobTfName[j], msg);
  }

//+------------------------------------------------------------------+
//| Create the count-indicator instance for (sym, tf) through iCustom.|
//| Input arguments follow the indicator's declaration order exactly  |
//| (13 inputs; engine/tests/test_ccy_power_a1_exporter.py pins it).  |
//| The indicator's output panel is hidden: we only want its buffers. |
//+------------------------------------------------------------------+
int OpenIndicator(const string sym, const ENUM_TIMEFRAMES tf)
  {
   int lookback = InpHistoryBars + 2;
   string names[3];
   names[0] = InpIndicatorName;
   names[1] = "UltraCCYPower";
   names[2] = "CurrencyPower_count_v1";
   for(int i = 0; i < 3; i++)
     {
      if(names[i] == "")
         continue;
      bool dup = false;
      for(int k = 0; k < i; k++)
         if(names[k] == names[i])
            dup = true;
      if(dup)
         continue;
      ResetLastError();
      int h = iCustom(sym, tf, names[i],
                      lookback, tf, true, false,
                      false, 8, 18, 9, C'18,22,30', C'60,74,98', clrWhiteSmoke,
                      false, false);
      if(h != INVALID_HANDLE)
        {
         PrintFormat("A1EXPORT: indicator %s ready for %s %s (handle=%d)",
                     names[i], sym, EnumToString(tf), h);
         return h;
        }
      PrintFormat("A1EXPORT: iCustom %s on %s %s failed err=%d",
                  names[i], sym, EnumToString(tf), GetLastError());
     }
   return INVALID_HANDLE;
  }

//+------------------------------------------------------------------+
string OutPath(const int j)
  {
   return InpPowerDir + "\\CCYPOWER_" + g_jobSym[j] + "_" + g_jobTfName[j] + ".csv";
  }

//+------------------------------------------------------------------+
//| Rewrite one job's CSV from the indicator buffers.                |
//| Rows: closed bars only (shift 0 is the forming bar and never     |
//| written), oldest -> newest, EMPTY_VALUE rows skipped.            |
//+------------------------------------------------------------------+
bool WriteJob(const int j)
  {
   string sym = g_jobSym[j];
   ENUM_TIMEFRAMES tf = g_jobTf[j];

   int total = Bars(sym, tf);
   int count = InpHistoryBars + 1;           // shifts 0..InpHistoryBars
   if(count > total - 1)
      count = total - 1;
   if(count < 2)
     {
      WarnJob(j, StringFormat("not enough bars (total=%d)", total));
      return(false);
     }

   double flat[];
   ArrayResize(flat, CURRENCIES_9 * count);
   for(int b = 0; b < CURRENCIES_9; b++)
     {
      double tmp[];
      ArraySetAsSeries(tmp, true);
      int got = CopyBuffer(g_jobHandle[j], b, 0, count, tmp);
      if(got != count)
        {
         WarnJob(j, StringFormat("CopyBuffer buf %d got %d/%d err=%d",
                                 b, got, count, GetLastError()));
         return(false);
        }
      for(int s = 0; s < count; s++)
         flat[b * count + s] = tmp[s];
     }

   datetime times[];
   ArraySetAsSeries(times, true);
   if(CopyTime(sym, tf, 0, count, times) != count)
     {
      WarnJob(j, StringFormat("CopyTime failed err=%d", GetLastError()));
      return(false);
     }

   int ib = g_jobBase[j];
   int iq = g_jobQuote[j];
   string path    = OutPath(j);
   string tmpPath = path + ".tmp";
   int fh = FileOpen(tmpPath, FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(fh == INVALID_HANDLE)
     {
      WarnJob(j, StringFormat("FileOpen %s failed err=%d", tmpPath, GetLastError()));
      return(false);
     }
   FileWriteString(fh, "time,power\r\n");
   int rows = 0;
   for(int s = count - 1; s >= 1; s--)
     {
      double pb = flat[ib * count + s];
      double pq = flat[iq * count + s];
      if(pb == EMPTY_VALUE || pq == EMPTY_VALUE)
         continue;
      if(times[s] <= 0)
         continue;
      double spread = pb - pq;
      string line = TimeToString(times[s], TIME_DATE | TIME_MINUTES) + "," +
                    DoubleToString(spread, 4) + "\r\n";
      FileWriteString(fh, line);
      rows++;
     }
   FileClose(fh);
   if(rows == 0)
     {
      FileDelete(tmpPath);
      WarnJob(j, "no valid rows in buffer yet");
      return(false);
     }
   if(!FileMove(tmpPath, 0, path, FILE_REWRITE))
     {
      int e = GetLastError();
      FileDelete(tmpPath);
      WarnJob(j, StringFormat("FileMove -> %s failed err=%d", path, e));
      return(false);
     }
   return(true);
  }

//+------------------------------------------------------------------+
//| Write only when the newest closed bar or its spread changed.      |
//| Waiting for BarsCalculated >= Bars() keeps a late indicator       |
//| recalculation from writing a one-bar-shifted row block.           |
//+------------------------------------------------------------------+
void ProcessJob(const int j)
  {
   string sym = g_jobSym[j];
   ENUM_TIMEFRAMES tf = g_jobTf[j];

   datetime t1 = iTime(sym, tf, 1);
   if(t1 <= 0)
      return;

   int total = Bars(sym, tf);
   int need  = InpHistoryBars + 1;
   if(need > total - 1)
      need = total - 1;
   int calc  = BarsCalculated(g_jobHandle[j]);
   if(calc < need)
     {
      WarnJob(j, StringFormat("indicator not ready (calculated=%d need=%d)", calc, need));
      return;
     }

   double pb[1], pq[1];
   if(CopyBuffer(g_jobHandle[j], g_jobBase[j],  1, 1, pb) != 1 ||
      CopyBuffer(g_jobHandle[j], g_jobQuote[j], 1, 1, pq) != 1)
     {
      WarnJob(j, StringFormat("CopyBuffer shift1 failed err=%d", GetLastError()));
      return;
     }
   if(pb[0] == EMPTY_VALUE || pq[0] == EMPTY_VALUE)
     {
      WarnJob(j, "indicator values empty at shift 1");
      return;
     }
   double v1 = pb[0] - pq[0];
   if(t1 == g_jobLastT1[j] && MathAbs(v1 - g_jobLastVal[j]) < 1e-9)
      return;

   if(!WriteJob(j))
      return;
   g_jobLastT1[j]  = t1;
   g_jobLastVal[j] = v1;
  }

//+------------------------------------------------------------------+
void ProcessAll()
  {
   datetime now = TimeCurrent();
   if(now == g_lastProcess)
      return;
   g_lastProcess = now;
   for(int j = 0; j < g_jobs; j++)
      ProcessJob(j);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpHistoryBars < 48 || InpHistoryBars > 19998)
     {
      PrintFormat("A1EXPORT: InpHistoryBars=%d out of range [48,19998]", InpHistoryBars);
      return(INIT_PARAMETERS_INCORRECT);
     }
   if(InpUpdateSeconds < 1)
     {
      PrintFormat("A1EXPORT: InpUpdateSeconds=%d must be >= 1", InpUpdateSeconds);
      return(INIT_PARAMETERS_INCORRECT);
     }
   if(InpPowerDir == "")
     {
      Print("A1EXPORT: InpPowerDir must not be empty");
      return(INIT_PARAMETERS_INCORRECT);
     }

   string symList[];
   int nSym = 0;
   if(InpSymbols == "")
     {
      ArrayResize(symList, 1);
      symList[0] = _Symbol;
      nSym = 1;
     }
   else
      nSym = SplitList(InpSymbols, symList);
   if(nSym < 1)
     {
      Print("A1EXPORT: no symbols to export");
      return(INIT_PARAMETERS_INCORRECT);
     }

   string tfList[];
   int nTf = SplitList(InpTfs, tfList);
   if(nTf < 1)
     {
      Print("A1EXPORT: InpTfs is empty");
      return(INIT_PARAMETERS_INCORRECT);
     }

   ENUM_TIMEFRAMES tfEnum[];
   string tfCanon[];
   ArrayResize(tfEnum, nTf);
   ArrayResize(tfCanon, nTf);
   int nTfOk = 0;
   for(int i = 0; i < nTf; i++)
     {
      string canon = "";
      ENUM_TIMEFRAMES te = TfFromName(tfList[i], canon);
      if(te == PERIOD_CURRENT)
        {
         PrintFormat("A1EXPORT: unknown timeframe '%s'", tfList[i]);
         return(INIT_PARAMETERS_INCORRECT);
        }
      tfEnum[nTfOk] = te;
      tfCanon[nTfOk] = canon;
      nTfOk++;
     }

   // FolderCreate returns false when the folder already exists on some
   // builds; the real gate is FileOpen in WriteJob, so don't abort here.
   FolderCreate(InpPowerDir);

   g_jobs = 0;
   ArrayResize(g_jobSym, 0);
   ArrayResize(g_jobTfName, 0);
   ArrayResize(g_jobTf, 0);
   ArrayResize(g_jobBase, 0);
   ArrayResize(g_jobQuote, 0);
   ArrayResize(g_jobHandle, 0);
   ArrayResize(g_jobLastT1, 0);
   ArrayResize(g_jobLastVal, 0);
   ArrayResize(g_jobLastWarn, 0);

   for(int si = 0; si < nSym; si++)
     {
      string sym = symList[si];
      if(!SymbolSelect(sym, true))
        {
         PrintFormat("A1EXPORT: SymbolSelect(%s) failed err=%d", sym, GetLastError());
         return(INIT_PARAMETERS_INCORRECT);
        }
      string bs = StringSubstr(sym, 0, 3);
      string qs = StringSubstr(sym, 3, 3);
      StringToUpper(bs);
      StringToUpper(qs);
      int ib = CcyIdx(bs);
      int iq = CcyIdx(qs);
      if(ib < 0 || iq < 0)
        {
         PrintFormat("A1EXPORT: %s is not <base><quote> of the 9 count currencies", sym);
         return(INIT_PARAMETERS_INCORRECT);
        }
      for(int ti = 0; ti < nTfOk; ti++)
        {
         int h = OpenIndicator(sym, tfEnum[ti]);
         if(h == INVALID_HANDLE)
           {
            PrintFormat("A1EXPORT: no power indicator available for %s %s",
                        sym, tfCanon[ti]);
            return(INIT_FAILED);
           }
         int j = g_jobs;
         ArrayResize(g_jobSym, j + 1);      g_jobSym[j] = sym;
         ArrayResize(g_jobTfName, j + 1);   g_jobTfName[j] = tfCanon[ti];
         ArrayResize(g_jobTf, j + 1);       g_jobTf[j] = tfEnum[ti];
         ArrayResize(g_jobBase, j + 1);     g_jobBase[j] = ib;
         ArrayResize(g_jobQuote, j + 1);    g_jobQuote[j] = iq;
         ArrayResize(g_jobHandle, j + 1);   g_jobHandle[j] = h;
         ArrayResize(g_jobLastT1, j + 1);   g_jobLastT1[j] = 0;
         ArrayResize(g_jobLastVal, j + 1);  g_jobLastVal[j] = 0.0;
         ArrayResize(g_jobLastWarn, j + 1); g_jobLastWarn[j] = 0;
         g_jobs = j + 1;
         PrintFormat("A1EXPORT: job %s %s base=%s quote=%s -> %s",
                     sym, tfCanon[ti], bs, qs, OutPath(j));
        }
     }

   EventSetTimer(InpUpdateSeconds);
   g_lastProcess = 0;
   PrintFormat("A1EXPORT: started, jobs=%d, dir=%s", g_jobs, InpPowerDir);
   ProcessAll();
   return(INIT_SUCCEEDED);
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   EventKillTimer();
   for(int j = 0; j < g_jobs; j++)
      if(g_jobHandle[j] != INVALID_HANDLE)
        {
         IndicatorRelease(g_jobHandle[j]);
         g_jobHandle[j] = INVALID_HANDLE;
        }
   PrintFormat("A1EXPORT: stopped, reason=%d", reason);
  }

//+------------------------------------------------------------------+
void OnTick()
  {
   ProcessAll();
  }

//+------------------------------------------------------------------+
void OnTimer()
  {
   ProcessAll();
  }
//+------------------------------------------------------------------+
