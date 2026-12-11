# -*- coding: utf-8 -*-
"""飞书「龙头案例库」：记录历史行情龙头，并每日更新板块/概念与龙头个股历史分位。"""
import csv,json,re,pickle,urllib.request,datetime
from pathlib import Path
R=Path(r"E:/quant-dragon");sys_path=str(R)
import sys;sys.path.insert(0,sys_path)
from scripts.feishu_track_sheet import tenant_token
TAB="龙头案例库"
HDR=["日期","类别","板块/概念","当时指数涨幅","当时龙头","代码","当时龙头涨幅","首次+10%","当前板块历史分位","当前龙头历史分位","当前板块价","当前龙头价","更新日"]
CSV=R/"docs/leader_cases_mainboard_20261211.csv"
CFG=json.loads((R/"config/feishu_sheet.json").read_text(encoding="utf-8"));TOKEN=CFG["spreadsheet_token"]
C=pickle.loads((R/"data/ths/concept_daily_585.pkl").read_bytes())
TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M)
def api(method,url,body=None):
 data=json.dumps(body).encode() if body is not None else None
 req=urllib.request.Request(url,data=data,method=method,headers={"Authorization":"Bearer "+tenant_token(),"Content-Type":"application/json"})
 with urllib.request.urlopen(req,timeout=30) as r:return json.loads(r.read().decode())
def pct(close):
 if not close:return None
 last=close[-1];return round(sum(1 for x in close if x<=last)/len(close)*100,1)
def theme_price(theme):
 base=re.sub(r"\((A股|B股)\)","",theme);base=re.sub(r"(Ⅲ|Ⅱ)$","",base)
 code=None
 for k in [theme,base]:
  if k in C:code=str(C[k].get("code"));break
 if code is None:
  for k,x in C.items():
   kk=re.sub(r"\((A股|B股)\)","",k);kk=re.sub(r"(Ⅲ|Ⅱ)$","",kk)
   if kk==base:code=str(x.get("code"));break
 mems=TM.get(code,[]) if code else []
 if mems:
  series=[];basepx={}
  for d in MD:
   vals=[]
   for c in mems:
    try:px=M[d][c]["close"]
    except Exception:continue
    if not px:continue
    basepx.setdefault(c,px);vals.append(px/basepx[c])
   if vals:series.append(sum(vals)/len(vals))
  if len(series)>20:return series
 if theme in C:return C[theme].get("close")
 return None
def stock_price(code):
 vals=[]
 for d in MD:
  try:
   c=M[d][code]["close"]
   if c:vals.append(c)
  except Exception:pass
 return vals
rows=[]
for x in csv.DictReader(CSV.open(encoding="utf-8-sig")):
 theme=x["theme"];code=x["code"].strip()
 tc=theme_price(theme);sc=stock_price(code)
 rows.append([x["date"],x["category"],theme,round(float(x["index_gain"])*100,1),x["leader"],code,round(float(x["leader_gain"])*100,1),x["first"],pct(tc) if tc else "",pct(sc) if sc else "",round(tc[-1],2) if tc else "",round(sc[-1],2) if sc else "",datetime.datetime.now().strftime("%Y%m%d")])
meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query")
sheets=(meta.get("data") or {}).get("sheets") or [];tab=next((s for s in sheets if s.get("title")==TAB),None)
if not tab:
 api("POST",f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/sheets_batch_update",{"requests":[{"addSheet":{"properties":{"title":TAB,"index":len(sheets)}}}]})
 meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or [];tab=next(s for s in sheets if s.get("title")==TAB)
sid=tab["sheet_id"];base=f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/values"
vals=[HDR]+rows+[[""]*len(HDR) for _ in range(max(0,200-len(rows)-1))]
res=api("PUT",base,{"valueRange":{"range":f"{sid}!A1:M200","values":vals}})
print(json.dumps({"tab":TAB,"rows":len(rows),"code":res.get("code"),"msg":res.get("msg"),"missing_theme":sum(1 for r in rows if r[8]==""),"missing_stock":sum(1 for r in rows if r[9]=="")},ensure_ascii=False))
