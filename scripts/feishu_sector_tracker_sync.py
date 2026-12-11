# -*- coding: utf-8 -*-
"""飞书「板块追踪」：每个行业/板块/概念选主板非ST高弹性票，展示板块与个股当前历史分位。"""
import json,re,pickle,urllib.request,datetime,sys,math
from pathlib import Path
R=Path(r"E:/quant-dragon");sys.path.insert(0,str(R))
from scripts.feishu_track_sheet import tenant_token
TAB="板块追踪";OLD="龙头追踪"
HDR=["更新日期","类别","板块/概念","板块当前历史分位(%)","高弹性票","代码","个股当前历史分位(%)","向上弹性","年化波动","板块位置","个股位置","当前板块价","当前个股价"]
CFG=json.loads((R/"config/feishu_sheet.json").read_text(encoding="utf-8"));TOKEN=CFG["spreadsheet_token"]
TI=pickle.loads((R/"data/ths/ths_index.pkl").read_bytes());TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
REGION=("北京","天津","上海","重庆","河北","山西","辽宁","吉林","黑龙江","江苏","浙江","安徽","福建","江西","山东","河南","湖北","湖南","广东","海南","四川","贵州","云南","陕西","甘肃","青海","台湾","内蒙古","广西","西藏","宁夏","新疆","香港","澳门","深圳","广州","杭州","南京","苏州","无锡","宁波","青岛","厦门","福州","济南","郑州","武汉","长沙","成都","西安","合肥","南昌","沈阳","大连","哈尔滨","长春","昆明","贵阳","南宁","海口","太原","石家庄","兰州","西宁","银川","乌鲁木齐","呼和浩特","拉萨","淄博","唐山","温州","东莞","佛山","珠海","中山","惠州","泉州","烟台","潍坊","徐州","常州","南通","绍兴","嘉兴","台州","金华","保定","廊坊","沧州","邯郸","洛阳","襄阳","宜昌","岳阳","株洲","赣州","九江","芜湖","蚌埠","绵阳","宜宾","泸州","遵义","曲靖","大理","咸阳","宝鸡","天水","酒泉","敦煌")
M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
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
def mainboard(c):
 c6=str(c)[:6]
 if str(names.get(c,"")).startswith(("ST","*ST","S*ST","SST","退市")):return False
 return c6.startswith(("600","601","603","605","000","001","002","003"))
def cat(t):
 for k,c in [("DeepSeek","AI/算力"),("深度求索","AI/算力"),("AI","AI/算力"),("算力","AI/算力"),("芯片","半导体"),("半导体","半导体"),("光刻","半导体"),("证券","金融"),("多元金融","金融"),("银行","金融"),("保险","金融"),("军工","军工"),("机器人","机器人"),("汽车","汽车"),("光伏","新能源"),("锂","新能源"),("电池","新能源"),("储能","新能源"),("风电","新能源"),("医药","医药"),("医疗","医药"),("白酒","消费"),("食品","消费"),("养殖","农业"),("猪肉","农业"),("鸡","农业"),("种业","农业"),("煤炭","周期"),("有色","周期"),("铜","周期"),("黄金","周期"),("化工","周期"),("钢铁","周期"),("石油","周期"),("电力","公用"),("通信","科技"),("计算机","科技"),("软件","科技"),("传媒","传媒"),("游戏","传媒"),("房地产","地产"),("建筑","建筑"),("机械","制造"),("家电","消费")]:
  if k in t:return c
 return "其他"
bad=("昨日","成交前十","换手前十","样本股","全收益","B股","转债","次新","融资融券","沪股通","深股通","MSCI","标普","富时","央企","国企改革","地方国企","城市群","自贸区","一带一路","高价股","同花顺A50","市指数","省指数","自治区指数","地区指数","城市指数","县指数")
def nb(t):
 return re.sub(r"(Ⅲ|Ⅱ|概念|板块|指数)$","",re.sub(r"\((A股|B股)\)","",t)).strip()
rows=[];seen=set()
cand={}
for it in TI:
 name=str(it.get("name") or "");code=str(it.get("ts_code") or "");mems0=TM.get(code,[]) or []
 if not name or not code or len(mems0)<5:continue
 b=nb(name)
 if b not in cand or len(mems0)>len(cand[b][2]):cand[b]=(name,code,mems0)
for theme,code,mems0 in cand.values():
 if any(k in theme for k in bad):continue
 if any(r in theme for r in REGION):continue
 b=nb(theme)
 if b in seen:continue
 mems=[c for c in mems0 if c in names and mainboard(c)]
 if len(mems)<5:continue
 # 等权代理
 proxy=[];bp={}
 for d in MD:
  vs=[]
  for c in mems:
   try:px=M[d][c]["close"]
   except Exception:continue
   if not px:continue
   bp.setdefault(c,px);vs.append(px/bp[c])
  if vs:proxy.append(sum(vs)/len(vs))
 if len(proxy)<120:continue
 pr=[proxy[i]/proxy[i-1]-1 for i in range(1,len(proxy))]
 # 个股弹性：上行捕获率
 best=None
 for c in mems:
  px=[]
  for d in MD:
   try:v=M[d][c]["close"]
   except Exception:v=None
   px.append(v)
  sr=[];rr=[]
  for i in range(1,len(px)):
   if px[i] and px[i-1] and pr[i-1] is not None:
    rr.append(pr[i-1]);sr.append(px[i]/px[i-1]-1)
  if len(sr)<120:continue
  up=[sr[i] for i in range(len(rr)) if rr[i]>0]
  ur=[rr[i] for i in range(len(rr)) if rr[i]>0]
  if not up or not ur:continue
  cap=sum(up)/sum(ur) if sum(ur)>0 else 0
  vol=math.sqrt(sum(v*v for v in sr)/len(sr)*252)
  score=cap+0.1*vol
  if best is None or score>best[0]:best=(score,cap,vol,c,px)
 if not best:continue
 _,cap,vol,c,px=best
 rows.append([datetime.datetime.now().strftime("%Y%m%d"),cat(theme),theme,pct(proxy),str(names.get(c,"")),c,pct([v for v in px if v]),round(cap,2),round(vol*100,1),status(pct(proxy)),status(pct([v for v in px if v])),round(proxy[-1],4),round(px[-1],2)])
 seen.add(b)
rows.sort(key=lambda r:(r[3] if isinstance(r[3],(int,float)) else 999,r[6] if isinstance(r[6],(int,float)) else 999))
meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or []
old=next((s for s in sheets if s.get("title")==OLD),None);tab=next((s for s in sheets if s.get("title")==TAB),None)
if tab is None and old is not None:
 api("POST",f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/sheets_batch_update",{"requests":[{"updateSheet":{"properties":{"sheetId":old["sheet_id"],"title":TAB}}}]})
 meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or [];tab=next((s for s in sheets if s.get("title")==TAB),None)
if tab is None:
 api("POST",f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/sheets_batch_update",{"requests":[{"addSheet":{"properties":{"title":TAB,"index":len(sheets)}}}]})
 meta=api("GET",f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or [];tab=next(s for s in sheets if s.get("title")==TAB)
sid=tab["sheet_id"];base=f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/values"
W=18;MAXOUT=2500
vals=[HDR+[""]*(W-len(HDR))]+[r+[""]*(W-len(r)) for r in rows]+[[""]*W for _ in range(max(0,MAXOUT-len(rows)-1))]
res=api("PUT",base,{"valueRange":{"range":f"{sid}!A1:R{MAXOUT}","values":vals}})
print(json.dumps({"tab":TAB,"rows":len(rows),"low":sum(1 for r in rows if r[9]=="低位"),"code":res.get("code"),"msg":res.get("msg")},ensure_ascii=False))
