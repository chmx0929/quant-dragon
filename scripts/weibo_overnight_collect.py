# -*- coding: utf-8 -*-
"""微博认证财经博主 17:00-08:00 轮询采集：最新帖子/图片OCR/评论/持仓线索。

2026-12-11补充：
- 充电视频需登录态 cookies；旧版未登录会跳过，不是权限问题；
- 图片OCR优先用 scripts/deepseek_ocr.py（DeepSeek OCR），失败留空；
- 观察池=367认证活跃 + 顶级游资王 + 猪吃饲料z + 满仓攻略君 + 复利玫瑰；
- 仅研究/纸面，不改P01。
"""
import json,re,time,requests,email.utils,hashlib,tempfile,datetime
from pathlib import Path
from PIL import Image
from deepseek_ocr import ocr_image
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"weibo_kol";OUT=K/"overnight";OUT.mkdir(exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
# watchlist
bs=[b for b in json.loads((K/"verified_active.json").read_text(encoding="utf-8")) if b.get("active")]
manual=[{"uid":"6475628130","name":"顶级游资王","fans":"10.2万","verified_reason":"财经博主"},{"uid":"8403375946","name":"猪吃饲料z","fans":"1.2万","verified_reason":""},{"uid":"7712162306","name":"满仓攻略君","fans":"","verified_reason":""},{"uid":"1920323413","name":"复利玫瑰顺势而为","fans":"","verified_reason":""}]
seen_uids={b["uid"] for b in bs}
for m in manual:
 if m["uid"] not in seen_uids:bs.append({**m,"active":True,"posts":[]})
statef=K/"overnight_state.json"
try:STATE=json.loads(statef.read_text(encoding="utf-8"))
except Exception:STATE={"seen":[],"cursor":0}
seen=set(STATE.get("seen") or [])
def strip(t):return re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",t or "")).strip()
def ocr(url):
 try:
  b=requests.get(url,timeout=15).content
  return ocr_image(b,"img.jpg","image/jpeg")[:1200]
 except Exception:return ""
def self_comments(mid,uid):
 out=[]
 try:
  j=S.get("https://m.weibo.cn/comments/hotflow",params={"id":mid,"mid":mid,"max_id_type":0},timeout=12).json()
  for c in (j.get("data") or {}).get("data") or []:
   if str((c.get("user") or {}).get("id"))==str(uid):out.append(strip(c.get("text"))[:200])
 except Exception:pass
 return " ".join(out)
def cycle():
 start=datetime.datetime.now()
 end=start+datetime.timedelta(minutes=25);records=[]
 # chunk through all bloggers, 20 per cycle
 n=len(bs);chunk=[]
 for i in range(20):chunk.append(bs[(STATE.get("cursor",0)+i)%n])
 ocr_budget=20
 for bi,b in enumerate(chunk):
  if bi%5==0:print("cycle",bi,"/",len(chunk),flush=True)
  try:j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"107603{b['uid']}","page":1},timeout=8).json()
  except Exception:continue
  for c in (j.get("data") or {}).get("cards") or []:
   m=c.get("mblog") or {};mid=str(m.get("id") or "")
   if not mid or mid in seen:continue
   seen.add(mid);txt=strip(m.get("text"));pics=[]
   for p in (m.get("pics") or [])[:2]:
    u=(p.get("large") or {}).get("url") or p.get("url")
    if u:pics.append(u)
   # OCR only if text/pics suggest holdings or stock pick
   ocrtext=""
   if pics and ocr_budget>0 and any(k in txt for k in ["持仓","成本","买入","卖出","加仓","减仓","实盘","涨停","票","仓"]):
    ocr_budget-=1
    ocrtext=ocr(pics[0])[:1200]
   cm=self_comments(mid,b["uid"])
   records.append({"ts":datetime.datetime.now().isoformat(timespec="seconds"),"created":m.get("created_at"),"mid":mid,"uid":b["uid"],"blogger":b["name"],"verified_reason":b.get("verified_reason",""),"text":txt[:500],"ocr":ocrtext,"self_comment":cm,"pics":pics})
 # save daily file
 day=start.strftime("%Y%m%d");f=OUT/f"{day}.jsonl"
 with f.open("a",encoding="utf-8") as fh:
  for r in records:fh.write(json.dumps(r,ensure_ascii=False)+"\n")
 STATE["seen"]=list(seen)[-20000:];STATE["cursor"]=(STATE.get("cursor",0)+20)%n;statef.write_text(json.dumps(STATE,ensure_ascii=False),encoding="utf-8")
 print(datetime.datetime.now().strftime("%H:%M"),"records",len(records),"total",len(seen),flush=True)
if __name__ == "__main__" and "--once" in __import__("sys").argv:
 cycle()
else:
 while True:
  now=datetime.datetime.now()
  if now.hour>=17 or now.hour<8:
   cycle()
  else:break
  time.sleep(1500)
