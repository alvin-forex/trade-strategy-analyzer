//+------------------------------------------------------------------+
//|  UltraMartingaleScanner.mq5                                      |
//|  Name: UltraMartingaleScanner (owner naming 2026-12-15);         |
//|  formerly MartingaleScanner_OrigClone; history stays as v1.00.   |
//|  MT5 clone of the MT4 panel "Martingale Scanner v1.00".          |
//|                                                                  |
//|  Clean-room: the original is a protected .ex4 and none of its    |
//|  code was seen.  The wave engine is the reference model in       |
//|  engine/scanner_orig.py, which reproduces every number of two    |
//|  original Scan Summary screenshots (EURUSD H1 2026-11-18: 26/26  |
//|  cells).  See README.md next to this file.                       |
//|                                                                  |
//|  The Live tab is a documented approximation: the original's      |
//|  batch rules are not published (assumptions A1-A5 in the README).|
//|                                                                  |
//|  Object prefix: "UMS_".  Buffer 0 = price of the merged pivots   |
//|  (0 elsewhere), not drawn, readable through iCustom/CopyBuffer.  |
//+------------------------------------------------------------------+
#property copyright "ZCODE for Alvin"
#property link      ""
#property version   "1.00"
#property strict
#property indicator_chart_window
#property indicator_buffers 1
#property indicator_plots   1

#property indicator_type1   DRAW_NONE
#property indicator_label1  "Merged pivot"

//--- Analysis Time Range, same order as the original's input
enum ENUM_ANALYSIS_RANGE
  {
   ANALYSIS_ALL_BARS   = 0,   // All Bars
   ANALYSIS_PAST_BARS  = 1,   // Past X Bars
   ANALYSIS_DATE_RANGE = 2    // Date Range
  };

//--- inputs: names, order and defaults follow the original's .set file
input group "===== ZigZag Setting ====="
input int                   InpDepth                         = 12; // Depth
input int                   InpDeviation                     = 5; // Deviation
input int                   InpBackstep                      = 3; // Backstep
input group "===== Analytical Setting ====="
input int                   InpNormalOccurrenceFrequency     = 80; // Normal Occurrence Frequency (%)
input int                   InpMediumOccurrenceFrequency     = 15; // Medium Occurrence Frequency (%)
input int                   InpCrazyOccurrenceFrequency      = 5; // Crazy Occurrence Frequency (%)
input double                InpMergePercentage               = 35.0; // Merge Percentage (%)
input group "===== Report Setting ====="
input ENUM_ANALYSIS_RANGE   InpAnalysisTimeRange             = ANALYSIS_PAST_BARS; // Analysis Time Range
input int                   InpPastBars                      = 1024; // Past X Bars
input datetime              InpCustomStartDate               = D'2012.01.02'; // Custom Start Date
input datetime              InpCustomEndDate                 = D'2035.01.01'; // Custom End Date (bar open time, exclusive)
input group "===== Display Setting ====="
input color                 InpNormalZigZagColor             = C'255,20,147'; // Zigzag Color Normal
input color                 InpMediumZigZagColor             = C'0,128,0'; // Zigzag Color Medium
input color                 InpCrazyZigZagColor              = C'0,0,255'; // Zigzag Color Crazy
input color                 InpBacktestGeneralTextColor      = C'255,0,0'; // Backtest Color General
input color                 InpBacktestBuyOrderTextColor     = C'0,0,255'; // Backtest Color Buy Order
input color                 InpBacktestSellOrderTextColor    = C'255,0,0'; // Backtest Color Sell Order
input color                 InpBacktestTakeProfitTextColor   = C'0,128,0'; // Backtest Color Take Profit
input color                 InpBacktestStopLossTextColor     = C'255,0,255'; // Backtest Color Stop Loss
input color                 InpBacktestBreakevenTextColor    = C'255,165,0'; // Backtest Color Breakeven
input bool                  InpShowText                      = false; // Show Text
input group "===== Scan Summary Settings (Live backtest model) ====="
input double                InpInitLotSize                   = 0.10; // Init Lot Size (Lot)
input double                InpLotSizeMultiplier             = 1.200; // Lot Size Multiplier Per Level
input double                InpPipStepPerLevel               = 50.0; // Pip Step Per Level (Pip)
input double                InpCommissionPerLot              = 7.00; // Commission ($USD Per Lot)
input bool                  InpUseTargetSLPip                = false; // Use Target S.L. (-pip)
input double                InpTargetSLPip                   = 128.00; // Target S.L. (-pip)
input bool                  InpUseTargetSLUsd                = false; // Use Target S.L. (-$)
input double                InpTargetSLUsd                   = 128.00; // Target S.L. (-$)
input bool                  InpUseTargetSTPUsd               = false; // Use Target S.T.P. (+$)
input double                InpTargetSTPUsd                  = 128.00; // Target S.T.P. (+$)
input bool                  InpUseTargetTPPer001             = false; // Use Target T.P. (+$ per 0.01 lot)
input double                InpTargetTPPer001                = 128.00; // Target T.P. (+$ per 0.01 lot)
input bool                  InpManualLevels                  = false; // Manual level table
input string              InpManualLevelTable            = "0.10,50;0.12,50;0.14,50"; // Manual: lot,pip step;lot,pip step;...
input group "===== Panel ====="
input int                   InpPanelX                        = 10; // Panel X offset (px)
input int                   InpPanelY                        = 20; // Panel Y offset (px)
input int                   InpPanelFontSize                 = 9; // Panel font size
input int                   InpZigZagWidth                   = 3; // Zigzag line width
input color                 InpTextUpColor                   = C'0,128,0'; // Wave label color (up wave)
input color                 InpTextDownColor                 = C'255,0,0'; // Wave label color (down wave)
input bool                  InpRecalcEveryTick               = true; // Recalculate on every tick
input bool                  InpLogSummary                    = true; // Print the Scan Summary to the Experts journal (first run + new bar)

#define PFX              "UMS_"
#define TAB_LIVE         0
#define TAB_SUMMARY      1
#define TAB_COLOR        2
#define TAB_SETTINGS     3

#define TIER_NORMAL      0
#define TIER_MEDIUM      1
#define TIER_CRAZY       2

//--- analysis result
struct SPivot
  {
   int               bar;
   datetime          t;
   double            price;
   int               dir;            // +1 = high pivot, -1 = low pivot
  };

struct SWave
  {
   int               s;              // start bar
   int               e;              // end bar
   int               bars;
   int               dir;            // +1 = up wave, -1 = down wave
   int               tier;
   double            amp;            // amplitude in pips
  };

struct STierStat
  {
   int               count;
   int               total_bars;
   double            total_pips;
   double            avg_bars;
   double            avg_pips;
   int               long_bars;
   double            long_pips;
   int               short_bars;
   double            short_pips;
   double            max_amp;
  };

//--- Live backtest
struct SOrder
  {
   int               batch;
   int               dir;
   double            lots;
   double            price;
   datetime          t;
  };

struct SBatch
  {
   int               dir;
   int               result;         // 0 = take profit / wave end, 1 = stop loss, 2 = still open
   datetime          t_open;
   datetime          t_close;
   double            profit;
   int               n_orders;
   double            lots;
   double            be;             // breakeven price of the basket
   double            exit_price;     // close price of the basket
  };

struct SBePoint
  {
   int               batch;
   datetime          t;
   double            be;
  };

//--- globals
double      g_BufPivot[];
string      g_Pfx          = PFX;
int         g_Tab          = TAB_SUMMARY;
bool        g_Show[3];
bool        g_ShowText     = false;
bool        g_Overlay      = false;
bool        g_PerTick      = true;
bool        g_Trend        = false;
double      g_PipSize      = 0.0;
double      g_PipValue     = 0.0;      // account-currency value of 1 pip for 1.00 lot
string      g_Sig          = "";
ulong       g_WaveHash     = 0;
datetime    g_LastLogBar   = 0;

SPivot      g_Raw[];
SPivot      g_Mrg[];
SWave       g_Wave[];
int         g_Sort[];                 // wave indices, ascending amplitude (stable)
int         g_nRaw      = 0;
int         g_nMrg      = 0;
int         g_nWave     = 0;
STierStat   g_Stat[3];
int         g_C0        = 0;
int         g_C1        = 0;
int         g_Edge[4];
int         g_WinStart  = 0;
int         g_WinEnd    = -1;
string      g_Note      = "";

SOrder      g_Ord[];
SBePoint    g_Be[];
SBatch     g_Bat[];
int         g_nOrd      = 0;
int         g_nBe       = 0;
int         g_nBat      = 0;
int         g_nSl       = 0;
int         g_nTp       = 0;
double      g_SlLoss    = 0.0;
double      g_TpGain    = 0.0;
double      g_Mdd       = 0.0;
datetime    g_MddT      = 0;
double      g_MddPrice  = 0.0;
datetime    g_BtFrom    = 0;
datetime    g_BtTo      = 0;

int         g_MlN       = 0;
double      g_MlLot[];
double      g_MlStep[];

int         g_nLine     = 0;
string      g_Line[];
color       g_LineClr[];
int         g_RenderedTab = -1;          // tab whose controls are currently on the chart
int         g_nLineDrawn = 0;            // number of text-row objects in use

//--- copies of the chart series, so the panel can redraw on a click
int         g_N         = 0;
datetime    g_T[];
double      g_O[];
double      g_H[];
double      g_L[];
double      g_C[];

//+------------------------------------------------------------------+
//| Pip size: 10 points on 3/5-digit symbols, 1 point otherwise      |
//+------------------------------------------------------------------+
double PipSize()
  {
   int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   double point = SymbolInfoDouble(_Symbol, SYMBOL_POINT);
   if(digits == 3 || digits == 5)
      return point * 10.0;
   return point;
  }

//+------------------------------------------------------------------+
//| Half-up rounding on the shortest decimal text of x.  Identical    |
//| construction to half_up() in engine/scanner_orig.py, so the two   |
//| cannot disagree.  Only the first dropped digit matters:           |
//| 5 or more goes up.  scale = 1 (integer) or 10 (one decimal).      |
//+------------------------------------------------------------------+
double HuRoundScaled(const double x, const int scale)
  {
   bool neg = (x < 0.0);
   double a = neg ? -x : x;
   if(a > 1.0e15)
      return x;

   // shortest text with at most 17 decimal places that reads back to the
   // same double
   string s = DoubleToString(a, 17);
   for(int p = 0; p <= 17; p++)
     {
      s = DoubleToString(a, p);
      if(StringToDouble(s) == a)
         break;
     }
   int dot = StringFind(s, ".");
   string ip = (dot >= 0) ? StringSubstr(s, 0, dot) : s;
   string fr = (dot >= 0) ? StringSubstr(s, dot + 1) : "";
   int keep = (scale == 10) ? 1 : 0;
   while(StringLen(fr) < keep)
      fr += "0";                                   // exact up to the kept digits
   long r = StringToInteger(ip);
   for(int i = 0; i < keep; i++)
      r = r * 10 + (long)(fr[i] - '0');
   if(StringLen(fr) > keep && fr[keep] >= '5')
      r += 1;                                      // half-up
   double out = (double)r / (double)scale;
   return neg ? -out : out;
  }

double HuRound1(const double x)
  {
   return HuRoundScaled(x, 10);
  }

int HuRound0(const double x)
  {
   return (int)HuRoundScaled(x, 1);
  }

string PipText(const double pips)
  {
   return DoubleToString(HuRound1(pips), 1);
  }

string MergePctText()
  {
   if(MathAbs(InpMergePercentage - MathRound(InpMergePercentage)) < 1e-9)
      return IntegerToString((int)MathRound(InpMergePercentage));
   return DoubleToString(InpMergePercentage, 1);
  }

string PeriodText()
  {
   return StringSubstr(EnumToString(_Period), 7);
  }

string Stamp(const datetime t)
  {
   return TimeToString(t, TIME_DATE | TIME_MINUTES);
  }

color TierColor(const int tier)
  {
   if(tier == TIER_NORMAL)
      return InpNormalZigZagColor;
   if(tier == TIER_MEDIUM)
      return InpMediumZigZagColor;
   return InpCrazyZigZagColor;
  }

double PipValuePerLot()
  {
   double tick_value = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double tick_size  = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tick_size <= 0.0)
      return 0.0;
   return tick_value * g_PipSize / tick_size;
  }

//+------------------------------------------------------------------+
//| MetaQuotes ZigZag (Depth / Deviation / Backstep), computed on    |
//| the window [ws .. we] only.  Literal port of engine/zigzag.py.   |
//+------------------------------------------------------------------+
int ZigzagRaw(const datetime &time[], const double &high[], const double &low[],
              const int ws, const int we, const int depth, const int dev_pts,
              const int backstep, const double point, SPivot &pivots[])
  {
   ArrayResize(pivots, 0);
   int n = we - ws + 1;
   if(backstep >= depth || n < depth + 1)
      return 0;

   double low_map[], high_map[], zz[];
   ArrayResize(low_map, n);
   ArrayResize(high_map, n);
   ArrayResize(zz, n);
   ArrayInitialize(low_map, 0.0);
   ArrayInitialize(high_map, 0.0);
   ArrayInitialize(zz, 0.0);

   double dev = dev_pts * point;
   double lastlow = 0.0;
   double lasthigh = 0.0;
   int limit = n - depth;

   // pass 1+2: raw extrema, oldest -> newest (buffers indexed by shift)
   for(int i = limit; i >= 0; i--)
     {
      int bi = ws + n - 1 - i;
      double extremum = low[bi];
      for(int k = 1; k < depth; k++)
        {
         if(low[bi - k] < extremum)
            extremum = low[bi - k];
        }
      if(extremum == lastlow)
         extremum = 0.0;
      else
        {
         lastlow = extremum;
         if(low[bi] - extremum > dev)
            extremum = 0.0;
         else
           {
            for(int back = 1; back <= backstep; back++)
              {
               int pos = i + back;
               if(pos < n && low_map[pos] != 0.0 && low_map[pos] > extremum)
                  low_map[pos] = 0.0;
              }
           }
        }
      if(low[bi] == extremum)
         low_map[i] = extremum;
      else
         low_map[i] = 0.0;

      extremum = high[bi];
      for(int k = 1; k < depth; k++)
        {
         if(high[bi - k] > extremum)
            extremum = high[bi - k];
        }
      if(extremum == lasthigh)
         extremum = 0.0;
      else
        {
         lasthigh = extremum;
         if(extremum - high[bi] > dev)
            extremum = 0.0;
         else
           {
            for(int back = 1; back <= backstep; back++)
              {
               int pos = i + back;
               if(pos < n && high_map[pos] != 0.0 && high_map[pos] < extremum)
                  high_map[pos] = 0.0;
              }
           }
        }
      if(high[bi] == extremum)
         high_map[i] = extremum;
      else
         high_map[i] = 0.0;
     }

   // pass 3: thin to an alternating high/low chain (oldest -> newest)
   int whatlookfor = 0;        // 0 = none yet, 1 = last was a low, -1 = last was a high
   lastlow = 0.0;
   lasthigh = 0.0;
   int lastlowpos = 0;
   int lasthighpos = 0;
   for(int i = limit; i >= 0; i--)
     {
      int bi = ws + n - 1 - i;
      if(whatlookfor == 0)
        {
         if(lastlow == 0.0 && lasthigh == 0.0)
           {
            if(high_map[i] != 0.0)
              {
               lasthigh = high[bi];
               lasthighpos = i;
               whatlookfor = -1;
               zz[i] = lasthigh;
              }
            if(low_map[i] != 0.0)
              {
               lastlow = low[bi];
               lastlowpos = i;
               whatlookfor = 1;
               zz[i] = lastlow;
              }
           }
        }
      else if(whatlookfor == 1)      // last pivot was a low, seek a high
        {
         if(low_map[i] != 0.0 && low_map[i] < lastlow && high_map[i] == 0.0)
           {
            zz[lastlowpos] = 0.0;
            lastlowpos = i;
            lastlow = low_map[i];
            zz[i] = lastlow;
           }
         if(high_map[i] != 0.0 && low_map[i] == 0.0)
           {
            lasthigh = high_map[i];
            lasthighpos = i;
            zz[i] = lasthigh;
            whatlookfor = -1;
           }
        }
      else                            // last pivot was a high, seek a low
        {
         if(high_map[i] != 0.0 && high_map[i] > lasthigh && low_map[i] == 0.0)
           {
            zz[lasthighpos] = 0.0;
            lasthighpos = i;
            lasthigh = high_map[i];
            zz[i] = lasthigh;
           }
         if(low_map[i] != 0.0 && high_map[i] == 0.0)
           {
            lastlow = low_map[i];
            lastlowpos = i;
            zz[i] = lastlow;
            whatlookfor = 1;
           }
        }
     }

   // emit oldest -> newest
   int count = 0;
   for(int i = limit; i >= 0; i--)
     {
      if(zz[i] == 0.0)
         continue;
      int bi = ws + n - 1 - i;
      int dir = 1;
      if(low_map[i] != 0.0 && low_map[i] == zz[i])
         dir = -1;
      if(count > 0 && pivots[count - 1].dir == dir)
        {
         // alternation is enforced by pass 3; guard defensively
         if((dir == 1 && zz[i] <= pivots[count - 1].price) ||
            (dir == -1 && zz[i] >= pivots[count - 1].price))
            continue;
        }
      ArrayResize(pivots, count + 1);
      pivots[count].bar = bi;
      pivots[count].t = time[bi];
      pivots[count].price = zz[i];
      pivots[count].dir = dir;
      count++;
     }
   return count;
  }

//+------------------------------------------------------------------+
//| Merge Percentage = extreme-aware continuation (engine/merge.py   |
//| merge_pivots_cont).  "cur" is the running extreme of the leg     |
//| started at the last confirmed pivot "last":                       |
//|   retrace >= pct * leg  -> cur confirmed, p starts the next leg   |
//|   retrace <  pct * leg  -> leg goes on: the next same-type pivot  |
//|                            replaces cur when it is further out,  |
//|                            otherwise the pair is skipped         |
//+------------------------------------------------------------------+
int MergeCont(const SPivot &src[], const int nsrc, const double pct, SPivot &out[])
  {
   ArrayResize(out, 0);
   if(nsrc == 0)
      return 0;
   if(nsrc < 3 || pct <= 0.0)
     {
      ArrayResize(out, nsrc);
      for(int i = 0; i < nsrc; i++)
         out[i] = src[i];
      return nsrc;
     }

   double ratio = pct / 100.0;
   int keep[];
   ArrayResize(keep, 1);
   keep[0] = 0;
   int nk = 1;
   int last = 0;
   int cur = 1;
   int i = 2;
   while(i < nsrc)
     {
      double leg = MathAbs(src[cur].price - src[last].price);
      double r = MathAbs(src[i].price - src[cur].price);
      if(leg > 0.0 && r < ratio * leg)
        {
         if(i + 1 < nsrc)
           {
            bool further = false;
            if(src[cur].dir == 1)
               further = (src[i + 1].price > src[cur].price);
            else
               further = (src[i + 1].price < src[cur].price);
            if(further)
               cur = i + 1;
            i += 2;
           }
         else
           {
            ArrayResize(keep, nk + 1);
            keep[nk++] = cur;
            cur = i;
            i += 1;
           }
        }
      else
        {
         ArrayResize(keep, nk + 1);
         keep[nk++] = cur;
         last = cur;
         cur = i;
         i += 1;
        }
     }
   ArrayResize(keep, nk + 1);
   keep[nk++] = cur;

   ArrayResize(out, nk);
   for(int m = 0; m < nk; m++)
      out[m] = src[keep[m]];
   return nk;
  }

//+------------------------------------------------------------------+
//| Analysis window (original semantics: Past X Bars includes the    |
//| forming bar; Date Range = start <= bar time < end)                |
//+------------------------------------------------------------------+
void FindWindow(const datetime &time[], const int rates_total)
  {
   g_WinStart = 0;
   g_WinEnd = rates_total - 1;
   g_Note = "";
   if(InpAnalysisTimeRange == ANALYSIS_PAST_BARS)
     {
      int n = MathMax(InpPastBars, 1);
      g_WinStart = MathMax(0, rates_total - n);
     }
   else if(InpAnalysisTimeRange == ANALYSIS_DATE_RANGE)
     {
      int first = -1;
      int last = -1;
      for(int i = 0; i < rates_total; i++)
        {
         if(time[i] < InpCustomStartDate)
            continue;
         if(first < 0)
            first = i;
         if(time[i] < InpCustomEndDate)
            last = i;
        }
      if(first < 0 || last < first)
        {
         g_WinStart = 0;
         g_WinEnd = -1;
         g_Note = "Date Range: no bars between Custom Start Date and Custom End Date";
         return;
        }
      g_WinStart = first;
      g_WinEnd = last;
     }
  }

//+------------------------------------------------------------------+
//| Waves, tiers and the Scan Summary statistics                     |
//+------------------------------------------------------------------+
void ComputeScan(const datetime &time[], const double &high[], const double &low[],
                 const int rates_total)
  {
   ArrayResize(g_Raw, 0);
   ArrayResize(g_Mrg, 0);
   ArrayResize(g_Wave, 0);
   ArrayResize(g_Sort, 0);
   g_nRaw = 0;
   g_nMrg = 0;
   g_nWave = 0;
   g_C0 = 0;
   g_C1 = 0;
   ArrayInitialize(g_Edge, 0);
   for(int t = 0; t < 3; t++)
      ZeroMemory(g_Stat[t]);

   FindWindow(time, rates_total);
   if(g_WinEnd - g_WinStart + 1 < InpDepth + 1)
     {
      if(g_Note == "")
         g_Note = "Not enough bars in the analysis range";
      return;
     }

   g_nRaw = ZigzagRaw(time, high, low, g_WinStart, g_WinEnd, InpDepth, InpDeviation,
                      InpBackstep, _Point, g_Raw);
   g_nMrg = MergeCont(g_Raw, g_nRaw, InpMergePercentage, g_Mrg);

   g_nWave = g_nMrg - 1;
   if(g_nWave < 1)
     {
      g_Note = "No wave found in the analysis range";
      return;
     }
   ArrayResize(g_Wave, g_nWave);
   ArrayResize(g_Sort, g_nWave);
   for(int i = 0; i < g_nWave; i++)
     {
      g_Wave[i].s = g_Mrg[i].bar;
      g_Wave[i].e = g_Mrg[i + 1].bar;
      g_Wave[i].bars = g_Mrg[i + 1].bar - g_Mrg[i].bar;
      g_Wave[i].amp = MathAbs(g_Mrg[i + 1].price - g_Mrg[i].price) / g_PipSize;
      g_Wave[i].dir = (g_Mrg[i + 1].price > g_Mrg[i].price) ? 1 : -1;
      g_Wave[i].tier = TIER_NORMAL;
      g_Sort[i] = i;
     }

   // stable insertion sort by amplitude (ties keep chronological order)
   for(int i = 1; i < g_nWave; i++)
     {
      int v = g_Sort[i];
      int j = i - 1;
      while(j >= 0 && g_Wave[g_Sort[j]].amp > g_Wave[v].amp)
        {
         g_Sort[j + 1] = g_Sort[j];
         j--;
        }
      g_Sort[j + 1] = v;
     }

   // tiers by COUNT of segments, half-up on the Normal / Medium shares
   int n = g_nWave;
   int tot = InpNormalOccurrenceFrequency + InpMediumOccurrenceFrequency + InpCrazyOccurrenceFrequency;
   if(tot > 0)
     {
      g_C0 = HuRound0((double)(n * InpNormalOccurrenceFrequency) / (double)tot);
      g_C1 = HuRound0((double)(n * InpMediumOccurrenceFrequency) / (double)tot);
     }
   if(n >= 3)
     {
      if(g_C0 < 1)
         g_C0 = 1;
      if(g_C1 < 1)
         g_C1 = 1;
      if(n - g_C0 - g_C1 < 1)
        {
         if(g_C0 > n - 2)
            g_C0 = n - 2;
         if(g_C1 > n - g_C0 - 1)
            g_C1 = n - g_C0 - 1;
        }
     }
   for(int rank = 0; rank < n; rank++)
     {
      int tier = TIER_NORMAL;
      if(rank >= g_C0 + g_C1)
         tier = TIER_CRAZY;
      else if(rank >= g_C0)
         tier = TIER_MEDIUM;
      g_Wave[g_Sort[rank]].tier = tier;
     }

   // per-tier statistics: Longest / Shortest chosen by BARS, ties -> the later wave
   for(int i = 0; i < n; i++)
     {
      int t = g_Wave[i].tier;
      int c = g_Stat[t].count;
      g_Stat[t].total_bars += g_Wave[i].bars;
      g_Stat[t].total_pips += g_Wave[i].amp;
      if(c == 0 || g_Wave[i].bars >= g_Stat[t].long_bars)
        {
         g_Stat[t].long_bars = g_Wave[i].bars;
         g_Stat[t].long_pips = g_Wave[i].amp;
        }
      if(c == 0 || g_Wave[i].bars <= g_Stat[t].short_bars)
        {
         g_Stat[t].short_bars = g_Wave[i].bars;
         g_Stat[t].short_pips = g_Wave[i].amp;
        }
      if(c == 0 || g_Wave[i].amp > g_Stat[t].max_amp)
         g_Stat[t].max_amp = g_Wave[i].amp;
      g_Stat[t].count = c + 1;
     }
   for(int t = 0; t < 3; t++)
     {
      if(g_Stat[t].count == 0)
         continue;
      g_Stat[t].avg_bars = HuRound1((double)g_Stat[t].total_bars / (double)g_Stat[t].count);
      g_Stat[t].avg_pips = HuRound1(g_Stat[t].total_pips / (double)g_Stat[t].count);
      g_Stat[t].total_pips = HuRound1(g_Stat[t].total_pips);
      g_Stat[t].long_pips = HuRound1(g_Stat[t].long_pips);
      g_Stat[t].short_pips = HuRound1(g_Stat[t].short_pips);
     }

   // range edges: Normal low = min RAW leg, Normal high = first Medium wave,
   // Medium high = largest Medium, Crazy high = largest wave (integers, truncated)
   double min_raw = 0.0;
   if(g_nRaw >= 2)
     {
      min_raw = MathAbs(g_Raw[1].price - g_Raw[0].price) / g_PipSize;
      for(int i = 1; i < g_nRaw - 1; i++)
        {
         double a = MathAbs(g_Raw[i + 1].price - g_Raw[i].price) / g_PipSize;
         if(a < min_raw)
            min_raw = a;
        }
     }
   g_Edge[0] = (int)min_raw;
   g_Edge[1] = (g_C0 < n) ? (int)g_Wave[g_Sort[g_C0]].amp : 0;
   g_Edge[2] = g_Edge[1];
   if(g_Stat[TIER_MEDIUM].count > 0)      // same test as the reference: Medium has a member
      g_Edge[2] = HuRound0(g_Stat[TIER_MEDIUM].max_amp);
   g_Edge[3] = HuRound0(g_Wave[g_Sort[n - 1]].amp);
  }

//+------------------------------------------------------------------+
//| Live backtest model (assumptions A1-A5, see README)              |
//+------------------------------------------------------------------+
void ParseManualTable()
  {
   ArrayResize(g_MlLot, 0);
   ArrayResize(g_MlStep, 0);
   g_MlN = 0;
   string rows[];
   int nr = StringSplit(InpManualLevelTable, StringGetCharacter(";", 0), rows);
   for(int i = 0; i < nr; i++)
     {
      string cols[];
      if(StringSplit(rows[i], StringGetCharacter(",", 0), cols) != 2)
         continue;
      double lot = StringToDouble(cols[0]);
      double step = StringToDouble(cols[1]);
      if(lot <= 0.0 || step <= 0.0)
         continue;
      ArrayResize(g_MlLot, g_MlN + 1);
      ArrayResize(g_MlStep, g_MlN + 1);
      g_MlLot[g_MlN] = lot;
      g_MlStep[g_MlN] = step;
      g_MlN++;
     }
  }

double NormalizeLot(double lot)
  {
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   if(step <= 0.0)
      step = 0.01;
   double out = MathFloor(lot / step + 0.5 + 1e-9) * step;
   double vmin = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   if(vmin > 0.0 && out < vmin)
      out = vmin;
   return out;
  }

double LotAt(const int level)
  {
   if(InpManualLevels && level < g_MlN)
      return NormalizeLot(g_MlLot[level]);
   return NormalizeLot(InpInitLotSize * MathPow(InpLotSizeMultiplier, level));
  }

double StepAt(const int level)      // distance in pips between level-1 and level
  {
   if(InpManualLevels && level >= 1 && level < g_MlN)
      return g_MlStep[level];
   return InpPipStepPerLevel;
  }

double Floating(const SOrder &ord[], const int n, const double price)
  {
   double f = 0.0;
   for(int i = 0; i < n; i++)
      f += ord[i].dir * (price - ord[i].price) / g_PipSize * g_PipValue * ord[i].lots
           - InpCommissionPerLot * ord[i].lots;
   return f;
  }

// 0 = none, 1 = stop loss, 2 = take profit
int CheckTargets(const SOrder &ord[], const int n, const double price, const double floating)
  {
   double lots = 0.0;
   double wsum = 0.0;
   for(int i = 0; i < n; i++)
     {
      lots += ord[i].lots;
      wsum += ord[i].lots * ord[i].price;
     }
   if(lots <= 0.0)
      return 0;
   double avg = wsum / lots;
   int dir = ord[0].dir;
   bool sl = false;
   bool tp = false;
   if(InpUseTargetSLPip)
      sl = (dir * (avg - price) / g_PipSize >= InpTargetSLPip);
   if(InpUseTargetSLUsd)
      sl = (sl || floating <= -MathAbs(InpTargetSLUsd));
   if(InpUseTargetSTPUsd)
      tp = (floating >= MathAbs(InpTargetSTPUsd));
   if(InpUseTargetTPPer001)
      tp = (tp || floating >= MathAbs(InpTargetTPPer001) * (lots / 0.01));
   if(sl)
      return 1;
   if(tp)
      return 2;
   return 0;
  }

double Breakeven(const SOrder &ord[], const int n)
  {
   double lots = 0.0;
   double wsum = 0.0;
   for(int i = 0; i < n; i++)
     {
      lots += ord[i].lots;
      wsum += ord[i].lots * ord[i].price;
     }
   if(lots <= 0.0 || g_PipValue <= 0.0)
      return 0.0;
   int dir = ord[0].dir;
   return wsum / lots + dir * InpCommissionPerLot * g_PipSize / g_PipValue;
  }

void PushOrder(const int batch, const int dir, const double lots, const double price, const datetime t)
  {
   ArrayResize(g_Ord, g_nOrd + 1);
   g_Ord[g_nOrd].batch = batch;
   g_Ord[g_nOrd].dir = dir;
   g_Ord[g_nOrd].lots = lots;
   g_Ord[g_nOrd].price = price;
   g_Ord[g_nOrd].t = t;
   g_nOrd++;
  }

void PushBe(const int batch, const datetime t, const double be)
  {
   ArrayResize(g_Be, g_nBe + 1);
   g_Be[g_nBe].batch = batch;
   g_Be[g_nBe].t = t;
   g_Be[g_nBe].be = be;
   g_nBe++;
  }

void RunBacktest()
  {
   ArrayResize(g_Ord, 0);
   ArrayResize(g_Be, 0);
   ArrayResize(g_Bat, 0);
   g_nOrd = 0;
   g_nBe = 0;
   g_nBat = 0;
   g_nSl = 0;
   g_nTp = 0;
   g_SlLoss = 0.0;
   g_TpGain = 0.0;
   g_Mdd = 0.0;
   g_MddT = 0;
   g_MddPrice = 0.0;
   g_BtFrom = 0;
   g_BtTo = 0;
   if(!g_Overlay || g_nWave < 1 || g_WinEnd < g_WinStart || g_PipValue <= 0.0)
      return;

   ParseManualTable();
   bool any_target = (InpUseTargetSLPip || InpUseTargetSLUsd || InpUseTargetSTPUsd || InpUseTargetTPPer001);

   int k = 0;
   while(k + 1 < g_nMrg)
     {
      int b = g_Mrg[k].bar;
      if(b < g_WinStart)
        {
         k++;
         continue;
        }
      // A1: a batch opens at every confirmed pivot, at the open of the pivot bar
      int dir = g_Trend ? g_Mrg[k].dir : -g_Mrg[k].dir;
      int wave_end = g_Mrg[k + 1].bar;

      SOrder ord[];
      ArrayResize(ord, 1);
      int no = 1;
      ord[0].batch = g_nBat;
      ord[0].dir = dir;
      ord[0].lots = LotAt(0);
      ord[0].price = g_O[b];
      ord[0].t = g_T[b];
      PushBe(g_nBat, g_T[b], Breakeven(ord, 1));

      int level = 1;
      double next_add = g_O[b] - dir * StepAt(1) * g_PipSize;
      int exit_bar = -1;
      int result = 2;
      double exit_price = 0.0;
      double dd = 0.0;
      datetime ddt = g_T[b];
      double dd_price = g_O[b];

      for(int j = b; j <= g_WinEnd && exit_bar < 0; j++)
        {
         double adverse = (dir > 0) ? g_L[j] : g_H[j];
         double fav     = (dir > 0) ? g_H[j] : g_L[j];
         double probe_a = g_PerTick ? adverse : g_C[j];   // price used for adds / stop loss
         double probe_f = g_PerTick ? fav     : g_C[j];   // price used for take profit

         // martingale adds: every Pip Step against the basket
         while((dir > 0 && probe_a <= next_add) || (dir < 0 && probe_a >= next_add))
           {
            ArrayResize(ord, no + 1);
            ord[no].batch = g_nBat;
            ord[no].dir = dir;
            ord[no].lots = LotAt(level);
            ord[no].price = next_add;
            ord[no].t = g_T[j];
            no++;
            PushBe(g_nBat, g_T[j], Breakeven(ord, no));
            level++;
            next_add = next_add - dir * StepAt(level) * g_PipSize;
           }

         double fa = Floating(ord, no, probe_a);
         if(fa < dd)
           {
            dd = fa;
            ddt = g_T[j];
            dd_price = probe_a;
           }
         if(any_target)
           {
            int hit = CheckTargets(ord, no, probe_a, fa);
            if(hit == 1)
              {
               exit_bar = j;
               result = 1;
               exit_price = probe_a;
               break;
              }
            double ff = Floating(ord, no, probe_f);
            hit = CheckTargets(ord, no, probe_f, ff);
            if(hit == 2)
              {
               exit_bar = j;
               result = 0;
               exit_price = probe_f;
               break;
              }
           }
         else if(j >= wave_end)
           {
            // A4: no target enabled -> close at the end of the wave
            exit_bar = j;
            result = 0;
            exit_price = g_C[j];
            break;
           }
        }

      for(int i = 0; i < no; i++)
         PushOrder(g_nBat, ord[i].dir, ord[i].lots, ord[i].price, ord[i].t);
      ArrayResize(g_Bat, g_nBat + 1);
      g_Bat[g_nBat].dir = dir;
      g_Bat[g_nBat].result = result;
      g_Bat[g_nBat].t_open = g_T[b];
      g_Bat[g_nBat].t_close = (exit_bar >= 0) ? g_T[exit_bar] : g_T[g_WinEnd];
      g_Bat[g_nBat].profit = Floating(ord, no, (exit_bar >= 0) ? exit_price : g_C[g_WinEnd]);
      g_Bat[g_nBat].n_orders = no;
      g_Bat[g_nBat].lots = 0.0;
      for(int i = 0; i < no; i++)
         g_Bat[g_nBat].lots += ord[i].lots;
      g_Bat[g_nBat].be = Breakeven(ord, no);
      g_Bat[g_nBat].exit_price = (exit_bar >= 0) ? exit_price : g_C[g_WinEnd];
      if(result == 1)
        {
         g_nSl++;
         g_SlLoss += g_Bat[g_nBat].profit;
        }
      else if(result == 0)
        {
         g_nTp++;
         g_TpGain += g_Bat[g_nBat].profit;
        }
      if(g_BtFrom == 0)
         g_BtFrom = g_T[b];
      if(result != 2)
         g_BtTo = g_Bat[g_nBat].t_close;
      g_nBat++;

      // A5: worst floating P/L of any batch (open batches included)
      if(dd < g_Mdd)
        {
         g_Mdd = dd;
         g_MddT = ddt;
         g_MddPrice = dd_price;
        }

      if(exit_bar < 0)
         break;
      int nk = k + 1;
      while(nk < g_nMrg && g_Mrg[nk].bar <= exit_bar)
         nk++;
      k = nk;
     }
   if(g_BtTo == 0 && g_nBat > 0)
      g_BtTo = g_T[g_WinEnd];             // every batch still open: scanned up to the end
  }

//+------------------------------------------------------------------+
//| Panel text                                                       |
//+------------------------------------------------------------------+
void AddLine(const string text, const color clr)
  {
   ArrayResize(g_Line, g_nLine + 1);
   ArrayResize(g_LineClr, g_nLine + 1);
   g_Line[g_nLine] = text;
   g_LineClr[g_nLine] = clr;
   g_nLine++;
  }

void AddTierBlock(const int tier, const string name, const int pct, const color clr)
  {
   if(g_Stat[tier].count == 0)
     {
      AddLine(StringFormat("%s Wave Frequency [%d%%]: n/a", name, pct), clr);
      AddLine("  Total: 0 bars with 0.0 pips", clr);
      AddLine("  Average: 0.0 bars with 0.0 pips", clr);
      AddLine("  Longest: 0 bars with 0.0 pips", clr);
      AddLine("  Shortest: 0 bars with 0.0 pips", clr);
      return;
     }
   AddLine(StringFormat("%s Wave Frequency [%d%%]: %d pips - %d pips", name, pct,
                        g_Edge[tier], g_Edge[tier + 1]), clr);
   AddLine(StringFormat("  Total: %d bars with %s pips", g_Stat[tier].total_bars,
                        PipText(g_Stat[tier].total_pips)), clr);
   AddLine(StringFormat("  Average: %s bars with %s pips", PipText(g_Stat[tier].avg_bars),
                        PipText(g_Stat[tier].avg_pips)), clr);
   AddLine(StringFormat("  Longest: %d bars with %s pips", g_Stat[tier].long_bars,
                        PipText(g_Stat[tier].long_pips)), clr);
   AddLine(StringFormat("  Shortest: %d bars with %s pips", g_Stat[tier].short_bars,
                        PipText(g_Stat[tier].short_pips)), clr);
  }

void BuildLines()
  {
   ArrayResize(g_Line, 0);
   ArrayResize(g_LineClr, 0);
   g_nLine = 0;
   color head = C'40,40,40';

   if(g_Tab == TAB_SUMMARY)
     {
      AddLine(StringFormat("Martingale Scanner (%d)(%d)(%d)(%s%%)", InpDepth, InpDeviation,
                           InpBackstep, MergePctText()), head);
      if(g_WinEnd < g_WinStart)
        {
         AddLine(g_Note, head);
        }
      else
        {
         AddLine(StringFormat("Analyzed from %s to %s", Stamp(g_T[g_WinStart]), Stamp(g_T[g_WinEnd])), head);
         AddLine(StringFormat("Symbol: %s Period: %s", _Symbol, PeriodText()), head);
         AddLine("", head);
         if(g_Stat[TIER_NORMAL].count > 0)
           {
            AddLine("", head);
            AddTierBlock(TIER_NORMAL, "Normal", InpNormalOccurrenceFrequency, InpNormalZigZagColor);
           }
         if(g_Stat[TIER_MEDIUM].count > 0)
           {
            AddLine("", head);
            AddTierBlock(TIER_MEDIUM, "Medium", InpMediumOccurrenceFrequency, InpMediumZigZagColor);
           }
         if(g_Stat[TIER_CRAZY].count > 0)
           {
            AddLine("", head);
            AddTierBlock(TIER_CRAZY, "Crazy", InpCrazyOccurrenceFrequency, InpCrazyZigZagColor);
           }
         if(g_Note != "")
            AddLine(g_Note, head);
        }
      return;
     }

   if(g_Tab == TAB_LIVE)
     {
      if(!g_Overlay)
        {
         AddLine("Please enable overlay to scan lines,", head);
         AddLine("it may take some time.", head);
         return;
        }
      if(g_nBat == 0)
        {
         AddLine("Scanned from n/a to n/a", head);
         AddLine("", head);
         AddLine("Number of All Batches: 0", head);
         AddLine("", head);
         AddLine("(Live tab = approximation, see README)", C'120,120,120');
         return;
        }
      AddLine(StringFormat("Scanned from %s to %s", Stamp(g_BtFrom), Stamp(g_BtTo)), head);
      AddLine("", head);
      AddLine(StringFormat("Number of Stop Loss Batches: %d", g_nSl), head);
      AddLine(StringFormat("Total Loss for Stop Loss Batches ($): %.2f", g_SlLoss), head);
      AddLine(StringFormat("Average Loss for Stop Loss Batches ($): %.2f",
                           (g_nSl > 0) ? g_SlLoss / (double)g_nSl : 0.0), head);
      AddLine("", head);
      AddLine(StringFormat("Number of Take Profit Batches: %d", g_nTp), head);
      AddLine(StringFormat("Total Gain for Take Profit Batches ($): %.2f", g_TpGain), head);
      AddLine(StringFormat("Average Gain for Take Profit Batches ($): %.2f",
                           (g_nTp > 0) ? g_TpGain / (double)g_nTp : 0.0), head);
      AddLine("", head);
      int nall = g_nSl + g_nTp;
      double pall = g_SlLoss + g_TpGain;
      AddLine(StringFormat("Number of All Batches: %d", nall), head);
      AddLine(StringFormat("Total Profit for All Batches ($): %.2f", pall), head);
      AddLine(StringFormat("Average Profit for All Batches ($): %.2f",
                           (nall > 0) ? pall / (double)nall : 0.0), head);
      AddLine("", head);
      AddLine(StringFormat("M.D.D. for whole scan ($): %.2f at %s", g_Mdd, Stamp(g_MddT)), head);
      AddLine("", head);
      AddLine("(Live tab = approximation, see README)", C'120,120,120');
      return;
     }

   if(g_Tab == TAB_SETTINGS)
     {
      AddLine("Scan Summary Settings", head);
      AddLine(StringFormat("Init Lot Size (Lot): %.2f", InpInitLotSize), head);
      AddLine(StringFormat("Lot Size Multiplier Per Level: %.3f", InpLotSizeMultiplier), head);
      AddLine(StringFormat("Pip Step Per Level (Pip): %.1f", InpPipStepPerLevel), head);
      AddLine(StringFormat("Commission ($USD Per Lot): %.2f", InpCommissionPerLot), head);
      AddLine("", head);
      AddLine(StringFormat("[%s] Use Target S.L. (-pip): %.2f", InpUseTargetSLPip ? "x" : " ", InpTargetSLPip), head);
      AddLine(StringFormat("[%s] Use Target S.L. (-$): %.2f", InpUseTargetSLUsd ? "x" : " ", InpTargetSLUsd), head);
      AddLine(StringFormat("[%s] Use Target S.T.P. (+$): %.2f", InpUseTargetSTPUsd ? "x" : " ", InpTargetSTPUsd), head);
      AddLine(StringFormat("[%s] Use Target T.P. (+$ per 0.01 lot): %.2f", InpUseTargetTPPer001 ? "x" : " ", InpTargetTPPer001), head);
      AddLine("", head);
      AddLine(StringFormat("[%s] Manual level table: %s", InpManualLevels ? "x" : " ",
                           InpManualLevels ? InpManualLevelTable : "off"), head);
      AddLine(StringFormat("Auto ladder: L1 %s / -   , L2 %s / %s, L3 %s / %s, L4 %s / %s",
                           DoubleToString(LotAt(0), 2), DoubleToString(LotAt(1), 2),
                           DoubleToString(StepAt(1), 1), DoubleToString(LotAt(2), 2),
                           DoubleToString(StepAt(2), 1), DoubleToString(LotAt(3), 2),
                           DoubleToString(StepAt(3), 1)), head);
      AddLine("", head);
      AddLine("Change them in the indicator Inputs (Ctrl+I),", C'120,120,120');
      AddLine("group \"Scan Summary Settings\".", C'120,120,120');
      return;
     }

   // Color Setting
   AddLine("Color Setting", head);
   AddLine("", head);
   AddLine("Zigzag Color Normal:", head);
   AddLine("Zigzag Color Medium:", head);
   AddLine("Zigzag Color Crazy:", head);
   AddLine("Backtest Color General:", head);
   AddLine("Backtest Color Buy Order:", head);
   AddLine("Backtest Color Sell Order:", head);
   AddLine("Backtest Color Take Profit:", head);
   AddLine("Backtest Color Stop Loss:", head);
   AddLine("Backtest Color Breakeven:", head);
   AddLine("", head);
   AddLine("Edit them in the indicator Inputs (Ctrl+I).", C'120,120,120');
  }

//+------------------------------------------------------------------+
//| Drawing helpers (all names start with the prefix)                |
//+------------------------------------------------------------------+
void SetCommon(const string nm, const int zorder)
  {
   ObjectSetInteger(0, nm, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, nm, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, nm, OBJPROP_SELECTED, false);
   ObjectSetInteger(0, nm, OBJPROP_HIDDEN, true);
   ObjectSetInteger(0, nm, OBJPROP_ZORDER, zorder);
  }

void PanelRect(const string id, const int x, const int y, const int w, const int h,
               const color bg, const color border)
  {
   string nm = g_Pfx + "P_" + id;
   ObjectCreate(0, nm, OBJ_RECTANGLE_LABEL, 0, 0, 0);
   SetCommon(nm, 0);
   ObjectSetInteger(0, nm, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, nm, OBJPROP_YDISTANCE, y);
   ObjectSetInteger(0, nm, OBJPROP_XSIZE, w);
   ObjectSetInteger(0, nm, OBJPROP_YSIZE, h);
   ObjectSetInteger(0, nm, OBJPROP_BGCOLOR, bg);
   ObjectSetInteger(0, nm, OBJPROP_COLOR, border);
   ObjectSetInteger(0, nm, OBJPROP_BORDER_TYPE, BORDER_FLAT);
  }

void PanelLabel(const string id, const int x, const int y, const string text, const color clr,
                const int fs)
  {
   string nm = g_Pfx + "P_" + id;
   ObjectCreate(0, nm, OBJ_LABEL, 0, 0, 0);
   SetCommon(nm, 0);
   ObjectSetInteger(0, nm, OBJPROP_ANCHOR, ANCHOR_LEFT_UPPER);
   ObjectSetInteger(0, nm, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, nm, OBJPROP_YDISTANCE, y);
   ObjectSetString(0, nm, OBJPROP_TEXT, text);
   ObjectSetString(0, nm, OBJPROP_FONT, "Arial");
   ObjectSetInteger(0, nm, OBJPROP_FONTSIZE, fs);
   ObjectSetInteger(0, nm, OBJPROP_COLOR, clr);
  }

void PanelButton(const string id, const int x, const int y, const int w, const int h,
                 const string text, const bool active, const color bg, const int fs)
  {
   string nm = g_Pfx + "P_" + id;
   ObjectCreate(0, nm, OBJ_BUTTON, 0, 0, 0);
   SetCommon(nm, 10);
   ObjectSetInteger(0, nm, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, nm, OBJPROP_YDISTANCE, y);
   ObjectSetInteger(0, nm, OBJPROP_XSIZE, w);
   ObjectSetInteger(0, nm, OBJPROP_YSIZE, h);
   ObjectSetString(0, nm, OBJPROP_TEXT, text);
   ObjectSetString(0, nm, OBJPROP_FONT, "Arial");
   ObjectSetInteger(0, nm, OBJPROP_FONTSIZE, fs);
   ObjectSetInteger(0, nm, OBJPROP_COLOR, clrBlack);
   ObjectSetInteger(0, nm, OBJPROP_BGCOLOR, bg);
   ObjectSetInteger(0, nm, OBJPROP_BORDER_COLOR, active ? clrWhite : C'150,150,150');
   ObjectSetInteger(0, nm, OBJPROP_STATE, false);
  }

string CheckText(const string label, const bool on)
  {
   return (on ? "[x] " : "[ ] ") + label;
  }

string RgbText(const color clr)
  {
   return StringFormat("%d,%d,%d", (int)(clr & 0xFF), (int)((clr >> 8) & 0xFF),
                       (int)((clr >> 16) & 0xFF));
  }

//+------------------------------------------------------------------+
//| Panel: title bar, tabs, check row, text rows                     |
//+------------------------------------------------------------------+
void RenderPanel()
  {
   BuildLines();

   int fs = MathMax(6, InpPanelFontSize);
   int lh = fs + 7;
   int W = 375;                       // the original dialog is 373 px wide
   int x0 = InpPanelX;
   int y0 = InpPanelY;
   int body_top = 44;                 // title 20 + tabs 24
   int text_top = body_top + 30;      // + check row
   int status_h = 18;                 // date-time strip under the text
   int n = ArraySize(g_Line);
   int H = text_top + MathMax(n, 3) * lh + 8 + status_h;
   int chart_h = (int)ChartGetInteger(0, CHART_HEIGHT_IN_PIXELS, 0);
   if(chart_h > y0 + 60 && H > chart_h - y0 - 5)
      H = chart_h - y0 - 5;

   // Controls that belong to one tab only are rebuilt when the tab changes.
   // Everything else is updated in place, so a tick never deletes a button
   // that the mouse is on.
   if(g_RenderedTab != g_Tab)
     {
      ObjectsDeleteAll(0, g_Pfx + "P_K_", 0, -1);
      ObjectsDeleteAll(0, g_Pfx + "P_BTN_", 0, -1);
      ObjectsDeleteAll(0, g_Pfx + "P_SW", 0, -1);
      ObjectsDeleteAll(0, g_Pfx + "P_SV", 0, -1);
      g_RenderedTab = g_Tab;
     }

   PanelRect("BG", x0, y0 + body_top, W, H - body_top, C'204,232,204', C'150,190,150');
   PanelRect("TITLE", x0, y0, W, 20, C'214,228,240', C'120,150,180');
   PanelLabel("TITLE_TXT", x0 + 6, y0 + 3, "Ultra Martingale Scanner Panel", clrBlack, fs);
   PanelRect("STATUS", x0, y0 + H - status_h, W, status_h, C'240,240,240', C'150,150,150');
   PanelLabel("STATUS_TXT", x0 + W - 142, y0 + H - status_h + 3,
              TimeToString(TimeLocal(), TIME_DATE | TIME_SECONDS), clrBlack, fs);

   color off = C'212,224,237';
   int live_view = (g_Tab == TAB_LIVE || g_Tab == TAB_SETTINGS);
   PanelButton("TAB0", x0 + 2, y0 + 20, 123, 24, "Live", live_view, live_view ? clrWhite : off, fs);
   PanelButton("TAB1", x0 + 126, y0 + 20, 123, 24, "Scan Summary", g_Tab == TAB_SUMMARY,
               (g_Tab == TAB_SUMMARY) ? clrWhite : off, fs);
   PanelButton("TAB2", x0 + 250, y0 + 20, 123, 24, "Color Setting", g_Tab == TAB_COLOR,
               (g_Tab == TAB_COLOR) ? clrWhite : off, fs);

   int cy = y0 + body_top + 5;
   color cb_bg = C'204,232,204';
   if(g_Tab == TAB_SUMMARY)
     {
      PanelButton("K_S0", x0 + 6, cy, 86, 22, CheckText("Normal", g_Show[0]), false, cb_bg, fs);
      PanelButton("K_S1", x0 + 96, cy, 86, 22, CheckText("Medium", g_Show[1]), false, cb_bg, fs);
      PanelButton("K_S2", x0 + 186, cy, 80, 22, CheckText("Crazy", g_Show[2]), false, cb_bg, fs);
      PanelButton("K_TXT", x0 + 270, cy, 70, 22, CheckText("Text", g_ShowText), false, cb_bg, fs);
     }
   else if(live_view)
     {
      PanelButton("K_OVL", x0 + 6, cy, 82, 22, CheckText("Overlay", g_Overlay), false, cb_bg, fs);
      PanelButton("K_PTK", x0 + 92, cy, 86, 22, CheckText("Per Tick", g_PerTick), false, cb_bg, fs);
      PanelButton("K_TRD", x0 + 182, cy, 60, 22, CheckText("Trend", g_Trend), false, cb_bg, fs);
      if(g_Tab == TAB_SETTINGS)
         PanelButton("BTN_BACK", x0 + 304, cy, 67, 22, "Back", false, off, fs);
      else
        {
         PanelButton("BTN_CLEAR", x0 + 246, cy, 54, 22, "Clear", false, off, fs);
         PanelButton("BTN_SETTINGS", x0 + 304, cy, 67, 22, "Settings...", false, off, fs);
        }
     }

   // rows that do not fit between the check row and the status strip stay empty
   int last_row_bottom = y0 + H - status_h - 2;
   for(int i = 0; i < n; i++)
     {
      bool fits = (y0 + text_top + (i + 1) * lh <= last_row_bottom);
      PanelLabel("L" + IntegerToString(i), x0 + 8, y0 + text_top + i * lh,
                 fits ? g_Line[i] : "", g_LineClr[i], fs);
     }
   // rows left over from a longer page of another tab
   for(int i = n; i < g_nLineDrawn; i++)
      PanelLabel("L" + IntegerToString(i), x0 + 8, y0 + text_top, "", clrBlack, fs);
   if(n > g_nLineDrawn)
      g_nLineDrawn = n;

   if(g_Tab == TAB_COLOR)
     {
      color cols[9];
      cols[0] = InpNormalZigZagColor;
      cols[1] = InpMediumZigZagColor;
      cols[2] = InpCrazyZigZagColor;
      cols[3] = InpBacktestGeneralTextColor;
      cols[4] = InpBacktestBuyOrderTextColor;
      cols[5] = InpBacktestSellOrderTextColor;
      cols[6] = InpBacktestTakeProfitTextColor;
      cols[7] = InpBacktestStopLossTextColor;
      cols[8] = InpBacktestBreakevenTextColor;
      for(int i = 0; i < 9; i++)
        {
         int ry = y0 + text_top + (i + 2) * lh;
         PanelRect("SW" + IntegerToString(i), x0 + W - 118, ry + 1, 18, 12, cols[i], C'80,80,80');
         PanelLabel("SV" + IntegerToString(i), x0 + W - 94, ry, RgbText(cols[i]), C'40,40,40', fs);
        }
     }
  }

//+------------------------------------------------------------------+
//| Chart: tier-coloured zigzag + optional "pips / bars" labels      |
//+------------------------------------------------------------------+
ulong WaveHash()
  {
   ulong h = 1469598103934665603;
   for(int i = 0; i < g_nMrg; i++)
     {
      h = (h ^ (ulong)g_Mrg[i].bar) * 1099511628211;
      h = (h ^ (ulong)(long)(g_Mrg[i].price * 100000000.0)) * 1099511628211;
     }
   return h;
  }

void StyleLine(const string nm, const color clr, const int width, const ENUM_LINE_STYLE style)
  {
   ObjectSetInteger(0, nm, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, nm, OBJPROP_WIDTH, width);
   ObjectSetInteger(0, nm, OBJPROP_STYLE, style);
   ObjectSetInteger(0, nm, OBJPROP_RAY_RIGHT, false);
   ObjectSetInteger(0, nm, OBJPROP_RAY_LEFT, false);
   SetCommon(nm, 0);
  }

void DrawZigzag()
  {
   ObjectsDeleteAll(0, g_Pfx + "W_", 0, -1);
   for(int i = 0; i < g_nWave; i++)
     {
      if(!g_Show[g_Wave[i].tier])
         continue;
      string nm = g_Pfx + "W_L" + IntegerToString(i);
      ObjectCreate(0, nm, OBJ_TREND, 0, g_Mrg[i].t, g_Mrg[i].price,
                   g_Mrg[i + 1].t, g_Mrg[i + 1].price);
      StyleLine(nm, TierColor(g_Wave[i].tier), InpZigZagWidth, STYLE_SOLID);
      if(!g_ShowText)
         continue;
      string tn = g_Pfx + "W_T" + IntegerToString(i);
      ObjectCreate(0, tn, OBJ_TEXT, 0, g_Mrg[i + 1].t, g_Mrg[i + 1].price);
      ObjectSetString(0, tn, OBJPROP_TEXT,
                      StringFormat("%s pips / %d bars", PipText(g_Wave[i].amp), g_Wave[i].bars));
      ObjectSetString(0, tn, OBJPROP_FONT, "Arial");
      ObjectSetInteger(0, tn, OBJPROP_FONTSIZE, MathMax(6, InpPanelFontSize - 1));
      ObjectSetInteger(0, tn, OBJPROP_COLOR, (g_Wave[i].dir > 0) ? InpTextUpColor : InpTextDownColor);
      ObjectSetInteger(0, tn, OBJPROP_ANCHOR, (g_Wave[i].dir > 0) ? ANCHOR_LOWER : ANCHOR_UPPER);
      SetCommon(tn, 0);
     }
  }

//+------------------------------------------------------------------+
//| Chart: Live backtest overlay                                     |
//+------------------------------------------------------------------+
void DrawBacktest()
  {
   ObjectsDeleteAll(0, g_Pfx + "B_", 0, -1);
   if(!g_Overlay)
      return;

   for(int i = 0; i < g_nOrd; i++)
     {
      bool buy = (g_Ord[i].dir > 0);
      string nm = g_Pfx + "B_O" + IntegerToString(i);
      ObjectCreate(0, nm, OBJ_ARROW, 0, g_Ord[i].t, g_Ord[i].price);
      ObjectSetInteger(0, nm, OBJPROP_ARROWCODE, buy ? 233 : 234);
      ObjectSetInteger(0, nm, OBJPROP_ANCHOR, buy ? ANCHOR_TOP : ANCHOR_BOTTOM);
      ObjectSetInteger(0, nm, OBJPROP_COLOR, buy ? InpBacktestBuyOrderTextColor : InpBacktestSellOrderTextColor);
      ObjectSetInteger(0, nm, OBJPROP_WIDTH, 1);
      SetCommon(nm, 0);
     }

   // lot size of the first order of every batch, on the other side of its arrow
   for(int i = 0; i < g_nOrd; i++)
     {
      if(i > 0 && g_Ord[i - 1].batch == g_Ord[i].batch)
         continue;
      bool buy = (g_Ord[i].dir > 0);
      string ln = g_Pfx + "B_LT" + IntegerToString(g_Ord[i].batch);
      ObjectCreate(0, ln, OBJ_TEXT, 0, g_Ord[i].t, g_Ord[i].price);
      ObjectSetString(0, ln, OBJPROP_TEXT, DoubleToString(g_Ord[i].lots, 2));
      ObjectSetString(0, ln, OBJPROP_FONT, "Arial");
      ObjectSetInteger(0, ln, OBJPROP_FONTSIZE, MathMax(6, InpPanelFontSize - 1));
      ObjectSetInteger(0, ln, OBJPROP_COLOR, buy ? InpBacktestBuyOrderTextColor : InpBacktestSellOrderTextColor);
      ObjectSetInteger(0, ln, OBJPROP_ANCHOR, buy ? ANCHOR_LOWER : ANCHOR_UPPER);
      SetCommon(ln, 0);
     }

   // one dashed segment per breakeven move, never across two batches
   for(int i = 1; i < g_nBe; i++)
     {
      if(g_Be[i].batch != g_Be[i - 1].batch)
         continue;
      string nm = g_Pfx + "B_E" + IntegerToString(i);
      ObjectCreate(0, nm, OBJ_TREND, 0, g_Be[i - 1].t, g_Be[i - 1].be, g_Be[i].t, g_Be[i].be);
      StyleLine(nm, InpBacktestBreakevenTextColor, 1, STYLE_DASH);
     }

   for(int i = 0; i < g_nBat; i++)
     {
      double be = g_Bat[i].be;
      datetime tbe = g_Bat[i].t_close;
      for(int p = g_nBe - 1; p >= 0; p--)
        {
         if(g_Be[p].batch == i)
           {
            be = g_Be[p].be;
            tbe = g_Be[p].t;
            break;
           }
        }
      string bn = g_Pfx + "B_BE" + IntegerToString(i);
      ObjectCreate(0, bn, OBJ_TEXT, 0, tbe, be);
      ObjectSetString(0, bn, OBJPROP_TEXT, "B.E.");
      ObjectSetString(0, bn, OBJPROP_FONT, "Arial");
      ObjectSetInteger(0, bn, OBJPROP_FONTSIZE, MathMax(6, InpPanelFontSize - 1));
      ObjectSetInteger(0, bn, OBJPROP_COLOR, InpBacktestBreakevenTextColor);
      ObjectSetInteger(0, bn, OBJPROP_ANCHOR, (g_Bat[i].dir > 0) ? ANCHOR_UPPER : ANCHOR_LOWER);
      SetCommon(bn, 0);

      if(g_Bat[i].result == 2)
         continue;
      bool win = (g_Bat[i].result == 0);
      string tn = g_Pfx + "B_R" + IntegerToString(i);
      ObjectCreate(0, tn, OBJ_TEXT, 0, g_Bat[i].t_close, g_Bat[i].exit_price);
      ObjectSetString(0, tn, OBJPROP_TEXT,
                      StringFormat("%s %+.2f", win ? "T.P." : "S.L.", g_Bat[i].profit));
      ObjectSetString(0, tn, OBJPROP_FONT, "Arial");
      ObjectSetInteger(0, tn, OBJPROP_FONTSIZE, MathMax(6, InpPanelFontSize - 1));
      ObjectSetInteger(0, tn, OBJPROP_COLOR, win ? InpBacktestTakeProfitTextColor : InpBacktestStopLossTextColor);
      ObjectSetInteger(0, tn, OBJPROP_ANCHOR, (g_Bat[i].dir > 0) ? ANCHOR_LOWER : ANCHOR_UPPER);
      SetCommon(tn, 0);
     }

   if(g_MddT > 0)
     {
      string dn = g_Pfx + "B_DD";
      ObjectCreate(0, dn, OBJ_TEXT, 0, g_MddT, g_MddPrice);
      ObjectSetString(0, dn, OBJPROP_TEXT, StringFormat("D.D. ($): %.2f", g_Mdd));
      ObjectSetString(0, dn, OBJPROP_FONT, "Arial");
      ObjectSetInteger(0, dn, OBJPROP_FONTSIZE, MathMax(6, InpPanelFontSize - 1));
      ObjectSetInteger(0, dn, OBJPROP_COLOR, InpBacktestGeneralTextColor);
      ObjectSetInteger(0, dn, OBJPROP_ANCHOR, ANCHOR_UPPER);
      SetCommon(dn, 0);
     }
  }

//+------------------------------------------------------------------+
//| Recalculation                                                    |
//+------------------------------------------------------------------+
void SyncSeries(const datetime &time[], const double &open[], const double &high[],
                const double &low[], const double &close[], const int rates_total)
  {
   if(g_N != rates_total)
     {
      ArrayResize(g_T, rates_total);
      ArrayResize(g_O, rates_total);
      ArrayResize(g_H, rates_total);
      ArrayResize(g_L, rates_total);
      ArrayResize(g_C, rates_total);
      ArrayCopy(g_T, time, 0, 0, rates_total);
      ArrayCopy(g_O, open, 0, 0, rates_total);
      ArrayCopy(g_H, high, 0, 0, rates_total);
      ArrayCopy(g_L, low, 0, 0, rates_total);
      ArrayCopy(g_C, close, 0, 0, rates_total);
      g_N = rates_total;
     }
   else
     {
      g_T[rates_total - 1] = time[rates_total - 1];
      g_O[rates_total - 1] = open[rates_total - 1];
      g_H[rates_total - 1] = high[rates_total - 1];
      g_L[rates_total - 1] = low[rates_total - 1];
      g_C[rates_total - 1] = close[rates_total - 1];
     }
  }

void LogSummary()
  {
   int save_tab = g_Tab;
   g_Tab = TAB_SUMMARY;
   BuildLines();
   int m = ArraySize(g_Line);
   for(int i = 0; i < m; i++)
      Print("UltraMartingaleScanner: ", g_Line[i]);
   PrintFormat("UltraMartingaleScanner: counts %d/%d/%d waves %d raw %d window %s..%s",
               g_Stat[0].count, g_Stat[1].count, g_Stat[2].count, g_nWave, g_nRaw,
               (g_WinEnd >= g_WinStart) ? Stamp(g_T[g_WinStart]) : "n/a",
               (g_WinEnd >= g_WinStart) ? Stamp(g_T[g_WinEnd]) : "n/a");
   g_Tab = save_tab;
  }

void RedrawAll(const bool force)
  {
   // "force" = a panel tick changed something the signature does not carry
   ulong hash = WaveHash();
   if(force || hash != g_WaveHash)
     {
      g_WaveHash = hash;
      RunBacktest();
      DrawZigzag();
      DrawBacktest();
     }
   RenderPanel();
   ChartRedraw(0);
  }

//+------------------------------------------------------------------+
//| OnCalculate                                                      |
//+------------------------------------------------------------------+
int OnCalculate(const int rates_total, const int prev_calculated,
                const datetime &time[], const double &open[], const double &high[],
                const double &low[], const double &close[],
                const long &tick_volume[], const long &volume[], const int &spread[])
  {
   if(rates_total < 1)
      return 0;

   // index 0 = oldest bar, do not rely on the default direction
   ArraySetAsSeries(time, false);
   ArraySetAsSeries(open, false);
   ArraySetAsSeries(high, false);
   ArraySetAsSeries(low, false);
   ArraySetAsSeries(close, false);
   ArraySetAsSeries(g_BufPivot, false);
   if(ArraySize(g_BufPivot) < rates_total)
      return prev_calculated;

   // history (re)loaded: re-copy the whole series and redraw everything
   bool new_bar = (prev_calculated == 0 || g_N != rates_total || g_N == 0 ||
                   time[rates_total - 1] != g_T[g_N - 1]);
   if(prev_calculated == 0)
     {
      g_N = 0;
      g_Sig = "";
     }
   if(!new_bar && !InpRecalcEveryTick)
      return prev_calculated;

   FindWindow(time, rates_total);
   SyncSeries(time, open, high, low, close, rates_total);
   if(new_bar)
      g_PipValue = PipValuePerLot();      // tick value moves with the market

   // data signature: window + the forming bar.  Panel state (tab, check boxes)
   // is NOT part of it: a click always redraws through OnChartEvent.
   int last = g_WinEnd;
   string sig = StringFormat("%d|%d|%s|%s|%s|%s",
                             rates_total, g_WinStart,
                             (last >= 0) ? Stamp(time[last]) : "-",
                             (last >= 0) ? DoubleToString(high[last], _Digits) : "-",
                             (last >= 0) ? DoubleToString(low[last], _Digits) : "-",
                             (last >= 0) ? DoubleToString(close[last], _Digits) : "-");
   if(sig == g_Sig)
      return rates_total;
   g_Sig = sig;

   ComputeScan(time, high, low, rates_total);
   ArrayInitialize(g_BufPivot, 0.0);
   for(int i = 0; i < g_nMrg; i++)
      g_BufPivot[g_Mrg[i].bar] = g_Mrg[i].price;
   RedrawAll(false);

   if(InpLogSummary && g_WinEnd >= g_WinStart && g_T[g_WinEnd] != g_LastLogBar)
     {
      g_LastLogBar = g_T[g_WinEnd];
      LogSummary();
     }
   return rates_total;
  }

//+------------------------------------------------------------------+
//| Panel clicks                                                     |
//+------------------------------------------------------------------+
void OnChartEvent(const int id, const long &lparam, const double &dparam, const string &sparam)
  {
   if(id != CHARTEVENT_OBJECT_CLICK)
      return;
   string head = g_Pfx + "P_";
   if(StringFind(sparam, head) != 0)
      return;
   string ctl = StringSubstr(sparam, StringLen(head));
   if(ObjectGetInteger(0, sparam, OBJPROP_TYPE) == OBJ_BUTTON)
      ObjectSetInteger(0, sparam, OBJPROP_STATE, false);

   bool relayout = false;
   if(ctl == "TAB0")
     {
      g_Tab = TAB_LIVE;
      relayout = true;
     }
   else if(ctl == "TAB1")
     {
      g_Tab = TAB_SUMMARY;
      relayout = true;
     }
   else if(ctl == "TAB2")
     {
      g_Tab = TAB_COLOR;
      relayout = true;
     }
   else if(ctl == "BTN_SETTINGS")
     {
      g_Tab = TAB_SETTINGS;
      relayout = true;
     }
   else if(ctl == "BTN_BACK")
     {
      g_Tab = TAB_LIVE;
      relayout = true;
     }
   else if(ctl == "BTN_CLEAR")
     {
      g_Overlay = false;
      relayout = true;
     }
   else if(ctl == "K_S0" || ctl == "K_S1" || ctl == "K_S2")
     {
      g_Show[ctl[3] - '0'] = !g_Show[ctl[3] - '0'];
      relayout = true;
     }
   else if(ctl == "K_TXT")
     {
      g_ShowText = !g_ShowText;
      relayout = true;
     }
   else if(ctl == "K_OVL")
     {
      g_Overlay = !g_Overlay;
      relayout = true;
     }
   else if(ctl == "K_PTK")
     {
      g_PerTick = !g_PerTick;
      relayout = true;
     }
   else if(ctl == "K_TRD")
     {
      g_Trend = !g_Trend;
      relayout = true;
     }
   if(!relayout)
      return;

   // check boxes and Clear change what is drawn on the chart; the tabs and the
   // Settings view only change the panel, so the chart objects are left alone
   bool redraw_chart = (StringFind(ctl, "K_") == 0 || ctl == "BTN_CLEAR");
   RedrawAll(redraw_chart);
  }

//+------------------------------------------------------------------+
//| Init / deinit                                                    |
//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpDepth < 2 || InpBackstep < 1 || InpBackstep >= InpDepth)
     {
      Print("UltraMartingaleScanner: Backstep must be >= 1 and smaller than Depth");
      return INIT_PARAMETERS_INCORRECT;
     }
   SetIndexBuffer(0, g_BufPivot, INDICATOR_DATA);
   ArraySetAsSeries(g_BufPivot, false);
   PlotIndexSetDouble(0, PLOT_EMPTY_VALUE, 0.0);
   PlotIndexSetString(0, PLOT_LABEL, "Merged pivot");
   IndicatorSetString(INDICATOR_SHORTNAME,
                      StringFormat("Ultra Martingale Scanner (%d)(%d)(%d)(%s%%)", InpDepth,
                                   InpDeviation, InpBackstep, MergePctText()));
   IndicatorSetInteger(INDICATOR_DIGITS, _Digits);

   g_PipSize = PipSize();
   g_PipValue = PipValuePerLot();
   g_Tab = TAB_SUMMARY;
   g_Show[0] = true;
   g_Show[1] = true;
   g_Show[2] = true;
   g_ShowText = InpShowText;
   g_Overlay = false;
   g_PerTick = true;
   g_Trend = false;
   g_Sig = "";
   g_WaveHash = 0;
   g_LastLogBar = 0;
   g_N = 0;
   g_RenderedTab = -1;
   g_nLineDrawn = 0;
   ParseManualTable();
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   ObjectsDeleteAll(0, g_Pfx, 0, -1);
   ChartRedraw(0);
  }
//+------------------------------------------------------------------+
