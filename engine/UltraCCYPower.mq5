//+------------------------------------------------------------------+
//|  UltraCCYPower.mq5                                               |
//|  Name: UltraCCYPower (owner naming 2026-12-15); formerly         |
//|  CurrencyPower_count_v1; history stays as v1.00.                 |
//|                                                                  |
//|  MT5 indicator: 9-currency strength from the ORIGINAL COUNT      |
//|  model, not the RSI/ATR% weighting used by CurrencyPower_v3.     |
//|                                                                  |
//|      Power_c = 9 * SUM(u_c) / (9 * N_c)   ==   SUM(u_c) / N_c    |
//|                                                                  |
//|      u_c  = 0..C  (how many of the previous C closes this        |
//|                    instrument closed higher; a tie counts 0)     |
//|      C    = 9     (fixed; decoded from 50 PowerHistory .dat)     |
//|      N_c  = how many instruments the currency appears in         |
//|             USD/EUR/JPY/GBP/AUD = 8                              |
//|             CAD/CHF/NZD         = 7                              |
//|             XAU                 = 5                              |
//|             (total 8*5 + 7*3 + 5 = 66 = 33 instruments * 2)      |
//|                                                                  |
//|  Structure invariant:  SUM_c Power_c * N_c  ==  9 * 33  =  297    |
//|  Quantisation: HALF-UP to 2dp (banker's rounding gets 156/180)   |
//|                                                                  |
//|  Why this file is separate from CurrencyPower_v3.mq5:            |
//|  v3.13 is still in service and uses the WRONG formula for this   |
//|  purpose. v1 keeps the v3 panel/plot shell but replaces the      |
//|  maths. v2 only has to replace CalcPairUnit() when the remaining |
//|  "~1 unit" root cause (u_c definition or denominator weight) is  |
//|  settled -- nothing else in this file should need to change.     |
//+------------------------------------------------------------------+
#property copyright "ZCODE for Alvin (TSA)"
#property version   "1.00"
#property strict
#property indicator_separate_window
#property indicator_buffers 9
#property indicator_plots   9

#property indicator_type1  DRAW_LINE
#property indicator_color1 clrDarkGoldenrod
#property indicator_width1 2
#property indicator_label1 "XAU"
#property indicator_type2  DRAW_LINE
#property indicator_color2 clrDodgerBlue
#property indicator_width2 2
#property indicator_label2 "USD"
#property indicator_type3  DRAW_LINE
#property indicator_color3 clrOrangeRed
#property indicator_width3 2
#property indicator_label3 "EUR"
#property indicator_type4  DRAW_LINE
#property indicator_color4 clrSeaGreen
#property indicator_width4 2
#property indicator_label4 "JPY"
#property indicator_type5  DRAW_LINE
#property indicator_color5 clrMediumPurple
#property indicator_width5 2
#property indicator_label5 "GBP"
#property indicator_type6  DRAW_LINE
#property indicator_color6 clrChocolate
#property indicator_width6 2
#property indicator_label6 "AUD"
#property indicator_type7  DRAW_LINE
#property indicator_color7 clrTeal
#property indicator_width7 2
#property indicator_label7 "CAD"
#property indicator_type8  DRAW_LINE
#property indicator_color8 clrDeepPink
#property indicator_width8 2
#property indicator_label8 "CHF"
#property indicator_type9  DRAW_LINE
#property indicator_color9 clrGray
#property indicator_width9 2
#property indicator_label9 "NZD"

//--- 1. Core Formula
input group "=== 1. Core Formula ==="
input int  InpLookbackBars = 500;   // Bars to compute (max 20000)

//--- 2. Universe & Timeframe
input group "=== 2. Universe & Timeframe ==="
input ENUM_TIMEFRAMES InpPairTF = PERIOD_H1;   // Pair timeframe (M15/M30/H1/H4/D1)
input bool InpRequireFullUniverse = true;      // Abort if any of the 33 instruments is missing
input bool InpIncludeFormingBar   = false;     // Panel reads the forming bar (ticks move it)

//--- 3. Panel & Display
input group "=== 3. Panel & Display ==="
input bool  InpShowPanel  = true;            // Show on-chart panel
input int   InpPanelX     = 8;               // Panel X offset (px)
input int   InpPanelY     = 18;              // Panel Y offset (px)
input int   InpFontSize   = 9;               // Panel font size
input color InpPanelBg    = C'18,22,30';     // Panel background
input color InpPanelBorder= C'60,74,98';     // Panel border
input color InpTextColor  = clrWhiteSmoke;   // Panel text

//--- 4. Diagnostics
input group "=== 4. Diagnostics ==="
input bool InpVerbose    = false;            // Print the 66 lattice points + resolution report
input bool InpAlertOnExtremes = false;       // Alert when a currency crosses 8.00 / 1.00

//+------------------------------------------------------------------+
//| Fixed model constants -- deliberately NOT inputs.                |
//| C is decoded from 50 PowerHistory .dat files and does not vary   |
//| with Period; N_c is the pinned 33-instrument universe. Making    |
//| either adjustable is how the parity work went wrong before.      |
//+------------------------------------------------------------------+
#define COMPARE_COUNT  9
#define UNIVERSE_SIZE  33
#define N_CURRENCIES   9

string   g_CCY[N_CURRENCIES] = {"XAU","USD","EUR","JPY","GBP","AUD","CAD","CHF","NZD"};
int      g_N[N_CURRENCIES]   = {5, 8, 8, 8, 8, 8, 7, 7, 7};
string   g_Prefix            = "UCP1_";

//: The 28 fiat pairs, verbatim from CurrencyPower_v3.mq5 Pairs[28][2].
string g_Pairs[28][2] =
  {
   {"EUR","USD"},{"GBP","USD"},{"AUD","USD"},{"NZD","USD"},
   {"USD","JPY"},{"USD","CHF"},{"USD","CAD"},
   {"EUR","GBP"},{"EUR","JPY"},{"EUR","CHF"},{"EUR","AUD"},{"EUR","CAD"},{"EUR","NZD"},
   {"GBP","JPY"},{"GBP","CHF"},{"GBP","AUD"},{"GBP","CAD"},{"GBP","NZD"},
   {"AUD","JPY"},{"AUD","CHF"},{"AUD","CAD"},{"AUD","NZD"},
   {"NZD","JPY"},{"NZD","CHF"},{"NZD","CAD"},
   {"CAD","JPY"},{"CAD","CHF"},{"CHF","JPY"}
  };

//: Gold crosses the broker actually lists (the other 3 of GoldQ[7] do not exist,
//: which is exactly why N_XAU is 5 and not 8).
string g_GoldCross[4] = {"XAUEUR","XAUGBP","XAUAUD","XAUJPY"};

//: One resolved instrument.
struct SInst
  {
   string sym;      // broker symbol actually used
   int    base;     // index into g_CCY that receives +u
   int    quote;    // index into g_CCY that receives +(C-u)
   bool   rev;      // true when broker symbol is QUOTEBASE (u must be counted with '<')
   bool   ok;       // resolved
  };

SInst    g_inst[UNIVERSE_SIZE];
int      g_resolved = 0;
int      g_missing  = 0;
string   g_missingList = "";
bool     g_ready = false;

double   B0[],B1[],B2[],B3[],B4[],B5[],B6[],B7[],B8[];
double   g_lastPw[N_CURRENCIES];
double   g_prevPw[N_CURRENCIES];
double   g_slope[N_CURRENCIES];
bool     g_have[N_CURRENCIES];
bool     g_show[N_CURRENCIES];
int      g_sub   = -1;
datetime g_lastBar = 0;

//+------------------------------------------------------------------+
//| HALF-UP quantisation to 2dp.                                     |
//|                                                                  |
//| Python's round() is banker's rounding and only matches 156/180   |
//| truth cells; the original panel is half-up (180/180). MQL5 has   |
//| no Decimal, so add 0.5 before flooring. The 1e-9 guards the      |
//| exact-tie cases (k/8 gives x.5 for odd k) against binary noise.   |
//+------------------------------------------------------------------+
double HalfUp2(const double v)
  {
   if(v >= 0.0)
      return MathFloor(v * 100.0 + 0.5 + 1e-9) / 100.0;
   return -MathFloor(-v * 100.0 + 0.5 + 1e-9) / 100.0;
  }

int Idx(const string c)
  {
   for(int i = 0; i < N_CURRENCIES; i++)
      if(g_CCY[i] == c)
         return i;
   return -1;
  }

//+------------------------------------------------------------------+
//| Broker symbol lookup: tolerate common suffixes and reversed      |
//| quotes. Same matching rules as CurrencyPower_v3.mq5 FindSym().    |
//+------------------------------------------------------------------+
string FindSym(const string base, const string quote, bool &rev)
  {
   string want = base + quote, back = quote + base;
   int total = SymbolsTotal(false);
   for(int i = 0; i < total; i++)
     {
      string s = SymbolName(i, false);
      string c = s;
      StringToUpper(c);
      StringReplace(c, ".R", "");
      StringReplace(c, ".RAW", "");
      StringReplace(c, ".M", "");
      StringReplace(c, "M", "");
      StringReplace(c, ".", "");
      if(c == want) { rev = false; return s; }
      if(c == back) { rev = true;  return s; }
     }
   rev = false;
   return "";
  }

//+------------------------------------------------------------------+
//| u for one instrument at one bar.                                 |
//|                                                                  |
//| This is the SINGLE function v2 will replace. It takes a price    |
//| series (series-indexed: 0 = newest) and a shift, and answers     |
//| "how many of the previous COMPARE_COUNT closes did this          |
//| instrument close above?"                                         |
//|                                                                  |
//| Returns -1 when there is not enough history -- never fabricates  |
//| a neutral 0.                                                     |
//|                                                                  |
//| `rev` = the broker symbol is the inverse of the intended pair,   |
//| so "the pair went up" means "this symbol went down": count with  |
//| '<'. A tie counts 0 in both directions, which is the documented  |
//| convention, so u_normal + u_rev = C - ties.                      |
//|                                                                  |
//| `buf` holds every instrument back to back (MQL5 has no array of   |
//| arrays); `off` is this instrument's first slot, `len` its length  |
//| and `shift` the bar offset inside it, so the price is always      |
//| buf[off + shift]. `len` is passed explicitly because the flat      |
//| buffer's own bound would let one instrument read into the next.    |
//+------------------------------------------------------------------+
int CalcPairUnit(const double &buf[], const int off, const int len,
                 const int shift, const bool rev)
  {
   if(shift < 0 || shift + COMPARE_COUNT >= len)
      return -1;
   double cur = buf[off + shift];
   if(cur == EMPTY_VALUE || cur <= 0.0)
      return -1;
   int u = 0;
   for(int j = 1; j <= COMPARE_COUNT; j++)
     {
      double prev = buf[off + shift + j];
      if(prev == EMPTY_VALUE || prev <= 0.0)
         return -1;
      if(rev) { if(cur < prev) u++; }
      else    { if(cur > prev) u++; }
     }
   return u;
  }

//+------------------------------------------------------------------+
//| Resolve all 33 instruments and verify the N_c table.             |
//|                                                                  |
//| The divisor is the pinned constant, but if the broker cannot     |
//| supply the exact 33-symbol universe we refuse to start rather    |
//| than silently recomputing N_c -- that silent change is precisely |
//| what made earlier parity attempts unmatchable.                   |
//+------------------------------------------------------------------+
bool BuildUniverse()
  {
   g_resolved = 0;
   g_missing = 0;
   g_missingList = "";

   for(int p = 0; p < 28; p++)
     {
      bool rev = false;
      string s = FindSym(g_Pairs[p][0], g_Pairs[p][1], rev);
      g_inst[p].sym   = s;
      g_inst[p].base  = Idx(g_Pairs[p][0]);
      g_inst[p].quote = Idx(g_Pairs[p][1]);
      g_inst[p].rev   = rev;
      g_inst[p].ok    = (s != "");
      if(s != "") { SymbolSelect(s, true); g_resolved++; }
      else        { g_missing++; g_missingList += g_Pairs[p][0] + g_Pairs[p][1] + " "; }
     }

   // XAUUSD (index 28)
   {
      bool rev = false;
      string s = FindSym("XAU", "USD", rev);
      g_inst[28].sym   = s;
      g_inst[28].base  = Idx("XAU");
      g_inst[28].quote = Idx("USD");
      g_inst[28].rev   = rev;
      g_inst[28].ok    = (s != "");
      if(s != "") { SymbolSelect(s, true); g_resolved++; }
      else        { g_missing++; g_missingList += "XAUUSD "; }
   }

   // 4 gold crosses (indices 29..32)
   for(int g = 0; g < 4; g++)
     {
      int k = 29 + g;
      string q = StringSubstr(g_GoldCross[g], 3);
      bool rev = false;
      string s = FindSym("XAU", q, rev);
      g_inst[k].sym   = s;
      g_inst[k].base  = Idx("XAU");
      g_inst[k].quote = Idx(q);
      g_inst[k].rev   = rev;
      g_inst[k].ok    = (s != "");
      if(s != "") { SymbolSelect(s, true); g_resolved++; }
      else        { g_missing++; g_missingList += g_GoldCross[g] + " "; }
     }

   // Verify the constant N_c table against the universe we actually resolved.
   int derived[N_CURRENCIES];
   ArrayInitialize(derived, 0);
   for(int i = 0; i < UNIVERSE_SIZE; i++)
     {
      if(!g_inst[i].ok)
         continue;
      if(g_inst[i].base  >= 0) derived[g_inst[i].base]++;
      if(g_inst[i].quote >= 0) derived[g_inst[i].quote]++;
     }
   bool countsOk = true;
   string diff = "";
   for(int c = 0; c < N_CURRENCIES; c++)
      if(derived[c] != g_N[c])
        {
         countsOk = false;
         diff += StringFormat(" %s derived=%d pinned=%d;", g_CCY[c], derived[c], g_N[c]);
        }

   PrintFormat("UCP v1.00: universe %d/%d resolved, C=%d, TF=%s",
               g_resolved, UNIVERSE_SIZE, COMPARE_COUNT, EnumToString(InpPairTF));
   if(g_missing > 0)
      PrintFormat("UCP v1.00: MISSING %d -> %s", g_missing, g_missingList);
   if(!countsOk)
      PrintFormat("UCP v1.00: N_c MISMATCH ->%s", diff);
   else
      PrintFormat("UCP v1.00: N_c table verified (8,8,8,8,8,7,7,7,5 = 66)");

   return (g_resolved == UNIVERSE_SIZE && countsOk);
  }

//+------------------------------------------------------------------+
//| Print every k/N lattice point so the half-up rule can be audited  |
//| against engine/count_power.py::quantise without a chart.          |
//+------------------------------------------------------------------+
void DumpLattice()
  {
   int printed = 0, bad = 0;
   for(int c = 0; c < N_CURRENCIES; c++)
     {
      int n = g_N[c];
      string row = g_CCY[c] + " (N=" + IntegerToString(n) + "):";
      for(int k = 0; k <= n; k++)
        {
         double raw = (double)k / (double)n;
         double q   = HalfUp2(raw);
         // independent half-up reference, done with integers only
         int hundredths = (200 * k + n) / (2 * n);
         double ref = hundredths / 100.0;
         if(MathAbs(q - ref) > 1e-12)
           {
            bad++;
            PrintFormat("  LATTICE MISMATCH %s k=%d q=%.4f ref=%.4f", g_CCY[c], k, q, ref);
           }
         row += " " + DoubleToString(q, 2);
         printed++;
        }
      Print(row);
     }
   PrintFormat("UCP v1.00: lattice points=%d half-up mismatches=%d", printed, bad);
  }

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

void SetLbl(const string nm, const int x, const int y, const string txt,
            const color clr, const int fs, const string font = "Courier New")
  {
   if(ObjectFind(0, nm) < 0)
      ObjectCreate(0, nm, OBJ_LABEL, g_sub, 0, 0);
   ObjectSetInteger(0, nm, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, nm, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, nm, OBJPROP_YDISTANCE, y);
   ObjectSetString(0, nm, OBJPROP_TEXT, txt);
   ObjectSetInteger(0, nm, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, nm, OBJPROP_FONTSIZE, fs);
   ObjectSetString(0, nm, OBJPROP_FONT, font);
   ObjectSetInteger(0, nm, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, nm, OBJPROP_HIDDEN, false);
   ObjectSetInteger(0, nm, OBJPROP_ZORDER, 21);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   SetIndexBuffer(0, B0, INDICATOR_DATA);
   SetIndexBuffer(1, B1, INDICATOR_DATA);
   SetIndexBuffer(2, B2, INDICATOR_DATA);
   SetIndexBuffer(3, B3, INDICATOR_DATA);
   SetIndexBuffer(4, B4, INDICATOR_DATA);
   SetIndexBuffer(5, B5, INDICATOR_DATA);
   SetIndexBuffer(6, B6, INDICATOR_DATA);
   SetIndexBuffer(7, B7, INDICATOR_DATA);
   SetIndexBuffer(8, B8, INDICATOR_DATA);
   ArraySetAsSeries(B0, true);
   ArraySetAsSeries(B1, true);
   ArraySetAsSeries(B2, true);
   ArraySetAsSeries(B3, true);
   ArraySetAsSeries(B4, true);
   ArraySetAsSeries(B5, true);
   ArraySetAsSeries(B6, true);
   ArraySetAsSeries(B7, true);
   ArraySetAsSeries(B8, true);

   IndicatorSetInteger(INDICATOR_DIGITS, 2);
   IndicatorSetInteger(INDICATOR_LEVELS, 3);
   IndicatorSetDouble(INDICATOR_LEVELVALUE, 0, 3.0);
   IndicatorSetDouble(INDICATOR_LEVELVALUE, 1, 4.5);
   IndicatorSetDouble(INDICATOR_LEVELVALUE, 2, 6.0);
   IndicatorSetString(INDICATOR_SHORTNAME, "Ultra CCY Power v1.00");

   for(int i = 0; i < 9; i++)
      PlotIndexSetInteger(i, PLOT_SHOW_DATA, false);

   ArrayInitialize(g_lastPw, EMPTY_VALUE);
   ArrayInitialize(g_prevPw, EMPTY_VALUE);
   ArrayInitialize(g_slope, 0.0);
   for(int i = 0; i < N_CURRENCIES; i++)
     {
      g_show[i] = true;
      g_have[i] = false;
     }

   g_sub = ChartWindowFind(0, "Ultra CCY Power v1.00");

   if(InpLookbackBars < 50 || InpLookbackBars > 20000)
     {
      PrintFormat("UCP: InpLookbackBars=%d out of range [50,20000]", InpLookbackBars);
      return(INIT_PARAMETERS_INCORRECT);
     }

   bool ok = BuildUniverse();
   if(!ok && InpRequireFullUniverse)
     {
      PrintFormat("UCP: refusing to start -- the count model is pinned to %d instruments "
                  "and N_c=(8,8,8,8,8,7,7,7,5). Missing: %s",
                  UNIVERSE_SIZE, g_missingList);
      return(INIT_PARAMETERS_INCORRECT);
     }
   if(!ok)
      Print("UCP: WARNING running on a partial universe -- power values are NOT comparable to truth");

   if(InpVerbose)
      DumpLattice();

   EventSetTimer(2);
   g_ready = false;
   g_lastBar = 0;
   return(INIT_SUCCEEDED);
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   EventKillTimer();
   CleanupObjects();
   ChartRedraw(0);
  }

//+------------------------------------------------------------------+
void OnTimer()
  {
   // Panel refresh only; the values themselves are tick driven via OnCalculate.
   if(!InpShowPanel)
      return;
   DrawPanel();
   ChartRedraw(0);
  }

//+------------------------------------------------------------------+
//| Read the pair-TF close series for one instrument into a flat      |
//| buffer at `off`. Series order: buf[off + 0] is the newest bar.    |
//| Returns the number of bars copied, or 0 on failure.               |
//+------------------------------------------------------------------+
int CopySeries(const string sym, const ENUM_TIMEFRAMES tf, const int need,
               double &buf[], const int off)
  {
   double tmp[];
   ArraySetAsSeries(tmp, true);
   int got = CopyClose(sym, tf, 0, need, tmp);
   if(got < need)
      return 0;
   for(int i = 0; i < need; i++)
      buf[off + i] = tmp[i];
   return got;
  }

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
   if(rates_total < 10)
      return(0);

   // Recompute on the first call, on a new bar, and (when the panel shows the
   // forming bar) on every tick. Otherwise return early -- a count model on
   // closed bars cannot change intra-bar, so recomputing 33 series per tick
   // would be pure waste.
   bool newBar = (time[rates_total - 1] != g_lastBar);
   if(prev_calculated > 0 && !newBar && !InpIncludeFormingBar)
      return(rates_total);
   g_lastBar = time[rates_total - 1];

   // Uniform history depth: the shortest instrument decides, because a
   // currency whose partner has fewer bars must not be silently dropped.
   int maxCompute = InpLookbackBars;
   if(maxCompute > rates_total - 1)
      maxCompute = rates_total - 1;

   int shortest = maxCompute;
   for(int i = 0; i < UNIVERSE_SIZE; i++)
     {
      if(!g_inst[i].ok)
         continue;
      int b = Bars(g_inst[i].sym, InpPairTF);
      int usable = b - COMPARE_COUNT - 1;
      if(usable < shortest)
         shortest = usable;
     }
   if(shortest <= 0)
     {
      PrintFormat("UCP: not enough history on %s (shortest usable=%d)", EnumToString(InpPairTF), shortest);
      return(rates_total);
     }
   int limit = MathMin(maxCompute, shortest);
   int need  = limit + COMPARE_COUNT + 1;

   // Pull every series once (33 CopyClose calls) into one flat buffer
   // (MQL5 cannot hold an array of dynamic arrays).
   double buf[];
   ArrayResize(buf, UNIVERSE_SIZE * need);
   ArrayInitialize(buf, EMPTY_VALUE);
   int    have[UNIVERSE_SIZE];
   for(int i = 0; i < UNIVERSE_SIZE; i++)
     {
      have[i] = 0;
      if(!g_inst[i].ok)
         continue;
      have[i] = CopySeries(g_inst[i].sym, InpPairTF, need, buf, i * need);
     }

   // Clear anything we will not fill.
   for(int i = limit; i < rates_total; i++)
     {
      B0[i] = EMPTY_VALUE; B1[i] = EMPTY_VALUE; B2[i] = EMPTY_VALUE;
      B3[i] = EMPTY_VALUE; B4[i] = EMPTY_VALUE; B5[i] = EMPTY_VALUE;
      B6[i] = EMPTY_VALUE; B7[i] = EMPTY_VALUE; B8[i] = EMPTY_VALUE;
     }

   double pw[N_CURRENCIES];

   for(int i = limit - 1; i >= 0; i--)
     {
      // Map the chart bar to the pair-TF bar. When the two timeframes agree
      // this is the identity, which is the normal case.
      int ps = i;
      if(InpPairTF != (ENUM_TIMEFRAMES)_Period)
        {
         ps = iBarShift(_Symbol, InpPairTF, time[rates_total - 1 - i], false);
         if(ps < 0)
           {
            B0[i] = EMPTY_VALUE; B1[i] = EMPTY_VALUE; B2[i] = EMPTY_VALUE;
            B3[i] = EMPTY_VALUE; B4[i] = EMPTY_VALUE; B5[i] = EMPTY_VALUE;
            B6[i] = EMPTY_VALUE; B7[i] = EMPTY_VALUE; B8[i] = EMPTY_VALUE;
            continue;
           }
        }

      ComputePowerAt(buf, need, have, ps, pw);

      B0[i] = pw[0]; B1[i] = pw[1]; B2[i] = pw[2];
      B3[i] = pw[3]; B4[i] = pw[4]; B5[i] = pw[5];
      B6[i] = pw[6]; B7[i] = pw[7]; B8[i] = pw[8];
     }

   // Panel reads the latest CLOSED bar (index 1) unless told otherwise: the
   // truth model compares closed bars only, so index 0 is a forming bar.
   int pi = InpIncludeFormingBar ? 0 : 1;
   double panelPw[N_CURRENCIES];
   panelPw[0] = B0[pi]; panelPw[1] = B1[pi]; panelPw[2] = B2[pi];
   panelPw[3] = B3[pi]; panelPw[4] = B4[pi]; panelPw[5] = B5[pi];
   panelPw[6] = B6[pi]; panelPw[7] = B7[pi]; panelPw[8] = B8[pi];

   bool anyData = false;
   for(int c = 0; c < N_CURRENCIES; c++)
      if(panelPw[c] != EMPTY_VALUE)
         anyData = true;

   if(anyData)
     {
      for(int c = 0; c < N_CURRENCIES; c++)
        {
         double prev = g_have[c] ? g_lastPw[c] : EMPTY_VALUE;
         g_prevPw[c] = prev;
         g_lastPw[c] = panelPw[c];
         g_have[c]   = (panelPw[c] != EMPTY_VALUE);
         g_slope[c]  = (g_have[c] && prev != EMPTY_VALUE) ? (panelPw[c] - prev) : 0.0;
        }

      if(InpAlertOnExtremes)
        {
         for(int c = 0; c < N_CURRENCIES; c++)
           {
            if(panelPw[c] == EMPTY_VALUE || g_prevPw[c] == EMPTY_VALUE)
               continue;
            if(panelPw[c] >= 8.0 && g_prevPw[c] < 8.0)
               Alert("Ultra CCY Power v1: ", g_CCY[c], " reached ", DoubleToString(panelPw[c], 2));
            if(panelPw[c] <= 1.0 && g_prevPw[c] > 1.0)
               Alert("Ultra CCY Power v1: ", g_CCY[c], " fell to ", DoubleToString(panelPw[c], 2));
           }
        }

      if(InpShowPanel)
        {
         DrawPanel();
         ChartRedraw(0);
        }
     }

   g_ready = true;
   return(rates_total);
  }

//+------------------------------------------------------------------+
//| One bar of the count model.                                       |
//|                                                                  |
//| `buf`/`need`/`have` are the flat per-instrument close buffer;     |
//| `ps` is the shift inside each series. Writes EMPTY_VALUE for any  |
//| currency whose observed instrument count differs from the pinned  |
//| N_c -- an under-populated currency is not a neutral reading.       |
//+------------------------------------------------------------------+
void ComputePowerAt(const double &buf[], const int len, const int &have[],
                    const int ps, double &pw[])
  {
   double sum[N_CURRENCIES];
   int    cnt[N_CURRENCIES];
   ArrayInitialize(sum, 0.0);
   ArrayInitialize(cnt, 0);
   bool   enough = true;

   for(int k = 0; k < UNIVERSE_SIZE; k++)
     {
      if(!g_inst[k].ok || have[k] == 0)
        {
         enough = false;
         continue;
        }
      int u = CalcPairUnit(buf, k * len, len, ps, g_inst[k].rev);
      if(u < 0)
        {
         enough = false;
         continue;
        }
      if(g_inst[k].base >= 0)
        {
         sum[g_inst[k].base] += (double)u;
         cnt[g_inst[k].base]++;
        }
      if(g_inst[k].quote >= 0)
        {
         sum[g_inst[k].quote] += (double)(COMPARE_COUNT - u);
         cnt[g_inst[k].quote]++;
        }
     }

   for(int c = 0; c < N_CURRENCIES; c++)
     {
      // Divisor is the PINNED N_c, never the observed cnt -- see header.
      if(!enough || cnt[c] != g_N[c])
         pw[c] = EMPTY_VALUE;
      else
         pw[c] = HalfUp2(sum[c] / (double)g_N[c]);
     }
  }

//+------------------------------------------------------------------+
//| On-chart panel: ranked rows, click a row to toggle its line.     |
//| Also shows the structure invariant so the maths is checkable at  |
//| a glance: SUM Power*N must sit at 297 (+-0.36 from 2dp rounding). |
//+------------------------------------------------------------------+
void DrawPanel()
  {
   if(!InpShowPanel)
     {
      CleanupObjects();
      return;
     }

   int rowH = InpFontSize + 5;
   int top  = InpPanelY;
   int w    = 168;

   string bg = g_Prefix + "BG";
   if(ObjectFind(0, bg) < 0)
      ObjectCreate(0, bg, OBJ_RECTANGLE_LABEL, g_sub, 0, 0);
   ObjectSetInteger(0, bg, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, bg, OBJPROP_XDISTANCE, InpPanelX);
   ObjectSetInteger(0, bg, OBJPROP_YDISTANCE, top);
   ObjectSetInteger(0, bg, OBJPROP_XSIZE, w);
   ObjectSetInteger(0, bg, OBJPROP_YSIZE, rowH * 14 + 14);
   ObjectSetInteger(0, bg, OBJPROP_BGCOLOR, InpPanelBg);
   ObjectSetInteger(0, bg, OBJPROP_COLOR, InpPanelBorder);
   ObjectSetInteger(0, bg, OBJPROP_BORDER_TYPE, BORDER_FLAT);
   ObjectSetInteger(0, bg, OBJPROP_BACK, false);
   ObjectSetInteger(0, bg, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, bg, OBJPROP_ZORDER, 20);

   int y = top + 4;
   SetLbl(g_Prefix + "HDR", InpPanelX + 8, y,
          StringFormat("ULTRA CCY POWER  C=%d  %s", COMPARE_COUNT, EnumToString(InpPairTF)),
          InpTextColor, InpFontSize, "Courier New Bold");
   y += rowH;

   // Invariant line -- the whole point of the count model.
   // 0.00 is a legitimate reading (a currency whose every quote is at its
   // extreme), so "no data" is tracked by g_have, not by comparing to zero.
   double inv = 0.0;
   int    invN = 0;
   for(int c = 0; c < N_CURRENCIES; c++)
     {
      if(!g_have[c])
         continue;
      inv += g_lastPw[c] * (double)g_N[c];
      invN++;
     }
   string invTxt;
   color  invClr = InpTextColor;
   if(invN == N_CURRENCIES)
     {
      invTxt = StringFormat("Universe %d/33  SUM P*N=%.2f", g_resolved, inv);
      invClr = (MathAbs(inv - 297.0) <= 0.36) ? clrLimeGreen : clrTomato;
     }
   else
     {
      invTxt = StringFormat("Universe %d/33  (no data)", g_resolved);
      invClr = clrOrange;
     }
   SetLbl(g_Prefix + "INV", InpPanelX + 8, y, invTxt, invClr, InpFontSize - 1);
   y += rowH - 1;

   SetLbl(g_Prefix + "SEP", InpPanelX + 8, y,
          "------------------------------", InpPanelBorder, InpFontSize - 1);
   y += rowH - 1;

   // Rank by power, descending.
   int order[N_CURRENCIES];
   for(int i = 0; i < N_CURRENCIES; i++)
      order[i] = i;
   for(int a = 0; a < N_CURRENCIES; a++)
      for(int b = a + 1; b < N_CURRENCIES; b++)
        {
         double va = (g_lastPw[order[a]] == EMPTY_VALUE) ? -1.0 : g_lastPw[order[a]];
         double vb = (g_lastPw[order[b]] == EMPTY_VALUE) ? -1.0 : g_lastPw[order[b]];
         if(vb > va)
           {
            int t = order[a]; order[a] = order[b]; order[b] = t;
           }
        }

   for(int r = 0; r < N_CURRENCIES; r++)
     {
      int c = order[r];
      string mark = g_show[c] ? "[x] " : "[  ] ";
      string val  = (g_lastPw[c] == EMPTY_VALUE) ? " --  " : DoubleToString(g_lastPw[c], 2);
      string arr  = " ";
      if(g_slope[c] > 0.0) arr = "^";
      if(g_slope[c] < 0.0) arr = "v";
      color  clr  = g_show[c] ? InpTextColor : clrDimGray;
      if(g_lastPw[c] != EMPTY_VALUE)
        {
         if(g_lastPw[c] >= 6.0) clr = clrLimeGreen;
         else if(g_lastPw[c] <= 3.0) clr = clrTomato;
        }
      SetLbl(g_Prefix + "T_" + g_CCY[c], InpPanelX + 8, y, mark, clr, InpFontSize);
      SetLbl(g_Prefix + "R_" + g_CCY[c], InpPanelX + 42, y,
             StringFormat("%s  %5s %s", g_CCY[c], val, arr), clr, InpFontSize);
      y += rowH;
     }

   SetLbl(g_Prefix + "SEP2", InpPanelX + 8, y,
          "------------------------------", InpPanelBorder, InpFontSize - 1);
   y += rowH - 1;
   SetLbl(g_Prefix + "FOOT", InpPanelX + 8, y,
          "half-up 2dp  N=(8,8,8,8,8,7,7,7,5)", clrSilver, InpFontSize - 1);
  }

//+------------------------------------------------------------------+
void OnChartEvent(const int id, const long &lparam, const double &dparam,
                  const string &sparam)
  {
   if(id != CHARTEVENT_OBJECT_CLICK)
      return;
   for(int c = 0; c < N_CURRENCIES; c++)
     {
      if(sparam != g_Prefix + "T_" + g_CCY[c])
         continue;
      g_show[c] = !g_show[c];
      PlotIndexSetInteger(c, PLOT_DRAW_TYPE, g_show[c] ? DRAW_LINE : DRAW_NONE);
      DrawPanel();
      ChartRedraw(0);
      return;
     }
  }
//+------------------------------------------------------------------+
