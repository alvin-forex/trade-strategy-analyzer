//+------------------------------------------------------------------+
//|                                        MartingaleScanner_v1_1.mq5|
//|                        AGY for Alvin — MT5 Martingale Scanner    |
//|  ZigZag + Merge% Wave Scanner + 3-Tier Bands + PipStep Advisor   |
//|  + 4-State Regime Classifier (On-Chart Heuristic Reference)      |
//|                                                                  |
//|  v1.10 Changes (per ZCODE PR #132 corrected review & PR #133):   |
//|   - P1-1: ComputeRawZigZag start index depth-1 + independent     |
//|           initial if(low_map[i]) overwrite (0/1327 EURAUD diff)  |
//|   - P1-2: Default merge mode = MERGE_CONT (merge_pivots_cont,    |
//|           26/26 against original EURUSD H1 panel truth);         |
//|           faithful MERGE_DROP_NEXT; MERGE_POST_FIXPOINT marked   |
//|           non-original comparison only                           |
//|   - P1-3: ComputeRegime BBW guard uses 2*bp + 2 (no neg index)   |
//|   - P2-4: OnInit validates Backstep < Depth & parameter ranges   |
//|   - P2-5: XAU/GOLD auto pip size = 0.01 (repo Martingale std)    |
//|   - P2-6 & P3-7: Regime/BBW comments aligned with implementation |
//+------------------------------------------------------------------+
#property copyright "AGY for Alvin (TSA)"
#property version   "1.10"
#property strict
#property indicator_chart_window
#property indicator_buffers 1
#property indicator_plots   1

#property indicator_label1  "MergedZigZag"
#property indicator_type1   DRAW_SECTION
#property indicator_color1  clrDodgerBlue
#property indicator_style1  STYLE_SOLID
#property indicator_width1  2

//--- Enumerations
enum ENUM_SCAN_MODE
  {
   SCAN_ALL_BARS   = 0, // All Available Bars
   SCAN_PAST_BARS  = 1, // Past X Bars
   SCAN_DATE_RANGE = 2  // Date Range (Start -> End)
  };

enum ENUM_MERGE_MODE
  {
   MERGE_CONT          = 0, // Continuation (Original Panel Standard, 26/26)
   MERGE_DROP_NEXT     = 1, // Drop Next (Repo Legacy Comparison Only)
   MERGE_POST_FIXPOINT = 2  // Post Fixpoint (Non-Original, Comparison Only)
  };

//--- 1. ZigZag & Merge Settings
input group "=== 1. ZigZag & Merge Settings ==="
input int             InpDepth          = 12;         // ZigZag Depth
input int             InpDeviation      = 5;          // ZigZag Deviation (Points)
input int             InpBackstep       = 3;          // ZigZag Backstep
input double          InpMergePct       = 35.0;       // Merge Percentage (0 = Raw ZigZag)
input ENUM_MERGE_MODE InpMergeMode      = MERGE_CONT; // Merge Algorithm Mode

//--- 2. Scan Range Settings
input group "=== 2. Scan Range Settings ==="
input ENUM_SCAN_MODE  InpScanMode       = SCAN_PAST_BARS;      // Scan Range Mode
input int             InpPastBars       = 2000;                // Past X Bars (if Past Bars Mode)
input datetime        InpStartDate      = D'2026.01.01 00:00'; // Start Date (if Date Range Mode)
input datetime        InpEndDate        = D'2026.12.31 23:59'; // End Date (if Date Range Mode)
input double          InpPipSizeManual  = 0.0;                 // Manual Pip Size (0 = Auto Detect)

//--- 3. Volatility Bands & Martingale Advisor
input group "=== 3. Volatility Bands & Martingale Advisor ==="
input double          InpBand1Pct       = 80.0; // Normal Band Percentile (%)
input double          InpBand2Pct       = 95.0; // Warning Band Percentile (%)
input int             InpMartLayers     = 6;    // Martingale Layers (2..10)
input double          InpStepMultiplier = 1.35; // Progressive PipStep Multiplier
input double          InpFirstStepRatio = 0.50; // Step 1 Ratio of Band1 Max (e.g. 0.50)

//--- 4. 4-State Regime Classifier (On-Chart Heuristic Reference)
input group "=== 4. 4-State Regime Classifier ==="
input bool            InpShowRegime     = true; // Show 4-State Regime Light
input int             InpChopPeriod     = 28;   // Choppiness Index Period
input int             InpRegPeriod      = 50;   // Linear Regression R2 Period
input int             InpAtrFast        = 14;   // Fast ATR Period
input int             InpAtrSlow        = 100;  // Slow ATR Baseline Period
input int             InpBbwPeriod      = 20;   // Bollinger BandWidth Period

//--- 5. Visual & Panel Display
input group "=== 5. Visual & Panel Display ==="
input bool            InpDrawZigZag     = true;              // Draw Merged ZigZag on Chart
input color           InpWaveColor      = clrDodgerBlue;     // ZigZag Line Color
input int             InpWaveWidth      = 2;                 // ZigZag Line Width
input bool            InpShowPanel      = true;              // Show On-Chart Scanner Panel
input ENUM_BASE_CORNER InpCorner        = CORNER_LEFT_UPPER; // Panel Corner
input int             InpOffsetX        = 14;                // Panel Offset X (px)
input int             InpOffsetY        = 24;                // Panel Offset Y (px)
input int             InpFontSize       = 9;                 // Panel Font Size
input color           InpPanelBg        = C'18,22,30';       // Panel Background Color
input color           InpPanelBorder    = C'60,74,98';       // Panel Border Color
input color           InpTextColor      = clrWhiteSmoke;     // Panel Primary Text Color

//--- Indicator buffer
double g_WaveBuf[];

//--- Pivot structure
struct SPivot
  {
   int      bar;
   double   price;
   int      dir; // +1 = High, -1 = Low
  };

//--- Wave structure
struct SWave
  {
   int      start_bar;
   int      end_bar;
   int      bars;
   double   pips;
  };

//--- Globals
string   g_Prefix = "MSCAN_";
datetime g_LastCalcBar = 0;
double   g_PipSize = 0.0001;

//+------------------------------------------------------------------+
//| Auto-detect Pip Size (FX 4/5d, JPY 2/3d, XAU/Metals = 0.01)      |
//+------------------------------------------------------------------+
double DetectPipSize()
  {
   if(InpPipSizeManual > 0.0)
      return InpPipSizeManual;

   string sym = _Symbol;
   StringToUpper(sym);
   if(StringFind(sym, "XAU") >= 0 || StringFind(sym, "GOLD") >= 0)
      return 0.01;
   if(StringFind(sym, "XAG") >= 0)
      return 0.01;

   int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   double pt  = SymbolInfoDouble(_Symbol, SYMBOL_POINT);
   if(digits == 3 || digits == 5)
      return pt * 10.0;
   return pt;
  }

//+------------------------------------------------------------------+
//| Format timeframe label                                           |
//+------------------------------------------------------------------+
string TfToStr(ENUM_TIMEFRAMES tf)
  {
   switch(tf)
     {
      case PERIOD_M1:  return "M1";
      case PERIOD_M5:  return "M5";
      case PERIOD_M15: return "M15";
      case PERIOD_M30: return "M30";
      case PERIOD_H1:  return "H1";
      case PERIOD_H4:  return "H4";
      case PERIOD_D1:  return "D1";
      case PERIOD_W1:  return "W1";
      case PERIOD_MN1: return "MN1";
      default:         return EnumToString(tf);
     }
  }

//+------------------------------------------------------------------+
//| Delete only our own prefixed chart objects                       |
//+------------------------------------------------------------------+
void CleanupObjects()
  {
   int total = ObjectsTotal(0, 0, -1);
   for(int i = total - 1; i >= 0; i--)
     {
      string name = ObjectName(0, i, 0, -1);
      if(StringFind(name, g_Prefix) == 0)
         ObjectDelete(0, name);
     }
  }

//+------------------------------------------------------------------+
//| Compute standard MT4/MT5 ZigZag pivots (oldest -> newest)        |
//| Matches MetaQuotes reference: start at depth-1, low overwrites   |
//| high when both maps are non-zero on the initial pivot bar.       |
//+------------------------------------------------------------------+
void ComputeRawZigZag(const double &high[], const double &low[], int start_idx, int end_idx, SPivot &pivots[])
  {
   ArrayResize(pivots, 0);
   int count = end_idx - start_idx + 1;
   int depth = MathMax(2, InpDepth);
   if(count < depth + 1)
      return;

   double pt = SymbolInfoDouble(_Symbol, SYMBOL_POINT);
   double dev_price = InpDeviation * pt;

   double high_map[];
   double low_map[];
   ArrayResize(high_map, count);
   ArrayResize(low_map, count);
   ArrayInitialize(high_map, 0.0);
   ArrayInitialize(low_map, 0.0);

   double last_low = 0.0, last_high = 0.0;
   int backstep = MathMax(1, InpBackstep);

   for(int i = depth - 1; i < count; i++)
     {
      int idx = start_idx + i;
      // Lowest in depth window
      double val_low = low[idx];
      for(int k = 1; k < depth; k++)
         if(low[idx - k] < val_low)
            val_low = low[idx - k];

      if(val_low == last_low)
         val_low = 0.0;
      else
        {
         last_low = val_low;
         if(low[idx] - val_low > dev_price)
            val_low = 0.0;
         else
           {
            for(int b = 1; b <= backstep && (i - b) >= 0; b++)
              {
               if(low_map[i - b] != 0.0 && low_map[i - b] > val_low)
                  low_map[i - b] = 0.0;
              }
           }
        }
      if(low[idx] == val_low)
         low_map[i] = val_low;

      // Highest in depth window
      double val_high = high[idx];
      for(int k = 1; k < depth; k++)
         if(high[idx - k] > val_high)
            val_high = high[idx - k];

      if(val_high == last_high)
         val_high = 0.0;
      else
        {
         last_high = val_high;
         if(val_high - high[idx] > dev_price)
            val_high = 0.0;
         else
           {
            for(int b = 1; b <= backstep && (i - b) >= 0; b++)
              {
               if(high_map[i - b] != 0.0 && high_map[i - b] < val_high)
                  high_map[i - b] = 0.0;
              }
           }
        }
      if(high[idx] == val_high)
         high_map[i] = val_high;
     }

   // Alternate High/Low selection
   int    what_look_for = 0; // 0 = first, 1 = high, -1 = low
   double cur_high = 0.0, cur_low = 0.0;
   int    cur_high_pos = -1, cur_low_pos = -1;

   for(int i = 0; i < count; i++)
     {
      int bar = start_idx + i;
      if(what_look_for == 0)
        {
         // Independent ifs match MetaQuotes reference: low overwrites high if both hit on same bar
         if(high_map[i] != 0.0)
           {
            cur_high = high_map[i];
            cur_high_pos = bar;
            what_look_for = -1;
            ArrayResize(pivots, 1);
            pivots[0].bar = bar;
            pivots[0].price = cur_high;
            pivots[0].dir = 1;
           }
         if(low_map[i] != 0.0)
           {
            cur_low = low_map[i];
            cur_low_pos = bar;
            what_look_for = 1;
            ArrayResize(pivots, 1);
            pivots[0].bar = bar;
            pivots[0].price = cur_low;
            pivots[0].dir = -1;
           }
        }
      else if(what_look_for == 1) // looking for peak
        {
         if(low_map[i] != 0.0 && low_map[i] < cur_low && high_map[i] == 0.0)
           {
            cur_low = low_map[i];
            cur_low_pos = bar;
            int last_p = ArraySize(pivots) - 1;
            if(last_p >= 0)
              {
               pivots[last_p].bar = bar;
               pivots[last_p].price = cur_low;
              }
           }
         if(high_map[i] != 0.0 && low_map[i] == 0.0)
           {
            cur_high = high_map[i];
            cur_high_pos = bar;
            what_look_for = -1;
            int n = ArraySize(pivots);
            ArrayResize(pivots, n + 1);
            pivots[n].bar = bar;
            pivots[n].price = cur_high;
            pivots[n].dir = 1;
           }
        }
      else if(what_look_for == -1) // looking for trough
        {
         if(high_map[i] != 0.0 && high_map[i] > cur_high && low_map[i] == 0.0)
           {
            cur_high = high_map[i];
            cur_high_pos = bar;
            int last_p = ArraySize(pivots) - 1;
            if(last_p >= 0)
              {
               pivots[last_p].bar = bar;
               pivots[last_p].price = cur_high;
              }
           }
         if(low_map[i] != 0.0 && high_map[i] == 0.0)
           {
            cur_low = low_map[i];
            cur_low_pos = bar;
            what_look_for = 1;
            int n = ArraySize(pivots);
            ArrayResize(pivots, n + 1);
            pivots[n].bar = bar;
            pivots[n].price = cur_low;
            pivots[n].dir = -1;
           }
        }
     }
  }

//+------------------------------------------------------------------+
//| Helper: True when pivot q extends further than current extreme c |
//+------------------------------------------------------------------+
bool IsFurtherExtreme(const SPivot &q, const SPivot &c)
  {
   return (q.dir == 1) ? (q.price > c.price) : (q.price < c.price);
  }

//+------------------------------------------------------------------+
//| Merge pivots using selected Merge Percentage algorithm           |
//+------------------------------------------------------------------+
void MergePivots(const SPivot &raw[], SPivot &merged[])
  {
   int n = ArraySize(raw);
   ArrayResize(merged, n);
   for(int i = 0; i < n; i++)
      merged[i] = raw[i];

   if(InpMergePct <= 0.0 || n < 3)
      return;

   double ratio = InpMergePct / 100.0;

   if(InpMergeMode == MERGE_CONT)
     {
      // Extreme-aware continuation (matches engine/merge.py::merge_pivots_cont, 26/26 original panel)
      SPivot out[];
      ArrayResize(out, 1);
      out[0] = raw[0];
      int last = 0, cur = 1, i = 2;
      while(i < n)
        {
         double leg     = MathAbs(raw[cur].price - raw[last].price);
         double retrace = MathAbs(raw[i].price   - raw[cur].price);
         if(leg > 0.0 && retrace < ratio * leg)
           {
            if(i + 1 < n)
              {
               if(IsFurtherExtreme(raw[i + 1], raw[cur]))
                  cur = i + 1;
               i += 2;
              }
            else
              {
               int c = ArraySize(out);
               ArrayResize(out, c + 1);
               out[c] = raw[cur];
               cur = i;
               i += 1;
              }
           }
         else
           {
            int c = ArraySize(out);
            ArrayResize(out, c + 1);
            out[c] = raw[cur];
            last = cur;
            cur = i;
            i += 1;
           }
        }
      int c = ArraySize(out);
      ArrayResize(out, c + 1);
      out[c] = raw[cur];

      ArrayResize(merged, ArraySize(out));
      for(int j = 0; j < ArraySize(out); j++)
         merged[j] = out[j];
     }
   else if(InpMergeMode == MERGE_DROP_NEXT)
     {
      // Faithful port of engine/merge.py::merge_pivots_drop_next (legacy comparison only)
      for(int iter = 0; iter < 50; iter++)
        {
         int sz = ArraySize(merged);
         if(sz < 3)
            break;
         bool dropped = false;
         SPivot out[];
         ArrayResize(out, 1);
         out[0] = merged[0];

         int k = 1;
         while(k < sz - 1)
           {
            double leg     = MathAbs(merged[k].price - out[ArraySize(out) - 1].price);
            double retrace = MathAbs(merged[k + 1].price - merged[k].price);
            if(leg > 0.0 && retrace < ratio * leg)
              {
               k += 2;
               dropped = true;
               continue;
              }
            int c = ArraySize(out);
            ArrayResize(out, c + 1);
            out[c] = merged[k];
            k++;
           }
         while(k < sz)
           {
            int c = ArraySize(out);
            ArrayResize(out, c + 1);
            out[c] = merged[k];
            k++;
           }

         ArrayResize(merged, ArraySize(out));
         for(int j = 0; j < ArraySize(out); j++)
            merged[j] = out[j];
         if(!dropped)
            break;
        }
     }
   else
     {
      // MERGE_POST_FIXPOINT (Non-Original, comparison only)
      for(int iter = 0; iter < 50; iter++)
        {
         int sz = ArraySize(merged);
         if(sz < 3)
            break;
         bool changed = false;
         SPivot surv[];
         ArrayResize(surv, 1);
         surv[0] = merged[0];

         for(int k = 1; k < sz - 1; k++)
           {
            double base = MathAbs(merged[k].price - surv[ArraySize(surv) - 1].price);
            double retr = MathAbs(merged[k + 1].price - merged[k].price);
            if(base > 0.0 && retr < ratio * base)
              {
               changed = true;
               continue;
              }
            int cs = ArraySize(surv);
            ArrayResize(surv, cs + 1);
            surv[cs] = merged[k];
           }
         int cs = ArraySize(surv);
         ArrayResize(surv, cs + 1);
         surv[cs] = merged[sz - 1];

         ArrayResize(merged, ArraySize(surv));
         for(int i = 0; i < ArraySize(surv); i++)
            merged[i] = surv[i];
         if(!changed)
            break;
        }
     }
  }

//+------------------------------------------------------------------+
//| Percentile helper on sorted array                                |
//+------------------------------------------------------------------+
double GetPercentile(const double &sorted[], double pct)
  {
   int n = ArraySize(sorted);
   if(n == 0)
      return 0.0;
   if(n == 1)
      return sorted[0];
   double pos = (pct / 100.0) * (n - 1);
   int lo = (int)MathFloor(pos);
   int hi = (int)MathCeil(pos);
   if(lo < 0) lo = 0;
   if(hi >= n) hi = n - 1;
   double frac = pos - lo;
   return sorted[lo] * (1.0 - frac) + sorted[hi] * frac;
  }

//+------------------------------------------------------------------+
//| Compute 4-State Regime (CHOP, R2, ATR ratio, BBW squeeze)        |
//+------------------------------------------------------------------+
void ComputeRegime(const double &high[], const double &low[], const double &close[], int last_bar,
                   double &chop_val, double &r2_val, double &atr_ratio, bool &is_squeeze,
                   string &regime_label, color &regime_clr)
  {
   chop_val = 50.0;
   r2_val = 0.0;
   atr_ratio = 1.0;
   is_squeeze = false;
   regime_label = "N/A";
   regime_clr = clrSilver;

   int bp = MathMax(5, InpBbwPeriod);
   // Guard requires 2*bp bars so close[last_bar - shift - k] never reads a negative index
   int need = MathMax(MathMax(InpChopPeriod, InpRegPeriod), MathMax(InpAtrSlow, 2 * bp)) + 2;
   if(last_bar < need)
      return;

   // 1. Choppiness Index (CHOP)
   double sum_tr = 0.0;
   double max_h = -DBL_MAX, min_l = DBL_MAX;
   for(int i = last_bar - InpChopPeriod + 1; i <= last_bar; i++)
     {
      double tr = MathMax(high[i] - low[i],
                  MathMax(MathAbs(high[i] - close[i - 1]), MathAbs(low[i] - close[i - 1])));
      sum_tr += tr;
      if(high[i] > max_h) max_h = high[i];
      if(low[i] < min_l)  min_l = low[i];
     }
   if(max_h > min_l && sum_tr > 0.0)
      chop_val = 100.0 * MathLog10(sum_tr / (max_h - min_l)) / MathLog10((double)InpChopPeriod);

   // 2. Linear Regression R^2
   int rp = MathMax(5, InpRegPeriod);
   double sx = 0.0, sy = 0.0, sxx = 0.0, syy = 0.0, sxy = 0.0;
   for(int k = 0; k < rp; k++)
     {
      double x = (double)k;
      double y = close[last_bar - rp + 1 + k];
      sx += x; sy += y; sxx += x * x; syy += y * y; sxy += x * y;
     }
   double denom_x = rp * sxx - sx * sx;
   double denom_y = rp * syy - sy * sy;
   if(denom_x > 0.0 && denom_y > 0.0)
     {
      double r = (rp * sxy - sx * sy) / MathSqrt(denom_x * denom_y);
      r2_val = r * r;
     }

   // 3. ATR Fast / Slow Ratio
   double atr_f = 0.0, atr_s = 0.0;
   for(int i = last_bar - InpAtrFast + 1; i <= last_bar; i++)
      atr_f += MathMax(high[i] - low[i], MathMax(MathAbs(high[i] - close[i - 1]), MathAbs(low[i] - close[i - 1])));
   atr_f /= InpAtrFast;

   for(int i = last_bar - InpAtrSlow + 1; i <= last_bar; i++)
      atr_s += MathMax(high[i] - low[i], MathMax(MathAbs(high[i] - close[i - 1]), MathAbs(low[i] - close[i - 1])));
   atr_s /= InpAtrSlow;
   if(atr_s > 0.0)
      atr_ratio = atr_f / atr_s;

   // 4. BBW Squeeze (current BBW < 0.78 * avg BBW over bp bars)
   double cur_bbw = 0.0, avg_bbw = 0.0;
   for(int shift = 0; shift < bp; shift++)
     {
      int idx = last_bar - shift;
      double mean = 0.0;
      for(int k = 0; k < bp; k++)
         mean += close[idx - k];
      mean /= bp;
      double var = 0.0;
      for(int k = 0; k < bp; k++)
        {
         double d = close[idx - k] - mean;
         var += d * d;
        }
      double sd = MathSqrt(var / bp);
      double bbw = (mean > 0.0) ? (4.0 * sd / mean) : 0.0;
      if(shift == 0) cur_bbw = bbw;
      avg_bbw += bbw;
     }
   avg_bbw /= bp;
   is_squeeze = (avg_bbw > 0.0 && cur_bbw < 0.78 * avg_bbw);

   // 4-State Heuristic Classification (On-Chart Reference; differs from TSA Pair DNA)
   if(chop_val < 42.0 && r2_val >= 0.45 && atr_ratio >= 1.15)
     {
      regime_label = "[RED] Trend Expansion (Pause Martingale)";
      regime_clr   = clrTomato;
     }
   else if(is_squeeze && atr_ratio <= 0.85)
     {
      regime_label = "[YELLOW] Squeeze Coiling (Caution)";
      regime_clr   = clrGold;
     }
   else if(r2_val >= 0.35 && chop_val >= 42.0)
     {
      regime_label = "[BLUE] Sawtooth Slope (Trend-Aligned)";
      regime_clr   = clrDeepSkyBlue;
     }
   else
     {
      regime_label = "[GREEN] Range Box (Martingale Friendly)";
      regime_clr   = clrLimeGreen;
     }
  }

//+------------------------------------------------------------------+
//| Helper: Create or update label                                   |
//+------------------------------------------------------------------+
void DrawLabel(string name, int x, int y, string text, color clr, int font_sz, string font = "Consolas")
  {
   if(ObjectFind(0, name) < 0)
     {
      ObjectCreate(0, name, OBJ_LABEL, 0, 0, 0);
      ObjectSetInteger(0, name, OBJPROP_CORNER, InpCorner);
      ObjectSetInteger(0, name, OBJPROP_ANCHOR, ANCHOR_LEFT_UPPER);
      ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
     }
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, y);
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   ObjectSetString(0, name, OBJPROP_FONT, font);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, font_sz);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
  }

//+------------------------------------------------------------------+
//| Render On-Chart Scanner Panel                                    |
//+------------------------------------------------------------------+
void RenderPanel(int bars_scanned, const SWave &waves[],
                 double chop_val, double r2_val, double atr_ratio,
                 string regime_label, color regime_clr)
  {
   if(!InpShowPanel)
     {
      CleanupObjects();
      return;
     }

   int nw = ArraySize(waves);
   double amps[];
   ArrayResize(amps, nw);
   double sum_pips = 0.0, sum_bars = 0.0;
   double min_pips = (nw > 0) ? DBL_MAX : 0.0;
   double max_pips = 0.0;

   for(int i = 0; i < nw; i++)
     {
      amps[i] = waves[i].pips;
      sum_pips += waves[i].pips;
      sum_bars += waves[i].bars;
      if(waves[i].pips < min_pips) min_pips = waves[i].pips;
      if(waves[i].pips > max_pips) max_pips = waves[i].pips;
     }
   ArraySort(amps);

   double avg_pips = (nw > 0) ? (sum_pips / nw) : 0.0;
   double avg_bars = (nw > 0) ? (sum_bars / nw) : 0.0;
   double p_b1     = GetPercentile(amps, InpBand1Pct);
   double p_b2     = GetPercentile(amps, InpBand2Pct);

   int c_b1 = 0, c_b2 = 0, c_b3 = 0;
   for(int i = 0; i < nw; i++)
     {
      if(amps[i] <= p_b1) c_b1++;
      else if(amps[i] <= p_b2) c_b2++;
      else c_b3++;
     }

   // Martingale progressive step schedule
   int layers = MathMax(2, MathMin(10, InpMartLayers));
   double step1 = MathMax(5.0, MathRound(p_b1 * InpFirstStepRatio));
   double steps[];
   double cums[];
   ArrayResize(steps, layers);
   ArrayResize(cums, layers);
   steps[0] = 0.0;
   cums[0]  = 0.0;
   double cur_step = step1;
   for(int L = 1; L < layers; L++)
     {
      steps[L] = MathRound(cur_step);
      cums[L]  = cums[L - 1] + steps[L];
      cur_step *= InpStepMultiplier;
     }
   double total_cov = cums[layers - 1];
   double cov_pct_max = (max_pips > 0.0) ? (100.0 * total_cov / max_pips) : 0.0;

   // Build lines
   string lines[];
   color  clrs[];
   int    idx = 0;

   string range_tag = (InpScanMode == SCAN_ALL_BARS) ? "All Bars" :
                      (InpScanMode == SCAN_PAST_BARS ? StringFormat("Past %d", InpPastBars) :
                       TimeToString(InpStartDate, TIME_DATE) + "->" + TimeToString(InpEndDate, TIME_DATE));
   string merge_tag = (InpMergeMode == MERGE_CONT) ? "CONT" :
                      (InpMergeMode == MERGE_DROP_NEXT ? "DROP_NEXT" : "POST_CMP");

   ArrayResize(lines, 24);
   ArrayResize(clrs, 24);

   lines[idx] = StringFormat("MARTINGALE SCANNER v1.1 (%d)(%d)(%d)(%.0f%% %s) | %s %s",
                             InpDepth, InpDeviation, InpBackstep, InpMergePct, merge_tag, _Symbol, TfToStr(_Period));
   clrs[idx++] = clrGold;

   lines[idx] = StringFormat("Range: %s | Bars: %d | Pip: %.5f", range_tag, bars_scanned, g_PipSize);
   clrs[idx++] = clrSilver;

   lines[idx] = "------------------------------------------------------";
   clrs[idx++] = InpPanelBorder;

   lines[idx] = StringFormat("Segments: %d | Avg: %.1fp (%.1f bars)", nw, avg_pips, avg_bars);
   clrs[idx++] = InpTextColor;

   lines[idx] = StringFormat("Total: %.0fp | Longest: %.1fp | Shortest: %.1fp", sum_pips, max_pips, min_pips);
   clrs[idx++] = InpTextColor;

   lines[idx] = "------------------------------------------------------";
   clrs[idx++] = InpPanelBorder;

   lines[idx] = StringFormat("Band1 (0-%.0f%%):  0.0 -> %6.1f p  (%d segs)", InpBand1Pct, p_b1, c_b1);
   clrs[idx++] = clrLimeGreen;

   lines[idx] = StringFormat("Band2 (%.0f-%.0f%%): %5.1f -> %6.1f p  (%d segs)", InpBand1Pct, InpBand2Pct, p_b1, p_b2, c_b2);
   clrs[idx++] = clrGold;

   lines[idx] = StringFormat("Band3 (Top %.0f%%): %5.1f -> %6.1f p  (%d segs)", 100.0 - InpBand2Pct, p_b2, max_pips, c_b3);
   clrs[idx++] = clrTomato;

   lines[idx] = "------------------------------------------------------";
   clrs[idx++] = InpPanelBorder;

   string step_str = StringFormat("Martingale %dL (x%.2f) Step:", layers, InpStepMultiplier);
   for(int L = 1; L < layers; L++)
      step_str += StringFormat(" %.0f", steps[L]);
   lines[idx] = step_str;
   clrs[idx++] = clrAqua;

   lines[idx] = StringFormat("Total Coverage: %.0fp (%.0f%% of Max | P%.0f=%.0fp)",
                             total_cov, cov_pct_max, InpBand2Pct, p_b2);
   clrs[idx++] = (total_cov >= p_b2) ? clrLimeGreen : clrOrange;

   if(InpShowRegime)
     {
      lines[idx] = "------------------------------------------------------";
      clrs[idx++] = InpPanelBorder;

      lines[idx] = StringFormat("CHOP(%d): %.1f | R2(%d): %.2f | ATR: %.2fx",
                                InpChopPeriod, chop_val, InpRegPeriod, r2_val, atr_ratio);
      clrs[idx++] = clrSilver;

      lines[idx] = "Regime: " + regime_label;
      clrs[idx++] = regime_clr;
     }

   // Draw background rectangle
   int line_h = InpFontSize + 7;
   int pad_x = 12, pad_y = 10;
   int box_w = MathMax(450, (int)(InpFontSize * 50));
   int box_h = idx * line_h + pad_y * 2;

   string bg_name = g_Prefix + "BG";
   if(ObjectFind(0, bg_name) < 0)
     {
      ObjectCreate(0, bg_name, OBJ_RECTANGLE_LABEL, 0, 0, 0);
      ObjectSetInteger(0, bg_name, OBJPROP_CORNER, InpCorner);
      ObjectSetInteger(0, bg_name, OBJPROP_BORDER_TYPE, BORDER_FLAT);
      ObjectSetInteger(0, bg_name, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, bg_name, OBJPROP_HIDDEN, true);
     }
   ObjectSetInteger(0, bg_name, OBJPROP_XDISTANCE, InpOffsetX);
   ObjectSetInteger(0, bg_name, OBJPROP_YDISTANCE, InpOffsetY);
   ObjectSetInteger(0, bg_name, OBJPROP_XSIZE, box_w);
   ObjectSetInteger(0, bg_name, OBJPROP_YSIZE, box_h);
   ObjectSetInteger(0, bg_name, OBJPROP_BGCOLOR, InpPanelBg);
   ObjectSetInteger(0, bg_name, OBJPROP_COLOR, InpPanelBorder);

   for(int i = 0; i < idx; i++)
      DrawLabel(g_Prefix + "L_" + IntegerToString(i), InpOffsetX + pad_x, InpOffsetY + pad_y + i * line_h, lines[i], clrs[i], InpFontSize);
  }

//+------------------------------------------------------------------+
//| Indicator initialization                                         |
//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpDepth < 2 || InpBackstep < 1 || InpBackstep >= InpDepth)
     {
      PrintFormat("MartingaleScanner v1.1 ERROR: Invalid ZigZag params (Depth=%d, Backstep=%d; require Depth>=2 and 1<=Backstep<Depth)",
                  InpDepth, InpBackstep);
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpMergePct < 0.0 || InpMergePct > 100.0)
     {
      PrintFormat("MartingaleScanner v1.1 ERROR: InpMergePct=%.2f out of range [0, 100]", InpMergePct);
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpBand1Pct <= 0.0 || InpBand1Pct >= InpBand2Pct || InpBand2Pct >= 100.0)
     {
      PrintFormat("MartingaleScanner v1.1 ERROR: Invalid Band percentiles (Band1=%.1f, Band2=%.1f)", InpBand1Pct, InpBand2Pct);
      return INIT_PARAMETERS_INCORRECT;
     }

   g_PipSize = DetectPipSize();
   SetIndexBuffer(0, g_WaveBuf, INDICATOR_DATA);
   PlotIndexSetDouble(0, PLOT_EMPTY_VALUE, 0.0);
   PlotIndexSetInteger(0, PLOT_LINE_COLOR, InpWaveColor);
   PlotIndexSetInteger(0, PLOT_LINE_WIDTH, InpWaveWidth);
   PlotIndexSetInteger(0, PLOT_DRAW_TYPE, InpDrawZigZag ? DRAW_SECTION : DRAW_NONE);

   IndicatorSetString(INDICATOR_SHORTNAME,
      StringFormat("MartingaleScanner_v1.1(%d,%d,%d,%.0f%%)", InpDepth, InpDeviation, InpBackstep, InpMergePct));
   g_LastCalcBar = 0;
   return INIT_SUCCEEDED;
  }

//+------------------------------------------------------------------+
//| Indicator deinitialization                                       |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   CleanupObjects();
  }

//+------------------------------------------------------------------+
//| Main calculation                                                 |
//+------------------------------------------------------------------+
int OnCalculate(const int rates_total,
                const int prev_calculated,
                const datetime &time[],
                const double &open[],
                const double &high[],
                const double &low[],
                const double &close[],
                const long &tick_volume[],
                const long &volume[],
                const int &spread[])
  {
   if(rates_total < InpDepth + 10)
      return 0;

   // Recalculate on first load or new bar (zero CPU waste on intra-bar ticks)
   if(prev_calculated > 0 && time[rates_total - 1] == g_LastCalcBar)
      return rates_total;
   g_LastCalcBar = time[rates_total - 1];

   // Determine scan range [start_idx .. end_idx] (non-series: 0 = oldest, rates_total-1 = newest)
   int start_idx = 0;
   int end_idx   = rates_total - 1;

   if(InpScanMode == SCAN_PAST_BARS)
     {
      start_idx = MathMax(0, rates_total - MathMax(50, InpPastBars));
     }
   else if(InpScanMode == SCAN_DATE_RANGE)
     {
      start_idx = -1;
      end_idx   = -1;
      for(int i = 0; i < rates_total; i++)
        {
         if(time[i] >= InpStartDate && start_idx < 0)
            start_idx = i;
         if(time[i] <= InpEndDate)
            end_idx = i;
        }
      if(start_idx < 0 || end_idx <= start_idx)
        {
         start_idx = MathMax(0, rates_total - 500);
         end_idx   = rates_total - 1;
        }
     }

   // Compute Raw ZigZag + Merge%
   SPivot raw_pivots[];
   SPivot merged_pivots[];
   ComputeRawZigZag(high, low, start_idx, end_idx, raw_pivots);
   MergePivots(raw_pivots, merged_pivots);

   // Fill ZigZag plot buffer
   ArrayInitialize(g_WaveBuf, 0.0);
   int mp = ArraySize(merged_pivots);
   for(int i = 0; i < mp; i++)
     {
      int b = merged_pivots[i].bar;
      if(b >= 0 && b < rates_total)
         g_WaveBuf[b] = merged_pivots[i].price;
     }

   // Build Wave list
   SWave waves[];
   int nw = MathMax(0, mp - 1);
   ArrayResize(waves, nw);
   for(int i = 0; i < nw; i++)
     {
      waves[i].start_bar = merged_pivots[i].bar;
      waves[i].end_bar   = merged_pivots[i + 1].bar;
      waves[i].bars      = waves[i].end_bar - waves[i].start_bar;
      waves[i].pips      = MathAbs(merged_pivots[i + 1].price - merged_pivots[i].price) / g_PipSize;
     }

   // Compute 4-State Regime on latest closed bar
   double chop_val, r2_val, atr_ratio;
   bool is_squeeze;
   string regime_label;
   color regime_clr;
   ComputeRegime(high, low, close, MathMax(0, rates_total - 2),
                 chop_val, r2_val, atr_ratio, is_squeeze, regime_label, regime_clr);

   RenderPanel(end_idx - start_idx + 1, waves, chop_val, r2_val, atr_ratio, regime_label, regime_clr);
   ChartRedraw(0);
   return rates_total;
  }
//+------------------------------------------------------------------+
