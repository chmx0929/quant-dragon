# -*- coding: utf-8 -*-
"""检查某交易日PIT归档是否齐全，供以后验证。

用法：python scripts/check_pit_archive.py --date 20261210
检查：
- 细行业 assignments: data/v7_membership/fine/YYYYMMDD.json.gz
- 行业ETF映射: data/v7_membership/proxies/YYYYMMDD.json
- 概念成员: data/member_snapshots/v7/YYYYMMDD.json
"""
import argparse,gzip,json,sys
from pathlib import Path

R=Path(__file__).resolve().parents[1]

def gz(path):
    return json.loads(gzip.decompress(path.read_bytes()))

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--date",required=True,help="YYYYMMDD")
    a=ap.parse_args();d=a.date
    checks={}
    fine=R/"data/v7_membership/fine"/f"{d}.json.gz"
    proxy=R/"data/v7_membership/proxies"/f"{d}.json"
    concept=R/"data/member_snapshots/v7"/f"{d}.json"
    if fine.exists():
        x=gz(fine);checks["fine"]={"ok":len(x.get("assignments") or {})>1000,"rows":len(x.get("assignments") or {}),"observed_at":x.get("observed_at")}
    else:checks["fine"]={"ok":False,"error":"missing"}
    if proxy.exists():
        x=json.loads(proxy.read_text(encoding="utf-8"));checks["proxy"]={"ok":len(x.get("mapping") or {})>10,"rows":len(x.get("mapping") or {}),"observed_at":x.get("observed_at")}
    else:checks["proxy"]={"ok":False,"error":"missing"}
    if concept.exists():
        x=json.loads(concept.read_text(encoding="utf-8"));checks["concept"]={"ok":len(x.get("concept_codes") or {})>10,"rows":len(x.get("concept_codes") or {}),"observed_at":x.get("observed_at")}
    else:checks["concept"]={"ok":False,"error":"missing"}
    print(json.dumps({"date":d,"checks":checks,"all_ok":all(v.get("ok") for v in checks.values())},ensure_ascii=False,indent=1))
    return 0 if all(v.get("ok") for v in checks.values()) else 1

if __name__=="__main__":
    sys.exit(main())
