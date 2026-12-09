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
    r.append(["大盘（卖点）", "P01 关闭「上证收盘 < MA7 全清」；仅保留披露，不再作为卖点",
              f"P01 把风控下放到个股/板块趋势与持仓回撤；情绪 > {V.SENT_HOLD_MAX} 时普通卖点暂缓。"])
    r.append(["牛熊判定", "MA7>MA28>MA56=牛市；MA7<MA28<MA56=熊市",
              "仅用于概念闸门/行业多头排列等辅助口径；生产 run_mode 固定 bull，熊市红利分支未启用"])
    r.append(["行业/板块（买点）", f"冻结细行业映射，有代理的行业用复权 ETF，其他行业用成员等权；板块站上 MA7 + 近 20 日上涨日量能 > 下跌日 + 板块 MA{'/'.join(map(str, V.ENTRY_SECTOR_MA_NONBEAR))} 非严格空头",
              "P01 关闭行业 5 日涨幅门槛；行业用对应 ETF/等权成员代表。"])
    r.append(["行业/板块（卖点）", f"板块失守 MA{'/'.join(map(str, V.EXIT_SECTOR_TREND_MA))} 严格多头排列（P01 趋势卖点）",
              "P01 关闭原板块连弱/放量跌/单日大跌三条；趋势失守受情绪 >95 暂缓。"])
    r.append(["概念（买点）", f"68 个窄概念（成员 ≥ {V.CONCEPT_POOL_MIN_MEMBERS}）；个股须属于至少 1 个多头排列概念（CONCEPT_MODE={V.CONCEPT_MODE}，牛市校验）",
              "概念只作买入前置过滤，不直接触发卖出（卖出交给价格：大盘/板块/个股三条链）；概念扩散度加严/排序实测为负，不采用"])
    r.append(["个股（买点）", f"放量突破 B：上穿 MA7 + 涨幅 > {V.PCT_B:g}% + 当日成交额 > {V.VOL_B:g}×前5日均成交额 + 收盘 > MA28 + 个股 MA{'/'.join(map(str, V.ENTRY_STOCK_MA_BULL))} 严格多头",
              f"过滤：主板非 ST/退（PIT） · 上市≥60交易日 · 成交额 ≥ {V.MIN_AMT/1e8:g} 亿 · 总市值 ≤ {V.MAX_MV_YI:g} 亿 · 尾盘30分钟涨幅 ≤ {V.TAIL30_MAX:g}%（P01 关闭换手上限）；板内取当日涨幅最弱（RANK=insec）"])
    r.append(["个股（卖点）", f"A. 收盘 < MA{V.STOCK_EXIT_MA}（不含当日）；B. 放量下跌（成交额 > {V.EXIT_DUMP_VOL_MULT:g}×前5日均额）；C. 失守 MA{'/'.join(map(str, V.EXIT_STOCK_TREND_MA))} 严格多头；D. 持仓最高收盘回撤 ≥ {V.P01_TRAIL_GIVE_PCT:g}%；E. 持有满 {V.P01_MAX_HOLD_DAYS} 个交易日（买入日收盘记 0）",
              f"卖出在触发日次一交易日开盘执行（T+1）。⇒ E 条的真实卖出日是**买入后第 {int(V.P01_MAX_HOLD_DAYS)+1} 个交易日开盘**，提前/拖后一天都会掉约 90%；「持仓监控」页签已直接列出「还需持有 / 预计卖出日」，照抄即可。不再有灾难止损/大盘/板块三条常规卖点。"])
    r.append(["执行", f"信号日收盘选股 → 次一交易日 09:30 开盘买（开盘涨幅 ≥ {gap:g}% 放弃）；收盘判定卖 → 次日开盘卖；T+1；{V.MAX_POS} 仓满仓",
              "当日买入可在收盘计算卖点；下一交易日同一开盘先卖旧再买新，余股继续占仓"])
    base_path = ROOT / "reports/v7_base_latest.json"
    nav_path = ROOT / "reports/v7_nav.json"
    if base_path.exists() and nav_path.exists():
        base = json.loads(base_path.read_text(encoding="utf8"))
        nav = json.loads(nav_path.read_text(encoding="utf8"))
        if "net_cum_pct" in nav and nav["end"] == base.get("meta", {}).get("end"):
            r.append(["回测（研究口径）", f"{nav['start']}～{nav['end']}，已平仓 {len(base['trades'])} 笔，"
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
    r.append(["P01 全期冠军（已采纳）", "扩展网格全期收益冠军；用户 2026-12-08 确认以 4 万实盘资金切换。研究口径 +8221.63% 含事后行业/概念名单与开盘价全额成交假设，不应视为预期收益", "2026-12-08 收盘信号起生效；前向以实盘为准；容量/选参偏差见 V7_RETURN_CHAMPION_DECISION_20261207"])
    r.append(["参数选择", (f"现行 {V.RULE_PROFILE}：扩展网格全期收益冠军 P01"
                          f"（约 497 亿参数坐标中按全期净收益选出；2026 参与筛选，无独立样本外）"),
              "2026-12-08 起实盘；研究口径的高收益依赖事后行业/概念名单与全额成交假设，前向需重新积累证据。"])
    r.append(["市场门子集评估（2026-12-08）", "全路径：双门（涨停≥50+情绪≥40）净 +8221.63%；仅涨停 +5799.59%；仅情绪 +5154.09%；都不用 +3573.23% ⇒ 双门最优。0AMV 代理无显著增量、叠加后复利下降", "P01 保持双门；详见 docs/FACTOR_AMV_20261208.md"])
    r.append(["历史成分核验（PIT）", "行业=信号日 bak_basic 细行业；行业ETF=已观测代理映射；概念=已观测成员；缺失记录缺口，不用事后名单", "默认逐日观测；回测研究提供 static/observed 对照（V7_PIT_MEMBERSHIP_20261207）"])
    r.append(["前向对照账户", f"两组各 100 万虚拟资金：现行档（{V.RULE_PROFILE}）/ 现行档 + 个股 MA7>MA28>MA56（组名沿用稳定键 train_net）；P01 以 4 万实盘从 2026-12-08 起单独记账", "写入飞书「前向对照」页签；只作前向观察，不用于实盘下单"])
    r.append(["情绪指标对比（研究）", (f"只用「情绪温度分」（SENT_BUY_MIN={V.SENT_BUY_MIN} / "
                            f"SENT_HOLD_MAX={V.SENT_HOLD_MAX}）；BBD（大单+特大单净流入代理）不接入"),
              "实测对次日上证方向：情绪分 AUC 0.515 / IC 0.048，BBD 代理 AUC 0.499 / IC 0.005，BBD占成交额% AUC 0.511 / IC 0.024；两者相关 0.62，组合无增量 ⇒ 选区分力最好的情绪分即可，BBD 不必要"])
    r.append(["盘中扫描", "收盘后生成卖点，盘中止损仅在研究回测启用",
              "逐笔卖点、同日多规则触发及卖后走势见 docs/BACKTEST_DETAIL.md"])
    r.append(["空仓资金", "不落地（默认现金）",
              "国债/黄金/银行/白酒研究：黄金风险调整略优但回撤 +4pp 且靠 2026 金价；银行/白酒五年负收益；用户决定不落地"])
    r.append(["定时任务", "工作日 09:00 晨间提醒 / 20:00 主选股",
              "工作日 09:00/20:00；**周五 20:00 的信号对应下周一开盘**，周日晚不运行；节假日前最后交易日的结果沿用至节后首个交易日；输出页签（共 8 个，按此顺序）：每日信号 / 选股漏斗 / 持仓监控（含净值）/ 策略说明（含各层买卖点）/ 运行日志（保留最近 7 天）/ 逐笔明细（实盘+回测、卖出日倒序）/ 前向对照（两组纸面账户）/ 策略实验清单（✅=现行应用）"])
    r.append(["我的操作（每日）", "① 收盘后看推送；② 09:00 看提醒；③ **下一交易日** 09:30 按当日计划执行新增或条件换仓；④ 持仓按卖点提示次日开盘卖",
              f"开盘涨幅 ≥{gap:g}% 放弃；买入当日不可卖（T+1）；勿盘中提前卖"])
    r.append(["数据", "前复权日线 + 本地上证指数 + 概念/ETF + 分钟(仅研究)",
              "20:00 刷新 8 类主数据 + 全市场分钟 + 全部辅助/研究数据（龙虎榜/资金流/竞价/THS/机构/公告/股东/筹码/两融）；分钟与日线同属主数据，尾盘缺失 fail-closed；主数据落后退出码3、市值缺失退出码5"])
    r.append(["文档", "README / docs/STATUS / docs/V7_STRATEGY / docs/LESSONS / docs/INDEX",
              "reports/ 是运行产物：现行交易、逐日净值和行业对照分别见 v7_base_latest、v7_nav 和 v7_sector_comparison"])
    r.append(["声明", "仅为量化研究参考，不构成投资建议",
              "对外只引用净额；毛收益仅研究对照，不可当预期收益或资金规划依据"])
    return r


if __name__ == "__main__":
    for row in rows():
        print(" | ".join(str(x) for x in row))
