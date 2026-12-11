# -*- coding: utf-8 -*-
"""飞书「博主推荐台账/博主胜率」：记录买卖方向，后续回测。"""
import json,pickle,urllib.request,datetime,sys
import pandas as pd
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon");sys.path.insert(0,str(R))
from scripts.feishu_track_sheet import tenant_token
LEDGER=R/"artifacts/weibo_kol/blogger_ledger.jsonl";CFG=json.loads((R/"config/feishu_sheet.json").read_text(encoding="utf-8"));TOKEN=CFG["spreadsheet_token"]
M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M)
MC={}
def minute_price(code,d,t):
 f=R/"data/minute/by_stock"/f"{code.replace('.','_')}.parquet"
 if not f.exists():return None,"无分钟"
 if code not in MC:
  try:MC[code]=pd.read_parquet(f)
  except Exception:return None,"读分钟失败"
 df=MC[code];target=datetime.datetime.strptime(d+t,"%Y%m%d%H:%M")+datetime.timedelta(minutes=10)
 sub=df[(df["trade_time"]>=str(target))&(df["trade_time"]<str(target+datetime.timedelta(days=1)))]
 if sub.empty:return None,"无T+10分钟"
 return float(sub.iloc[0]["close"]),"分钟T+10"
def api(method,url,body=None):
 data=json.dumps(body).encode() if body is not None else None
 req=urllib.request.Request(url,data=data,method=method,headers={"Authorization":"Bearer "+tenant_token(),"Content-Type":"application/json"})
 with urllib.request.urlopen(req,timeout=30) as r:return json.loads(r.read().decode())
def ensure(title,hdr,rows):
 meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or [];tab=next((s for s in sheets if s.get("title")==title),None)
 if tab is None:
  api("POST",f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/sheets_batch_update",{"requests":[{"addSheet":{"properties":{"title":title,"index":len(sheets)}}}]})
  meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or [];tab=next(s for s in sheets if s.get("title")==title)
 sid=tab["sheet_id"];base=f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/values"
 vals=[hdr]+rows+[[""]*len(hdr) for _ in range(max(0,300-len(rows)-1))]
 res=api("PUT",base,{"valueRange":{"range":f"{sid}!A1:{chr(64+len(hdr))}300","values":vals}})
 return res
def ret(code,entry,d0,n):
 try:i=MD.index(d0)
 except ValueError:return None
 if i+n>=len(MD) or not entry:return None
 try:b=M[MD[i+n]][code]["close"]
 except Exception:return None
 return round((b/entry-1)*100,2) if b else None
events=[]
for line in LEDGER.read_text(encoding="utf-8").splitlines():
 try:events.append(json.loads(line))
 except Exception:pass
rows=[];scores=defaultdict(lambda:{"buy":[],"sell":[]})
for e in events:
 d=e["date"];code=e["code"]
 price,src=minute_price(code,d,e.get("time","") or "09:30")
 if price is None:
  price=M[d][code]["close"] if d in M and code in M[d] else ""
  src="日收盘(分钟缺)"
 r1=ret(code,price,d,1);r3=ret(code,price,d,3);r5=ret(code,price,d,5);r10=ret(code,price,d,10)
 status="待回测" if r3 is None else ("盈利" if (e["direction"]=="买入" and r3>0) or (e["direction"]=="卖出" and r3<0) else "亏损")
 rows.append([d,e.get("time",""),e.get("blogger",""),e.get("direction",""),e.get("name",""),code,price,src,r1,r3,r5,r10,status,e.get("url",""),e.get("quote","")[:120]])
 if r3 is not None:scores[e.get("blogger","")][e["direction"]].append(r3)
ensure("博主推荐台账",["日期","时间","博主","方向","股票","代码","参考价","价格来源","1日%","3日%","5日%","10日%","状态","原帖URL","理由"],rows)
srows=[]
for b,v in scores.items():
 buys=v["buy"];sells=v["sell"]
 bw=sum(1 for x in buys if x>0);sw=sum(1 for x in sells if x<0)
 srows.append([b,len(buys),round(bw/len(buys)*100,1) if buys else "",round(sum(buys)/len(buys),2) if buys else "",len(sells),round(sw/len(sells)*100,1) if sells else "",round(sum(sells)/len(sells),2) if sells else ""])
srows.sort(key=lambda r:-(r[2] if isinstance(r[2],float) else -1))
ensure("博主胜率",["博主","买入样本","买入胜率%","买入3日均值%","卖出样本","卖出正确率%","卖出3日均值%"],srows)
print(json.dumps({"ledger":len(rows),"bloggers":len(srows),"evaluated":sum(1 for r in rows if r[12]!="待回测")},ensure_ascii=False))
