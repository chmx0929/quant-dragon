# -*- coding: utf-8 -*-
"""P01 规则说明，供项目文档、策略页和 QuantBox 共用。

阈值取 config.v7 和 config.roles_online，买卖决策仍由选股、卖点与账户代码计算。
validate 只检查配置名，生成一致性不能替代行为测试。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import roles_online as R, v7 as V  # noqa: E402
from config.fees import SLIPPAGE, round_trip_pct  # noqa: E402


def _legacy_layers() -> list[dict]:
    """四层 × 买卖点（顺序即展示顺序）。"""
    return [
        {
            "layer": "大盘（市场）",
            "buy": (f"全市场涨停家数 ≥ {V.MIN_LIMIT_UP} 家"
                    f" 且 情绪温度分 ≥ {V.SENT_BUY_MIN}（未达标或缺数据不开新仓）"),
            "buy_why": (
                "买点同时读取信号日涨停池的去重代码数和信号日情绪。两者只限制新增候选。"
                "卖点暂缓使用前一交易日的情绪，不能用当天分数代替。"
            ),
            "sell": ("P01 关闭「上证收盘 < MA7 全部清仓」，仅保留披露；"
                     f"上证收盘 ≥ MA7 且前一日情绪温度分 > {V.SENT_HOLD_MAX} 时个股/板块常规卖点暂缓"),
            "sell_why": (
                "P01 把组合风控下放到个股/板块趋势失守与持仓回撤/限时，不再用大盘均线做全清；"
                "大盘跌破 MA7 仍会展示给用户，但不作为卖点触发。"
            ),
            "code": "MIN_LIMIT_UP / SENT_BUY_MIN / SENT_HOLD_MAX / MARKET_GATE / MARKET_MA_BACKTEST",
        },
        {
            "layer": "行业 / 板块",
            "buy": (
                "板块收盘 > MA7。前 20 日上涨日与下跌日成交额合计之比仅在有限且 < 1 时剔除。"
                + (f"信号日前 5 个交易日累计涨幅 ≥ {V.MIN_SEC_RET5:g}%；" if getattr(V, "MIN_SEC_RET5", 0) > -90
                   else "P01 关闭「板块 5 日涨幅」门槛；")
                # 正式 run_mode=bull 在牛市加验板块排列。
                + (f"牛市时板块 MA7>MA28>MA56 严格多头（ALIGN_MODE={V.ALIGN_MODE}）；"
                   if getattr(V, "ALIGN_MODE", 0) else "")
                + f"板块 MA{'/'.join(map(str, getattr(V, 'ENTRY_SECTOR_MA_NONBEAR', ()) or ()))} 均须有效，排除短均线 < 中均线 < 长均线的严格空头排列。"
                "只做满足条件的板块（板块内再排序取票）"
            ),
            "buy_why": (
                "板块优先用已知行业 ETF 复权序列，缺少可用代理时用成员等权。"
                "量能窗口不含信号日。上涨和下跌日成交额合计相等时通过，下跌日合计为零时该项不拦截。"
            ),
            "sell": (
                f"板块失守 MA{'/'.join(map(str, getattr(V, 'EXIT_SECTOR_TREND_MA', ()) or ()))} 严格多头排列（P01 趋势卖点）；"
                "P01 已关闭板块连弱、板块放量跌和板块单日大跌三条旧规则"
            ),
            "sell_why": (
                "失守要求上一交易日严格多头、当日不再严格多头。两次排列均包含各自判定日的收盘价。"
                "持续不满足排列本身不会每天生成新的失守信号。"
            ),
            "code": "EXIT_SECTOR_TREND_MA / SENT_HOLD_MAX",
        },
        {
            "layer": "概念",
            "buy": f"个股须属于至少 1 个「多头排列」概念（CONCEPT_MODE={V.CONCEPT_MODE}，牛市校验）",
            "buy_why": (
                f"概念池门槛为 {V.CONCEPT_POOL_MIN_MEMBERS} 名成员。只有牛市才额外要求至少一个所属概念多头。"
                "历史对照必须说明使用信号日前的可用快照还是事后名单。"
            ),
            "sell": "概念不直接触发卖出。",
            "sell_why": "概念热度变化不会撤销已产生的待卖计划。",
            "code": "CONCEPT_MODE / CONCEPT_POOL_MIN_MEMBERS",
        },
        {
            "layer": "个股",
            "buy": (
                "放量突破 B：上穿 MA7（昨收 ≤ MA7 且今收 > MA7）"
                f" + 当日涨幅 > {V.PCT_B:g}%"
                f" + 成交额 > {V.VOL_B:g} × 前5日均成交额"
                f" + 收盘 > MA28（ENTRY_MA28={int(getattr(V, 'ENTRY_MA28', 1))}）"
                f"；过滤：主板非 ST/退 · 上市满 {V.MIN_LIST_DAYS} 个交易日 · 成交额 ≥ {V.MIN_AMT/1e8:g} 亿 · 总市值 ≤ {V.MAX_MV_YI:g} 亿"
                f" · 尾盘30根分钟线首尾收盘涨幅（14:31 至 15:00）≤ {V.TAIL30_MAX:g}%"
                + (f" · 换手率 ≤ {V.TURN_RATIO_MAX:g} × 20日均换手" if getattr(V, "TURN_RATIO_MAX", 1e9) < 1e8
                   else " · P01 关闭换手率上限")
                + f" · 个股 MA{'/'.join(map(str, getattr(V, 'ENTRY_STOCK_MA_BULL', ()) or ()))} 严格多头"
                + f" · 情绪分 ≥ {V.SENT_BUY_MIN}"
                "。前 20 日上涨与下跌日成交额合计均有效时，前者须 ≥ 后者。个股收盘须 ≥ 板块低点日对应个股收盘"
                "；排序：先按板块强度，再在板块内取当日涨幅最弱的一只（RANK=insec）"
            ),
            "buy_why": (
                "买点均线使用判定日之前的窗口，上穿分别比较昨天和今天各自的均线。"
                f"在信号日及此前 {V.LOOKBACK_TDAYS} 个交易日的板块累计收益序列中定位首次最低点，"
                "比较的是同一只股票在低点日与信号日的收盘。低点日股价缺失时剔除。"
            ),
            "sell": (
                f"A. 个股收盘 < 此前 {V.STOCK_EXIT_MA} 个交易日的有效收盘均值（MA{V.STOCK_EXIT_MA}，不含当日，至少 3 个有效值）；"
                f"B. 个股放量下跌：当日跌 且 成交额 > {V.EXIT_DUMP_VOL_MULT:g} × 前5日均额；"
                f"C. 个股失守 MA{'/'.join(map(str, getattr(V, 'EXIT_STOCK_TREND_MA', ()) or ()))} 严格多头（P01 趋势卖点）；"
                f"D. 持仓最高收盘回撤 ≥ {getattr(V, 'P01_TRAIL_GIVE_PCT', 0):g}%；"
                f"E. 持有满 {getattr(V, 'P01_MAX_HOLD_DAYS', 0)} 个交易日（买入日收盘=0）；"
                "固定止损与止盈均关闭。卖出最早在触发后的下一交易日开盘执行（T+1）"
            ),
            "sell_why": (
                "个股五条加板块趋势一条，共六条普通卖点。破均线用此前窗口，失守排列则比较昨天与今天各自含当日的均线。"
                "买入日可以在收盘判卖，受阻的卖单保留到后续可成交开盘。"
            ),
            "code": "LOOKBACK_TDAYS / PCT_B / VOL_B / ENTRY_MA28 / MIN_AMT / MAX_MV_YI / TAIL30_MAX / ENTRY_STOCK_MA_BULL / SENT_BUY_MIN / STOCK_EXIT_MA / EXIT_DUMP_VOL_MULT / EXIT_STOCK_TREND_MA / P01_TRAIL_GIVE_PCT / P01_MAX_HOLD_DAYS",
        },
    ]


def _layers(as_of: str | None = None) -> list[dict]:
    """默认显示部署方案。旧快照的面板按信号日回看基础规则。"""
    if as_of is not None and not R.active(as_of):
        return _legacy_layers()
    return [
        dict(
            layer="选股池",
            buy="主板非 ST/退、上市满 60 个交易日；\u673a\u5668\u98ce\u9669\u6392\u9664：\u672a\u6765 30 \u4e2a\u81ea\u7136\u65e5\u5185\u89e3\u7981\uff08\u6bd4\u4f8b\u2265 1% \u6216\u672a\u62ab\u9732\uff09\u6216\u516c\u53f8/\u63a7\u80a1\u80a1\u4e1c/\u5b9e\u63a7\u4eba\u8bc1\u76d1\u4f1a\u672a\u7ed3\u6848\u7684\u80a1\u7968\u3002\u81ea 2026-12-15 \u6536\u76d8\u4fe1\u53f7\u8d77\u751f\u6548\u3002",
            buy_why="\u98ce\u9669\u6392\u9664\u53ea\u4f7f\u7528\u4fe1\u53f7\u65e5\u6536\u76d8\u524d\u5df2\u516c\u544a\u7684\u4fe1\u606f\uff1a\u89e3\u7981\u7528 ann_date/float_date/float_ratio\uff0c\u8bc1\u76d1\u4f1a\u7528\u516c\u544a\u65e5\u6eda\u52a8\u8ddf\u8e2a\u7acb\u6848\u4e0e\u7ed3\u6848/\u5904\u7f5a\u3002\u4e3b\u677f\u4ee5\u5916\u3001ST\u3001\u9000\u5e02\u4ecd\u7531\u539f\u6765\u9009\u80a1\u6c60\u89c4\u5219\u6392\u9664\u3002\u6570\u636e\u672a\u5c31\u7eea\u65f6\u6682\u505c\u65b0\u589e\u3002",
            sell="\u98ce\u9669\u6392\u9664\u4ec5\u7ea6\u675f\u65b0\u589e\uff0c\u4e0d\u89e6\u53d1\u6301\u4ed3\u5356\u51fa\u3002",
            sell_why="\u5df2\u6301\u4ed3\u6309\u539f\u6709\u540c\u7fa4\u8d70\u5f31\u3001\u56de\u64a4\u4e0e\u5230\u671f\u89c4\u5219\u7ba1\u7406\u3002",
            code="roles.UNLOCK_WINDOW_DAYS / roles.UNLOCK_MIN_RATIO / roles.RISK_EFFECTIVE_DATE",
        ),
        dict(
            layer="大盘（市场）",
            buy=f"当日去重涨停家数 ≥ {V.MIN_LIMIT_UP}，当日情绪分 ≥ {V.SENT_BUY_MIN}。任一不足或缺失均不新增。",
            buy_why="市场门只约束新增。上证前 7、28、56 日均线严格多头时，加验板块及概念多头。",
            sell=f"前一交易日情绪 > {V.SENT_HOLD_MAX} 且上证收盘 ≥ 前 7 日均价时，暂缓回撤和到期两项。",
            sell_why="上证跌破 MA7 不单独清仓。保护不会撤销同群走弱卖点或已发待卖单。",
            code="MIN_LIMIT_UP / SENT_BUY_MIN / SENT_HOLD_MAX",
        ),
        dict(
            layer="行业 / 板块",
            buy="行业至少 5 只。板块收盘 > 前 7 日均线，前 10/30/60 日均线不能严格空头。"
                "前 20 日上涨日成交额合计 ≥ 下跌日。多头市场还须板块 MA7>MA28>MA56。",
            buy_why="使用逐日行业，优先采用截至 20:00 已知且可用的行业 ETF。无代理时用行业等权。"
                    "不设板块 5 日涨幅下限。",
            sell="板块均线失守不触发角色单仓卖出。",
            sell_why="板块只参与买前筛选和同档排序。切换前持仓按原档案管理。",
            code="ENTRY_SECTOR_MA_NONBEAR",
        ),
        dict(
            layer="概念与价格联动",
            buy=f"多头市场须有至少 1 个多头概念，成员数 ≥ {V.CONCEPT_POOL_MIN_MEMBERS}。"
                "排除弹性或小弟组走弱的候选。其余同群强者优先，无同群也能候选。",
            buy_why=f"概念成员按 20:00 前已见名单。联动群由价格历史独立构造，只用此前 1 至 {R.MAX_AGE} 个交易日"
                    "确认的行情，剔除自身。同群至少 4 只、上涨占比 ≥60% 且均涨 ≥1% 为强。",
            sell="锁定信号日同一段行情。弹性组或小弟组任一走弱即触发卖点，买入日收盘起判断。",
            sell_why="每组分别排除本人后至少 2 只、下跌占比 ≥60% 且平均收益 ≤−1% 为弱。"
                     "无样本不视为弱。同股可兼任，持有期间不换群。",
            code="CONCEPT_POOL_MIN_MEMBERS / roles.MAX_AGE / roles.STRONG_N / roles.WEAK_N / roles.SHARE / roles.MOVE",
        ),
        dict(
            layer="个股",
            buy=f"主板非 ST/退，上市满 {V.MIN_LIST_DAYS} 个交易日。放量突破 B，{R.PCT_B:g}% < 涨幅 ≤ {R.PCT_MAX:g}%，"
                f"成交额 ≥ {V.MIN_AMT/1e8:g} 亿且 > 前 5 日均额 × {V.VOL_B:g}，总市值 ≤ {V.MAX_MV_YI:g} 亿。"
                "MA5>MA20>MA60，昨收 ≤ 昨日 MA7，今收 > MA7 且 > MA28。前 20 日上涨日成交额合计 ≥ 下跌日。"
                f"收盘不低于板块低点日个股收盘，尾盘 30 分钟首尾涨幅 ≤ {V.TAIL30_MAX:g}%。",
            buy_why=f"买点均线不含判断日。板块低点取当日和此前 {V.LOOKBACK_TDAYS} 个交易日累计收益首次最低值。"
                    "同群强弱分档后依次比较板块前 5 日涨幅高、个股当日涨幅低、个股自低点日涨幅高者。",
            sell=f"买入以来最高可比收盘回撤 ≥ {R.TRAIL:.0%} 或含买入日在内满 {R.HOLD_SESSIONS} 个交易日。"
                 "另有独立的同群走弱卖点。",
            sell_why="收盘判定，下一交易日开盘尝试卖出。买入日收盘为第 1 天。"
                     "已触发的卖单跨日保留，部分成交只更新余股。",
            code="MIN_LIST_DAYS / MIN_AMT / MAX_MV_YI / VOL_B / LOOKBACK_TDAYS / TAIL30_MAX / roles.PCT_B / roles.PCT_MAX / roles.TRAIL / roles.HOLD_SESSIONS",
        ),
    ]


def execution_rows() -> list[dict]:
    return [
        dict(item="版本", rule=f"{R.RULE_PROFILE}，自 2026-12-14 收盘信号起，单仓。", why="12 月 14 日早晨仅发切换说明，旧计划作废。"),
        dict(item="收盘决策", rule="仅收盘空仓、成交对账一致、风控放行、输入完整时拟买首选。", why="有仓或待卖不换仓。纸面信号不视为成交。"),
        dict(item="开盘核验", rule=f"次日以官方除权参考价上浮 {R.ABORT_OPEN_GAP_PCT:g}% 后向上取整到分。开盘达到该价或涨停即放弃买入。",
             why="复核主板非 ST、停牌、限价与账户可用资金。跳过不递补。跌停、停牌或未全部成交时余股继续待卖。"),
        dict(item="价量", rule="真实报价、官方涨跌停和当日参考价判断成交。比较跨日价格用各日原价乘当日因子。",
             why="尾盘按 14:31 至 15:00 的 30 根 1 分钟线。数据不足时不出新买单。"),
        dict(item="账户风控", rule=f"账户回撤 ≥ {V.KILL_L0_DD:g}% 告警，≥ {V.KILL_L1_DD:g}% 停止新增。"
             f"连续 {V.KILL_L2_LOSSES} 笔净收益 ≤ 0 或近 {V.KILL_L2_WINDOW} 笔峰值回撤 ≥ {V.KILL_L2_DD:g}% 提示复审。",
             why="已有待卖继续。流水、持仓或账户状态无法核实时暂停新增。"),
        dict(item="回测成本", rule=f"每笔按名义 100 万元往返 {round_trip_pct(1_000_000):.5f}%，含单边滑点 {SLIPPAGE*100:g}%。",
             why="仅用于历史策略比较。未模拟真实排队、容量和逐笔成交，线上另有账户风控。"),
        dict(item="风险排除", rule="选股池先排除未来 30 个自然日内解禁（比例≥1%或未披露）、公司/控股股东/实控人证监会未结案；数据未就绪暂停新增。",
             why="仅使用信号日收盘前已公告信息；解禁比例小于 1% 且已知的不误杀；不触发持仓卖出。"),
    ]


def validate() -> list[str]:
    """检查引用的 config 常量是否存在（用于 CI / gen_strategy_tables --check）。"""
    bad = []
    for row in _layers():
        for key in str(row.get("code") or "").split("/"):
            name = key.strip()
            if name and not hasattr(R if name.startswith("roles.") else V, name.removeprefix("roles.")):
                bad.append(f"{row['layer']}: config 缺少 {name}")
    return bad


def markdown() -> str:
    rows = _layers()
    out = ["| 层级 | 买点 | 卖点 |", "|---|---|---|"]
    for r in rows:
        buy = r["buy"].replace(chr(10), "<br>")
        sell = r["sell"].replace(chr(10), "<br>")
        out.append(f"| **{r['layer']}** | {buy} | {sell} |")
    out.append('')
    out.append('### 每条规则的依据')
    out.append('')
    for r in rows:
        out.append(f"**{r['layer']} · 买点**　{r['buy_why']}")
        out.append('')
        out.append(f"**{r['layer']} · 卖点**　{r['sell_why']}")
        out.append('')
    out.append('### 执行与风控（跨层共同口径）')
    out.append('')
    out.append('| 项 | 规则 | 依据 |')
    out.append('|---|---|---|')
    for e in execution_rows():
        out.append(f"| {e['item']} | {e['rule']} | {e['why']} |")
    return chr(10).join(out)
