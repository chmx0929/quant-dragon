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
TAB_SIG = "每日信号与运行日志"
ROWS_SPEC = [
["项目", "口径", "备注"],
    ["状态", "2026-12-06 现行方案（P0-1 账本修复后重定基准）", "唯一买点=放量突破；买入不看大盘（与实盘统一）；2026-12-06 采纳涨停家数≥40 门；二次上车已回退；竞价闸门默认关闭（AUCTION_FILTER=0，只留痕不拦截）"],
    ["策略分层", "见独立页签「策略分层」（层级 × 买点/卖点 × 依据，5 列）", "大盘/行业板块/概念/个股四层；内容由 engine/v7_layers.py 生成，参数取自 config/v7.py，与回测/实盘同源"],
    ["大盘闸门", "**买入不看大盘**（与实盘统一）；卖出侧上证破MA7全部清仓", "MARKET_GATE=entry-off；MA7/28/56 仅用于牛熊判定"],
    ["牛市", "MA7>MA28>MA56", "只做 ETF 多头排列的板块"],
    ["熊市", "MA7<MA28<MA56", "红利分支白名单 `DIVETFS` 已收进 config 单一源（2026-12-06 修复内核 NameError）；生产 run_mode 仍固定 bull，熊市分支实际不触发"],
    ["行业层", "110 个板块（49 个有 ETF / 61 个等权）；站上MA7 + 近5日涨幅 ≥3% + 近20日量能↑", "每行业取近40日成交额最大的纯被动ETF（排除主动/港股/QDII/期货）"],
    ["概念层", "成员数≥50 的 68 个概念", "个股须属于至少一个多头排列概念"],
    ["买点（唯一）", "放量突破：上穿MA7 + 涨幅>6% + 成交额>1.2×前5日均成交额（成交额=amount，非成交量） + 收盘>MA28", "单只满仓；市值≤800亿；**成交额≥1亿**；主板非ST"],
    ["个股排序", "板块强度第一键 → 板块内按当日涨幅**最弱**（RANK=insec）", "只影响同板块同日多只候选；D9 已在新基准重验：取最弱四维全胜取最强（累计 +136.05pp / 回撤 −12.02pp / 胜率 +4.1pp / 单笔中位 0.781% vs 0.333%，差异 +15/−13 笔）"],
    ["情绪闸门", "温度分<35 不开新仓（SENT_BUY_MIN=35）；温度分>**95** 暂缓卖出（SENT_HOLD_MAX=95，lag=1）", "PIT 脚本 sentiment_daily.py；2026-12-04 补进 exit_v7；**2026-12-05 D10 由 85 上调到 95**：邻域 75/80/85/88/92/97 全扫，85 是局部谷底（两侧都比它好），95 与 92 等价、比 97/关闭 少依赖 1 笔；差异仅 +2/−0 笔"],
    ["换手上限（D8）", "信号日换手率 > **3×** 自身近 20 日均换手 ⇒ 当日不买（TURN_RATIO_MAX=3.0）", "D8 采纳：换手比 ≥3 倍的 13 笔胜率 23.1%/均值 −4.44%、Spearman rho=−0.237 p=0.034；上限 2.5→4.0 单笔均值单调下滑，3.0 取圆整档；剔除更少（75 vs 69）且不选峰值 2.5"],
    ["尾盘过滤", "信号日 14:30→15:00 涨幅 > **0.95%** 则不买（TAIL30_MAX=0.95）", "0.3~3.0 全区间扫描后用户拍板：相对 0.5 档收益 +336pp/胜率 +2.4pp，回撤 +1.24pp（用户接受）；0.85/0.9/0.95 同一交易集，1.0 起回落"],
    ["卖点", "6 条：大盘破MA7全清 / 个股破MA7 / 个股放量下跌(1.5×5日均额) / 板块连弱2日 / 板块放量下跌(1.5×) / 板块跌>2.5%", "不设固定止损；含 T+1，买入当日不卖"],
    ["股票池", "主板 000/001/002/003/600/601/603/605", "排除 ST/退、科创688/689、创业300/301、北交8x/4x/920"],
    ["仓位", "最多 1 只、满仓（100%）", "只做最强，不做等权分散"],
    ["回测（现行·2026-12-06 03:15）", "毛 **+1047.82%** / 净 +672.76%（**107 笔** / 胜率 51.4% / 已实现回撤 26.37%；2022-01~2026-12-04，含T+1）", "三步：修 P0-1 账本泄漏（78/+796.92% 作废）+ 1 亿成交额地板（116/+515.00%）+ 涨停家数≥40 门（112/+886.63%→**107/+1047.82%**）；剔最赚 1/2/3/5/10 = 662/475/339/177/**+18.2%**"],
    ["分年（复利）", "2022 +2.6%(24) / 2023 +105.8%(11) / 2024 +63.0%(15) / 2025 +55.1%(26) / 2026 +114.9%(31)", "五年全正；笔数合计 107"],
    ["尾部检验", "剔最赚 1/2/3/5/10 笔后 662% / 475% / 339% / 177% / **+18.2%**", "剔 10 笔已转正（此前 −34.0%），但仍薄；历史区间上限，非预期"],
    ["实盘样本", "1 笔：恒铭达 002947（12-01 47.92 → 12-04 50.52，+5.43%，板块大跌触发）", "样本过少，仅作留痕不作为验证"],
    ["14:45 盘中卖点（已评估，任务已删除 2026-12-06）", "原计划 14:45 提前执行个股/板块卖点；回测 107 笔：994.6 vs 1047.8（−53pp），拖一天并不更亏 ⇒ 不采用", "现行唯一路径：收盘判定（20:00 exit_v7）→ 次一交易日开盘卖；大盘破 MA7 同理；脚本仅保留为研究工具"],
 ["盘中扫描", "**已停用**。2026-12-06 分钟级重验（修复分钟价复权后）：10 分钟 bar 卖出 +580% / 下一 bar +563% / 1% 缓冲 +684% / 30 分钟 +485%，全部远低于基准 +1047.82%；盘中提前卖砍右尾且回撤几乎不降", "卖点唯一路径：收盘后 exit_v7 判定 → 次日开盘执行。买入侧只有「14:50~14:57 尾盘确认 + 收盘竞价」值得立项（前视风险需全市场 PIT 验证）"],
    ["空仓资金", "已研究、**暂不落地**。前复权口径：国债511010 +893.6%/回撤25.5%（Calmar 2.55）；黄金159934 +1383%/29.4%（2.73，靠2024-26金价）；银行512800 +619.6%/58.5%、白酒512690 +454%/40.1%（自身五年负收益）", "黄金优于国债但回撤 +4pp 且 regime 依赖；银行/白酒不可用；纳指溢价风险大。用户决定不落地，本项目核心在买卖点"],
 ["定时任务（2026-12-06）", "09:00 晨间提醒 / 20:00 主选股；两个任务都必须写「运行日志」", "09:00：策略说明+每日信号+持仓+净值+运行日志；20:00：策略说明+每日信号+漏斗+持仓+净值+运行日志"],
 ["文档地图", "README（唯一对外说明）/ docs/STATUS（当前状态）/ docs/V7_STRATEGY（规则证据）/ docs/LESSONS（踩坑）/ docs/INDEX（地图）", "reports/ 只有 4 个文件是现行口径；其余为历史实验快照，数字已作废"],
 ["优化经验（LESSONS）", "见 docs/LESSONS_20261206.md：先修账本/单位/前视再谈参数；参数是刀尖+锯齿，只取平台下沿；只有 1 亿地板与涨停≥40 通过门槛；卖点层几乎挖不动", "另：毛收益≠规划收益（对外只报净额）；样本内上限≠预期；参数选择即拟合，样本外只能靠 forward"],
 ["参数验证（2026-12-06）", "买点：PCT_B 6 / MA7突破 / 市值800亿 / 高开9.5% / 尾盘0.95 / 换手3× / 情绪35-95 复验通过；MA3~MA10 全扫 MA7 最优（邻域全崩）；量能=成交额比，1.1/1.2/1.3/1.4/1.5/1.6/1.7/1.8 = +553/+1048/+407/+162/+64/+22/+17/+4%，关闭净额−23% ⇒ 量能确认必要，1.2 为尖峰", "卖出：板块连弱2日、MA有效7、板块跌幅−2.5 维持；二次上车关、固定止损无效、扩池/盘中/绝对成交额门槛均否决"],
 ["预期（保守）", "年化 40%~55%（净）/ 净值回撤 30%~45% 属常态区间", "2026-12-06 bootstrap（20000×，seed 20261206）：p05 +145.4% / 中位 +1021.3% / p95 +5430.5%（正概率 99.9%）⇒ +1047.82% 是 107 笔已实现路径，不是预期"],
    ["T+1", "已遵守：当日买入当日不可卖", "入场价 = 次日开盘价（非信号日收盘）"],
    ["实盘流程（定时任务）", "本仓库活跃任务：工作日 09:00 晨间提醒、20:00 主选股（含卖点/净值/飞书同步）；WorkBuddy 侧另有本地调度，以实际配置为准", "09:00→策略说明/每日信号/持仓/净值/运行日志；20:00→策略说明/每日信号/漏斗/持仓/净值/运行日志；盘中扫描（含 14:45 卖点）均已停用"],
    ["我的操作（每日）", "① 收盘后看推送（次日买不买、买哪只）；② 早 09:00 看提醒；③ 09:30 按开盘价买入那 1 只（满仓）；④ 持仓按卖点提示在**次日开盘**卖出", "开盘价 ≥ 信号日收盘×1.095 则放弃；买入当日不可卖（T+1）"],
    ["我的操作（卖出）", "收盘后收到卖点提示 → **次日开盘卖出**（个股/板块类）；大盘破MA7则全部清仓", "**勿盘中提前卖**：8 组盘中提前卖变体全部更差（MA7/放量盘中噪声大，砍掉的是右偏尾部）；情绪>**95** 时暂缓卖出"],
    ["回测 vs 实盘", "口径已统一：买入不看大盘、卖出看大盘；两侧同为「收盘判定 → 次日开盘执行」", "2026-12-05 统一；盘中实时判定已停用，无此差异项"],
    ["盘中监控表", "**已停用**（2026-12-05）：不再写入盘中情绪/快照", "盘中提前卖实测全部更差，见「盘中扫描」行"],
    ["数据", "每次推荐前检查四类数据新鲜度", "落后则退出码3；市值缺失退出码5（不伪装成0候选）"],
    ["声明", "仅为量化研究参考，不构成投资建议", "对外只引用**净额**（往返 0.3691%，含双边滑点）；毛收益仅用于研究对照，不可当预期收益或资金规划依据"],
]


def strategy_rows() -> list:
    """策略说明（合并策略分层后）：通用口径 + 各层买卖点 + 执行风控。"""
    from engine import v7_layers
    rows = [list(r) for r in ROWS_SPEC if r and r[0] not in ("策略分层", "盘中监控表")]
    rows.append([])
    rows.append(["各层买卖点（参数取 config/v7.py，与回测/实盘同源）"])
    rows.append(["层级", "买点", "卖点", "买点依据", "卖点依据"])
    for r in v7_layers._layers():
        rows.append([r["layer"], r["buy"], r["sell"], r["buy_why"], r["sell_why"]])
    rows.append([])
    rows.append(["执行与风控（跨层）", "规则", "依据"])
    for e in v7_layers.execution_rows():
        rows.append([e["item"], e["rule"], e["why"]])
    return rows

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
    rows = strategy_rows()
    ok = write(token, tok, sid, rows)
    print("策略页签写入:", "ok" if ok else "失败", f"({len(rows)} 行)")
    # 信号写入合并页签（保留运行日志段）
    p = ROOT / "data" / "live" / "paper_v7.json"
    if p.exists():
        recs = json.loads(p.read_text(encoding="utf-8")).get("records", [])
        sig = [["基准日", "市场", "股票名称", "代码", "买点", "涨幅%", "成交额(亿)", "行业",
                "板块ETF", "所属概念", "放弃开盘价(≥此价不买)"]]
        recs = sorted(recs, key=lambda x: str(x.get("date", "")), reverse=True)
        for r in recs[:120]:
            cs = r.get("candidates", [])
            if not cs:
                sig.append([r.get("date"), r.get("market"), "空仓", "", "", "", "", "", "", "", ""])
                continue
            for c in cs[:1]:
                sig.append([r.get("date"), r.get("market"), c.get("name", c.get("code")), c.get("code"),
                            c.get("type"), c.get("pct"), c.get("amt_yi"), c.get("sector", ""),
                            (c.get("sector_etf") or "") + (f"（{c.get('sector_etf_code')}）" if c.get("sector_etf_code") else ""),
                            "、".join(c.get("concepts") or []), c.get("abort_open_above", "")])
        from scripts import feishu_merged as fm
        sid2 = fm.ensure_tab(token, tok, TAB_SIG, index=1)
        cur = fm.read(sid2, token, tok)
        logs, _ = fm.split(cur)
        ok2 = fm.write(sid2, token, tok, fm.compose(logs, sig))
        print("信号页签写入:", "ok" if ok2 else "失败", f"({len(sig)-1} 条)")
    print("https://my.feishu.cn/sheets/" + token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
