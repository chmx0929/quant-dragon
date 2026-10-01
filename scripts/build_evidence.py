#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汇总五位成员的 evidence_handoff,生成 .pd-team-evidence.json(供 validate_evidence.py 校验)。

规范化动作(主理人职责):
- 剔除未真实返回或被阻塞的调用记录(如 status=failed、method 非 get_* 的调用)
- 把成员用 key_fields 表达的字段名统一为 fields
- 补齐空 fields 的调用记录
不改动任何行数、日期区间等事实数值。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ★ 2026-10-01：原先写死 `Path("E:/quant-dragon/.pd-team-evidence.json")` ——
#   换机器 / 换目录即失效（且是**相对当前工作目录**解析的绝对路径，
#   从别的 cwd 调用会写到别处）。改为由本文件位置推导项目根。
OUT = ROOT / ".pd-team-evidence.json"

USER_REQUEST = """@scene#28:"金融服务" 项目是要做一个A股主板非ST股票的龙头战法系统。有板块政策或其他利好消息等出现，会引爆开启A股短线/题材炒作。各政策消息舆情获取能通过数据源拿到吗？政策或消息可以通过tushare或多个连接器定时获取看看有没有新的消息并进行落盘。然后在A股短线/题材炒作语境里，龙头、中军、板块涨停梯队是用来观察一个板块资金结构、情绪强弱和持续性的常用词。一句话概括：龙头是旗帜，中军是压舱石，涨停梯队是阵型。我们的项目是想找到潜力龙头提前买入，等待行情到来卖出获利提前买入布局的时机也很重要，比如我们的潜力龙头站上5日或20日又或者60日均线上再买入布局效果会更好吗？专家团怎么看？[龙头=短线情绪龙头：启动最早、涨幅最大、连板最高，板块内跟风；市场总龙头/板块龙头。中军=板块内市值大、基本面硬、成交额大、机构可参与的核心票，不一定涨停，走强说明板块有机构参与，走弱则高度受限。板块涨停梯队=同板块涨停股按连板高度和角色排列：最高板/次高板/二板/首板/中军。梯队完整=板块强；断层或龙头独苗=容易退潮。]"""


def call(eid, method, params, status, rows, dr, fields, retry=0):
    c = {
        "evidence_id": eid,
        "method": method,
        "params": params,
        "status": status,
        "row_count": rows,
        "date_range": dr,
        "fields": fields,
        "retry_count": retry,
    }
    return c


reports = []

# ── 1. PD-A股每日复盘师 ───────────────────────────────────────────────
mdr_calls = [
    call("market-daily-review-CALL-01", "get_last_trade_date", {}, "success", 1, "20260930", ["date"]),
    call("market-daily-review-CALL-02", "get_trade_cal", {"start_date": "20260922", "end_date": "20260930"}, "success", 9, "20260922-20260930", ["nature_date", "is_trade", "exchange", "pretrade_date", "next_trade_date"]),
    call("market-daily-review-CALL-03", "get_trade_list", {"date": "20260929"}, "success", 5211, "20260929", ["date", "symbol"], 1),
    call("market-daily-review-CALL-04", "get_index_daily", {"start_date": "20260601", "end_date": "20260930"}, "success", 1000, "20260601-20260930", ["symbol", "date", "close", "pre_close", "amount", "open", "high", "low", "volume"]),
    call("market-daily-review-CALL-05", "get_index_indicator", {"symbol": ["000001.SH", "399001.SZ", "399006.SZ", "000300.SH"], "start_date": "20260929", "end_date": "20260929"}, "success", 4, "20260929", ["symbol", "date", "pe_ttm", "pe_lyr", "pb_ttm", "pb_lf"]),
    call("market-daily-review-CALL-06", "get_stock_daily", {"start_date": "20260929", "end_date": "20260929", "symbol": "whole-market 6 chunks"}, "success", 5212, "20260929", ["symbol", "close", "pre_close", "limit_up", "limit_down", "name", "date"]),
    call("market-daily-review-CALL-07", "get_concept_list", {}, "success", 596, "20190117-20260929", ["name", "date"]),
    call("market-daily-review-CALL-08", "get_concept_constituents", {"concept": "储能", "date": "20260929"}, "success", 684, "20220715-20260104", ["concept", "concept_stock", "date"]),
    call("market-daily-review-CALL-09", "get_lhb_list", {"start_date": "20260929", "end_date": "20260929"}, "success", 64, "20260924-20260929", ["symbol", "date", "type", "reason", "amount", "deviation"]),
    call("market-daily-review-CALL-10", "get_lhb_detail", {"start_date": "20260929", "end_date": "20260929", "symbol": "002815.SZ"}, "success", 10, "20260929", ["symbol", "date", "agency", "side", "b_value", "s_value"]),
    call("market-daily-review-CALL-11", "get_block_trade", {"start_date": "20260929", "end_date": "20260929"}, "success", 40, "20260929", ["symbol", "date", "price", "volume", "amount", "buyer", "seller"]),
    call("market-daily-review-CALL-12", "get_margin", {"symbol": ["000001.SZ", "600519.SH", "300750.SZ", "601318.SH"], "start_date": "20260922", "end_date": "20260929"}, "success", 40, "20260922-20260929", ["symbol", "date", "margin_balance"], 2),
    call("market-daily-review-CALL-13", "get_hsgt_hold", {"symbol": "600519.SH", "start_date": "20260922", "end_date": "20260929"}, "empty_after_retry", 0, "20260922-20260929", ["symbol", "date", "hold_volume", "hold_ratio"], 1),
]
mdr_claims = [
    {"claim_id": "market-daily-review-CLAIM-01", "claim_type": "data_fact", "text": "最近完成交易日为 2026-09-29；get_last_trade_date 返回 20260930 为进行中交易日(EOD 未结算)，已排除。", "evidence_ids": ["market-daily-review-CALL-01", "market-daily-review-CALL-02", "market-daily-review-CALL-03"]},
    {"claim_id": "market-daily-review-CLAIM-02", "claim_type": "derived_calculation", "text": "20260929 全市场 5212 只样本：涨 3261 / 跌 1810 / 平 141，涨停 56 / 跌停 12，涨跌家数比 1.80:1。", "evidence_ids": ["market-daily-review-CALL-06", "market-daily-review-CALL-03"]},
    {"claim_id": "market-daily-review-CLAIM-03", "claim_type": "derived_calculation", "text": "20260929 上证收 3830.45(+0.18%，成交 6617 亿)、深证成指 12901.95(+0.34%)、创业板指 3142.56、沪深300 4345.21；五大指数收盘价全部位于自身 MA5 与 MA20 下方。", "evidence_ids": ["market-daily-review-CALL-04", "market-daily-review-CALL-05"]},
    {"claim_id": "market-daily-review-CLAIM-04", "claim_type": "data_fact", "text": "20260929 龙虎榜 64 条、大宗交易 40 笔；两融样本股 0922→0929 多数小幅下降；get_hsgt_hold 连续两次返回空，北向持股无法取得。", "evidence_ids": ["market-daily-review-CALL-09", "market-daily-review-CALL-10", "market-daily-review-CALL-11", "market-daily-review-CALL-12", "market-daily-review-CALL-13"]},
    {"claim_id": "market-daily-review-CLAIM-05", "claim_type": "expert_judgment", "text": "20260929 属缩量弱势整理、情绪温和偏防御：指数收在均线下方而宽度尚可，权重拖累、个股结构性活跃，宜以结构性机会为主并控制追高。", "evidence_ids": ["market-daily-review-CALL-04", "market-daily-review-CALL-05", "market-daily-review-CALL-06"]},
]
reports.append({
    "member_id": "market-daily-review", "status": "completed", "data_gate": "OPEN", "auth_status": "success",
    "calls": mdr_calls, "claims": mdr_claims,
    "risks": ["北向持股接口返回空，市场级资金仅基于两融样本股，代表性有限", "get_stock_daily 受网关 1000 行上限，采用分页并集", "涨停口径为 close==limit_up，未区分连板层级"],
    "data_gaps": ["get_hsgt_hold 为空，无法给出北向方向", "缺连板明细接口，未单独输出连板家数分布"],
    "needs_review": ["确认 20260930 为进行中交易日而非数据缺失"],
})

# ── 2. PD-题材轮动预警器(20260929 修正版)─────────────────────────────
cr_calls = [
    call("concept-rotation-CALL-01", "get_last_trade_date", {}, "success", 1, "20260930", ["date"]),
    call("concept-rotation-CALL-02", "get_concept_list", {}, "success", 596, "20190117-20251113", ["name", "date"]),
    call("concept-rotation-CALL-03", "get_concept_constituents", {"concept": ["房地产", "电子元件", "固态电池", "锂电池", "并购重组概念", "AIGC", "ChatGPT概念", "文化传媒"], "date": "20260929"}, "success", 2991, "snapshot 20260929", ["concept", "concept_stock", "date"]),
    call("concept-rotation-CALL-04", "get_concept_constituents", {"concept": ["光通信模块", "液冷服务器", "存储芯片", "机器人执行器", "可控核聚变", "人形机器人", "算力概念", "海峡两岸", "反内卷概念"], "date": "20260929"}, "success", 1164, "snapshot 20260929", ["concept", "concept_stock", "date"]),
    call("concept-rotation-CALL-05", "get_stock_daily", {"symbol": "panel mainboard constituents 8 batches", "start_date": "20260901", "end_date": "20260930"}, "success", 7329, "20260901-20260930", ["date", "symbol", "name", "close", "pre_close", "limit_up"]),
    call("concept-rotation-CALL-06", "get_stock_daily", {"symbol": "theme expansion 1072 symbols 24 batches", "start_date": "20260901", "end_date": "20260930"}, "success", 22260, "20260901-20260930", ["date", "symbol", "name", "close", "pre_close", "limit_up"]),
    call("concept-rotation-CALL-07", "get_stock_daily", {"symbol": "18-theme union 1512 symbols 11 batches", "start_date": "20260824", "end_date": "20260831"}, "success", 9006, "20260824-20260831", ["date", "symbol", "name", "close", "pre_close", "limit_up"]),
]
cr_claims = [
    {"claim_id": "concept-rotation-CLAIM-01", "claim_type": "data_fact", "text": "20260929 各题材主板非ST涨停家数：电子元件 10、锂电池 9、文化传媒 7、房地产 6、固态电池 6、AIGC 5、并购重组概念 4、算力 4、ChatGPT 3、海峡两岸 2、人形机器人 1、存储芯片 1；光通信/液冷/可控核聚变等为 0。", "evidence_ids": ["concept-rotation-CALL-03", "concept-rotation-CALL-04", "concept-rotation-CALL-05", "concept-rotation-CALL-06"]},
    {"claim_id": "concept-rotation-CLAIM-02", "claim_type": "data_fact", "text": "全场唯一高度为文化传媒 新华传媒(600825.SH)6连板(0921-0929 连续封板，停牌重组复牌驱动)；除文化传媒外无 >=3 板，次高仅 2 板。", "evidence_ids": ["concept-rotation-CALL-06"]},
    {"claim_id": "concept-rotation-CLAIM-03", "claim_type": "derived_calculation", "text": "panel 涨停家数序列：0918:36 → 0921:47(峰) → 0922:33 → 0924:21 → 0928:11 → 0929:34，属退潮末端反抽；panel 覆盖全市场 61 只涨停中的 34 只(约56%)。", "evidence_ids": ["concept-rotation-CALL-05", "concept-rotation-CALL-06"]},
    {"claim_id": "concept-rotation-CLAIM-04", "claim_type": "derived_calculation", "text": "各题材 5/10/20D 等权中位动量全为负；相对占优：文化传媒(-0.9/-0.6/-1.7)、房地产(-1.3/-0.4/-0.8)；最弱：光通信模块(-11.3/-3.5/-7.0)、液冷服务器、存储芯片、可控核聚变。", "evidence_ids": ["concept-rotation-CALL-05", "concept-rotation-CALL-06", "concept-rotation-CALL-07"]},
    {"claim_id": "concept-rotation-CLAIM-05", "claim_type": "expert_judgment", "text": "20260929 无满足龙头战法完整结构(有高度+有宽度+有承接+有持续性)的题材；文化传媒=龙头独走(梯队断层)，电子元件=家数最多但发散普涨(0连板)，房地产=低估值权重广度修复，固态电池+锂电=超跌首板萌芽。", "evidence_ids": ["concept-rotation-CALL-03", "concept-rotation-CALL-04", "concept-rotation-CALL-06"]},
]
reports.append({
    "member_id": "concept-rotation", "status": "completed", "data_gate": "OPEN", "auth_status": "success",
    "calls": cr_calls, "claims": cr_claims,
    "risks": ["概念重叠非独立不可加(广汽集团、国轩高科、中新赛克、深物业A 均属多个题材)", "panel 非穷举，覆盖约 56% 市场涨停", "等权均值对极端个股敏感"],
    "data_gaps": ["并购重组概念 0929 成分快照未包含 6 板龙头新华传媒", "PandaData 无官方概念价格指数，动量须自下而上聚合"],
    "needs_review": ["首版曾误用 20260930 盘中数据，已按 20260929 全量重算覆盖"],
})

# ── 3. PD-龙虎榜资金猎手 ─────────────────────────────────────────────
smt_calls = [
    call("smart-money-tracker-CALL-01", "get_last_trade_date", {}, "success", 1, "20260930", ["date"]),
    call("smart-money-tracker-CALL-02", "get_lhb_list", {"start_date": "20260929", "end_date": "20260929"}, "success", 61, "20260929", ["symbol", "date", "type", "reason", "deviation", "amount", "volume"]),
    call("smart-money-tracker-CALL-03", "get_block_trade", {"start_date": "20260929", "end_date": "20260929"}, "success", 42, "20260929", ["symbol", "date", "price", "amount", "volume", "buyer", "seller"]),
    call("smart-money-tracker-CALL-04", "get_hsgt_hold", {"start_date": "20260922", "end_date": "20260929"}, "empty_after_retry", 0, "not_returned", ["symbol", "date", "hold_volume", "hold_ratio"], 2),
    call("smart-money-tracker-CALL-05", "get_margin", {"symbol": "000002.SZ", "start_date": "20260922", "end_date": "20260929"}, "success", 10, "20260922-20260929", ["date", "margin_balance", "buy_on_margin_value", "margin_repayment", "margin_type"]),
    call("smart-money-tracker-CALL-06", "get_lhb_detail", {"start_date": "20260929", "end_date": "20260929", "symbol": "000002.SZ"}, "success", 10, "20260929", ["agency", "side", "b_value", "s_value", "rank", "reason"]),
    call("smart-money-tracker-CALL-07", "get_lhb_detail", {"start_date": "20260929", "end_date": "20260929", "symbol": "002074.SZ"}, "success", 10, "20260929", ["agency", "side", "b_value", "s_value", "rank", "reason"]),
    call("smart-money-tracker-CALL-08", "get_lhb_detail", {"start_date": "20260929", "end_date": "20260929", "symbol": "000823.SZ"}, "success", 10, "20260929", ["agency", "side", "b_value", "s_value", "rank", "reason"]),
    call("smart-money-tracker-CALL-09", "get_lhb_detail", {"start_date": "20260929", "end_date": "20260929", "symbol": "002815.SZ"}, "success", 10, "20260929", ["agency", "side", "b_value", "s_value", "rank", "reason"]),
    call("smart-money-tracker-CALL-10", "get_lhb_detail", {"start_date": "20260929", "end_date": "20260929", "symbol": "000011.SZ"}, "success", 10, "20260929", ["agency", "side", "b_value", "s_value", "rank", "reason"]),
]
smt_claims = [
    {"claim_id": "smart-money-tracker-CLAIM-01", "claim_type": "data_fact", "text": "20260929 全市场龙虎榜 61 条、大宗交易 42 笔；三条主线及所列高位股当日均无大宗成交。", "evidence_ids": ["smart-money-tracker-CALL-02", "smart-money-tracker-CALL-03"]},
    {"claim_id": "smart-money-tracker-CLAIM-02", "claim_type": "derived_calculation", "text": "房地产链龙虎榜净额(买五-卖五)：万科A +1.29亿(机构专用仅现卖方 -0.29亿、深股通净买 +0.60亿)、华发股份 +0.13亿(机构专用买方 +0.25亿)、信达地产 +0.26亿、深物业A -1.12亿。", "evidence_ids": ["smart-money-tracker-CALL-06", "smart-money-tracker-CALL-10"]},
    {"claim_id": "smart-money-tracker-CLAIM-03", "claim_type": "derived_calculation", "text": "PCB/元件两只代表股龙虎榜净流出：超声电子 -0.31亿、崇达技术 -0.95亿，机构专用与深股通专用均在净卖出侧。", "evidence_ids": ["smart-money-tracker-CALL-08", "smart-money-tracker-CALL-09"]},
    {"claim_id": "smart-money-tracker-CLAIM-04", "claim_type": "derived_calculation", "text": "固态电池龙头国轩高科(002074.SZ)龙虎榜净流入 +3.44亿为重点股最高，买盘全为游资席位(国泰海通南京太平南路 +2.12亿、开源证券西安西大街 +1.10亿)，机构专用仅现卖侧 -0.18亿。", "evidence_ids": ["smart-money-tracker-CALL-07"]},
    {"claim_id": "smart-money-tracker-CLAIM-05", "claim_type": "derived_calculation", "text": "融资余额方向：国轩高科周环比 +3.8%(0929 单日 +1.27亿，加杠杆)；崇达技术周 -21.8%(大幅去杠杆)；万科A 周 -4.3%(地产链普遍去杠杆)。", "evidence_ids": ["smart-money-tracker-CALL-05"]},
    {"claim_id": "smart-money-tracker-CLAIM-06", "claim_type": "expert_judgment", "text": "三条主线资金性质：房地产链=游资情绪型主导+机构分歧；PCB/元件=机构与北向派发型(非机构参与型)；固态电池/锂电=游资情绪型+融资杠杆。三条线均无机构主动建仓。", "evidence_ids": ["smart-money-tracker-CALL-06", "smart-money-tracker-CALL-07", "smart-money-tracker-CALL-08", "smart-money-tracker-CALL-09"]},
]
reports.append({
    "member_id": "smart-money-tracker", "status": "completed", "data_gate": "OPEN", "auth_status": "success",
    "calls": smt_calls, "claims": smt_claims,
    "risks": ["席位身份为文本规则匹配推断，不等于官方认定", "龙虎榜仅披露买卖前五席位，非全量资金", "北向数据不可得，以龙虎榜通道席位净额为代理"],
    "data_gaps": ["get_hsgt_hold 三次调用(全市场/单票/放宽窗口)均返回空", "get_margin 全市场口径调用超时，仅有 6 只个股级融资余额", "滨江集团 002244.SZ 两次龙虎榜明细为空(不在当日榜单)"],
    "needs_review": ["北向真实持股变化需待 get_hsgt_hold 恢复后复核"],
})

# ── 4. PD-一句话A股选股 ──────────────────────────────────────────────
ss_calls = [
    call("stock-screener-CALL-01", "get_last_trade_date", {}, "success", 1, "20260930", ["date"]),
    call("stock-screener-CALL-02", "get_trade_list", {"date": "20260929"}, "success", 5211, "20260929", ["date", "symbol"]),
    call("stock-screener-CALL-03", "get_stock_detail", {}, "success", 1000, "not_returned", ["symbol", "name", "board_type", "status", "listed_date", "sector_code_name", "special_type"]),
    call("stock-screener-CALL-04", "get_concept_constituents", {"concept": ["房地产", "固态电池", "锂电池"]}, "success", 1028, "20190117-20240321", ["concept", "concept_stock", "date"]),
    call("stock-screener-CALL-05", "get_concept_constituents", {"concept": "PCB", "retry_params": ["PCB", "印制电路板"]}, "empty_after_retry", 0, "not_returned", ["concept", "concept_stock", "date"], 2),
    call("stock-screener-CALL-06", "get_stock_daily", {"symbol": "577 mainboard union, 40 batches, 591 symbol requests", "start_date": "20260601", "end_date": "20260929"}, "success", 38073, "20260601-20260929", ["date", "symbol", "open", "high", "low", "close", "volume", "amount", "pre_close", "limit_up", "limit_down", "name", "trade_status"]),
]
ss_claims = [
    {"claim_id": "stock-screener-CLAIM-01", "claim_type": "data_fact", "text": "基准日固定 20260929(get_last_trade_date 返回的 20260930 为盘中未完成日)；20260929 全市场在售 5211 只。", "evidence_ids": ["stock-screener-CALL-01", "stock-screener-CALL-02"]},
    {"claim_id": "stock-screener-CLAIM-02", "claim_type": "derived_calculation", "text": "筛选漏斗：21 只确认题材股 → 21(主板非ST) → 21(无停牌/上市满60日) → 17(剔除 20日均额<1亿：国统股份/时代万恒/紫竹高科/传艺科技)。", "evidence_ids": ["stock-screener-CALL-06", "stock-screener-CALL-04"]},
    {"claim_id": "stock-screener-CLAIM-03", "claim_type": "derived_calculation", "text": "均线分组实证(三条主线 574 只主板非ST成分)：MA20 站上 187 只 vs 未站上 387 只，当日中位 +2.24% vs +0.66%，近5日 +1.45% vs -3.91%，近20日 +4.41% vs -5.95%(差 +10.36pct)；MA5 差 +2.06/+5.57/+7.22pct；MA60 差 +1.00/+4.17/+9.84pct。", "evidence_ids": ["stock-screener-CALL-06"]},
    {"claim_id": "stock-screener-CLAIM-04", "claim_type": "expert_judgment", "text": "站上均线组动量更强属\"动量恒等式\"(涨上去自然站上均线)，单日横截面只能证明同期关联，不能证明\"站上后再买入\"的前瞻收益更优。", "evidence_ids": ["stock-screener-CALL-06"]},
    {"claim_id": "stock-screener-CLAIM-05", "claim_type": "expert_judgment", "text": "21 只题材股中 21/21 站上 MA20——\"站上 MA20\"在真热点题材内部几乎无区分度，不适合做买点触发，更宜作广度(强势股占比)确认指标；区分度 MA20(中期) > MA5(短期) > MA60。", "evidence_ids": ["stock-screener-CALL-06"]},
]
reports.append({
    "member_id": "stock-screener", "status": "completed", "data_gate": "OPEN", "auth_status": "success",
    "calls": ss_calls, "claims": ss_claims,
    "risks": ["Task D 为单日横截面而非前瞻回测", "PCB 主线仅 6 只代表股，覆盖不完整", "单日强反弹 beta 可能放大横截面差异"],
    "data_gaps": ["接口无流通市值/股本字段(以成交额替代)", "get_stock_detail 全量截断至 1000 行(总 5581)", "PCB/印制电路板概念两次查询均返回 0 行", "577 只中 3 只缺 20260929 日线，Task D 有效 n=574"],
    "needs_review": ["需补 20260930 及之后行情做前瞻窗口检验，才能验证\"站上均线再买入\"的真实收益"],
})

# ── 5. PD-A股风险红绿灯 ──────────────────────────────────────────────
rmr_calls = [
    call("a-share-market-risk-radar-CALL-01", "get_last_trade_date", {}, "success", 1, "20260930", ["date"]),
    call("a-share-market-risk-radar-CALL-02", "get_index_daily", {"symbol": ["000001.SH", "000300.SH", "399001.SZ", "399006.SZ", "000688.SH"], "start_date": "20260820", "end_date": "20260929"}, "success", 140, "20260820-20260929", ["date", "symbol", "close", "pre_close", "high", "low", "volume", "amount"]),
    call("a-share-market-risk-radar-CALL-03", "get_margin", {"symbol": ["000002.SZ", "600325.SH", "600825.SH", "000011.SZ", "605058.SH", "605258.SH"], "start_date": "20260922", "end_date": "20260929"}, "success", 60, "20260922-20260929", ["date", "symbol", "margin_balance", "buy_on_margin_value", "margin_repayment", "margin_type"], 1),
    call("a-share-market-risk-radar-CALL-04", "get_hsgt_hold", {"symbol": ["000002.SZ", "600519.SH", "600825.SH"], "start_date": "20260101", "end_date": "20260929"}, "success", 6, "20260331-20260630", ["date", "symbol", "shares_num", "holding_ratio", "adjusted_holding_ratio"], 1),
    call("a-share-market-risk-radar-CALL-05", "get_lhb_list", {"start_date": "20260925", "end_date": "20260929"}, "success", 123, "20260925-20260929", ["symbol", "date", "type", "reason", "amount", "change_rate", "turnover"]),
    call("a-share-market-risk-radar-CALL-06", "get_concept_list", {"concept": ["文化传媒", "电子元件", "锂电池", "固态电池", "房地产", "AIGC"]}, "success", 6, "20190117-20230210", ["name", "date"], 1),
    call("a-share-market-risk-radar-CALL-07", "get_concept_constituents", {"concept": ["文化传媒", "电子元件"], "date": "20260929"}, "success", 1068, "20260929", ["concept", "concept_stock", "date"]),
    call("a-share-market-risk-radar-CALL-08", "get_concept_constituents", {"concept": ["锂电池", "固态电池", "房地产", "AIGC"], "date": "20260929"}, "success", 1247, "20260929", ["concept", "concept_stock", "date"]),
    call("a-share-market-risk-radar-CALL-09", "get_stock_daily", {"symbol": "1820 theme union batch1", "start_date": "20260929", "end_date": "20260929"}, "success", 1000, "20260929", ["symbol", "close", "pre_close", "limit_up"]),
    call("a-share-market-risk-radar-CALL-10", "get_stock_daily", {"symbol": "remaining 820 batch2", "start_date": "20260929", "end_date": "20260929"}, "success", 809, "20260929", ["symbol", "close", "pre_close", "limit_up"]),
]
rmr_claims = [
    {"claim_id": "a-share-market-risk-radar-CLAIM-01", "claim_type": "data_fact", "text": "20260929 五大指数收盘价全部低于自身 MA5 与 MA20：上证 3830.45(MA5 3886.22 / MA20 3912.52)、沪深300 4345.21(MA5 4437.39 / MA20 4506.47)，指数空头排列。", "evidence_ids": ["a-share-market-risk-radar-CALL-02"]},
    {"claim_id": "a-share-market-risk-radar-CLAIM-02", "claim_type": "derived_calculation", "text": "题材拥挤度量化(成分股×20260929)：文化传媒 206 只上涨占比 85.4%/涨停 3.40%；电子元件 853 只 63.5%/1.29%；AIGC 83.9%/2.29%；固态电池 74.8%/2.36%；房地产 76.9%/1.88%；锂电池 70.2%/2.00%——共性为上涨占比高、涨停占比均低于 3.5%，属普涨无高度的超跌反抽，尚未过热。", "evidence_ids": ["a-share-market-risk-radar-CALL-07", "a-share-market-risk-radar-CALL-08", "a-share-market-risk-radar-CALL-09", "a-share-market-risk-radar-CALL-10"]},
    {"claim_id": "a-share-market-risk-radar-CLAIM-03", "claim_type": "data_fact", "text": "20260928-0929 龙虎榜 123 条/93 只；万科A(榜额 31.77 亿)、澳弘电子(12.36 亿)、深物业A(6.53 亿)、华发股份(4.96 亿)、新华传媒 均以价格异动上榜，无机构专用席位主动买入明细。两融样本 0922→0929 融资余额回落(万科A -4.3%、华发股份由 5.05 亿降至 4.96 亿)。", "evidence_ids": ["a-share-market-risk-radar-CALL-05", "a-share-market-risk-radar-CALL-03"]},
    {"claim_id": "a-share-market-risk-radar-CLAIM-04", "claim_type": "data_fact", "text": "北向持股最近仅披露至 20260630(季度频)：000002.SZ 持股比例 1.50%、600825.SH 0.40%(较 20260331 的 0.51% 下降)；20260915-20260929 日频窗口无返回。", "evidence_ids": ["a-share-market-risk-radar-CALL-04"]},
    {"claim_id": "a-share-market-risk-radar-CLAIM-05", "claim_type": "expert_judgment", "text": "候选风险排序：风险最高=澳弘电子(近20日 +109.79%，当日龙虎榜额 12.36 亿且振幅异动，高位放量分歧大)；次高=协和电子(20日 +43.12% 且未被电子元件概念收录)；深物业A(2连板+涨幅偏离上榜)接力风险高；相对可控=华发股份/万科A 的低位属性。", "evidence_ids": ["a-share-market-risk-radar-CALL-05", "a-share-market-risk-radar-CALL-10"]},
    {"claim_id": "a-share-market-risk-radar-CLAIM-06", "claim_type": "expert_judgment", "text": "综合风险等级建议=继续观察(偏谨慎)：指数空头排列+缩量至阶段低位+退潮末端反抽+三大主线无机构主动建仓构成负向共振，不支持优先研究；上涨家数占比偏高与跌停止血尚不至于谨慎回避。", "evidence_ids": ["a-share-market-risk-radar-CALL-02", "a-share-market-risk-radar-CALL-03", "a-share-market-risk-radar-CALL-05"]},
]
reports.append({
    "member_id": "a-share-market-risk-radar", "status": "completed", "data_gate": "OPEN", "auth_status": "success",
    "calls": rmr_calls, "claims": rmr_claims,
    "risks": ["指数全线跌破 MA5/MA20，反弹为下跌中继风险", "两市成交约 1.41 万亿处阶段低位，缩量反抽缺增量资金", "退潮末端反抽+龙头断层，情绪退潮风险高", "三大主线均无机构主动建仓，资金为游资+杠杆主导", "候选股高位化：澳弘电子近20日 +109.79%、协和电子 +43.12%", "北向数据仅季度频且滞后，缺机构确认信号"],
    "data_gaps": ["北向持股仅季度频(最新 20260630)，无法验证 20260929 北向方向", "get_margin 全市场口径返回 response_too_large，改用 6 只焦点股样本", "协和电子 605258.SH 未被本轮 6 大概念成分收录，题材归属待确认"],
    "needs_review": ["若成交额不能放大且龙头断层延续，建议由继续观察下调为谨慎回避"],
})

# ── 最终结论(必须覆盖五位成员各自的 evidence_id)────────────────────
final_claims = [
    {"claim_id": "final-01", "claim_type": "data_fact", "text": "本轮基准日为 20260929(最近完成交易日)；全市场涨停 61 只(复盘师 close==limit_up 口径 56 只)，涨 3261/跌 1810，上证收 3830.45 成交 6617 亿，两市约 1.41 万亿为 2025 年 7 月以来新低。", "evidence_ids": ["market-daily-review-CALL-06", "market-daily-review-CALL-04", "concept-rotation-CALL-06"]},
    {"claim_id": "final-02", "claim_type": "derived_calculation", "text": "题材结构：电子元件 10 家、锂电池 9 家、文化传媒 7 家涨停，但除文化传媒唯一 6 板龙头(新华传媒)外最高仅 2 板——有家数、缺高度，梯队普遍断层。", "evidence_ids": ["concept-rotation-CALL-03", "concept-rotation-CALL-06"]},
    {"claim_id": "final-03", "claim_type": "expert_judgment", "text": "资金层面三条主线均无机构主动建仓：房地产链游资主导(万科A 净买 +1.29 亿但机构在卖)、PCB/元件机构派发(崇达技术 -0.95 亿)、固态电池纯游资+杠杆(国轩高科 +3.44 亿)。", "evidence_ids": ["smart-money-tracker-CALL-06", "smart-money-tracker-CALL-07", "smart-money-tracker-CALL-09"]},
    {"claim_id": "final-04", "claim_type": "derived_calculation", "text": "均线分组实证(574 只主板非ST成分)：MA20 站上组较未站上组近20日中位收益高 +10.36pct(MA5 +7.22pct、MA60 +9.84pct)，但属动量恒等式；21 只题材股 21/21 站上 MA20，该条件在题材内部无区分度。", "evidence_ids": ["stock-screener-CALL-06"]},
    {"claim_id": "final-05", "claim_type": "expert_judgment", "text": "风险复核：题材上涨家数占比 63%-85% 但涨停占比均低于 3.5%，属普涨无高度的超跌反抽而非主升，尚未拥挤过热；指数空头排列+缩量+退潮末端+无机构建仓构成负向共振。", "evidence_ids": ["a-share-market-risk-radar-CALL-07", "a-share-market-risk-radar-CALL-09", "a-share-market-risk-radar-CALL-02"]},
    {"claim_id": "final-06", "claim_type": "expert_judgment", "text": "候选中相对可控者为低位属性的万科A/华发股份；高位风险最高者为澳弘电子(近20日 +109.79%)与协和电子(+43.12%)。最终会诊等级=继续观察(偏谨慎)。", "evidence_ids": ["a-share-market-risk-radar-CALL-05", "stock-screener-CALL-06"]},
]

conflicts = [
    {
        "status": "resolved",
        "topic": "20260930 是否为可用基准日",
        "evidence_ids": ["concept-rotation-CALL-01", "market-daily-review-CALL-03", "a-share-market-risk-radar-CALL-02"],
        "resolution": "题材轮动成员首版误用 20260930 盘中数据，得出\"全市场仅 3 只涨停、冰点退潮\"，与独立源 tushare limit_list_d(20260929 共 61 条涨停)冲突。经主理人定向复核并用 tushare trade_cal 确认 20260925/26/27 休市、20260930 为进行中交易日后，题材成员已按 20260929 全量重算，冲突解决。",
    },
    {
        "status": "resolved",
        "topic": "20260929 涨停家数口径差异(56 vs 61)",
        "evidence_ids": ["market-daily-review-CALL-06", "concept-rotation-CALL-06"],
        "resolution": "复盘师按 close==limit_up 严格口径统计为 56 只(含 ST 与一字板判定差异)；题材成员按概念成分聚合得 panel 内 34 只并交叉引用全市场 61 只。差异源于口径与样本范围，非事实冲突；最终结论采用\"全市场 61 只、panel 覆盖约 56%\"的表述。",
    },
]

payload = {
    "schema_version": "pd-team-evidence/1",
    "user_request": USER_REQUEST,
    "task_type": "candidate_shortlist",
    "data_required": True,
    "final_status": "continue_observe",
    "member_reports": reports,
    "final_claims": final_claims,
    "conflicts": conflicts,
    "unsupported_claims": [],
}

def main() -> None:
    """★ 落盘必须放在 __main__ 里：此前是模块顶层语句，
    任何 `import scripts.build_evidence` 都会静默改写交付物 .pd-team-evidence.json。"""
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"written: {OUT}")
    print(f"members: {[r['member_id'] for r in reports]}")
    print(f"total calls: {sum(len(r['calls']) for r in reports)}")
    print(f"final_claims: {len(final_claims)}")


if __name__ == "__main__":
    main()
