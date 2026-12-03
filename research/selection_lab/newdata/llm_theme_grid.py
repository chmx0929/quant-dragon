#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DeepSeek-Flash chooses one candidate theme per day from deep Top6."""
from __future__ import annotations
import json,os,pickle,re,sys,time
from pathlib import Path
import numpy as np
import urllib.request
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, eval_lib as E
KEY=os.environ.get("DEEPSEEK_API_KEY","")
if not KEY: raise SystemExit("missing key")
SRC=ROOT/"research/selection_lab/newdata/major_news"; OUT=ROOT/"research/selection_lab/newdata/llm_theme_cache.json"

def call(prompt):
 data=json.dumps({"model":"deepseek-flash","messages":[{"role":"user","content":prompt}],"temperature":0.1,"max_tokens":4000,"reasoning_effort":"low"}).encode()
 req=urllib.request.Request("https://api.deepseek.com/chat/completions",data=data,headers={"Authorization":"Bearer "+KEY,"Content-Type":"application/json"})
 with urllib.request.urlopen(req,timeout=240) as r: j=json.loads(r.read().decode())
 txt=j["choices"][0]["message"].get("content") or ""
 m=re.search(r"\{.*\}",txt,re.S)
 if not m: return {}
 try:
  obj=json.loads(m.group(0)); return {str(k):str(v) for k,v in obj.items() if re.fullmatch(r"\d{8}",str(k))}
 except Exception: return {}

def heads(day):
 p=SRC/f"news_{day[:4]}-{day[4:6]}-{day[6:]}.jsonl"
 if not p.exists(): return []
 out=[]
 for line in p.read_text(encoding="utf-8",errors="ignore").splitlines():
  try: r=json.loads(line)
  except Exception: continue
  t=str(r.get("title") or "").strip()
  if t: out.append(t)
  if len(out)>=10: break
 return out

def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 score="v3_regbal_zb1"; df["_s"]=df[score].astype(float)
 days=sorted(df[df.fold.notna()].day.unique())
 cand={}
 for day in days:
  sub=df[(df.day==day)&df._s.notna()].sort_values("_s",ascending=False)
  themes=[]
  for _,r in sub.iterrows():
   th=str(r.theme)
   if th not in themes: themes.append(th)
   if len(themes)>=6: break
  if len(themes)>=2: cand[day]=themes
 cache={}
 if OUT.exists():
  try: cache=json.loads(OUT.read_text(encoding="utf-8"))
  except Exception: cache={}
 missing=[d for d in cand if d not in cache]
 print("days",len(cand),"missing",len(missing),flush=True)
 for i in range(0,len(missing),5):
  batch=missing[i:i+5]; lines=[]
  for day in batch:
   lines.append(f"日期 {day}；候选主题：\n"+"\n".join(f"  {j+1}. {th}" for j,th in enumerate(cand[day]))+f"\n标题："+" | ".join(heads(day)))
  prompt="你是A股短线题材选择器。每个日期从候选主题编号中选1个，依据该日期收盘前已知的新闻标题，判断次日相对上证最强的主题；不要使用未来信息，不要解释。\n严格返回JSON对象 {日期: 编号整数}，编号只能是该日期列出的数字。\n\n"+"\n".join(lines)
  try:
   got=call(prompt)
   for day,idx in got.items():
    try:
     j=int(idx)
     if 1<=j<=len(cand[day]): cache[day]=cand[day][j-1]
    except Exception: pass
   print("[theme]",i+len(batch),"/",len(missing),"got",len(got),flush=True)
  except Exception as e: print("[err]",batch[0],type(e).__name__,str(e)[:100],flush=True); time.sleep(2)
  OUT.write_text(json.dumps(cache,ensure_ascii=False,indent=2),encoding="utf-8")
 print("saved",len(cache))

if __name__=="__main__": main()
