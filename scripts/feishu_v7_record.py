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
    ["状态", "2026-12-05 现行方案", "唯一买点=放量突破；买入不看大盘（与实盘统一）；二次上车已回退；竞价闸门默认关闭（AUCTION_FILTER=0，只留痕不拦截）"],
    ["大盘闸门", "**买入不看大盘**（与实盘统一）；卖出侧上证破MA7全部清仓", "MARKET_GATE=entry-off；MA7/28/56 仅用于牛熊判定"],
    ["牛市", "MA7>MA28>MA56", "只做 ETF 多头排列的板块"],
    ["熊市", "MA7<MA28<MA56", "只做红利类 ETF"],
    ["行业层", "约 50 个细分行业 ETF；站上MA7 + 近5日涨幅 ≥3% + 近20日量能↑", "每行业取近40日成交额最大的纯被动ETF（排除主动/港股/QDII/期货）"],
    ["概念层", "成员数≥50 的 68 个概念", "个股须属于至少一个多头排列概念"],
    ["买点（唯一）", "放量突破：上穿MA7 + 涨幅>6% + 量>1.2×5日均量 + 收盘>MA28", "单只满仓；市值≤800亿；主板非ST"],
    ["个股排序", "板块强度第一键 → 板块内按当日涨幅**最弱**（RANK=insec）", "只影响同板块同日多只候选；D9 已在新基准重验：取最弱四维全胜取最强（累计 +136.05pp / 回撤 −12.02pp / 胜率 +4.1pp / 单笔中位 0.781% vs 0.333%，差异 +15/−13 笔）"],
    ["情绪闸门", "温度分<35 不开新仓（SENT_BUY_MIN=35）；温度分>**95** 暂缓卖出（SENT_HOLD_MAX=95，lag=1）", "PIT 脚本 sentiment_daily.py；2026-12-04 补进 exit_v7；**2026-12-05 D10 由 85 上调到 95**：邻域 75/80/85/88/92/97 全扫，85 是局部谷底（两侧都比它好），95 与 92 等价、比 97/关闭 少依赖 1 笔；差异仅 +2/−0 笔"],
    ["换手上限（D8）", "信号日换手率 > **3×** 自身近 20 日均换手 ⇒ 当日不买（TURN_RATIO_MAX=3.0）", "D8 采纳：换手比 ≥3 倍的 13 笔胜率 23.1%/均值 −4.44%、Spearman rho=−0.237 p=0.034；上限 2.5→4.0 单笔均值单调下滑，3.0 取圆整档；剔除更少（75 vs 69）且不选峰值 2.5"],
    ["尾盘过滤", "信号日 14:30→15:00 涨幅 > **0.95%** 则不买（TAIL30_MAX=0.95）", "0.3~3.0 全区间扫描后用户拍板：相对 0.5 档收益 +336pp/胜率 +2.4pp，回撤 +1.24pp（用户接受）；0.85/0.9/0.95 同一交易集，1.0 起回落"],
    ["卖点", "6 条：大盘破MA7全清 / 个股破MA7 / 个股放量下跌(1.5×5日均额) / 板块连弱2日 / 板块放量下跌(1.5×) / 板块跌>2.5%", "不设固定止损；含 T+1，买入当日不卖"],
    ["股票池", "主板 000/001/002/003/600/601/603/605", "排除 ST/退、科创688/689、创业300/301、北交8x/4x/920"],
    ["仓位", "最多 1 只、满仓（100%）", "只做最强，不做等权分散"],
    ["回测（现行·2026-12-05 D10 后）", "+860.63%（**77 笔** / 胜率 55.8% / 已实现回撤 22.62%；2022-01~2026-12-04，含T+1，不计成本=毛收益，insec+尾盘0.95+换手比上限3.0+情绪闸门35/95，买入不看大盘=实盘口径，卖出=触发日次日开盘）", "⚠ 2026-12-05 **三次**重定：①修「无 ETF 板块收益率漏 /100」（+2562.22%→+430.29%）；②采纳换手比上限 3.0（→+659.87%）；③情绪抑制 85→95（→+860.63%）。剔最赚 1/2/3/5/10 笔 = 537.7/381.4/267.4/131.5/**+3.15%（剔 10 笔仍为正）**"],
    ["分年（复利）", "2022 +12.9%(16) / 2023 +101.5%(9) / 2024 +41.7%(13) / 2025 +40.7%(21) / 2026 +111.7%(18)", "五年全正；笔数合计 77。2024/2025 因情绪抑制 85→95 抬高（2024 18.9→41.7、2025 32.7→40.7），2022 因 tail30 口径修复由 +37.4% 下修至 +12.9%"],
    ["尾部检验", "剔最赚 1/2/3/5/10 笔后 537.7% / 381.4% / 267.4% / 131.5% / **+3.15%**", "剔 10 笔仍为正（D10 前为 −16.28%）；bootstrap 20000 次 p05 +161.11% / p95 +3870.55%（跨 24 倍）⇒ 估计本身高度不确定"],
    ["实盘样本", "1 笔：恒铭达 002947（12-01 47.92 → 12-04 50.52，+5.43%，板块大跌触发）", "样本过少，仅作留痕不作为验证"],
    ["盘中扫描", "**盘中任务已停用（2026-12-05）**：8 组盘中提前卖变体在 **D7 前**基准上全部更差（最好 +873.7% vs 当时基准 +2562.2%），回撤 17.77%→24~37%", "卖点唯一路径：收盘后 exit_v7 判定 → 次日开盘执行；09:00 只引用前一晚 exit_v7 结论。⚠ D7 后该组实验绝对数字作废、方向大概率不变（砍右偏尾部）"],
    ["空仓资金", "已研究，**2026-12-05 决定暂不落地**，不纳入当前口径", "曾比较国债 ETF：511010（5 年）风险调整后最优（自身回撤 −1.56%）；用户明确不作资金层改动，本项目核心在买卖点。仅作背景，不参与回测"],
 ["预期（保守）", "年化 40%~80%、净值回撤 25%~35% 属常态区间", "⚠ D10 后扰动+bootstrap 已重跑：基准在 16 组扰动中列 73.3% 分位（中位 +617.28%），bootstrap p05 +161.11%、实测在 51.2% 分位、p05→p95 跨 24 倍 ⇒ +860.63% 是这 77 笔已实现路径，不是预期，区间上沿性质仍成立"],
    ["T+1", "已遵守：当日买入当日不可卖", "入场价 = 次日开盘价（非信号日收盘）"],
    ["实盘流程（定时任务）", "WorkBuddy：工作日 08:05 主选股（刷数据→校验→情绪分→选股含漏斗→卖点判定→推送）、08:25 补跑守护、周五 16:00 周复盘；deepseek harness：09:00 选股/推送、09:20 守护、09:25 竞价留痕", "两套调度同策略同数据；盘中监控（10:00~14:30 每 30 分钟）已于 2026-12-05 全部停用"],
    ["我的操作（每日）", "① 收盘后看推送（次日买不买、买哪只）；② 早 09:00 看提醒；③ 09:30 按开盘价买入那 1 只（满仓）；④ 持仓按卖点提示在**次日开盘**卖出", "开盘价 ≥ 信号日收盘×1.095 则放弃；买入当日不可卖（T+1）"],
    ["我的操作（卖出）", "收盘后收到卖点提示 → **次日开盘卖出**（个股/板块类）；大盘破MA7则全部清仓", "**勿盘中提前卖**：8 组盘中提前卖变体全部更差（MA7/放量盘中噪声大，砍掉的是右偏尾部）；情绪>85 时暂缓卖出"],
    ["回测 vs 实盘", "口径已统一：买入不看大盘、卖出看大盘；两侧同为「收盘判定 → 次日开盘执行」", "2026-12-05 统一；盘中实时判定已停用，无此差异项"],
    ["盘中监控表", "**已停用**（2026-12-05）：不再写入盘中情绪/快照", "盘中提前卖实测全部更差，见「盘中扫描」行"],
    ["数据", "每次推荐前检查四类数据新鲜度", "落后则退出码3；市值缺失退出码5（不伪装成0候选）"],
    ["声明", "仅为量化研究参考，不构成投资建议", "所有收益为毛收益（COST=0）回测值，往返成本实算约 0.369%，不可当预期收益或资金规划依据"],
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
