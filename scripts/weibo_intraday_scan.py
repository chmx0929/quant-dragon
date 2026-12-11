# -*- coding: utf-8 -*-
"""盘中微博扫描：每10分钟取最新帖子，OCR+LLM判断是否为前瞻推荐，更新飞书表。
只保留forward_buy；排除持仓回顾/热门整理/新闻。一股一天一行。
"""
import json,re,sys,pickle,email.utils,datetime,requests,urllib.request
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
from collections import defaultdict
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"weibo_kol";sys.path.insert(0,str(R))
from scripts.feishu_track_sheet import tenant_token
TAB="博主荐股追踪";STATE=K/"intraday_state.json";LEDGER=K/"blogger_ledger.jsonl";MAX_USERS=90
HDR=["日期","首次时间","最近时间","出现次数","代码","名称","博主","可靠度","LLM理由","原帖URL（博主:链接）","摘要","最后扫描"]
KEY=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json").read_text(encoding="utf-8",errors="ignore")).group(1)
now=datetime.datetime.now()
if "--since" in sys.argv:
 try:
  v=sys.argv[sys.argv.index("--since")+1];hh,mm=map(int,v.split(":"))
  slot_start=now.replace(hour=hh,minute=mm,second=0,microsecond=0);slot_end=now
 except Exception:
  slot_end=now.replace(minute=(now.minute//10)*10,second=0,microsecond=0);slot_start=slot_end-datetime.timedelta(minutes=10)
else:
 slot_end=now.replace(minute=(now.minute//10)*10,second=0,microsecond=0);slot_start=slot_end-datetime.timedelta(minutes=10)
# 盘外测试：允许取最近10分钟
# stock map
names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes());code_full={};n2={}
for c,n in names.items():
 c6=str(c)[:6]
 if re.fullmatch(r"\d{6}",c6):
  code_full[c6]=str(c);nm=str(n).strip()
  if len(nm)>=3:n2[nm]=c6
def mainboard(c):
 c6=str(c)[:6];nm=str(names.get(c,""))
 if nm.startswith(("ST","*ST","S*ST","SST","退市")):return False
 return c6.startswith(("600","601","603","605","000","001","002","003"))
# cookies
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")):S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
def pdt(s):
 try:return email.utils.parsedate_to_datetime(s).astimezone().replace(tzinfo=None)
 except Exception:return None
# watchlist: 只选个人股票KOL，不再按大众媒体粉丝数取前60
def fansnum(s):
 s=str(s or "").strip()
 try:
  if s.endswith("万"):return int(float(s[:-1])*10000)
  if s.endswith("亿"):return int(float(s[:-1])*100000000)
  return int(float(s))
 except Exception:return 0
try:wl=json.loads((K/"classified_bloggers.json").read_text(encoding="utf-8"))
except Exception:wl=[]
pool=[]
for x in wl:
 if x.get("class")!="personal_kol":continue
 if int(x.get("stock_score") or 0)<2:continue
 pool.append({"uid":str(x.get("uid")),"name":x.get("name") or "","fansn":fansnum(x.get("fans")),"score":int(x.get("stock_score") or 0)})
pool.sort(key=lambda x:(-x["score"],-x["fansn"]))
picked=pool
manual=[{"uid":"1908417784","name":"遂昌快活林","fansn":1},{"uid":"8403375946","name":"猪吃饲料z","fansn":1},{"uid":"3210943762","name":"滚雪球的凸教授","fansn":1},{"uid":"1731112475","name":"孤狼复盘","fansn":1},{"uid":"7767038436","name":"游资小侠","fansn":1}]
for m in manual:
 if str(m["uid"]) not in {str(x.get("uid")) for x in picked}:picked.append(m)
# OCR
try:
 from rapidocr_onnxruntime import RapidOCR
 _ocr=RapidOCR()
except Exception:_ocr=None
def ocr(url):
 if not url or _ocr is None:return ""
 try:
  b=requests.get(url,timeout=15).content
  if not b:return ""
  import tempfile
  p=Path(tempfile.gettempdir())/"weibo_intraday.jpg";p.write_bytes(b)
  r,_=_ocr(str(p));return " ".join(str(x[1]) for x in (r or []))
 except Exception:return ""
# fetch new posts
posts=[];seen=set()
try:st=json.loads(STATE.read_text(encoding="utf-8"))
except Exception:st={"date":now.strftime("%Y%m%d"),"rows":{},"seen":[]}
if str(st.get("date"))!=now.strftime("%Y%m%d"):st={"date":now.strftime("%Y%m%d"),"rows":{},"seen":[]}
seen=set(st.get("seen") or [])
def fetch_user(u):
 raw=[]
 try:
  j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"107603{u['uid']}","page":1},timeout=15).json()
 except Exception:return raw
 for c in (j.get("data") or {}).get("cards") or []:
  m=c.get("mblog") or {}
  if not isinstance(m,dict) or not m:continue
  mid=str(m.get("id") or "")
  if not mid or mid in seen:continue
  dt=pdt(m.get("created_at") or "")
  if not dt or not(slot_start<=dt<=slot_end):continue
  text=re.sub(r"<[^>]+>"," ",m.get("text") or "");text=re.sub(r"\s+"," ",text).strip()
  pics=[]
  for p in (m.get("pics") or [])[:3]:
   pics.append((p.get("large") or {}).get("url") or p.get("url"))
  raw.append({"uid":str(u["uid"]),"blogger":u.get("name") or "","mid":mid,"created":dt,"text":text,"pics":pics,"url":f"https://weibo.com/{u['uid']}/{mid}"})
 return raw
raw_posts=[]
with ThreadPoolExecutor(max_workers=16) as ex:
 for arr in ex.map(fetch_user,picked):
  raw_posts.extend(arr)
posts=[]
for p in raw_posts:
 if p["mid"] in seen:continue
 ocr_txt=[]
 for uu in p["pics"]:
  t=ocr(uu)
  if t:ocr_txt.append(t)
 p["ocr"]=" ".join(ocr_txt);posts.append(p);seen.add(p["mid"])
# LLM
def batch(items):
 lines=[]
 for i,r in enumerate(items,1):lines.append(f"{i}. 博主={r['blogger']} 内容={r['text'][:700]} OCR={r['ocr'][:300]}")
 p='''你是A股博主“下一交易日可执行推荐”分类器。只判断：博主是否明确建议读者未来买入/关注，而不是回顾已持仓、已赚多少、今日操作或热门整理。
只输出JSON对象：{"results":[{"i":1,"intent":"forward_buy|past_holdings|sell|hot_recap|news|other",""stocks":["原文明确出现、被建议买入或卖出的股票名"],"quote":"证据原文"}]}
规则：建议买入/看好/可关注/低吸/上车/打板/目标价/明天重点→forward_buy；我已持仓/已买入/已赚/浮盈/落袋/今日操作/持仓更新/继续持有→past_holdings；卖出清仓→sell；热门整理/连板/龙虎榜/热度榜→hot_recap；新闻→news；其他→other。past_holdings绝不能归为forward_buy；stocks只填被明确建议未来买入的股票；不要编造。
'''+"\n".join(lines)
 body={"model":"deepseek-chat","temperature":0,"response_format":{"type":"json_object"},"messages":[{"role":"user","content":p}]}
 for _ in range(3):
  try:
   r=requests.post("https://api.deepseek.com/v1/chat/completions",headers={"Authorization":"Bearer "+KEY},json=body,timeout=90)
   if r.status_code==200:return json.loads(r.json()["choices"][0]["message"]["content"]).get("results") or []
  except Exception:pass
 return []
items=[]
for i in range(0,len(posts),8):
 out=batch(posts[i:i+8])
 for x in out:
  try:k=int(x.get("i"))-1
  except Exception:continue
  if 0<=k<min(8,len(posts)-i):
   p=dict(posts[i+k]);p["intent"]=x.get("intent");p["stocks"]=x.get("stocks") or [];p["quote"]=x.get("quote") or ""
   if p["intent"] in ("forward_buy","sell"):
    p["direction"]="买入" if p["intent"]=="forward_buy" else "卖出";items.append(p)
# map stocks
res=[]
for p in items:
 cds=set()
 for s in p.get("stocks") or []:
  s=str(s).strip()
  if s in n2:cds.add(n2[s])
  else:
   for nm,c in n2.items():
    if nm in s or s in nm:cds.add(c);break
 for c in re.findall(r"(?<!\d)((?:00|30|60|68)\d{4})(?!\d)",p["text"]+p["ocr"]):
  if c in code_full:cds.add(c)
 for c in cds:
  if mainboard(c):res.append((c,p))
# 博主推荐台账：买卖都记录（用于后续回测
ledger_keys=set()
if LEDGER.exists():
 for line in LEDGER.read_text(encoding="utf-8").splitlines():
  try:
   e=json.loads(line);ledger_keys.add(e.get("key"))
  except Exception:pass
with LEDGER.open("a",encoding="utf-8") as f:
 for c,p in res:
  key=f"{now.strftime('%Y%m%d')}|{p['blogger']}|{p.get('mid','')}|{c}|{p['direction']}"
  if key in ledger_keys:continue
  ledger_keys.add(key)
  f.write(json.dumps({"key":key,"date":now.strftime("%Y%m%d"),"time":p["created"].strftime("%H:%M"),"blogger":p["blogger"],"direction":p["direction"],"code":c,"name":names.get(c,""),"url":p["url"],"quote":p.get("quote",""),"mid":p.get("mid","")},ensure_ascii=False)+"\n")
res=[(c,p) for c,p in res if p["direction"]=="买入"]
# state update
rows={k:v for k,v in (st.get("rows") or {}).items() if mainboard(k)}
for c,p in res:
 r=rows.setdefault(c,{"code":code_full[c],"name":names.get(code_full[c],""),"first":p["created"].strftime("%H:%M"),"last":now.strftime("%H:%M"),"count":0,"evidence":[]})
 r["last"]=now.strftime("%H:%M");r["count"]+=1
 if not any(e.get("url")==p["url"] for e in r["evidence"]):r["evidence"].append({"blogger":p["blogger"],"url":p["url"],"quote":p.get("quote","")})
for r in rows.values():r["last"]=now.strftime("%H:%M")
st={"date":now.strftime("%Y%m%d"),"rows":rows,"seen":list(seen)};STATE.write_text(json.dumps(st,ensure_ascii=False,indent=1),encoding="utf-8")
# table rebuild
tok=tenant_token();cfg=json.loads((R/"config/feishu_sheet.json").read_text(encoding="utf-8"));token=cfg["spreadsheet_token"]
base=f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{token}";req=urllib.request.Request(base+"/sheets/query",headers={"Authorization":"Bearer "+tok});meta=json.loads(urllib.request.urlopen(req,timeout=30).read().decode());sheets=(meta.get("data") or {}).get("sheets") or [];tab=next(s for s in sheets if s.get("title")==TAB);sid=tab["sheet_id"]
vals=[HDR]
for c,r in sorted(rows.items(),key=lambda kv:kv[1].get("last",""),reverse=True):
 ev=r.get("evidence") or [];bloggers=",".join(dict.fromkeys(e.get("blogger","") for e in ev if e.get("blogger")))
 score=2 if len(set(e.get("blogger") for e in ev))>=2 else 1
 mark="A" if score>=3 else ("B" if score>=2 else "C")
 link="；".join(f"{e.get('blogger','')}:{e['url']}" for e in ev if e.get("url"))
 vals.append([st["date"],r.get("first"),r.get("last"),str(r.get("count",1)),r["code"],r.get("name"),bloggers,mark,"LLM判定前瞻推荐",link,"",now.strftime("%H:%M")])
vals=vals+[[""]*len(HDR) for _ in range(max(0,200-len(vals)))]
url=f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{token}/values";body={"valueRange":{"range":f"{sid}!A1:L200","values":vals}}
req=urllib.request.Request(url,data=json.dumps(body).encode(),method="PUT",headers={"Authorization":"Bearer "+tok,"Content-Type":"application/json"});print(urllib.request.urlopen(req,timeout=30).read().decode()[:200])
print(json.dumps({"slot":[slot_start.strftime("%H:%M"),slot_end.strftime("%H:%M")],"users":len(picked),"new_posts":len(posts),"forward":len(items),"stocks":len(rows)},ensure_ascii=False))
(R/"reports").mkdir(exist_ok=True);(R/"reports/weibo_intraday_latest.json").write_text(json.dumps({"slot":[slot_start.isoformat(),now.isoformat()],"new_posts":len(posts),"forward":len(items),"rows":rows},ensure_ascii=False,indent=1),encoding="utf-8")
