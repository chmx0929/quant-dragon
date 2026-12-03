#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM binary buy/skip on deep top1 candidates."""
from __future__ import annotations
import json,os,pickle,re,sys,time
from pathlib import Path
import numpy as np
import urllib.request
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
KEY=os.environ.get("DEEPSEEK_API_KEY","")
if not KEY: raise SystemExit("missing key")
SRC=ROOT/"research/selection_lab/newdata/major_news"; OUT=ROOT/"research/selection_lab/newdata/llm_binary_cache.json"
def call(prompt):
 data=json.dumps({"model":"deepseek-flash","messages":[{"role":"user","content":prompt}],"temperature":0.1,"max_tokens":4000,"reasoning_effort":"low"}).encode()
 req=urllib.request.Request("https://api.deepseek.com/chat/completions",data=data,headers={"Authorization":"Bearer "+KEY,"Content-Type":"application/json"})
 with urllib.request.urlopen(req,timeout=240) as r: j=json.loads(r.read().decode())
 txt=j["choices"][0]["message"].get("content") or ""
 m=re.search(r"\{.*\}",txt,re.S)
 if not m: return {}
 try:
  obj=json.loads(m.group(0)); return {str(k):int(v) for k,v in obj.items() if re.fullmatch(r"\d{8}",str(k)) and int(v) in (0,1)}
 except Exception: return {}
def heads(day):
 p=SRC/f"news_{day[:4]}-{day[4:6]}-{day[6:]}.jsonl"
 if not p.exists(): return []
 out=[]
 for line in p.read_text(encoding="utf-8",errors="ignore").splitlines():
  try: r=json.loads(line)
  except Exception: continue
  t=str(r.get("title") or "").strip()
  if any(k in t for k in ("政策","国务院","央行","财政部","证监会","降准","降息","贴息","补贴","专项债","监管","会议","支持","扩大","改革")): out.append(t)
  if len(out)>=8: break
 return out
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 ns=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8"))
 RR._ensure(df)
 base=RR.gate_mask_any(df,"gate_all") & RR.filter_mask_any(df,"f_no_chase_mom3") & (np.nan_to_num(df["v3_regbal_zb1"].values,nan=-9)>0)
 sig=E.top1_signals(df,ctx,"v3_regbal_zb1",base)
 rmap={(str(r.day),str(r.code)):r for _,r in df.iterrows()}
 tasks={}
 for k,lst in sig.items():
  day=ctx.rows_days[k]; r=rmap.get((day,lst[0]["code"]))
  if r is not None: tasks[day]=r
 cache={}
 if OUT.exists():
  try: cache=json.loads(OUT.read_text(encoding="utf-8"))
  except Exception: cache={}
 missing=[d for d in sorted(tasks) if d not in cache]
 print("tasks",len(tasks),"missing",len(missing),flush=True)
 for i in range(0,len(missing),5):
  batch=missing[i:i+5]; lines=[]
  for day in batch:
   r=tasks[day]
   lines.append(f"日期 {day}；代码 {r.code} 题材 {r.theme}；zb分 {r.v3_regbal_zb1:.3f}；涨跌 {r.pct:.2f}%；换手 {r.turnover:.1f}%；ATR {r.atr_pct:.1f}%；距MA20 {r.dist20:.1f}%；LLM日分 {ns.get(str(day),'NA')}；标题："+" | ".join(heads(day)))
  prompt="你是A股短线风控官。每个日期只有一只深度Top1候选。判断T+1开盘买入、持有1日，是否值得交易（相对上证超额为正）。只能使用T日收盘及之前信息；不要解释。\n严格返回JSON对象 {日期: 1或0}，1=买，0=跳过。\n\n"+"\n".join(lines)
  try:
   got=call(prompt); cache.update(got); print("[bin]",i+len(batch),"/",len(missing),"got",len(got),flush=True)
  except Exception as e: print("[err]",batch[0],type(e).__name__,str(e)[:100],flush=True); time.sleep(2)
  OUT.write_text(json.dumps(cache,ensure_ascii=False,indent=2),encoding="utf-8")
 print("saved",len(cache))
if __name__=="__main__": main()
