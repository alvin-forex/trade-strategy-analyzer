//+------------------------------------------------------------------+
//|                                          PositionsExporter.mq4   |
//|                     Open-position exporter for TSA (card #5)      |
//+------------------------------------------------------------------+
//| Writes the *open* positions of the running account so the         |
//| collector can fill the `positions` table. Existing exports only    |
//| carry closed trades, which is why `positions` has stayed at 0 rows |
//| (issue #5, OpenClaw finding 2026-11-14 23:48).                     |
//|                                                                    |
//| Output (MQL4/Files/):                                              |
//|   forex_positions.csv                the card's required filename  |
//|   forex_positions_<account>.csv      per-account mirror            |
//|                                                                    |
//| Contract — column order is fixed and asserted by                     |
//| `engine/positions_export/__init__.py`. Do not reorder: a swapped    |
//| column is read as a wrong field (sl shown as tp), not as an error.  |
//|   as_of,account,symbol,lots,pnl,open_time,ticket,type,open_price,   |
//|   current_price,sl,tp,swap,commission,magic,comment                 |
//|                                                                    |
//| Three rules that each fix a failure this repo has already hit:      |
//|  1. No open positions  -> header only. Never a 0-lot filler row,     |
//|     otherwise the table holds rows that look real but are not.      |
//|  2. Account in every row, not just in the filename (#76 / TD v1.53  |
//|     ghost rows: a shared file let the previous account's rows leak  |
//|     into the next account's panel).                                 |
//|  3. Account switch deletes the canonical file before the first      |
//|     export, so the collector never sees another account's rows      |
//|     under the canonical name.                                       |
//|                                                                    |
//| Write is atomic (tmp + FileMove) so a reader never sees a half      |
//| written file: a truncated CSV reads as a short position list,       |
//| which is indistinguishable from "some positions closed".            |
//+------------------------------------------------------------------+
#property copyright "TSA / ZCODE local lane"
#property version   "1.00"
#property strict
#property description "Open positions -> forex_positions.csv (card #5). Fixed 16-column contract."

//--- inputs
input  int    ExportIntervalSeconds = 900;                  // Export interval (s); card asks 15-30 min
input  string CsvFilename           = "forex_positions.csv"; // Canonical filename (card requirement)
input  bool   WritePerAccountCopy   = true;                 // Also write forex_positions_<account>.csv
input  bool   IncludePendingOrders  = false;                // Pending orders have no lots/pnl yet -> off
input  bool   DebugMode             = false;                // Print every export

//--- globals
int      g_lastAccount  = 0;
datetime g_lastExport   = 0;
string   g_exportStamp  = "";   // one as_of for every row of one export

//+------------------------------------------------------------------+
int OnInit()
{
   if(ExportIntervalSeconds < 60)
   {
      Print("ERROR: ExportIntervalSeconds must be >= 60 (card asks 15-30 min)");
      return(INIT_PARAMETERS_INCORRECT);
   }
   g_lastAccount = AccountNumber();
   if(DebugMode)
      Print("PositionsExporter v1.00 started: account=", g_lastAccount,
            " interval=", ExportIntervalSeconds, "s file=", CsvFilename);
   EventSetTimer(5);      // watchdog tick; actual export is throttled by interval
   ExportPositions();     // first snapshot immediately
   return(INIT_SUCCEEDED);
}

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   EventKillTimer();
}

//+------------------------------------------------------------------+
void OnTimer()
{
   // Account switch: the canonical file may still hold the previous
   // account's rows. Delete it first (no file is honest; a wrong-account
   // file is not) and export the new account immediately.
   if(AccountNumber() != g_lastAccount)
   {
      Print("PositionsExporter: account changed ", g_lastAccount, " -> ", AccountNumber(),
            "; removing stale ", CsvFilename);
      FileDelete(CsvFilename);
      g_lastAccount = AccountNumber();
      g_lastExport  = 0;
   }
   if(TimeCurrent() - g_lastExport >= ExportIntervalSeconds)
   {
      g_lastExport = TimeCurrent();
      ExportPositions();
   }
}

//+------------------------------------------------------------------+
//| Count real market positions (pending orders excluded).            |
//+------------------------------------------------------------------+
int CountOpenPositions()
{
   int n = 0;
   for(int i = 0; i < OrdersTotal(); i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderType() <= OP_SELL)      n++;
      else if(IncludePendingOrders)   n++;
   }
   return(n);
}

//+------------------------------------------------------------------+
//| Value of one column for the currently selected order.             |
//+------------------------------------------------------------------+
string ColumnValue(const string name)
{
   string sym    = OrderSymbol();
   int    digits = (int)MarketInfo(sym, MODE_DIGITS);
   if(digits <= 0) digits = 5;

   if(name == "as_of")         return(g_exportStamp);
   if(name == "account")       return(IntegerToString(AccountNumber()));
   if(name == "symbol")        return(sym);
   if(name == "lots")          return(DoubleToStr(OrderLots(), 2));
   if(name == "pnl")           return(DoubleToStr(OrderProfit() + OrderSwap() + OrderCommission(), 2));
   if(name == "open_time")     return(TimeToString(OrderOpenTime(), TIME_DATE|TIME_SECONDS));
   if(name == "ticket")        return(IntegerToString(OrderTicket()));
   if(name == "type")          return(OrderType() == OP_BUY ? "BUY" : (OrderType() == OP_SELL ? "SELL" : "PENDING"));
   if(name == "open_price")    return(DoubleToStr(OrderOpenPrice(), digits));
   if(name == "current_price") return(DoubleToStr(OrderType() == OP_SELL ? MarketInfo(sym, MODE_ASK)
                                                                        : MarketInfo(sym, MODE_BID), digits));
   if(name == "sl")            return(DoubleToStr(OrderStopLoss(), digits));
   if(name == "tp")            return(DoubleToStr(OrderTakeProfit(), digits));
   if(name == "swap")          return(DoubleToStr(OrderSwap(), 2));
   if(name == "commission")    return(DoubleToStr(OrderCommission(), 2));
   if(name == "magic")         return(IntegerToString(OrderMagicNumber()));
   if(name == "comment")       return(Clean(OrderComment()));
   return("");
}

//+------------------------------------------------------------------+
//| Strip the CSV metacharacters the collector cannot round-trip.      |
//+------------------------------------------------------------------+
string Clean(const string s)
{
   string out = s;
   StringReplace(out, ",", " ");
   StringReplace(out, "\"", "'");
   StringReplace(out, "\r", " ");
   StringReplace(out, "\n", " ");
   return(out);
}

//+------------------------------------------------------------------+
//| Write one file atomically. Returns false if the write failed.      |
//+------------------------------------------------------------------+
bool WriteCsv(const string filename, const int rows)
{
   string tmp = filename + ".tmp";
   int h = FileOpen(tmp, FILE_WRITE|FILE_CSV|FILE_ANSI, ',');
   if(h == INVALID_HANDLE)
   {
      Print("ERROR: cannot open ", tmp, " err=", GetLastError());
      return(false);
   }

   // Column order is the contract — mirrors engine/positions_export COLUMNS.
   FileWrite(h, "as_of", "account", "symbol", "lots", "pnl", "open_time",
                "ticket", "type", "open_price", "current_price", "sl", "tp",
                "swap", "commission", "magic", "comment");

   int written = 0;
   for(int i = 0; i < OrdersTotal(); i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderType() > OP_SELL && !IncludePendingOrders) continue;

      FileWrite(h,
         ColumnValue("as_of"),
         ColumnValue("account"),
         ColumnValue("symbol"),
         ColumnValue("lots"),
         ColumnValue("pnl"),
         ColumnValue("open_time"),
         ColumnValue("ticket"),
         ColumnValue("type"),
         ColumnValue("open_price"),
         ColumnValue("current_price"),
         ColumnValue("sl"),
         ColumnValue("tp"),
         ColumnValue("swap"),
         ColumnValue("commission"),
         ColumnValue("magic"),
         ColumnValue("comment"));
      written++;
   }
   FileClose(h);

   if(written != rows)
      Print("WARN: ", filename, " wrote ", written, " rows but counted ", rows,
            " (position changed mid-loop)");

   FileDelete(filename);
   if(!FileMove(tmp, 0, filename, FILE_REWRITE))
   {
      Print("ERROR: cannot move ", tmp, " -> ", filename, " err=", GetLastError());
      return(false);
   }
   return(true);
}

//+------------------------------------------------------------------+
void ExportPositions()
{
   // One timestamp for the whole export: if `as_of` were read per row, a
   // second-long loop would produce rows that disagree on the snapshot time
   // and the collector's latest-group grouping would split one export in two.
   g_exportStamp = TimeToString(TimeCurrent(), TIME_DATE|TIME_SECONDS);

   int n = CountOpenPositions();
   bool okCanonical = WriteCsv(CsvFilename, n);
   bool okCopy      = true;
   if(WritePerAccountCopy)
      okCopy = WriteCsv("forex_positions_" + IntegerToString(AccountNumber()) + ".csv", n);

   if(DebugMode || !okCanonical || !okCopy)
      Print("PositionsExporter: account=", AccountNumber(), " rows=", n,
            " as_of=", g_exportStamp,
            " canonical=", (okCanonical ? "ok" : "FAIL"),
            " per_account=", (okCopy ? "ok" : "FAIL"));
}
//+------------------------------------------------------------------+
