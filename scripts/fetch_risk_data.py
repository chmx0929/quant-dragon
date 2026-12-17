# -*- coding: utf-8 -*-
"""拉取完整风险数据：限售解禁（float_date/ann_date/ratio）与证监会公告事件，用于 P01 归档复核。A21337 同群限价版直接通过 online.a21337.risk 校验风险。"""
from __future__ import annotations
import argparse,json,pickle,re,sys,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import date,timedelta
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT));OUT=ROOT/"data"/"risk";OUT.mkdir(parents=True,exist_ok=True)
from scripts.backtest_ab_tx import _pro
KW=re.compile("立案|调查|结案|行政处罚|处罚决定|事先告知|监管措施|警示函|公开谴责|通报批评|监管函|撤销|终止")
def sf_day(pro,d):
 for _ in range(3):
  try:return pro.share_float(float_date=d)
  except Exception:time.sleep(0.5)
 return None
def share_float(pro):
 days=[];d=date(2022,1,1);e=date(2027,1,31)
 while d<=e:days.append(d.strftime("%Y%m%d"));d+=timedelta(days=1)
 rows=[];fails=[]
 def one(day):
  df=sf_day(pro,day)
  if df is None:return day,None
  out=[]
  for r in df.itertuples(index=False):
   try:out.append({"ts_code":str(r.ts_code),"ann_date":str(r.ann_date),"float_date":str(r.float_date),"float_share":float(r.float_share or 0),"float_ratio":float(r.float_ratio or 0),"holder_name":str(getattr(r,"holder_name","") or ""),"share_type":str(getattr(r,"share_type","") or "")})
   except Exception:pass
  return day,out
 with ThreadPoolExecutor(max_workers=8) as ex:
  for n,f in enumerate(as_completed([ex.submit(one,d) for d in days]),1):
   day,out=f.result()
   if out is None:fails.append(day)
   else:rows+=out
   if n%100==0:print("sf",n,"/",len(days),"rows",len(rows),"fails",len(fails),flush=True)
 rows=sorted({(r["ts_code"],r["ann_date"],r["float_date"],r["holder_name"],r["share_type"]):r for r in rows}.values(),key=lambda r:(r["float_date"],r["ts_code"],r["ann_date"]))
 OUT.joinpath("share_float.pkl").write_bytes(pickle.dumps(rows));print("sf saved",len(rows),"fails",len(fails),flush=True)
def ann_day(pro,d):
 for _ in range(3):
  try:return pro.anns_d(ann_date=d)
  except Exception:time.sleep(0.5)
 return None
def csrc_local():
 ev=[]
 for f in ["anns_20240102-20261130.pkl","anns_20261201-20261214.pkl"]:
  p=ROOT/"data/alt"/f
  if not p.exists():continue
  d=pickle.loads(p.read_bytes())
  for dt,mp in d.items():
   if f.startswith("anns_20261201") and dt<"20261201":continue
   for code,titles in mp.items():
    for t in titles or []:
     t=str(t)
     if KW.search(t):ev.append((dt,str(code),t))
 return ev
def csrc(pro,start="20200101",end="20231231"):
 ev=csrc_local();print("local events",len(ev),flush=True)
 todo=[];d=date(int(start[:4]),int(start[4:6]),int(start[6:]));e=date(int(end[:4]),int(end[4:6]),int(end[6:]))
 while d<=e:
  if d.weekday()<5:todo.append(d.strftime("%Y%m%d"))
  d+=timedelta(days=1)
 print("fetch days",len(todo),flush=True)
 def one(day):
  df=ann_day(pro,day);out=[]
  if df is None:return day,None
  for r in df.itertuples(index=False):
   t=str(getattr(r,"title","") or "")
   if KW.search(t):out.append((day,str(getattr(r,"ts_code","") or ""),t))
  return day,out
 fails=[]
 with ThreadPoolExecutor(max_workers=8) as ex:
  for n,f in enumerate(as_completed([ex.submit(one,d) for d in todo]),1):
   day,out=f.result()
   if out is None:fails.append(day)
   else:ev+=out
   if n%100==0:print("anns",n,"/",len(todo),"events",len(ev),"fails",len(fails),flush=True)
 ev=sorted(set(ev));OUT.joinpath("csrc_news.pkl").write_bytes(pickle.dumps(ev));print("csrc saved",len(ev),"fails",len(fails),flush=True)
def main():
 ap=argparse.ArgumentParser();ap.add_argument("--what",choices=["all","sf","csrc"],default="all");a=ap.parse_args();pro=_pro()
 if a.what in ("all","sf"):share_float(pro)
 if a.what in ("all","csrc"):csrc(pro)
 if a.what=="all":
  sf=pickle.loads((OUT/"share_float.pkl").read_bytes());news=pickle.loads((OUT/"csrc_news.pkl").read_bytes())
  state=dict(day=max(e[0] for e in news),share_float_as_of=max(r["ann_date"] for r in sf),csrc_as_of=max(e[0] for e in news),share_float_events=len(sf),csrc_events=len(news))
  OUT.joinpath("state.json").write_text(json.dumps(state,ensure_ascii=False,indent=1),encoding="utf-8");print("state",state,flush=True)
if __name__=="__main__":main()
