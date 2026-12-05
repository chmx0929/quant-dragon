#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 v7 策略口径与每日信号写入飞书表格页签（策略说明 / 每日信号）。幂等。"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB_SPEC = "策略说明"
TAB_SIG = "每日信号"
ROWS_SPEC = [
["项目", "口径", "备注"],
    ["状态", "2026-12-05 现行方案", "唯一买点=放量突破；买入不看大盘（与实盘统一）；二次上车已回退、竞价确认已删除"],
    ["大盘闸门", "**买入不看大盘**（与实盘统一）；卖出侧上证破MA7全部清仓", "MARKET_GATE=entry-off；MA7/28/56 仅用于牛熊判定"],
    ["牛市", "MA7>MA28>MA56", "只做 ETF 多头排列的板块"],
    ["熊市", "MA7<MA28<MA56", "只做红利类 ETF"],
    ["行业层", "约 50 个细分行业 ETF；站上MA7 + 近5日涨幅 ≥3% + 近20日量能↑", "每行业取近40日成交额最大的纯被动ETF（排除主动/港股/QDII/期货）"],
    ["概念层", "成员数≥50 的 68 个概念", "个股须属于至少一个多头排列概念"],
    ["买点（唯一）", "放量突破：上穿MA7 + 涨幅>6% + 量>1.2×5日均量 + 收盘>MA28", "单只满仓；市值≤800亿；主板非ST"],
    ["个股排序", "板块强度第一键 → 板块内按当日涨幅最强（RANK=insec）", "E1：胜率+2.2pp、回撤−3.9pp；仅影响同板块同日多只候选"],
    ["情绪闸门（新）", "温度分<35 不开新仓（SENT_BUY_MIN=35）；温度分>85 暂缓卖出（SENT_HOLD_MAX=85，lag=1）", "PIT 脚本 sentiment_daily.py；已于 2026-12-04 补进 exit_v7；回测 91 笔/+2803.14%/已实现14.86%/净值19.31%/胜率59.3%"],
    ["尾盘过滤", "信号日 14:30→15:00 涨幅 > **0.95%** 则不买（TAIL30_MAX=0.95）", "0.3~3.0 全区间扫描后用户拍板：收益+366pp/胜率+2.0pp，回撤+2.63pp"],
    ["卖点", "6 条：大盘破MA7全清 / 个股破MA7 / 个股放量下跌(1.5×5日均额) / 板块连弱2日 / 板块放量下跌(1.5×) / 板块跌>2.5%", "不设固定止损；含 T+1，买入当日不卖"],
    ["股票池", "主板 000/001/002/003/600/601/603/605", "排除 ST/退、科创688/689、创业300/301、北交8x/4x/920"],
    ["仓位", "最多 1 只、满仓（100%）", "只做最强，不做等权分散"],
    ["回测（现行）", "+2562.22%（**91 笔** / 胜率 60.4% / 已实现 17.77%；2022-01~2026-12-04，含T+1，不计成本=毛收益，insec+尾盘0.95+情绪闸门35/85，买入不看大盘=实盘口径，卖出=触发日次日开盘）", "91 笔，胜率 60.4%，已实现回撤 17.77%；净值回撤 21.15% = 已实现 1.19×（实盘账户看到的是前者）"],
    ["分年（复利）", "2022 +1.6%(21) / 2023 +106.4%(12) / 2024 +101.5%(13) / 2025 +103.8%(23) / 2026 +209.1%(22)", "五年全正；2022 因 tail30 口径修复由 +37.4% 下修至 +1.6%"],
    ["尾部检验", "剔最赚 1/2/3/10 笔后 1667% / 1217% / 894% / 126%", "剔除后仍为正，但收益集中度高"],
    ["实盘样本", "1 笔：恒铭达 002947（12-01 47.92 → 12-04 50.52，+5.43%，板块大跌触发）", "样本过少，仅作留痕不作为验证"],
    ["盘中扫描", "**盘中任务已停用（2026-12-05）**：10/30 分钟扫描回测全部更差（全规则 +422%/+394%、仅大盘 +874% vs 收盘判定 +2562%），回撤 17.77%→24~37%", "卖出统一：20:00 收盘判定 exit_v7 → 次日开盘执行；09:00 只引用昨晚 exit_v7 结论，不用实时价重判"],
    ["空仓资金", "空仓日占 66.2%：首选**国债 ETF 511010（5 年）**，组合 +2505.6%→+2718.5%、回撤 21.15%→20.91%、Calmar 4.89→5.11", "511090(30年)+3127%但自身回撤 −11.44%/2025 年 −8.25%；511260(10年)+2863%/−2.49%；纳指 513300 +4628% 但回撤 35.0%、QDII 溢价 2.95~11.7% 不推荐当现金"],
 ["预期（保守）", "年化 40%~80%、净值回撤 25%~35% 属常态区间", "净值回撤 21.18% = 已实现 15.76% 的 1.34×；勿按 +2478% 做资金规划"],
    ["T+1", "已遵守：当日买入当日不可卖", "入场价 = 次日开盘价（非信号日收盘）"],
    ["实盘流程（定时任务）", "工作日触发｜20:00 主选股：先拉数据(日线/ETF/概念/市值/涨停·炸板·跌停池/复权)→校验→算情绪分→选股→写表→推送；09:00 晨间提醒；10:00~14:30 每30分钟扫描（盘中情绪/卖点/快照选股）", "全部由 deepseek harness 驱动；卖点并入每30分钟扫描，情绪闸门盘中用实时分"],
    ["我的操作（每日）", "① 前晚 20:00 看推送；② 早 09:00 看提醒；③ 09:30 按开盘价买入那1只（满仓）；④ 盘中收到卖点提示就卖（情绪>85 时会提示暂缓）", "开盘价 ≥ 信号日收盘×1.095 则放弃；买入当日不可卖"],
    ["我的操作（卖出）", "收到卖点提示当日卖出（个股/板块类）；大盘破MA7全部清仓", "板块/个股类拖到次日平均多亏 0.62~0.91%/笔"],
    ["回测 vs 实盘", "口径已统一：买入不看大盘、卖出看大盘；差异只剩「判定价收盘vs实时」与「情绪lag1 vs 盘中」⇒ ±10pp 内", "2026-12-04 统一"],
    ["盘中监控表", "每次扫描写：行业强弱 / 量能 / 概念 / **情绪分（盘中）**", "情绪分列 2026-12-04 新增"],
    ["数据", "每次推荐前检查四类数据新鲜度", "落后则退出码3；市值缺失退出码5（不伪装成0候选）"],
    ["声明", "仅为量化研究参考，不构成投资建议", ""],
]


def api(method: str, url: str, tok: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def ensure_tab(token: str, tok: str, title: str) -> str | None:
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    found = next((s for s in sheets if s.get("title") == title), None)
    if found is None:
        body = {"requests": [{"addSheet": {"properties": {"title": title, "index": 1}}}]}
        api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update", tok, body)
        meta = api("GET", base + "/sheets/query", tok)
        sheets = (meta.get("data") or {}).get("sheets") or []
        found = next((s for s in sheets if s.get("title") == title), None)
        print("[feishu] 新建页签", title)
    return found["sheet_id"] if found else None


def write(token: str, tok: str, sid: str, rows: list) -> bool:
    ncol = max(len(r) for r in rows)
    col = chr(ord("A") + ncol - 1)
    rng = f"{sid}!A1:V{len(rows)}"
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    blank = [[""] * 22 for _ in range(200)]
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:V200", "values": blank}})
    r = api("PUT", url, tok, {"valueRange": {"range": rng, "values": rows}})
    return r.get("code") == 0


def main() -> int:
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token = cfg["spreadsheet_token"]
    tok = tenant_token()
    sid = ensure_tab(token, tok, TAB_SPEC)
    if not sid:
        print("页签创建失败", file=sys.stderr)
        return 2
    ok = write(token, tok, sid, ROWS_SPEC)
    print("策略页签写入:", "ok" if ok else "失败")
    # 信号页签：读 paper 记录
    p = ROOT / "data" / "live" / "paper_v7.json"
    if p.exists():
        recs = json.loads(p.read_text(encoding="utf-8")).get("records", [])
        rows = [["基准日", "市场", "股票名称", "代码", "买点", "涨幅%", "成交额(亿)", "行业", "板块ETF", "所属概念", "放弃开盘价(≥此价不买)"]]
        recs = sorted(recs, key=lambda x: str(x.get("date", "")), reverse=True)
        for r in recs[:120]:
            cs = r.get("candidates", [])
            if not cs:
                rows.append([r.get("date"), r.get("market"), "空仓", "", "", "", "", "", "", "", ""])
                continue
            for c in cs[:1]:   # 只推最强 ETF 的 1 只（满仓单票）
                rows.append([r.get("date"), r.get("market"), c.get("name", c.get("code")), c.get("code"),
                             c.get("type"), c.get("pct"), c.get("amt_yi"), c.get("sector", ""),
                             (c.get("sector_etf") or "") + (f"（{c.get('sector_etf_code')}）" if c.get("sector_etf_code") else ""),
                             "、".join(c.get("concepts") or []), c.get("abort_open_above", "")])
        sid2 = ensure_tab(token, tok, TAB_SIG)
        if sid2:
            ok2 = write(token, tok, sid2, rows)
            print("信号页签写入:", "ok" if ok2 else "失败", f"({len(rows)-1} 条)")
    print("https://my.feishu.cn/sheets/" + token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
