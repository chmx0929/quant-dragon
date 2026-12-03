#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DeepSeek-V4.1-Flash batch reranker on deep Top5 candidates."""
from __future__ import annotations
import json,os,pickle,re,sys,time
from pathlib import Path
import numpy as np
import urllib.request
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, eval_lib as E
KEY=os.environ.get("DEEPSEEK_API_KEY","")
if not KEY: raise SystemExit("missing key")
OUT=ROOT/"research/selection_lab/newdata/llm_picks.json"; CACHE=ROOT/"research/selection_lab/newdata/llm_pick_cache.json"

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

def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 # candidate score prefer roll12 rc1, fallback others
 score="v3_roll12_rc1" if "v3_roll12_rc1" in df.columns else "v3_regbal_zb1"
 df["_s"]=df[score].astype(float)
 # add minute features
 mp=pickle.loads((ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl").read_bytes())
 def mv(d,c,k):
  v=mp.get((str(d),str(c)))
  names=["first","last","day","cp","vwap","range","vf","vl","hi"]
  return v[names.index(k)] if v is not None else None
 # daily news LLM score
 ns=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8")) if (ROOT/"research/selection_lab/newdata/llm_daily_scores.json").exists() else {}
 days=sorted(d for d in df[df.fold.notna()].day.unique() if "20250101"<=d<="20261127")
 todo={}
 for day in days:
  sub=df[(df.day==day)&df._s.notna()].sort_values("_s",ascending=False).head(6)
  if len(sub)<2: continue
  todo[day]=sub
 cache={}
 if CACHE.exists():
  try: cache=json.loads(CACHE.read_text(encoding="utf-8"))
  except Exception: cache={}
 missing=[d for d in todo if d not in cache]
 print("days",len(todo),"missing",len(missing),flush=True)
 for i in range(0,len(missing),3):
  batch=missing[i:i+3]; lines=[]
  for day in batch:
   sub=todo[day]; lines.append(f"日期 {day}，上证/宽度见候选。")
   for _,r in sub.iterrows():
    lines.append(f"  代码 {r.code} 题材 {r.theme} 阶段? 分数 {r._s:.3f} 涨跌 {r.pct:.2f}% 换手 {r.turnover:.1f}% 距MA20 {r.dist20:.1f}% ATR {r.atr_pct:.1f}% 日内首30/末30 {mv(day,r.code,'first')}/{mv(day,r.code,'last')} 尾/首量比 {mv(day,r.code,'vl')}/{mv(day,r.code,'vf')} 当日消息分 {ns.get(str(day),0)}")
  prompt="你是A股短线选股器。每个日期只能从当天候选里选1只，T日收盘已知信息，T+1开盘买入、持有1个交易日，目标是相对上证超额为正。不要使用未来信息，不要解释。\n严格返回JSON对象 {日期: 代码}。\n\n"+"\n".join(lines)
  try:
   got=call(prompt); cache.update(got); print("[llm]",i+len(batch),"/",len(missing),"got",len(got),flush=True)
  except Exception as e: print("[err]",batch[0],type(e).__name__,str(e)[:100],flush=True); time.sleep(2)
  CACHE.write_text(json.dumps(cache,ensure_ascii=False,indent=2),encoding="utf-8")
 OUT.write_text(json.dumps(cache,ensure_ascii=False,indent=2),encoding="utf-8")
 print("saved",len(cache))

if __name__=="__main__": main()
