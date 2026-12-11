# -*- coding: utf-8 -*-
"""飞书「龙头追踪」：以当前位置为主，记录历史板块/龙头案例，并每日更新历史分位。"""
import csv,json,re,pickle,urllib.request,datetime,sys
from pathlib import Path
R=Path(r"E:/quant-dragon");sys.path.insert(0,str(R))
from scripts.feishu_track_sheet import tenant_token
TAB="龙头追踪";OLD="龙头案例库"
HDR=["更新日期","类别","板块/概念","板块当前历史分位(%)","龙头名称","龙头代码","龙头当前历史分位(%)","板块当前位置","龙头当前位置","当时日期","当时指数涨幅(%)","当时龙头涨幅(%)","首次+10%","当前板块价","当前龙头价","当前行业龙头","当前行业龙头代码","当前行业龙头历史分位(%)"]
CSV=R/"docs/leader_cases_mainboard_20261211.csv"
CFG=json.loads((R/"config/feishu_sheet.json").read_text(encoding="utf-8"));TOKEN=CFG["spreadsheet_token"]
C=pickle.loads((R/"data/ths/concept_daily_585.pkl").read_bytes());TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M)
IND_LEADER={
 "养殖业":("牧原股份","002714.SZ"),"猪肉":("牧原股份","002714.SZ"),"养鸡":("圣农发展","002299.SZ"),
 "证券":("中信证券","600030.SH"),"多元金融":("中油资本","000617.SZ"),"银行":("招商银行","600036.SH"),
 "白酒":("贵州茅台","600519.SH"),"汽车整车":("比亚迪","002594.SZ"),"房地产经营":("保利发展","600048.SH"),
 "建筑材料":("海螺水泥","600585.SH"),"半导体":("北方华创","002371.SZ"),"光刻机":("北方华创","002371.SZ"),
 "医药":("恒瑞医药","600276.SH"),"医疗服务":("爱尔眼科","300015.SZ"),"煤炭":("中国神华","601088.SH"),
 "有色金属":("紫金矿业","601899.SH"),"工业金属":("紫金矿业","601899.SH"),"钢铁":("宝钢股份","600019.SH"),
 "军工":("中航沈飞","600760.SH"),"通信服务":("中兴通讯","000063.SZ"),"通信设备":("中兴通讯","000063.SZ"),
 "软件":("用友网络","600588.SH"),"计算机":("浪潮信息","000977.SZ"),"家电":("美的集团","000333.SZ"),
 "食品":("海天味业","603288.SH"),"电力":("长江电力","600900.SH"),"建筑":("中国建筑","601668.SH"),
 "保险":("中国平安","601318.SH"),"传媒":("分众传媒","002027.SZ"),"新能源":("隆基绿能","601012.SH"),
 "工程机械":("三一重工","600031.SH"),"机器人":("三花智控","002050.SZ")
}
def ind_for(theme):
 for k,v in IND_LEADER.items():
  if k in theme:return v
 return ("","")
def api(method,url,body=None):
 data=json.dumps(body).encode() if body is not None else None
 req=urllib.request.Request(url,data=data,method=method,headers={"Authorization":"Bearer "+tenant_token(),"Content-Type":"application/json"})
 with urllib.request.urlopen(req,timeout=30) as r:return json.loads(r.read().decode())
def pct(v):
 if not v:return None
 return round(sum(1 for x in v if x<=v[-1])/len(v)*100,1)
def status(p):
 if p is None:return ""
 return "低位" if p<30 else ("高位" if p>70 else "中位")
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
 return [M[d][code]["close"] for d in MD if code in M[d] and M[d][code].get("close")]
# dedupe theme+leader keep latest case
def nb(t):return re.sub(r"(Ⅲ|Ⅱ|概念|板块|指数)$","",re.sub(r"\((A股|B股)\)","",t)).strip()
case={}
for x in csv.DictReader(CSV.open(encoding="utf-8-sig")):
 k=nb(x["theme"])
 if k not in case or x["date"]>case[k]["date"]:case[k]=x
rows=[]
for x in case.values():
 tc=theme_price(x["theme"]);sc=stock_price(x["code"]);tp=pct(tc);sp=pct(sc)
 ind_name,ind_code=ind_for(x["theme"]);isc=stock_price(ind_code) if ind_code else [];rows.append([datetime.datetime.now().strftime("%Y%m%d"),x["category"],x["theme"],tp if tp is not None else "",x["leader"],x["code"],sp if sp is not None else "",status(tp),status(sp),x["date"],round(float(x["index_gain"])*100,1),round(float(x["leader_gain"])*100,1),x["first"],round(tc[-1],4) if tc else "",round(sc[-1],2) if sc else "",ind_name,ind_code,pct(isc) if isc else ""])
rows.sort(key=lambda r:(r[3] if isinstance(r[3],(int,float)) else 999,r[6] if isinstance(r[6],(int,float)) else 999))
meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or []
old=next((s for s in sheets if s.get("title")==OLD),None);tab=next((s for s in sheets if s.get("title")==TAB),None)
if tab is None and old is not None:
 res=api("POST",f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/sheets_batch_update",{"requests":[{"updateSheet":{"properties":{"sheetId":old["sheet_id"],"title":TAB}}}]})
 meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or [];tab=next((s for s in sheets if s.get("title")==TAB),None)
if tab is None:
 api("POST",f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/sheets_batch_update",{"requests":[{"addSheet":{"properties":{"title":TAB,"index":len(sheets)}}}]})
 meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or [];tab=next(s for s in sheets if s.get("title")==TAB)
sid=tab["sheet_id"];base=f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/values"
vals=[HDR]+rows+[[""]*len(HDR) for _ in range(max(0,250-len(rows)-1))]
res=api("PUT",base,{"valueRange":{"range":f"{sid}!A1:R250","values":vals}})
print(json.dumps({"tab":TAB,"rows":len(rows),"low":sum(1 for r in rows if r[7]=="低位"),"code":res.get("code"),"msg":res.get("msg")},ensure_ascii=False))
