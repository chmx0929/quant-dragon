# -*- coding: utf-8 -*-
"""把各概念核心票按龙头/中军/小弟/弹性写入盘中主题表「核心票库」。"""
import json,sys
from pathlib import Path
R=Path(r"E:/quant-dragon");sys.path.insert(0,str(R))
from scripts.feishu_track_sheet import tenant_token
import urllib.request
H=json.loads((R/"research/theme_intraday/core_history_full.json").read_text(encoding="utf-8"));names=json.loads((R/"data/live/stock_names.json").read_text(encoding="utf-8")) if (R/"data/live/stock_names.json").exists() else {}
if not names:
 import pickle;names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
CFG=json.loads((R/"config/feishu_projects.json").read_text(encoding="utf-8"));TOKEN=CFG["theme"]["spreadsheet_token"];tok=tenant_token()
TAB="核心票库";ROLE_ORDER=["龙头","中军","小弟","弹性"]
manual={
 "华为昇腾":[("龙头","000158.SZ"),("中军","600839.SH"),("弹性","300339.SZ"),("小弟","002261.SZ")],
 "DeepSeek概念":[("龙头","000818.SZ"),("中军","600126.SH"),("弹性","300766.SZ"),("小弟","600797.SH")],
 "AI视频":[("龙头","603721.SH"),("中军","002555.SZ"),("弹性","300781.SZ"),("小弟","603598.SH")],
 "低空经济":[("龙头","002085.SZ"),("中军","001696.SZ"),("弹性","600843.SH"),("小弟","000099.SZ")],
 "机器人概念":[("龙头","002050.SZ"),("中军","601689.SH"),("弹性","603728.SH"),("小弟","002896.SZ")],
 "证券":[("龙头","601162.SH"),("中军","600030.SH"),("弹性","000750.SZ"),("小弟","601099.SH")],
}
themes={}
for x in H:themes.setdefault(x["theme"],[]).append(x)
rows=[]
for theme,eps in themes.items():
 eps.sort(key=lambda x:x["start"])
 latest=eps[-1]
 if theme in manual:
  rolemap=dict(manual[theme]);src="视频/人工对齐";ep=latest
 else:
  rolemap={};src="历史自动";ep=latest
  for c in ep["cores"]:
   role="小弟" if c["role"]=="前排" else c["role"]
   if role in ROLE_ORDER and role not in rolemap:rolemap[role]=c["code"]
  # 最近3期补缺失角色
  for e in reversed(eps[-3:]):
   for c in e["cores"]:
    role="小弟" if c["role"]=="前排" else c["role"]
    if role in ROLE_ORDER and role not in rolemap:rolemap[role]=c["code"]
  ep=latest
 # 近3期出现次数
 cnt={}
 for e in eps[-3:]:
  for c in e["cores"]:cnt[c["code"]]=cnt.get(c["code"],0)+1
 for role in ROLE_ORDER:
  code=rolemap.get(role)
  if not code:continue
  rows.append([theme,role,code,names.get(code,""),f"{ep['start']}~{ep['peak']}",src,cnt.get(code,0)])
# 去重排序
seen=set();out=[]
for r in sorted(rows,key=lambda x:(x[5]!="视频/人工对齐",x[0],ROLE_ORDER.index(x[1]))):
 k=(r[0],r[1],r[2])
 if k in seen:continue
 seen.add(k);out.append(r)
header=["概念/板块","角色","代码","名称","最近行情段","来源","近3期出现次数"]
# 创建/获取tab
def api(method,url,body=None):
 data=json.dumps(body).encode() if body is not None else None
 req=urllib.request.Request(url,data=data,method=method,headers={"Authorization":"Bearer "+tok,"Content-Type":"application/json"})
 return json.loads(urllib.request.urlopen(req,timeout=60).read().decode())
base=f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{TOKEN}"
meta=api("GET",base+"/sheets/query");sheets=(meta.get("data") or {}).get("sheets") or []
tab=next((s for s in sheets if s.get("title")==TAB),None)
if tab is None:
 api("POST",f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/sheets_batch_update",{"requests":[{"addSheet":{"properties":{"title":TAB,"index":3}}}]})
 meta=api("GET",base+"/sheets/query");tab=next(s for s in (meta.get("data") or {}).get("sheets") or [] if s.get("title")==TAB)
sid=tab["sheet_id"]
url=f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{TOKEN}/values"
api("PUT",url,{"valueRange":{"range":f"{sid}!A1:Z{max(200,len(out)+20)}","values":[[""]*7 for _ in range(max(200,len(out)+20))]}})
api("PUT",url,{"valueRange":{"range":f"{sid}!A1:G1","values":[header]}})
for i in range(0,len(out),400):
 chunk=out[i:i+400];api("PUT",url,{"valueRange":{"range":f"{sid}!A{i+2}:G{i+1+len(chunk)}","values":chunk}})
print(json.dumps({"tab":TAB,"rows":len(out),"themes":len(set(r[0] for r in out))},ensure_ascii=False))
