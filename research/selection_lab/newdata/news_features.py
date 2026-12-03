#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Aggregate backfilled major_news to daily features."""
from __future__ import annotations
import json, pickle
from pathlib import Path
from collections import Counter
ROOT=Path(r"E:/quant-dragon"); SRC=ROOT/"research/selection_lab/newdata/major_news"; OUT=ROOT/"research/selection_lab/newdata/major_news_daily.pkl"
def main():
 out={}
 for p in sorted(SRC.glob("news_*.jsonl")):
  day=p.stem.replace("news_","").replace("-",""); n=pos=neg=strong=pol=0; tot=0.0; tools=Counter()
  for line in p.read_text(encoding="utf-8",errors="ignore").splitlines():
   try: r=json.loads(line)
   except Exception: continue
   n+=1; sc=float(r.get("sentiment_score") or 0); tot+=sc
   if sc>0: pos+=1
   if sc<0: neg+=1
   if sc>=3: strong+=1
   if r.get("category")=="policy" or "政策" in str(r.get("title") or ""):
    pol+=1
   for t in r.get("tags") or []: tools[str(t)]+=1
  out[day]={"n":n,"pos":pos,"neg":neg,"strong":strong,"policy":pol,"score":round(tot/n,3) if n else 0,
            "top_tools":[x for x,_ in tools.most_common(5)]}
 OUT.write_bytes(pickle.dumps(out,protocol=4)); print("days",len(out),"saved",OUT)
if __name__=="__main__": main()
