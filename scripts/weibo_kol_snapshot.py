# -*- coding: utf-8 -*-
"""每个交易日盘前：抓取靠谱微博博主的近期推荐，写飞书「博主荐股追踪」。"""
import json,re,sys,pickle,email.utils,urllib.request
from pathlib import Path
from datetime import datetime,timedelta
R=Path(r"E:/quant-dragon");A=R/"artifacts";sys.path.insert(0,str(R))
from scripts.feishu_track_sheet import tenant_token
TAB="博主荐股追踪"
# 只跟稳定个人博主：n>=8、个人、扣成本为正/胜率>=55%
TRACK=[
 {"uid":"5645756008","name":"价值投资日志","fans":619200,"note":"n80/62.5%/+1.44净"},
 {"uid":"1657765690","name":"老艾观察","fans":5854000,"note":"n15/93.3%/+3.51净（样本小）"},

]
HDR=["快照日","推荐日","博主","粉丝","代码","名称","推荐时间","来源","原帖摘要","跟踪状态","备注"]
COLS=len(HDR)
_OCR=None
OCR_CACHE=A/"weibo_kol"/"ocr_cache.json"
try: OCR_MAP=json.loads(OCR_CACHE.read_text(encoding="utf-8"))
except Exception: OCR_MAP={}
COMMENT_CACHE=A/"weibo_kol"/"self_comment_cache.json"
try: SELF_COMMENTS=json.loads(COMMENT_CACHE.read_text(encoding="utf-8"))
except Exception: SELF_COMMENTS={}
def ocr_image(url):
 if not url:return ""
 if url in OCR_MAP:return OCR_MAP[url]
 try:
  global _OCR
  if _OCR is None:
   from rapidocr_onnxruntime import RapidOCR
   _OCR=RapidOCR()
  import requests,tempfile
  b=requests.get(url,timeout=20).content
  if not b:return ""
  p=Path(tempfile.gettempdir())/"weibo_kol_ocr.jpg";p.write_bytes(b)
  res,_=_OCR(str(p))
  txt=" ".join(str(x[1]) for x in (res or [])).strip()
  OCR_MAP[url]=txt
  OCR_CACHE.parent.mkdir(parents=True,exist_ok=True)
  OCR_CACHE.write_text(json.dumps(OCR_MAP,ensure_ascii=False),encoding="utf-8")
  return txt
 except Exception as e:
  print("OCR ERR",type(e).__name__,str(e)[:80],file=sys.stderr);return ""
def api(method,url,tok,body=None):
 data=json.dumps(body).encode() if body is not None else None
 req=urllib.request.Request(url,data=data,method=method);req.add_header("Authorization","Bearer "+tok);req.add_header("Content-Type","application/json")
 with urllib.request.urlopen(req,timeout=30) as r:return json.loads(r.read().decode())
# stock map
names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes());code_full={};name_to_code={}
for code,name in names.items():
 c6=str(code)[:6]
 if not re.fullmatch(r"\d{6}",c6):continue
 code_full[c6]=code;nm=str(name).strip()
 if len(nm)>=3:name_to_code.setdefault(nm,c6)
by=__import__("collections").defaultdict(list)
for nm,c in name_to_code.items():by[nm[0]].append((nm,c))
code_re=re.compile(r"(?<!\d)((?:00|30|60|68)\d{4})(?!\d)")
bull=("看好","推荐","关注","买入","低吸","打板","上车","布局","目标价","涨停","加仓","参与","重点","龙头","机会","牛股","强势","突破","反包","连板","首板","补涨","抄底","潜伏","梭哈","干")
def mentions(text):
 out=set()
 for c6 in code_re.findall(text):
  if c6 in code_full:out.add(c6)
 for i,ch in enumerate(text):
  for nm,c in by.get(ch,[]):
   if text.startswith(nm,i):out.add(c)
 return out
def blogger_comments(mid,uid):
 if not mid:return ""
 if mid in SELF_COMMENTS:return SELF_COMMENTS[mid]
 out=[]
 max_id=None
 for _ in range(2):
  try:
   p={"id":str(mid),"mid":str(mid),"max_id_type":0}
   if max_id:p["max_id"]=max_id
   j=S.get("https://m.weibo.cn/comments/hotflow",params=p,timeout=15).json()
   d=j.get("data") or {}
   for c in d.get("data") or []:
    try: cu=str((c.get("user") or {}).get("id") or "")
    except Exception: cu=""
    if cu==str(uid):
     t=re.sub(r"<[^>]+>"," ",c.get("text") or "");t=re.sub(r"\s+"," ",t).strip()
     if len(t)>=3:out.append(t)
   max_id=d.get("max_id")
   if not max_id:break
  except Exception:break
 txt=" ".join(dict.fromkeys(out))[:300]
 SELF_COMMENTS[mid]=txt
 try:
  COMMENT_CACHE.parent.mkdir(parents=True,exist_ok=True);COMMENT_CACHE.write_text(json.dumps(SELF_COMMENTS,ensure_ascii=False),encoding="utf-8")
 except Exception:pass
 return txt

def post_date(s):
 try:return email.utils.parsedate_to_datetime(s)
 except Exception:return None
# weibo API
import requests
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")):S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
today=datetime.now().strftime("%Y%m%d");rows=[];seen=set()
state_path=A/"weibo_kol"/"snapshot_seen.json"
try: seen_state=set(json.loads(state_path.read_text(encoding="utf-8")))
except Exception: seen_state=set()
for b in TRACK:
 for page in range(1,4):
  try:j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"107603{b['uid']}","page":page},timeout=15).json()
  except Exception:break
  for c in (j.get("data") or {}).get("cards") or []:
   m=c.get("mblog") or {}
   if not isinstance(m,dict) or not m:continue
   dt=post_date(m.get("created_at") or "")
   if not dt:continue
   d=dt.strftime("%Y%m%d")
   if d< (datetime.now()-timedelta(days=5)).strftime("%Y%m%d"):continue
   text=re.sub(r"<[^>]+>"," ",m.get("text") or "");text=re.sub(r"\s+"," ",text).strip()
   pic_text=[]
   for p in (m.get("pics") or [])[:4]:
    u=(p.get("large") or {}).get("url") or p.get("url")
    t=ocr_image(u)
    if t: pic_text.append(t)
   selfc=blogger_comments(m.get("id"),b["uid"])
   full=(text+" "+" ".join(pic_text)+" "+selfc).strip()
   if len(full)<30 or not any(x in full for x in bull):continue
   src=("图文" if pic_text else "文字")+("+评论" if selfc else "")
   for c6 in mentions(full):
    k=(b["uid"],d,c6)
    if k in seen:continue
    seen.add(k)
    if k in seen_state:continue
    seen_state.add(k);rows.append([today,d,b["name"],b["fans"],c6,names.get(code_full[c6],""),dt.strftime("%H:%M"),src,full[:180],"待观察",b["note"]])
print("rows",len(rows),flush=True)
# feishu tab
cfg=json.loads((R/"config/feishu_sheet.json").read_text(encoding="utf-8"));token=cfg["spreadsheet_token"];tok=tenant_token();base="https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/"+token
meta=api("GET",base+"/sheets/query",tok);sheets=(meta.get("data") or {}).get("sheets") or []
tab=next((s for s in sheets if s.get("title")==TAB),None)
if tab is None:
 api("POST","https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/"+token+"/sheets_batch_update",tok,{"requests":[{"addSheet":{"properties":{"title":TAB,"index":len(sheets)}}}]})
 meta=api("GET",base+"/sheets/query",tok);sheets=(meta.get("data") or {}).get("sheets") or [];tab=next(s for s in sheets if s.get("title")==TAB)
sid=tab["sheet_id"];url="https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/"+token+"/values"
api("PUT",url,tok,{"valueRange":{"range":f"{sid}!A1:K1","values":[HDR]}})
cur=api("GET",url+f"/{sid}!A1:K10000",tok);vals=((cur.get("data") or {}).get("valueRange") or {}).get("values") or []
last=0
for i,r in enumerate(vals,1):
 if any(x is not None and str(x).strip() for x in r):last=i
exist_keys=set()
for rr in vals:
 if len(rr)>=5 and rr[0] is not None and rr[4] is not None:exist_keys.add((str(rr[0]).strip(),str(rr[4]).strip()))
rows=[rr for rr in rows if (str(rr[0]).strip(),str(rr[4]).strip()) not in exist_keys]
if not rows:print("NO_NEW_DEDUP",flush=True);raise SystemExit(0)
start=max(last+1,2);api("PUT",url,tok,{"valueRange":{"range":f"{sid}!A{start}:K{start+len(rows)-1}","values":rows}})
state_path.parent.mkdir(parents=True,exist_ok=True)
state_path.write_text(json.dumps(sorted(seen_state),ensure_ascii=False),encoding="utf-8")
print(f"{TAB}: ok {len(rows)} 行",flush=True)
