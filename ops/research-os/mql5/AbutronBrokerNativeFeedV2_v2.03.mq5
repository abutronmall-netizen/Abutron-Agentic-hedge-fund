// ABUTRON broker-native read-only Deriv MT5 market and position feed
// Independently generated from authenticated DEMO terminal. NO ORDER FUNCTIONS.
#property strict
#property version "2.03"

const string SYMBOLS[13]={
 "Volatility 10 Index.0","Volatility 25 Index.0",
 "Volatility 50 Index.0","Volatility 75 Index.0","Volatility 100 Index.0",
 "Crash 150 Index.0","Crash 300 Index.0","Crash 600 Index.0","Crash 1000 Index.0",
 "Boom 150 Index.0","Boom 300 Index.0","Boom 600 Index.0","Boom 1000 Index.0"
};
const ENUM_TIMEFRAMES FRAMES[6]={PERIOD_M1,PERIOD_M5,PERIOD_M15,PERIOD_H1,PERIOD_H4,PERIOD_D1};
const string FRAME_NAMES[6]={"M1","M5","M15","H1","H4","D1"};
bool Hex32(const string s){
 if(StringLen(s)!=32)return false;
 for(int i=0;i<32;i++){ushort c=StringGetCharacter(s,i);
  if(!((c>=48&&c<=57)||(c>=97&&c<=102)))return false;}
 return true;
}
bool BrokerOK(string id,string company){
 StringToLower(company);
 if(id=="DERIV_BVI")return StringFind(company,"deriv")>=0;
 if(id=="IC_MARKETS")return StringFind(company,"ic markets")>=0||StringFind(company,"icmarkets")>=0||StringFind(company,"raw trading")>=0;
 if(id=="FP_MARKETS")return StringFind(company,"fp markets")>=0||StringFind(company,"fpmarkets")>=0;
 return false;
}
bool ServerOK(string b,string s,string mode){
 if(mode!="DEMO")return false;
 return (b=="DERIV_BVI"&&s=="Deriv-Demo")||
  (b=="IC_MARKETS"&&s=="ICMarketsSC-Demo")||
  (b=="FP_MARKETS"&&s=="FPMarketsSC-Demo Server");
}
bool Verified(const string broker,const string server,const string login){
 return TerminalInfoInteger(TERMINAL_CONNECTED) &&
   AccountInfoInteger(ACCOUNT_LOGIN)==StringToInteger(login) &&
   AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO &&
   AccountInfoString(ACCOUNT_SERVER)==server &&
   BrokerOK(broker,AccountInfoString(ACCOUNT_COMPANY));
}
void WriteHeartbeat(const string nonce,const string owner,const string broker,
 const string server,const string mode,const bool healthy){
 int h=FileOpen("ABUTRON_SESSION_HEARTBEAT_V1_"+nonce+".txt",
                FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"ABUTRON_MT5_NATIVE_HEARTBEAT_V1\r\n");
 FileWriteString(h,nonce+"\r\n");
 FileWriteString(h,owner+"\r\n");
 FileWriteString(h,broker+"\r\n");
 FileWriteString(h,server+"\r\n");
 FileWriteString(h,mode+"\r\n");
 FileWriteString(h,(healthy?"CONNECTED":"OFFLINE")+"\r\n");
 FileWriteString(h,"NO_ORDER_FUNCTIONS\r\n");
 FileFlush(h);FileClose(h);
}
void ExportAccount(const string nonce){
 int h=FileOpen("ABUTRON_NATIVE_ACCOUNT_V2_"+nonce+".txt",
     FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"ABUTRON_NATIVE_ACCOUNT_V2\n");
 FileWriteString(h,nonce+"\n");
 FileWriteString(h,IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN))+"\n");
 FileWriteString(h,DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE),2)+"\n");
 FileWriteString(h,DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY),2)+"\n");
 FileWriteString(h,AccountInfoString(ACCOUNT_CURRENCY)+"\n");
 int count=PositionsTotal();
 FileWriteString(h,IntegerToString(count)+"\n");
 for(int i=0;i<count;i++){
  ulong ticket=PositionGetTicket(i);
  if(ticket==0||!PositionSelectByTicket(ticket))continue;
  string row=IntegerToString((long)ticket)+"\t"+PositionGetString(POSITION_SYMBOL)+"\t"+
    IntegerToString((long)PositionGetInteger(POSITION_TYPE))+"\t"+
    DoubleToString(PositionGetDouble(POSITION_VOLUME),4)+"\t"+
    DoubleToString(PositionGetDouble(POSITION_PRICE_OPEN),8)+"\t"+
    DoubleToString(PositionGetDouble(POSITION_SL),8)+"\t"+
    DoubleToString(PositionGetDouble(POSITION_TP),8)+"\t"+
    DoubleToString(PositionGetDouble(POSITION_PROFIT),2);
  FileWriteString(h,row+"\n");
 }
 FileFlush(h);FileClose(h);
}
void ExportBars(const string nonce,const string owner,const string broker,
                const string server,const string mode,const string login){
 int h=FileOpen("ABUTRON_NATIVE_BARS_V2_"+nonce+".txt",
     FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 FileWriteString(h,"ABUTRON_NATIVE_BARS_V2\n");
 FileWriteString(h,nonce+"\n");
 // One row per completed broker candle, including each symbol/timeframe.
 // Missing symbols or histories remain missing: NO synthetic placeholder candles.
 for(int i=0;i<13;i++){
  string symbol=SYMBOLS[i];
  if(!SymbolSelect(symbol,true))continue;
  for(int j=0;j<6;j++){
   MqlRates rows[];
   ArraySetAsSeries(rows,false);
   // Keep broker session proof fresh during slower historical-data reads.
   WriteHeartbeat(nonce,owner,broker,server,mode,Verified(broker,server,login));
   int n=CopyRates(symbol,FRAMES[j],1,100,rows);
   WriteHeartbeat(nonce,owner,broker,server,mode,Verified(broker,server,login));
   if(n<1)continue;
   for(int k=0;k<n;k++){
    string line=symbol+"\t"+FRAME_NAMES[j]+"\t"+
      IntegerToString((long)rows[k].time)+"\t"+
      DoubleToString(rows[k].open,8)+"\t"+
      DoubleToString(rows[k].high,8)+"\t"+
      DoubleToString(rows[k].low,8)+"\t"+
      DoubleToString(rows[k].close,8);
    FileWriteString(h,line+"\n");
   }
  }
 }
 FileFlush(h);FileClose(h);
}
// ===== ABUTRON IC_MARKETS read-only price export (IC feed V1). NO ORDER FUNCTIONS. =====
// Runs only after the heartbeat for this cycle was written, never writes account identifiers,
// and every step is bounded so the heartbeat (13 s freshness) cannot be delayed.
const string IC_CANON[13]={"XAUUSD","BTCUSD","EURUSD","GBPUSD","USDJPY","AUDUSD","US100","US30","US500","GER40","XTIUSD","USDCHF","NZDUSD"};
const string IC_CANDS[13]={
 "XAUUSD|XAUUSD.a|GOLD",
 "BTCUSD|BTCUSD.a",
 "EURUSD|EURUSD.a",
 "GBPUSD|GBPUSD.a",
 "USDJPY|USDJPY.a",
 "AUDUSD|AUDUSD.a",
 "USTEC|US100|NAS100|USTECH|NDX100|USTEC.a",
 "US30|DJ30|DJI30|WS30|US30.a",
 "US500|SPX500|SP500|US500.a",
 "DE40|GER40|DAX40|DE30|GER30|DE40.a",
 "XTIUSD|WTI|USOIL|XTIUSD.a|USOUSD",
 "USDCHF|USDCHF.a",
 "NZDUSD|NZDUSD.a"
};
const ENUM_TIMEFRAMES IC_TF[4]={PERIOD_M5,PERIOD_M15,PERIOD_H1,PERIOD_H4};
const string IC_TF_NAMES[4]={"M5","M15","H1","H4"};
string g_ic_sym[13];
int g_ic_cycle=0;
bool g_ic_listed=false;
bool g_ic_resolved=false;
datetime g_ic_next_resolve=0;
datetime g_ic_next_bars=0;
int g_ic_bar_idx=0;
string g_ic_rows[];
int g_ic_n=0;

void IcBeat(const string nonce,const string owner,const string broker,
            const string server,const string mode,const string login){
 WriteHeartbeat(nonce,owner,broker,server,mode,Verified(broker,server,login));
}
void IcHeader(const int h,const string schema){
 // Lines 3-5: no account identity. Line 4 carries the (public) server name only.
 FileWriteString(h,schema+"\n"+"IC\n-\nICMarketsSC-Demo\n-\nDEMO\n"+IntegerToString((long)TimeGMT())+"\n");
}
bool IcCommit(const int h,const string tmp,const string fin,const int rows){
 FileWriteString(h,"END\t"+IntegerToString(rows)+"\n");
 FileFlush(h);FileClose(h);
 return FileMove(tmp,0,fin,FILE_REWRITE);
}
void IcResolve(){
 int h=FileOpen("ABUTRON_IC_RESOLVE_V1.tmp",FILE_WRITE|FILE_TXT|FILE_ANSI);
 for(int i=0;i<13;i++){
  string parts[];
  int n=StringSplit(IC_CANDS[i],'|',parts);
  string got="";
  for(int k=0;k<n;k++){
   bool custom=false;
   if(SymbolExist(parts[k],custom)){
    if(SymbolSelect(parts[k],true)){got=parts[k];break;}
   }
  }
  g_ic_sym[i]=got;
  if(h!=INVALID_HANDLE)
   FileWriteString(h,IC_CANON[i]+"\t"+(got==""?"MISSING":got)+"\t"+IC_CANDS[i]+"\n");
 }
 if(h!=INVALID_HANDLE){FileFlush(h);FileClose(h);FileMove("ABUTRON_IC_RESOLVE_V1.tmp",0,"ABUTRON_IC_RESOLVE_V1.txt",FILE_REWRITE);}
 g_ic_resolved=true;
 g_ic_next_resolve=TimeLocal()+600;
}
void IcSymbols(const string nonce,const string owner,const string broker,
               const string server,const string mode,const string login){
 int h=FileOpen("ABUTRON_IC_SYMBOLS_V1.tmp",FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 int total=SymbolsTotal(false);
 for(int i=0;i<total;i++){
  string name=SymbolName(i,false);
  if(name=="")continue;
  FileWriteString(h,name+"\t"+SymbolInfoString(name,SYMBOL_DESCRIPTION)+"\t"+SymbolInfoString(name,SYMBOL_PATH)+"\n");
  if(i%300==299)IcBeat(nonce,owner,broker,server,mode,login);
 }
 FileFlush(h);FileClose(h);
 FileMove("ABUTRON_IC_SYMBOLS_V1.tmp",0,"ABUTRON_IC_SYMBOLS_V1.txt",FILE_REWRITE);
 g_ic_listed=true;
}
void IcQuotes(){
 int h=FileOpen("ABUTRON_IC_QUOTES_V1.tmp",FILE_WRITE|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 IcHeader(h,"ABUTRON_IC_QUOTES_V1");
 int rows=0;
 for(int i=0;i<13;i++){
  if(g_ic_sym[i]=="")continue;
  MqlTick t;
  if(!SymbolInfoTick(g_ic_sym[i],t)||t.time==0)continue;
  FileWriteString(h,IC_CANON[i]+"\t"+g_ic_sym[i]+"\t"+IntegerToString((long)t.time)+"\t"+
     DoubleToString(t.bid,8)+"\t"+DoubleToString(t.ask,8)+"\n");
  rows++;
 }
 IcCommit(h,"ABUTRON_IC_QUOTES_V1.tmp","ABUTRON_IC_QUOTES_V1.txt",rows);
}
void IcBars(const uint t0,const string nonce,const string owner,const string broker,
            const string server,const string mode,const string login){
 const int steps=13*4;
 while(g_ic_bar_idx<steps && GetTickCount()-t0<6000){
  int i=g_ic_bar_idx/4,j=g_ic_bar_idx%4;
  g_ic_bar_idx++;
  string sym=g_ic_sym[i];
  if(sym=="")continue;
  // Never block on history sync: ask for it (iTime) and pick it up on a later pass.
  if(!(bool)SeriesInfoInteger(sym,IC_TF[j],SERIES_SYNCHRONIZED)){iTime(sym,IC_TF[j],0);continue;}
  MqlRates r[];
  ArraySetAsSeries(r,false);
  IcBeat(nonce,owner,broker,server,mode,login);
  int n=CopyRates(sym,IC_TF[j],1,300,r);
  IcBeat(nonce,owner,broker,server,mode,login);
  if(n<1)continue;
  for(int k=0;k<n;k++){
   if(g_ic_n>=ArraySize(g_ic_rows))ArrayResize(g_ic_rows,g_ic_n+512);
   g_ic_rows[g_ic_n++]=IC_CANON[i]+"\t"+sym+"\t"+IC_TF_NAMES[j]+"\t"+IntegerToString((long)r[k].time)+"\t"+
     DoubleToString(r[k].open,8)+"\t"+DoubleToString(r[k].high,8)+"\t"+
     DoubleToString(r[k].low,8)+"\t"+DoubleToString(r[k].close,8);
  }
 }
 if(g_ic_bar_idx>=steps){
  int h=FileOpen("ABUTRON_IC_BARS_V1.tmp",FILE_WRITE|FILE_TXT|FILE_ANSI);
  if(h!=INVALID_HANDLE){
   IcHeader(h,"ABUTRON_IC_BARS_V1");
   for(int k=0;k<g_ic_n;k++)FileWriteString(h,g_ic_rows[k]+"\n");
   IcCommit(h,"ABUTRON_IC_BARS_V1.tmp","ABUTRON_IC_BARS_V1.txt",g_ic_n);
  }
  g_ic_bar_idx=0;g_ic_n=0;
  g_ic_next_bars=TimeLocal()+60;
 }
}
// One bounded slice per heartbeat cycle; called only after the heartbeat was written.
void IcCycle(const string nonce,const string owner,const string broker,
             const string server,const string mode,const string login){
 g_ic_cycle++;
 if(g_ic_cycle<3)return;                 // heartbeat settles first
 uint t0=GetTickCount();
 if(!g_ic_resolved||TimeLocal()>=g_ic_next_resolve){IcResolve();IcBeat(nonce,owner,broker,server,mode,login);return;}
 if(!g_ic_listed){IcSymbols(nonce,owner,broker,server,mode,login);return;}
 IcQuotes();
 IcBeat(nonce,owner,broker,server,mode,login);
 if(TimeLocal()>=g_ic_next_bars)IcBars(t0,nonce,owner,broker,server,mode,login);
}

void OnStart(){
 int h=FileOpen("ABUTRON_MT5_CUSTOMER_CHALLENGE_V6.txt",FILE_READ|FILE_TXT|FILE_ANSI);
 if(h==INVALID_HANDLE)return;
 string schema=FileReadString(h),nonce=FileReadString(h),owner=FileReadString(h);
 string broker=FileReadString(h),login=FileReadString(h);
 string server=FileReadString(h),mode=FileReadString(h);
 bool trailing=!FileIsEnding(h);
 FileClose(h);
 FileDelete("ABUTRON_MT5_CUSTOMER_CHALLENGE_V6.txt");
 if(schema!="ABUTRON_MT5_CUSTOMER_V6"||!Hex32(nonce)||
   StringLen(owner)!=36||StringSubstr(owner,14,1)!="4"||
   StringLen(login)<4||StringLen(login)>20||trailing||
   !ServerOK(broker,server,mode))return;
 // Position state must refresh independently of slower 78-series candle export.
 // Detect broker position-count changes promptly; still export every 10 s
 // when positions are unchanged. No order functions and no bypass of checks.
 long last_account=0,last_bars=0;
 int last_position_count=-1;
 while(!IsStopped()){
  bool ok=Verified(broker,server,login);
  WriteHeartbeat(nonce,owner,broker,server,mode,ok);
  if(ok && broker=="IC_MARKETS")IcCycle(nonce,owner,broker,server,mode,login);
  if(ok && broker=="DERIV_BVI"){
   long current=(long)TimeLocal();
   int current_positions=PositionsTotal();
   if(current_positions!=last_position_count || current-last_account>=10){
    ExportAccount(nonce);
    last_position_count=current_positions;
    last_account=(long)TimeLocal();
   }
   if(current-last_bars>=60){
    ExportBars(nonce,owner,broker,server,mode,login);
    last_bars=(long)TimeLocal();
   }
  }
  Sleep(3000);
 }
}
