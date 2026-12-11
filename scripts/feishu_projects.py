# -*- coding: utf-8 -*-
"""四项目Feishu表格路由：环境变量 > 脚本名/任务名推断。"""
import os,json,sys
from pathlib import Path
R=Path(__file__).resolve().parent.parent
CFG=R/"config/feishu_projects.json"
def load():
 try:return json.loads(CFG.read_text(encoding="utf-8"))
 except Exception:return {}
def project(argv=None):
 p=os.environ.get("FEISHU_PROJECT","").strip()
 if p in ("p01","huimaqiang","blogger","theme"):return p
 text=" ".join(sys.argv or (argv or []))
 if any(k in text for k in ("回马枪","huimaqiang","hmq","H01")):return "huimaqiang"
 if any(k in text for k in ("微博","博主","板块","blogger","weibo","sector")):return "blogger"
 if any(k in text for k in ("主题","theme_intraday")):return "theme"
 return "p01"
def cfg(p=None):
 d=load();p=p or project();return d.get(p) or d.get("p01") or {}
def token(p=None):return cfg(p).get("spreadsheet_token","")
def url(p=None):return cfg(p).get("url","")
