#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重建飞书表格（v7 唯一口径）：
  1) 删除旧系统页签（旧系统台账）
  2) 保留/重建：策略说明、每日信号
  3) 全量重写内容（清空后写），避免历史残留
"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

SPEC_TAB = "策略说明"
SIG_TAB = "每日信号"


def api(method, url, tok, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def spec_rows():
    return [
        ["项目", "口径", "说明"],
        ["系统状态", "v7（2026-12-01 上线，线上唯一方案）", "旧系统 LGBM+题材低吸 已删除，归档 archive/old_quant_system_20261201"],
        ["第一层·大盘", "上证 MA7/28/56", "收盘 > MA7 才开仓；跌破 MA7 全部清仓"],
        ["第二层·行业", "约 50 个细分行业 ETF", "每行业取近40日成交额最大的纯被动ETF（排除主动/QDII/期货/债券）"],
        ["第二层·概念", "成员数 ≥50 的概念（68 个）", "行业ETF站上MA7 + 所属概念多头排列"],
        ["第三层·范围", "主板 000/001/002/003/600/601/603/605（排除 300/301/688/689/8x/4x/920）", "排除 ST、退市、科创688/689、创业300/301、北交8x/4x/920"],
        ["第三层·市值", "总市值 ≤ 800 亿元", "2026-12-01 前该上限因单位错+空转参数从未生效；现为风控约束，非收益来源"],
        ["买点（唯一）", "放量突破", "上穿MA7 + 涨幅>6% + 量>1.2×5日均量 + 收盘>MA28"],
        ["不采用", "缩量贴线", "回测单笔仅+0.92%，稀释整体（+165.6%→+143.0%）"],
        ["卖点", "6 条：大盘破MA7全清 / 个股破MA7 / 个股放量下跌 / 板块连弱2日 / 板块放量下跌 / 板块跌超2.5%",
         "不设固定止损（EXEC_STOP_LOSS=0）、无时间止损；含 T+1"],
        ["T+1", "买入当日不可卖", "回测与实盘均遵守；修复T+1后回测反而更好"],
        ["仓位", "最多 1 只，满仓 100%", "只做最强，不做等权分散；信号不足可空仓"],
        ["回测（当前基准）", "毛 +1047.82% / **净 +672.76%**（2022-01-04~2026-12-04，107 笔，T+1，MAX_POS=1，前复权）",
         "胜率51.4%，单笔均值+2.739%，已实现回撤26.37%/净值33.85%；往返成本0.3691%（含双边滑点）；"
         "毛额仅研究对照，对外只引用净额。旧口径 116/+515.00%、112/+886.63% 已作废"],
        ["分年（笔数／年内）", "2022 +2.6%(24) / 2023 +105.8%(11) / 2024 +63.0%(15) / 2025 +55.1%(26) / 2026 +114.9%(31)",
         "五年 4 正 1 负；2026 单年 +114.9% 而同期上证 −10.1%；笔数合计 107；勿当预期收益"],
        ["实盘流程", "前一晚 20:00 主链路（刷新→选股→卖点→推送）→ 次日 09:00 晨间 → 09:30 按开盘价买入",
         "2026-12-06 起**本机 WorkBuddy 无定时任务**（由 deepseek harness 侧调度）；"
         "盘中巡检由 sector_hourly 每 30 分钟调用 check_sell_v7（只提示不自动执行）"],
        ["数据", "每次推荐前刷新并校验新鲜度", "落后于最近交易日则退出码3，不出信号"],
        ["声明", "仅为量化研究参考，不构成投资建议", ""],
    ]


def sig_rows():
    rows = [["基准日", "市场", "股票名称", "代码", "买点", "涨幅%", "成交额(亿)", "行业", "行业ETF", "所属概念"]]
    p = ROOT / "data" / "live" / "paper_v7.json"
    if p.exists():
        for r in json.loads(p.read_text(encoding="utf-8")).get("records", [])[-120:]:
            cs = r.get("candidates", [])
            if not cs:
                rows.append([r.get("date"), r.get("market"), "空仓", "", "", "", "", "", "", ""])
                continue
            for c in cs:
                rows.append([r.get("date"), r.get("market"), c.get("name", ""), c.get("code", ""),
                             c.get("type", ""), c.get("pct", ""), c.get("amt_yi", ""), c.get("sector", ""),
                             (c.get("sector_etf") or "") + (f"（{c.get('sector_etf_code')}）" if c.get("sector_etf_code") else ""),
                             "、".join(c.get("concepts") or [])])
    return rows


def ensure_tab(token, tok, title):
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    found = next((s for s in sheets if s.get("title") == title), None)
    if found:
        return found["sheet_id"], sheets
    api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
        tok, {"requests": [{"addSheet": {"properties": {"title": title, "index": 1}}}]})
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    found = next((s for s in sheets if s.get("title") == title), None)
    return (found["sheet_id"] if found else None), sheets


def write_all(token, tok, sid, rows):
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    blank = [[""] * 12 for _ in range(300)]
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:L300", "values": blank}})
    ncol = max(len(r) for r in rows)
    col = chr(ord("A") + ncol - 1)
    r = api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:{col}{len(rows)}", "values": rows}})
    return r.get("code") == 0


def main() -> int:
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    # 1) 删除旧系统页签
    for s in sheets:
        if s.get("title") in ("旧系统台账", "Sheet1"):
            api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
                tok, {"requests": [{"deleteSheet": {"sheetId": s["sheet_id"]}}]})
            print("已删除页签:", s.get("title"))
    # 2) 重建两个页签
    for title, rows in ((SPEC_TAB, spec_rows()), (SIG_TAB, sig_rows())):
        sid, _ = ensure_tab(token, tok, title)
        if not sid:
            print("页签创建失败:", title, file=sys.stderr)
            continue
        ok = write_all(token, tok, sid, rows)
        print(f"{title}: {'ok' if ok else '失败'}（{len(rows)-1} 行）")
    meta = api("GET", base + "/sheets/query", tok)
    print("最终页签:", [s["title"] for s in (meta.get("data") or {}).get("sheets") or []])
    print("https://my.feishu.cn/sheets/" + token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
