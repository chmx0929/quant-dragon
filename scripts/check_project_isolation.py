# -*- coding: utf-8 -*-
"""四项目隔离检查：P01指纹、四张Feishu表页签、跨项目写入。"""
import sys,json,urllib.request
from pathlib import Path
sys.path.insert(0,r"E:/quant-dragon")
R=Path(r"E:/quant-dragon")
from config.v7 import params_snapshot
from scripts.feishu_track_sheet import tenant_token
EXP={
 "p01":{"title":"P01选股","tabs":{"每日信号","选股漏斗","持仓监控","策略说明","逐笔明细","前向对照","策略实验清单","运行日志"}},
 "huimaqiang":{"title":"回马枪","tabs":{"回马枪信号","运行日志"}},
 "blogger":{"title":"博主推荐","tabs":{"博主荐股追踪","博主推荐台账","博主胜率","板块追踪","运行日志"}},
 "theme":{"title":"盘中主题","tabs":{"框架说明","视频清单","研究假设","核心票库","运行日志"}},
}
errors=[]
snap=params_snapshot()
if snap.get("sha256")!="0c8b2d25e984d2e2":errors.append("P01参数hash变化: "+str(snap.get("sha256")))
def read(p):
 try:return (R/p).read_text(encoding="utf-8")
 except Exception:return ""
for p in ["research/theme_intraday/scripts/asr_batch.py","research/theme_intraday/scripts/fetch_up_videos.py","research/theme_intraday/scripts/distill_framework.py","scripts/weibo_intraday_scan.py","scripts/feishu_blogger_ledger_sync.py","scripts/feishu_sector_tracker_sync.py"]:
 t=read(p)
 for bad in ["pick_v7.py","v7_positions.json","reports/pick_v7","topdown_v9.py"]:
  if bad in t:errors.append(p+" 引用了P01写入路径 "+bad)
for p in ["scripts/pick_v7.py"]:
 t=read(p)
 for bad in ["theme_intraday","weibo_intraday","huimaqiang","blogger_ledger"]:
  if bad in t:errors.append(p+" 引用了非P01模块 "+bad)
cfg=json.loads((R/"config/feishu_projects.json").read_text(encoding="utf-8"));tok=tenant_token()
for key,e in EXP.items():
 token=cfg[key]["spreadsheet_token"]
 q=json.loads(urllib.request.urlopen(urllib.request.Request(f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{token}/sheets/query",headers={"Authorization":"Bearer "+tok}),timeout=30).read().decode())
 tabs={s.get("title") for s in (q.get("data") or {}).get("sheets") or []}
 if tabs!=e["tabs"]:errors.append(key+"页签不一致 missing="+str(e["tabs"]-tabs)+" extra="+str(tabs-e["tabs"]))
print(json.dumps({"p01_hash":snap.get("sha256"),"projects":{k:cfg[k]["title"] for k in cfg},"errors":errors,"ok":not errors},ensure_ascii=False,indent=1))
sys.exit(0 if not errors else 1)
