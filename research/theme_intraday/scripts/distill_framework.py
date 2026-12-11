# -*- coding: utf-8 -*-
"""用LLM从来去由心视频转写中提炼盘中主题交易框架。"""
import json,re,requests
from pathlib import Path
P=Path(r"E:/quant-dragon/research/theme_intraday");T=P/"transcripts"
key=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json").read_text(encoding="utf-8",errors="ignore")).group(1)
parts=[]
for f in sorted(T.glob("*.json")):
 d=json.loads(f.read_text(encoding="utf-8"));parts.append(f"### {d['bvid']} {d['title']}\n{d['transcript']}")
prompt='''你是A股盘中主题交易研究员。下面是B站UP“来去由心”的6个视频转写。请提炼一个可独立研究的“盘中主题交易框架”，并与P01分开。
只输出JSON对象：
{"videos":[{"bvid":"","one_line":"","rules":[""]}],
 "framework":{"market_regime":[""],"theme_selection":[""],"premarket_scenarios":[""],"intraday_trigger":[""],"leader_and_capacity":[""],"entry":[""],"exit_risk":[""],"trend_etf":[""]},
 "stock_examples":[{"name":"","role":""}],
 "unverified_claims":[""],
 "research_hypotheses":[""]}
规则：只提取视频明确表达的内容；区分“盘前预案/盘中确认/低吸/趋势ETF”；区分龙头、前排、容量、辨识度、弹性；不要把它写成已验证策略；不确定的股票名标注“ASR不确定”。
'''+"\n\n".join(parts)
body={"model":"deepseek-chat","temperature":0,"response_format":{"type":"json_object"},"messages":[{"role":"user","content":prompt}]}
r=requests.post("https://api.deepseek.com/v1/chat/completions",headers={"Authorization":"Bearer "+key},json=body,timeout=180);print(r.status_code);txt=r.json()["choices"][0]["message"]["content"];(P/"analysis_llm.json").write_text(txt,encoding="utf-8");print(txt[:2000])
