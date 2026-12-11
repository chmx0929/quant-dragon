# -*- coding: utf-8 -*-
"""项目隔离检查：P01指纹、Feishu页签、跨项目写入/导入。"""
import sys,re,json,urllib.request
from pathlib import Path
sys.path.insert(0,r"E:/quant-dragon")
R=Path(r"E:/quant-dragon")
from config.v7 import params_snapshot
from scripts.feishu_track_sheet import tenant_token
EXPECTED={"每日信号","选股漏斗","持仓监控","策略说明","运行日志","逐笔明细","前向对照","策略实验清单","回马枪信号","博主荐股追踪","板块追踪","博主推荐台账","博主胜率"}
errors=[]
snap=params_snapshot()
if snap.get("sha256")!="0c8b2d25e984d2e2":errors.append("P01参数hash变化: "+str(snap.get("sha256")))
def read(p):
 try:return (R/p).read_text(encoding="utf-8")
 except Exception:return ""
# 非P01项目不得出现P01写入口
for p in ["research/theme_intraday/scripts/asr_batch.py","research/theme_intraday/scripts/fetch_up_videos.py","research/theme_intraday/scripts/distill_framework.py","scripts/weibo_intraday_scan.py","scripts/feishu_blogger_ledger_sync.py","scripts/feishu_sector_tracker_sync.py"]:
 t=read(p)
 for bad in ["pick_v7.py","v7_positions.json","reports/pick_v7","topdown_v9.py"]:
  if bad in t:errors.append(p+" 引用了P01写入路径 "+bad)
# P01核心不得引用研究/微博/H01
for p in ["scripts/pick_v7.py"]:
 t=read(p)
 for bad in ["theme_intraday","weibo_intraday","huimaqiang","blogger_ledger"]:
  if bad in t:errors.append(p+" 引用了非P01模块 "+bad)
# config/v7 允许登记调度命令，但不允许 import/写非P01逻辑
c=read("config/v7.py")
if re.search(r"(import|from)\s+(research\.theme_intraday|scripts\.weibo_intraday|scripts\.huimaqiang)",c):errors.append("config/v7 引用了非P01模块")
# Feishu tabs
cfg=json.loads((R/"config/feishu_sheet.json").read_text(encoding="utf-8"));tok=tenant_token();token=cfg["spreadsheet_token"]
meta=json.loads(urllib.request.urlopen(urllib.request.Request(f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{token}/sheets/query",headers={"Authorization":"Bearer "+tok}),timeout=30).read().decode())
tabs={s.get("title") for s in (meta.get("data") or {}).get("sheets") or []}
if tabs!=EXPECTED:errors.append("Feishu页签不一致: missing="+str(EXPECTED-tabs)+" extra="+str(tabs-EXPECTED))
print(json.dumps({"p01_hash":snap.get("sha256"),"tabs":len(tabs),"errors":errors,"ok":not errors},ensure_ascii=False,indent=1))
sys.exit(0 if not errors else 1)
