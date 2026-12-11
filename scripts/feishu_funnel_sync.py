#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把选股漏斗写入飞书「选股漏斗」页签（最新基准日在上）。

列：基准日 | 层级 | 规则 | 剩余 | 本层剔除（≤9 只时列出，附所属板块）

★ 2026-12-09 纠错：原实现把 pick_v7 的 `codes`（本层剔除名单）当「剩余个股」，
  导致已上穿 MA7 的股票被标在「上穿 MA7」行；现明确列「本层剔除」，不再误标。
  最终存活另起汇总行。
"""
from __future__ import annotations
import json, pickle, sys, urllib.request
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
from scripts.feishu_projects import token as project_token  # noqa: E402

TAB = "选股漏斗"
SHOW_WHEN_CUT_LE = 9       # 本层剔除 ≤ 9 只时列出明细（避免误把剔除当剩余）
COLS = ["基准日", "层级", "规则", "剩余", "本层剔除（≤9 只时列出，含板块）"]


def api(method, url, tok, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def _s(v):
    return "" if v is None else v


def _sector_map() -> dict:
    try:
        return pickle.loads((ROOT / "research" / "selection_lab" / "industry_map.pkl").read_bytes())
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 行业表读取失败，板块列将为空：{exc}", file=sys.stderr)
        return {}


def _fmt(codes, sectors: dict) -> str:
    """兼容字符串/dict两种survivors格式，输出名称(代码)·行业。"""
    out = []
    for c in codes:
        if isinstance(c, dict):
            code = str(c.get("code") or "")
            label = str(c.get("name") or code)
            sec = str(c.get("sector") or sectors.get(code, "") or "")
            out.append(f"{label}({code})·{sec}" if sec else f"{label}({code})")
            continue
        c = str(c)
        code = c.split("(")[-1].rstrip(")") if "(" in c else c
        sec = sectors.get(code) or sectors.get(code + "") or ""
        out.append(f"{c}·{sec}" if sec else c)
    return "；".join(out)


def main() -> int:
    token, tok = project_token(), tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    tab = next((s for s in sheets if s.get("title") == TAB), None)
    if tab is None:
        api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
            tok, {"requests": [{"addSheet": {"properties": {"title": TAB, "index": 2}}}]})
        meta = api("GET", base + "/sheets/query", tok)
        sheets = (meta.get("data") or {}).get("sheets") or []
        tab = next(s for s in sheets if s.get("title") == TAB)
    sid = tab["sheet_id"]
    fp = ROOT / "reports" / "funnel_v7.json"
    if not fp.exists():
        print("缺 reports/funnel_v7.json，先跑 funnel_v7.py", file=sys.stderr)
        return 2
    d = json.loads(fp.read_text(encoding="utf-8"))
    layers = d.get("layers") or []
    sectors = _sector_map()
    date = str(d.get("date", ""))
    ncol = len(COLS)
    rows = [COLS]
    prev_name = ""
    for L in layers:
        left = L.get("left") or 0
        cut = L.get("cut") or 0
        name = str(L.get("name", ""))
        cells = ""
        if 0 < cut <= SHOW_WHEN_CUT_LE:
            cells = _fmt((L.get("cut_codes") or [])[:cut], sectors)
        rows.append([date if name != prev_name else "", str(L.get("level") or ""), name, str(left), cells])
        prev_name = name
    # 末行：最终存活（始终列出，没有就写 0 只）
    surv = d.get("survivors") or []
    rows.append(["", "汇总", "★ 最终存活（候选）", str(len(surv)),
                 (_fmt(surv, sectors) if surv else "0 只（今日无候选）")])
    import config.v7 as V7
    _eff = V7.RULE_EFFECTIVE_DATE
    _mode = "生效前回放（现行参数，仅供对照）" if date < _eff else "现行档案实盘口径"
    rows.append([""] * 4)
    rows.append(["口径", "", f"档案 {V7.RULE_PROFILE}｜涨停≥{V7.MIN_LIMIT_UP}｜板块5日≥{V7.MIN_SEC_RET5:g}%｜"
                        f"成交额≥{V7.MIN_AMT/1e8:g}亿｜涨幅>{V7.PCT_B:g}%｜情绪≥{V7.SENT_BUY_MIN}", "", ""])
    rows.append(["说明", "", f"基准日 {date}：{_mode}；生效日 {_eff}（自该日收盘信号起为实盘口径）", "", ""])
    rows.append(["说明", "", "「本层剔除」为当前层被剔除；上市<60交易日/ST/科创/创业/北交已先在股票池层统一过滤；最终存活以汇总行为准", "", ""])
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:V200",
                                        "values": [[""] * 22 for _ in range(200)]}})
    r = api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:V{len(rows)}", "values": rows}})
    print(f"{TAB}: {'ok' if r.get('code') == 0 else '失败'}（{len(rows)-1} 行，基准日 {date}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
