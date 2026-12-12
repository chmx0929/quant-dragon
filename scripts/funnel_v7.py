#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P01 漏斗展示工具，读取 pick_v7 记录的剔除明细。

按 reports/pick_v7.json 的日期读取 reports/v7_funnel_<日期>.json。
归档缺失时用当前配置重新运行选股器并写临时文件。重算可能和原信号不同。
输出：reports/funnel_v7.json {date, layers:[{stage, name(规则), level(股票池/大盘/板块/个股), left, cut, cut_codes}]}。
注意：cut_codes 是「本层剔除」的股票，不是剩余股票。
"""

from __future__ import annotations
import json, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "funnel_v7.json"


# 层级归属：大盘 / 板块 / 个股（股票池为基础过滤）
LEVEL = {
    "S1": "股票池",
    "S2": "股票池",
    "S0": "股票池",
    "S3": "板块",
    "S4": "板块",
    "S5": "板块",
    "S6": "板块",
    "S7": "板块",
    "S8": "板块",
    "S31": "板块",
    "S32": "个股",
    "S27": "大盘",
    "S30": "大盘",
}
for _sid in (
    "S9",
    "S10",
    "S11",
    "S12",
    "S13",
    "S14",
    "S15",
    "S16",
    "S17",
    "S18",
    "S19",
    "S20",
    "S29",
    "S21",
    "S22",
    "S23",
    "S24",
    "S25",
    "S26",
    "S28",
):
    LEVEL[_sid] = "个股"


def read_source():
    reports = ROOT / "reports"
    pick = reports / "pick_v7.json"
    plan = json.loads(pick.read_text(encoding="utf-8")) if pick.exists() else {}
    date = plan.get("date")
    archived = reports / f"v7_funnel_{date}.json"
    if date and archived.is_file():
        source = json.loads(archived.read_text(encoding="utf-8"))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "funnel.json"
            cmd = [
                sys.executable,
                str(ROOT / "scripts" / "pick_v7.py"),
                "--funnel-out",
                str(raw),
                "--out",
                str(Path(tmp) / "pick.json"),
            ]
            if date:
                cmd.extend(["--end", date, "--date", date])
            r = subprocess.run(
                cmd,
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if r.returncode or not raw.exists():
                raise RuntimeError(f"本轮未成功生成选股漏斗：{(r.stderr or '')[-300:]}")
            source = json.loads(raw.read_text(encoding="utf-8"))
    if (
        not source.get("date")
        or (date and source["date"] != date)
        or not source["check"]["ok"]
    ):
        raise ValueError("选股和漏斗的日期或完整性校验不符")
    if "all_candidates" in plan:
        expected = {r["code"] for r in plan["all_candidates"]}
        if expected != {r["code"] for r in source["survivors"]}:
            raise ValueError("漏斗与同日选股名单不符，拒绝发布")
    return source


def main() -> int:
    d = read_source()
    stages = d.get("stages") or []
    layers = []
    for st in stages:
        layers.append(
            {
                "stage": st.get("stage"),
                "name": st.get("label") or st.get("stage"),
                "level": LEVEL.get(str(st.get("stage")), "其他"),
                "left": st.get("remain"),
                "cut": st.get("cut"),
                "cut_codes": st.get("codes") or [],
            }
        )
    out = {
        "date": d.get("date"),
        "market": d.get("market"),
        "universe": d.get("universe"),
        "survivors": d.get("survivors"),
        "layers": layers,
        "mode": d["mode"],
        "gates": d.get("gates", []),
        "unevaluated": d.get("unevaluated", 0),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"=== v7 选股漏斗 · 基准日 {out['date']}（来自 pick_v7 内置打点）===")
    for L in layers:
        print(f"{L['name'][:26]:<28} {L['left']:>6}  剔除 {L['cut']:>6}")
        if L["cut_codes"] and (L["cut"] or 0) <= 10:
            print("      本层剔除：" + "、".join(x["code"] for x in L["cut_codes"]))
        elif 0 < (L["left"] or 0) < 10:
            print("      （剩余明细未打点，仅数字）")
    print(f"存活 {len(out['survivors'])} 只，未评估 {out['unevaluated']} 只")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
