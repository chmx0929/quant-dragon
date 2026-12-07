# -*- coding: utf-8 -*-
"""飞书「策略说明」通用口径行（唯一来源，参数直接取 config/v7.py）。

由 scripts/feishu_v7_record.py 消费；与 engine/v7_layers.py 的「各层买卖点」表拼接后写入飞书。
改参数后无需手改飞书：跑一次 feishu_v7_record.py 即刷新。
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import v7 as V  # noqa: E402


def _bench_by_year(root, end):
    """上证价格指数年度涨跌（%），最后一年截至 end。"""
    import pickle
    p = root / "data" / "index" / "sse_daily.pkl"
    try:
        sse = pickle.loads(p.read_bytes())
    except Exception:
        return {}
    days = sorted(d for d in sse if isinstance(sse.get(d), dict) and "close" in sse[d])
    close = {d: float(sse[d]["close"]) for d in days}
    years = sorted({d[:4] for d in days})
    ends = {y: [d for d in days if d[:4] == y][-1] for y in years if [d for d in days if d[:4] == y]}
    out = {}
    for i, y in enumerate(years):
        if i == 0 or y not in ends:
            continue
        prev = ends[years[i - 1]]
        out[y] = (close[ends[y]] / close[prev] - 1) * 100
    return out


def _win_by_year(base):
    """已平仓按退出年份的扣费胜率（%）。"""
    cost = float(base.get("cost_all_in_pct_exact") or base.get("cost_all_in_pct") or 0.0) / 100.0
    hits, cnt = {}, {}
    for t in base.get("trades") or []:
        y = str(t.get("x") or t.get("exit") or "")[:4]
        if not y:
            continue
        net = (1 + float(t.get("ret") or 0.0) / 100.0) * (1 - cost) - 1
        hits[y] = hits.get(y, 0) + (1 if net > 0 else 0)
        cnt[y] = cnt.get(y, 0) + 1
    return {y: hits[y] / cnt[y] * 100 for y in hits}


def _n_year(base, y):
    return sum(1 for t in (base.get("trades") or []) if str(t.get("x") or t.get("exit") or "")[:4] == y)


def rows() -> list[list[str]]:
    gap = getattr(V, "ABORT_OPEN_GAP_PCT", 9.5)
    stop_loss = float(getattr(V, "EXEC_STOP_LOSS", 0.0) or 0.0)
    stop_txt = "关闭（EXEC_STOP_LOSS=0）" if stop_loss <= 0 else f"{stop_loss:g}%"
    r = []
    r.append(["项目", "口径", "备注"])
    effective = V.RULE_EFFECTIVE_DATE
    r.append(["版本/口径", f"{V.RULE_PROFILE}，自 {effective[:4]}-{effective[4:6]}-{effective[6:]} 收盘信号起采用",
              "主板非 ST 放量突破、单仓、T+1。已发出的开盘计划按原归档执行。"])
    r.append(["买点市场门（大盘层）", f"信号日全市场涨停家数 ≥ {V.MIN_LIMIT_UP} 家 且 情绪温度分 ≥ {V.SENT_BUY_MIN}（弱势日不开新仓）",
              "涨停家数是赚钱效应/主线的直接度量；情绪温度分是市场级广度指标（PIT）。两道市场门任一不满足都不开新仓；数据取信号日收盘后的涨停池/情绪序列（无未来信息）"])
    r.append(["大盘（卖点）", f"上证收盘 < MA{V.MARKET_MA_BACKTEST} ⇒ 全部清仓（优先级最高）；前一日情绪 > {V.SENT_HOLD_MAX} 时个股/板块常规卖点暂缓（大盘清仓不受抑制）",
              "指数跌破短期均线表明市场整体转弱，大盘卖点不受情绪抑制。开仓使用上一行的两道市场门；情绪抑制只作用于个股/板块卖点，不是清仓规则。"])
    r.append(["牛熊判定", "MA7>MA28>MA56=牛市；MA7<MA28<MA56=熊市",
              "仅用于概念闸门/行业多头排列等辅助口径；生产 run_mode 固定 bull，熊市红利分支未启用"])
    r.append(["行业/板块（买点）", f"冻结细行业映射，有代理的行业用复权 ETF，其他行业用成员等权；板块站上 MA7 + 信号日前 5 日累计涨幅 ≥ {V.MIN_SEC_RET5:g}% + 近 20 日上涨日量能 > 下跌日",
              "日常刷新沿用冻结的行业代理，基金价格按复权因子调整，成交额保留原值。"])
    r.append(["行业/板块（卖点）", f"A. 连续 ≥{V.EXIT_SEC_WEAK_DAYS} 日不在板块 MA7 上；B. 板块放量下跌（成交额 > {V.EXIT_DUMP_VOL_MULT:g}×前5日均额）；C. 板块单日跌 < {V.EXIT_SEC_DROP_PCT:g}%",
              "三条任一触发即卖；情绪 > SENT_HOLD_MAX 时这三条暂缓（强势日不因板块噪声下车）"])
    r.append(["概念（买点）", f"68 个窄概念（成员 ≥ {V.CONCEPT_POOL_MIN_MEMBERS}）；个股须属于至少 1 个多头排列概念（CONCEPT_MODE={V.CONCEPT_MODE}，牛市校验）",
              "概念只作买入前置过滤，不直接触发卖出（卖出交给价格：大盘/板块/个股三条链）；概念扩散度加严/排序实测为负，不采用"])
    r.append(["个股（买点）", f"放量突破 B：上穿 MA7 + 涨幅 > {V.PCT_B:g}% + 当日成交额 > {V.VOL_B:g}×前5日均成交额 + 收盘 > MA28",
              f"过滤：主板非 ST/退（PIT） · 成交额 ≥ {V.MIN_AMT/1e8:g} 亿 · 总市值 ≤ {V.MAX_MV_YI:g} 亿 · 尾盘30分钟涨幅 ≤ {V.TAIL30_MAX:g}% · 换手率 ≤ {V.TURN_RATIO_MAX:g}×20日均；板内取当日涨幅最弱（RANK=insec）"])
    r.append(["个股（卖点）", f"A. 收盘 < 此前 {V.STOCK_EXIT_MA} 个交易日的有效收盘均值（MA{V.STOCK_EXIT_MA}，不含当日）；B. 放量下跌（成交额 > {V.EXIT_DUMP_VOL_MULT:g}×前5日均额）；C. 灾难止损 {stop_txt}",
              "无时间止损、无固定止盈；卖出在触发日次一交易日开盘执行（T+1）；10%/12% 分钟止损只作研究，见行业对照目录的完整路径回放"])
    r.append(["执行", f"信号日收盘选股 → 次一交易日 09:30 开盘买（开盘涨幅 ≥ {gap:g}% 放弃）；收盘判定卖 → 次日开盘卖；T+1；{V.MAX_POS} 仓满仓",
              "当日买入可在收盘计算卖点；下一交易日同一开盘先卖旧再买新，余股继续占仓"])
    base_path = ROOT / "reports/v7_base_latest.json"
    nav_path = ROOT / "reports/v7_nav.json"
    if base_path.exists() and nav_path.exists():
        base = json.loads(base_path.read_text(encoding="utf8"))
        nav = json.loads(nav_path.read_text(encoding="utf8"))
        if "net_cum_pct" in nav and nav["end"] == base.get("meta", {}).get("end"):
            r.append(["回测（样本内）", f"{nav['start']}～{nav['end']}，已平仓 {len(base['trades'])} 笔，"
                      f"期末持仓 {len(base.get('open_positions', []))} 笔",
                      f"逐日盯市扣费累计 {nav['net_cum_pct']:+.2f}%，扣费净值最大回撤 {nav['mdd_net_nav_pct']:.2f}%"])
            _bench = _bench_by_year(ROOT, nav["end"])
            _win = _win_by_year(base)

            def _year_cell(y):  # noqa: ANN001
                parts = [f"{y} {nav['net_by_year_pct'][y]:+.2f}%"]
                if y in _bench:
                    parts.append(f"上证 {_bench[y]:+.2f}%")
                    parts.append(f"超额 {nav['net_by_year_pct'][y] - _bench[y]:+.2f}pp")
                if y in _win:
                    parts.append(f"净胜率 {_win[y]:.1f}%({_n_year(base, y)}笔)")
                return "，".join(parts)

            r.append(["分年（扣费盯市 vs 上证）", "；".join(_year_cell(y) for y in nav["net_by_year_pct"]),
                      f"含持仓浮盈亏；超额=策略净−上证价格指数涨跌（不含分红）；最后一年截至 {nav['end']}。"])
            r.append(["已平仓", f"已平仓净累计 {base['net_cum']:+.2f}%，扣费盈利比例 {nav['closed_net_win_pct']:.2f}%",
                      "已平仓交易计入胜率，期末未平仓另按收盘估值。"])
            drop = nav["closed_net_drop_best_pct"].get("10")
            if drop is not None:
                r.append(["盈利集中度", f"剔除最赚钱的十笔后，已平仓交易扣费复利 {drop:+.2f}%",
                          "保留原有其他成交，衡量样本对右尾收益的依赖。"])
    r.append(["全期冠军复核（P01）", "扩展网格全期收益冠军 P01 已逐笔复核与真实竞价量压力测试；其历史收益依赖事后行业/概念归属与不可成交假设，未采纳，正式档案继续 train_net", "P01 全期 +8221.63%（开盘价全额成交口径），按真实竞价量回填后为负；详见 V7_RETURN_CHAMPION_DECISION_20261207"])
    r.append(["参数选择", (f"现行 {V.RULE_PROFILE}：只用 2022–2024 选出的训练期冠军"
                          f"（6,075 组买点 × 11 套卖点；全期共 66,825 组），"
                          f"2025–2026 为样本外复核（+68.25% / +45.32%）；"
                          f"全样本收益最高的 full_net 仅作对照，不作默认"),
              "样本为 2022-01-04 至 2026-12-04。全样本冠军的 2025/2026 参与了筛选，"
              "不是样本外；行业分类、分钟入场与板内配对实验沿用旧 131 笔基准。"])
    r.append(["历史成分核验（PIT）", "行业=信号日 bak_basic 细行业；行业ETF=已观测代理映射；概念=已观测成员；缺失记录缺口，不用事后名单", "默认逐日观测；回测研究提供 static/observed 对照（V7_PIT_MEMBERSHIP_20261207）"])
    r.append(["前向对照账户", "两组各 100 万虚拟资金：train_net / train_net+个股 MA7>MA28>MA56；收盘冻结信号、次日开盘撮合，独立记账", "写入飞书「前向对照」页签；只作前向观察，不用于实盘下单"])
    r.append(["情绪指标对比（研究）", (f"只用「情绪温度分」（SENT_BUY_MIN={V.SENT_BUY_MIN} / "
                            f"SENT_HOLD_MAX={V.SENT_HOLD_MAX}）；BBD（大单+特大单净流入代理）不接入"),
              "实测对次日上证方向：情绪分 AUC 0.515 / IC 0.048，BBD 代理 AUC 0.499 / IC 0.005，BBD占成交额% AUC 0.511 / IC 0.024；两者相关 0.62，组合无增量 ⇒ 选区分力最好的情绪分即可，BBD 不必要"])
    r.append(["盘中扫描", "收盘后生成卖点，盘中止损仅在研究回测启用",
              "逐笔卖点、同日多规则触发及卖后走势见 docs/BACKTEST_DETAIL.md"])
    r.append(["空仓资金", "不落地（默认现金）",
              "国债/黄金/银行/白酒研究：黄金风险调整略优但回撤 +4pp 且靠 2026 金价；银行/白酒五年负收益；用户决定不落地"])
    r.append(["定时任务", "工作日 09:00 晨间提醒 / 20:00 主选股",
              "工作日 09:00/20:00；**周五 20:00 的信号对应下周一开盘**，周日晚不运行；节假日前最后交易日的结果沿用至节后首个交易日；输出页签：策略说明（含各层买卖点）/ 每日信号与运行日志 / 选股漏斗 / 持仓监控（含净值）/ 逐笔明细（实盘+回测、卖出日倒序）/ 前向对照（两组纸面账户）"])
    r.append(["我的操作（每日）", "① 收盘后看推送；② 09:00 看提醒；③ **下一交易日** 09:30 按当日计划执行新增或条件换仓；④ 持仓按卖点提示次日开盘卖",
              f"开盘涨幅 ≥{gap:g}% 放弃；买入当日不可卖（T+1）；勿盘中提前卖"])
    r.append(["数据", "前复权日线 + 本地上证指数 + 概念/ETF + 分钟(仅研究)",
              "每次推荐前检查四类数据新鲜度；落后退出码3、市值缺失退出码5（不伪装成0候选）"])
    r.append(["文档", "README / docs/STATUS / docs/V7_STRATEGY / docs/LESSONS / docs/INDEX",
              "reports/ 是运行产物：现行交易、逐日净值和行业对照分别见 v7_base_latest、v7_nav 和 v7_sector_comparison"])
    r.append(["声明", "仅为量化研究参考，不构成投资建议",
              "对外只引用净额；毛收益仅研究对照，不可当预期收益或资金规划依据"])
    return r


if __name__ == "__main__":
    for row in rows():
        print(" | ".join(str(x) for x in row))
