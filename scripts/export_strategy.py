#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出「当前选股系统策略」快照，供 DSH 插件「策略」Tab 展示。

为什么需要
----------
config/strategy.py 是参数的单一源，但「用了哪些策略」散落在
engine/pick.py / engine/theme_pick.py / scripts/low_absorb.py /
quant/flow/moneyflow.py / scripts/build_playbook.py 等处。
本脚本把它们当前生效的链路 + 参数 + 模型 + 未启用方向固化成一份 JSON；
插件只读快照，不复制策略逻辑，也不会因为插件重写而和代码分叉。

快照带每个源文件的 sha1：插件读取时逐个重算，若与快照不一致就提示「快照过期」。
改完策略参数/闸门后重跑一次即可。

用法
----
  E:/anaconda3/python.exe scripts/export_strategy.py
  E:/anaconda3/python.exe scripts/export_strategy.py --out data/strategy/current.json
  E:/anaconda3/python.exe scripts/export_strategy.py --print   # 只打印摘要
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import fees as F  # noqa: E402
from config import strategy as S  # noqa: E402
from config.settings import EXCLUDE_PREFIX, MAIN_BOARD_PREFIX  # noqa: E402
from datahub.llm_classify import (BATCH as LLM_BATCH,  # noqa: E402
                                  MAX_THEMES_PER_NEWS, MIN_CONF, STRONG_CONF)
from engine.pick import MAX_THEMES_PER_PICK  # noqa: E402
from quant.excess_ridge import MODEL_PATH, model_meta  # noqa: E402
from quant.factors.spec import FEATURES_PROD, FEATURES_V2  # noqa: E402
from quant.flow.moneyflow import OUTFLOW_TH_PCT  # noqa: E402
from quant.limit_up.stage import STAGE_META  # noqa: E402
from quant.news.llm_theme import DEFAULT_BASE_URL, _model as llm_theme_model  # noqa: E402
from quant.screen.levels import MIN_REWARD_PCT, MAX_RISK_PCT  # noqa: E402
from scripts.backtest_ab_tx import (LA_DIST_MA20, LA_MAX_ABS_PCT_HI,  # noqa: E402
                                    LA_MAX_ABS_PCT_LO, LA_MIN_AMT_YI,
                                    LA_MIN_CIRC_YI, LA_MIN_HIST,
                                    LA_TOR_HI, LA_TOR_LO, LA_VOL_RATIO)
from scripts.build_playbook import TIER_POLICY_ENABLED  # noqa: E402

#: 执行层止损/退出以 config.strategy 为单一源（2026-11-14 最优口径：stop=0、exit=open）。
EXEC_STOP_PCT = S.EXEC_STOP_PCT
EXEC_EXIT_MODE = S.EXEC_EXIT_MODE

#: 参与「过期检测」的源文件（路径相对仓库根）。
SOURCE_FILES = (
    "config/strategy.py",
    "config/fees.py",
    "config/settings.py",
    "quant/factors/spec.py",
    "quant/excess_ridge.py",
    "quant/flow/moneyflow.py",
    "quant/limit_up/stage.py",
    "quant/screen/levels.py",
    "quant/news/llm_theme.py",
    "datahub/llm_classify.py",
    "engine/pick.py",
    "engine/theme_pick.py",
    "scripts/low_absorb.py",
    "scripts/backtest_ab_tx.py",
    "scripts/build_playbook.py",
)


def _file_meta(rel: str) -> dict:
    p = ROOT / rel
    data = p.read_bytes()
    return {
        "path": rel,
        "bytes": len(data),
        "sha1": hashlib.sha1(data).hexdigest(),
        "mtime_ms": int(p.stat().st_mtime * 1000),
    }


def _rule(k: str, v) -> dict:
    return {"k": k, "v": v}


def _layer(lid: str, name: str, status: str, summary: str, rules: list[dict]) -> dict:
    return {"id": lid, "name": name, "status": status, "summary": summary, "rules": rules}


def build_snapshot() -> dict:
    """构建快照（纯只读；模型 meta 读取 joblib 一次）。"""
    buy_stages = [cn for st, (cn, allowed, _) in STAGE_META.items() if allowed]
    fallback_stages = [cn for st, (cn, allowed, _) in STAGE_META.items() if not allowed]
    meta = model_meta()

    layers = [
        _layer(
            "universe", "股票池", "live",
            "主板非 ST；题材成分（THS 快照）；当日未涨停。",
            [
                _rule("主板前缀", " / ".join(f"{p}xxxxx" for p in MAIN_BOARD_PREFIX)),
                _rule("排除", "科创/创业/北交（" + "、".join(EXCLUDE_PREFIX) + " 前缀）、ST、退市"),
                _rule("题材成分", "THS 静态快照（无 PIT）—— 全项目已知局限"),
                _rule("停牌", "无当日行情自然缺席（按日线取数）"),
                _rule("涨停", "低吸第①条剔除当日涨停"),
                _rule("题材池上限", f"{MAX_THEMES_PER_PICK} 个题材"),
            ],
        ),
        _layer(
            "theme_discovery", "题材发现", "live",
            "官方涨停梯队 ∪ LLM 舆情 ∪ 盘中实时涨停 ∪ 市场题材（概念涨幅 Top-K）；合并去重后截断。",
            [
                _rule("官方涨停梯队", "Top 5 题材（kpl_list → ladder → expand_ladder_themes）"),
                _rule("消息题材", "按舆情条数降序取 Top 5（2026-11-17 修：原先取无序 dict 前 5）"),
                _rule("市场题材", f"Top {S.MARKET_THEME_TOP_K}（quantbox_concepts 当日涨幅；0=关闭）"),
                _rule("盘中实时涨停", "仅实时层活跃时并入（overlay，优先官方梯队之后）"),
                _rule("LLM 模型", f"{llm_theme_model()} @ {DEFAULT_BASE_URL}"),
                _rule("LLM 窗口", "最近 18 小时新闻；缓存只读当日 + 前一日分片"),
                _rule("LLM 分类约束", f"闭集题材名、每条 ≤{MAX_THEMES_PER_NEWS} 个、批次 {LLM_BATCH} 条"),
                _rule("置信度阈值", f"≥{MIN_CONF:.2f} 进池；≥{STRONG_CONF:.2f} 记强信号"),
                _rule("关闭开关", "LLM_CLASSIFY=0 回落纯关键词；LLM_* 环境变量可覆盖模型/地址"),
            ],
        ),
        _layer(
            "theme_verify", "题材校验", "live",
            "题材名必须落到可用指数；绑定失败/停更都 fail-closed。",
            [
                _rule("固定绑定", "THS_VERIFIED 人工校验表优先（ths_code + 新鲜度）"),
                _rule("自动解析", "A 股目录 + 名字相符 + 指数新鲜度；失败记 unresolved"),
                _rule("已知取舍", "llm_only 分支跳过 verify，产物 ths_verified=False（防清空整条 LLM 链路）"),
            ],
        ),
        _layer(
            "theme_stage", "题材阶段", "live",
            (f"阶段闸门已关闭（2026-11-17）；阶段只作展示，不再阻止出候选。"
             f"历史口径：只在 {' / '.join(buy_stages)} 给「可下单」。"),
            [
                _rule("开关", "config.strategy.STAGE_GATE_ENABLED = False"),
                _rule("可买阶段（历史）", " / ".join(buy_stages)),
                _rule("观望阶段", " / ".join(fallback_stages)),
                _rule("关闭依据", "backtest_stage_gate.py：有闸门 −9.68% vs 无闸门 −9.13%"),
                _rule("强信号放行", "默认关闭（--strong-relax 才放行政策强信号）"),
            ],
        ),
        _layer(
            "theme_gate", "题材闸门", "live",
            ("题材闸门已关闭（2026-11-16）；闸门指标仍照常计算并写入产物，只展示不拦截。"
             "历史口径：指数站上 MA20、涨停家数达标、炸板率不过高才放行。"),
            [
                _rule("开关", "config.strategy.THEME_GATE_ENABLED = False"),
                _rule("指数位置", "收盘 > MA20（仍计算）"),
                _rule("涨停家数", f"≥ {S.THEME_GATE_MIN_LIMIT} 家（仍计算）"),
                _rule("炸板率", f"< {S.THEME_GATE_MAX_BROKEN:.2f}（仍计算）"),
                _rule("数据缺失", "指数取不到数 ⇒ 单独计 data_missing（不算闸门拦截）"),
            ],
        ),
        _layer(
            "candidate", "低吸候选（8 条）", "live",
            "买还没涨停的放量股；阈值与 scripts/backtest_ab_tx.py 的 LA_* 常量同源（selftest 源码锁）。",
            [
                _rule("① 未涨停", "当日不在涨停名单"),
                _rule("② 涨幅区间", f"{LA_MAX_ABS_PCT_LO:+.0f}% ~ {LA_MAX_ABS_PCT_HI:+.0f}%"),
                _rule("③ 放量", f"当日成交额 ≥ 前 5 日均额 × {LA_VOL_RATIO:.1f}"),
                _rule("④ 换手健康", f"{LA_TOR_LO:.0f}% ~ {LA_TOR_HI:.0f}%"),
                _rule("⑤ 趋势未破", f"距 MA20 ≥ {LA_DIST_MA20:.0f}%"),
                _rule("⑥ 流通盘", f"≥ {LA_MIN_CIRC_YI:.0f} 亿"),
                _rule("⑦ 成交额", f"≥ {LA_MIN_AMT_YI:.1f} 亿"),
                _rule("⑧ 不追涨", f"20 日涨幅 ≤ {S.MAX_MOM20_PCT:.0f}%"),
                _rule("最少历史", f"{LA_MIN_HIST} 根日线"),
                _rule("风险预算", f"止损距离 ≤ {MAX_RISK_PCT:.0f}% 且 止盈距离 ≥ {MIN_REWARD_PCT:.0f}%"),
            ],
        ),
        _layer(
            "selection", "组内选票", "live",
            "每题材只留 1 只；selector=small（成交额 + 流通盘双低）。",
            [
                _rule("每题材只数", f"{S.PLAN_PER_THEME} 只（回测定稿）"),
                _rule("选择器", "SELECTOR_SMALL：成交额小、流通盘小"),
                _rule("组内排序", "量能（量比）优先 → sel_rank → 代码"),
                _rule("回退", "缺 small 特征时自动退回确定性抽样 stable_sample"),
                _rule("分数", "candidate_score 只作解释标签，不参与选择"),
            ],
        ),
        _layer(
            "ranking", "排序与每日只数", "live",
            "Ridge 预测 T+3 相对上证超额，取第 1 名；模型失败回退 c_all3。",
            [
                _rule("排序键", f"{S.POOL_SORT}（Ridge 预测超额）"),
                _rule("每日只数", f"{S.DAILY_TOP_N} 只"),
                _rule("模型", f"Ridge（{len(FEATURES_PROD)} 维 base13）"),
                _rule("训练标签", "T+1 开盘 → T+3 开盘（复权桥接）− 上证同期"),
                _rule("回退", "模型缺失 / 字段缺失 → c_all3（贴均线 + 成交额 + 放量）"),
            ],
        ),
        _layer(
            "veto", "否决与风险闸门", "live",
            "资金流一票否决在候选进池前执行；环境档位只记录不改仓位。",
            [
                _rule("资金流否决", f"5 日主力净流出 > 流通市值 {OUTFLOW_TH_PCT}% ⇒ 剔除并顺延下一名"),
                _rule("数据缺失", "资金流取不到 ⇒ 不误杀，但计数并告警"),
                _rule("环境档位", "attack / neutral / defend 照常判定并写 checks"),
                _rule("档位压制", f"{'开启' if TIER_POLICY_ENABLED else '关闭'}（TIER_POLICY_ENABLED={TIER_POLICY_ENABLED}；回测为负增量）"),
                _rule("震荡市", f"{'空仓' if S.RANGE_SKIP_BUY else '不空仓'}（RANGE_SKIP_BUY={S.RANGE_SKIP_BUY}）"),
            ],
        ),
        _layer(
            "sizing", "仓位", "live",
            f"{S.MAX_POS} 仓等权，每仓 {S.EQUAL_WEIGHT_PCT:.2f}%；1% 风险定仓仅作回退。",
            [
                _rule("模式", f"{S.POSITION_MODE}（3 仓等权）"),
                _rule("单仓目标", f"{S.EQUAL_WEIGHT_PCT:.2f}%"),
                _rule("最大并发", f"{S.MAX_POS} 只"),
                _rule("回退口径", f"1% / 止损距离，上限 {S.MAX_POSITION_PCT:.0f}%（POSITION_MODE=risk）"),
            ],
        ),
        _layer(
            "execution", "执行与费用", "live",
            (f"T+1 开盘买入、持有 {S.SHORT_HOLD_DAYS} 个交易日、" +
             ("不设保护止损、" if EXEC_STOP_PCT == 0 else f"−{EXEC_STOP_PCT:.0f}% 保护止损、") +
             f"第 {S.SHORT_HOLD_DAYS} 日" + ("开盘" if EXEC_EXIT_MODE == "open" else "收盘") + "卖出、不设止盈。"),
            [
                _rule("入场", "次日开盘价（竞价挂高价确保成交）"),
                _rule("持有", f"{S.SHORT_HOLD_DAYS} 个交易日"),
                _rule("止损", "不设（EXEC_STOP_PCT=0）" if EXEC_STOP_PCT == 0
                      else f"−{EXEC_STOP_PCT:.0f}%（收盘价 × {1 - EXEC_STOP_PCT / 100:.2f}，跌破即走）"),
                _rule("退出", f"第 {S.SHORT_HOLD_DAYS} 日" + ("开盘卖" if EXEC_EXIT_MODE == "open" else "收盘卖")),
                _rule("止盈", "不设（避免切断右尾）"),
                _rule("佣金", f"{F.COMMISSION_RATE*10000:.3f}‱，最低 {F.COMMISSION_MIN:.0f} 元/笔"),
                _rule("印花税 / 过户", f"卖出 {F.STAMP_TAX*100:.2f}%；沪市 {F.TRANSFER_FEE_SH*100:.3f}%/边"),
                _rule("滑点", f"{F.SLIPPAGE*100:.2f}%/边（冲击成本假设）"),
                _rule("盈亏平衡单笔", f"¥{F.BREAK_EVEN_NOTIONAL:,.0f}"),
            ],
        ),
        _layer(
            "data_gates", "数据门与可复现", "live",
            "数据没到不出结论；产物冻结 + 指纹，禁止静默改写历史。",
            [
                _rule("新鲜度", "data_freshness.ok=false ⇒ 拒绝播报（不把未就绪当「今天没票」）"),
                _rule("T-1 回退", "DATA_PENDING_DATE 非空 ⇒ 报告/推送显式标注"),
                _rule("产物冻结", "playbook / settlement / theme_pick 等派生物写 fingerprint"),
                _rule("结算事实", "已平仓记录锁定；坏行拒绝整文件重写"),
            ],
        ),
    ]

    not_live = [
        {"name": "机构式 PIT 全市场基线", "status": "research",
         "reason": "费用后最佳 +45.7%，未通过替换闸门；生产保留题材池 + Ridge。"},
        {"name": "超跌反弹（RSI/回撤）", "status": "research",
         "reason": "同题材池 RSI35 仅 15 笔 -0.55%，不建议整体切换。"},
        {"name": "1–3 日上涨概率模型", "status": "research",
         "reason": "Top1 胜率 73.7% 但平均收益 0.00%，组合层否决现行选股。"},
        {"name": "LightGBM / MLP / 集成", "status": "research",
         "reason": "IC 有提升但组合超额为负；单种子与集成不稳定。"},
        {"name": "题材闸门（MA20/涨停≥3/炸板率）", "status": "disabled",
         "reason": "THEME_GATE_ENABLED=False（2026-11-16）；指标仍计算展示，不拦截。"},
        {"name": "阶段闸门（仅启动/发酵可买）", "status": "disabled",
         "reason": "STAGE_GATE_ENABLED=False（2026-11-17）；有闸门 −9.68% vs 无闸门 −9.13%。"},
        {"name": "环境档位压制仓位", "status": "disabled",
         "reason": "TIER_POLICY_ENABLED=False；全档位压制回测 −22.9pp。"},
        {"name": "1% 风险定仓", "status": "fallback",
         "reason": "POSITION_MODE=equal_weight；risk 模式仅作回退。"},
        {"name": "关键词舆情分类", "status": "fallback",
         "reason": "已被 LLM 分类替代（LLM_CLASSIFY=1）；无 key/失败时回落关键词。"},
    ]

    constants = {
        "MAX_POS": S.MAX_POS,
        "DAILY_TOP_N": S.DAILY_TOP_N,
        "SHORT_HOLD_DAYS": S.SHORT_HOLD_DAYS,
        "ENTRY_MODE": S.ENTRY_MODE,
        "STOP_PCT": EXEC_STOP_PCT,
        "POSITION_MODE": S.POSITION_MODE,
        "EQUAL_WEIGHT_PCT": round(S.EQUAL_WEIGHT_PCT, 2),
        "POOL_SORT": S.POOL_SORT,
        "PLAN_PER_THEME": S.PLAN_PER_THEME,
        "MAX_THEMES_PER_PICK": MAX_THEMES_PER_PICK,
        "OUTFLOW_TH_PCT": OUTFLOW_TH_PCT,
        "THEME_GATE_ENABLED": bool(S.THEME_GATE_ENABLED),
        "STAGE_GATE_ENABLED": bool(S.STAGE_GATE_ENABLED),
        "MARKET_THEME_TOP_K": int(S.MARKET_THEME_TOP_K),
        "THEME_GATE_MIN_LIMIT": S.THEME_GATE_MIN_LIMIT,
        "THEME_GATE_MAX_BROKEN": S.THEME_GATE_MAX_BROKEN,
        "MAX_MOM20_PCT": S.MAX_MOM20_PCT,
        "MAX_RISK_PCT": MAX_RISK_PCT,
        "MIN_REWARD_PCT": MIN_REWARD_PCT,
        "STOP_ATR_MULT": S.STOP_ATR_MULT,
        "TP_ATR_MULT": S.TP_ATR_MULT,
    }

    return {
        "schema": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "root": str(ROOT),
        "headline": (
            "题材轮动（涨停梯队 ∪ LLM 舆情）→ 阶段/题材闸门 → 低吸 8 条 → "
            "Ridge base13 超额排序（Top1）→ 资金流否决 → "
            f"{S.MAX_POS} 仓等权（T+1 开盘买 / 持 {S.SHORT_HOLD_DAYS} 日 / "
            + ("不设止损" if EXEC_STOP_PCT == 0 else f"−{EXEC_STOP_PCT:.0f}% 止损") + "）"
        ),
        "model": {
            "name": "Ridge",
            "feature_set": "FEATURES_PROD（base13）",
            "features": list(FEATURES_PROD),
            "n_features": len(FEATURES_PROD),
            "research_features": len(FEATURES_V2),
            "path": str(MODEL_PATH.relative_to(ROOT)),
            "exists": MODEL_PATH.exists(),
            "meta": meta,
            "fallback": "c_all3",
        },
        "constants": constants,
        "layers": layers,
        "not_live": not_live,
        "sources": [_file_meta(p) for p in SOURCE_FILES],
    }


CLIENT_BEGIN = "// === STRATEGY_SNAPSHOT_BEGIN"
CLIENT_END = "// === STRATEGY_SNAPSHOT_END ==="


def _embed_client_snapshot(path: Path, snap: dict) -> None:
    """把快照写进 client bundle 的标记块（host 未重启时面板仍能看到策略）。

    只替换两个标记之间的那一行常量；标记缺失直接报错，避免把 bundle 写坏。
    """
    src = path.read_text(encoding="utf-8")
    if CLIENT_BEGIN not in src or CLIENT_END not in src:
        raise SystemExit(f"client.js 缺少策略快照标记：{path}")
    start = src.index(CLIENT_BEGIN)
    end = src.index(CLIENT_END, start)
    line_start = src.index("\n", start) + 1
    payload = json.dumps(snap, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    block = "    const STRATEGY_SNAPSHOT = " + payload + ";\n"
    path.write_text(src[:line_start] + block + src[end:], encoding="utf-8")

def main() -> int:
    ap = argparse.ArgumentParser(description="导出当前选股策略快照（DSH 插件「策略」Tab 数据源）")
    ap.add_argument("--out", default=str(ROOT / "data" / "strategy" / "current.json"))
    ap.add_argument("--client", default="",
                    help="把快照嵌入 client bundle（host 未重启时的兜底）")
    ap.add_argument("--no-client-embed", action="store_true")
    ap.add_argument("--print", action="store_true", help="只打印摘要，不写文件")
    args = ap.parse_args()

    snap = build_snapshot()
    text = json.dumps(snap, ensure_ascii=False, indent=1)
    if args.print:
        print(snap["headline"])
        for layer in snap["layers"]:
            print(f"- {layer['name']}（{layer['status']}）：{layer['summary']}")
        print(f"模型：{snap['model']['name']} / {snap['model']['n_features']} 维"
              f"（{snap['model']['meta'].get('trained_through') or '未训练'}）")
        print(f"层数：{len(snap['layers'])}，未启用/研究：{len(snap['not_live'])}")
        return 0

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    print(f"[strategy] {len(snap['layers'])} 层 / {snap['model']['n_features']} 维"
          f" / 未启用 {len(snap['not_live'])} 项 → {out}")
    if args.client and not args.no_client_embed:
        _embed_client_snapshot(Path(args.client), snap)
        print(f"[strategy] 嵌入 client → {args.client}")
    print(f"[strategy] 关键参数：{snap['constants']['DAILY_TOP_N']} 只/日、"
          f"{snap['constants']['MAX_POS']} 仓等权 {snap['constants']['EQUAL_WEIGHT_PCT']:.2f}%、"
          f"持 {snap['constants']['SHORT_HOLD_DAYS']} 日、止损 "
          + ("不设" if not snap['constants']['STOP_PCT'] else f"{snap['constants']['STOP_PCT']:.0f}%"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
