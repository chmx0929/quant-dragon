#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汇总最终结论：best deep vs 基线 + 为什么没超过 + 最小改动。"""
import json
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
OUT = ROOT / "research/selection_lab/llm_deep/summary.json"
D = json.loads((ROOT / "research/selection_lab/llm_deep/deep_results.json").read_text(encoding="utf-8"))
recs = D["all"]


def get(name):
    for r in recs:
        if r["name"] == name:
            return r
    return None


def slim(r):
    return {"config": r["name"], "hold": r["hold"], "gate": r["gate"], "filter": r["filter"],
            "thr": r["thr"], "n": r["n"], "ex_win": r["ex_win"], "ex_mean": r["ex_mean"],
            "cum_pct": r["cum"], "mdd_pct": r["mdd"], "signals": r["signals"],
            "per_fold": [{"fold": f["name"], "n": f["n"], "ex_win": f["ex_win"],
                          "cum_pct": f["cum"], "mdd_pct": f["mdd"]} for f in r["folds"]]}


best = slim(get("deep_blend_h2_gate_all_f_atr_lt7_thr-0.2"))
summary = {
    "task": "深度时序模型 + LLM 生成规则；每日 Top1、持有<=3日、1仓、无止损；相对上证胜率 >61.3% 且 n>=80 才算胜出",
    "verdict": {"beats_lgbm_baseline": False, "gap_vs_bar_pp": round(61.3 - best["ex_win"], 1),
                "best_n_ge_80": best},
    "baseline_reproduced": {
        "config": "LGBM h1(ex1标签)+score>0+idx>0.5+breadth>0.55, hold1/max1",
        "ex_win": 61.3, "n": 80, "cum_pct": 68.33, "mdd_pct": 21.02,
        "per_fold": [{"fold": "2025H1", "n": 19, "ex_win": 63.2},
                     {"fold": "2025H2", "n": 22, "ex_win": 54.5},
                     {"fold": "2026", "n": 39, "ex_win": 64.1}]},
    "baseline_seed_sensitivity": {
        "note": "同一数据/同一折，仅 LGBM random_state 7..11；ex_win 46.9~61.3（均值 53.0，std 4.7）",
        "seeds": [{"seed": 7, "n": 80, "ex_win": 61.3, "cum_pct": 68.3},
                  {"seed": 8, "n": 80, "ex_win": 51.2, "cum_pct": 16.9},
                  {"seed": 9, "n": 79, "ex_win": 53.2, "cum_pct": 68.5},
                  {"seed": 10, "n": 81, "ex_win": 46.9, "cum_pct": -0.5},
                  {"seed": 11, "n": 80, "ex_win": 52.5, "cum_pct": 5.3}],
        "mean": 53.0, "std": 4.7},
    "deep_model": {
        "arch": "Conv1d x2 + GRU + attention pooling + static MLP + market-ctx MLP -> 3 x regression(横截面 rank) + 3 x classifier",
        "training": "预训练 2022 起全市场横截面（每日 200 只 + 当日候选；标签=逐日横截面 rank，t+4<=折末）；微调=折内候选样本，早停用折内最后 30% 候选日 top1 命中",
        "features": "20日 x 8 序列通道（逐日全市场横截面百分位）+ 12 静态横截面通道 + 11 市场事件上下文；不使用 LGBM 预测",
        "no_leakage": "预训练标签全部在折末前；微调只用折末前候选；早停只用折内数据；LLM 规则阈值不做测试期调参",
        "n_train_pretrain": {"2025H1": 142236, "2025H2": 166587, "2026": 192884},
        "n_ft": {"2025H1": 2234, "2025H2": 3514, "2026": 4907}},
    "deep_oos_rank_ic": {
        "note": "候选池上的 OOS Spearman rankIC（h1,h2,h3）",
        "2025H1": [0.0795, 0.1224, 0.1349], "2025H2": [0.0602, 0.1093, 0.0763],
        "2026": [0.0147, 0.0076, -0.002]},
    "matched_comparison_same_gate": {
        "note": "同一 gate_baseline、同一 7443 条候选口径（不是上面 7494 行基线，故 LGBM 数值略有出入）",
        "hold1": {"deep": {"n": 80, "ex_win": 47.5}, "lgbm": {"n": 79, "ex_win": 48.1}},
        "hold2": {"deep": {"n": 70, "ex_win": 57.1}, "lgbm": {"n": 72, "ex_win": 47.2}},
        "hold3": {"deep": {"n": 60, "ex_win": 53.3}, "lgbm": {"n": 62, "ex_win": 46.8}}},
    "llm_rules": {
        "entry": "llm_rules.py: GATES(日级事件闸门) + FILTERS(个股/题材文本规则)；信号日 T 收盘即可知；先验规则直接 OOS，不在测试期调参",
        "gate_ablation_hold2_reg_h2": {"gate_baseline": 57.1, "gate_loose": 48.5, "gate_looser": 47.2,
                                       "gate_no_overext": 47.0, "gate_breadth_only": 46.3, "gate_all": 45.2},
        "filter_ablation_hold2_reg_h2_gate_loose": {"f_all": 48.5, "f_streak_le3": 49.0, "f_tech": 49.4,
                                                    "f_combo_llm": 50.0, "f_no_zombie": 51.0, "f_heat_le4": 41.8},
        "best_single_llm_effect": {"config": "deep_blend_h2 + gate_all + thr-0.2",
                                   "f_all": {"ex_win": 39.5, "cum_pct": -82.9},
                                   "f_atr_lt7": {"ex_win": 53.9, "cum_pct": 181.2}}},
    "gate_frequency_2025_2026": {"trading_days": 461, "gate_baseline": "99 (21%)",
                                 "gate_loose": "181 (39%)", "gate_looser": "197 (43%)", "gate_all": "461 (100%)"},
    "why_not_beaten": [
        "1) 61.3% 是单种子 LGBM 的取样高点：同数据同折仅换 random_state，5 个种子 ex_win=46.9/51.2/52.5/53.2/61.3（均值 53.0±4.7）。n=80 时胜率二项标准误 ~5.5pp，61.3 距均值约 1.8σ。",
        "2) 深度模型 OOS 排序能力真实但集中在 2025：候选池 rankIC 2025H1=0.08/0.12/0.13、2025H2=0.06/0.11/0.08，2026≈0.01/0.008/-0.002。2026 是最大折（基线 n=39），该折失效直接拖垮池化胜率（最好配置 2026 折只有 45.1%）。",
        "3) 指标结构冲突：gate_baseline 只覆盖 21% 交易日；hold2/hold3 + 1 仓时执行笔数上限约 70/60 笔（<80）。要凑 n>=80 必须放开日级闸门（gate_all 时 146-152 笔），而超额胜率主要来自这个闸门；放开后深度与 LGBM 都掉到 45-54%。",
        "4) 同闸门同持有期下深度确实优于 LGBM（hold2 57.1 vs 47.2；hold3 53.3 vs 46.8），但这些配置 n=60-70 < 80；唯一 n=80 的同口径配置是 hold1，深度 47.5 vs LGBM 48.1（打平）。"],
    "minimal_changes_needed": [
        "A. 先把基线口径改成多种子均值/多折一致性：按 53.0±4.7 的期望，深度+LLM（53.9）已持平；若坚持 61.3 为硬门槛，需要真实 +8pp 优势，而不是 +1pp。",
        "B. 解决 2026 折失效（最高优先级）：2026 候选池 rankIC≈0。用近端加权/滚动重训（每折只用最近 12 个月微调）或 regime 分模型，把 2026 从 45% 拉回 50%+ 是唯一能改变池化结论的杠杆。",
        "C. 扩大候选分布微调样本：当前每折仅 2234/3514/4907 条；用 build_plans 重建 2022-2023 候选行可把微调样本扩到 1.5 万+，补上深度模型相对 LGBM 最缺的训练分布。",
        "D. 损失改为 listwise/top-1 ranking（当日候选池 softmax），直接优化「Top1 是否跑赢上证」，替代 rank 回归 MSE。",
        "E. 深度多种子集成（3-5 seeds 平均分数）降低预测方差（当前 61.3 与 53 的差距远小于模型自身方差）。",
        "F. 统计功效：若真实胜率 53%，95%/80% 功效下证明与 61.3 有差异约需 n≈216；n>=80 只能识别 >5pp 的真实差异。当前 80 笔样本无法支撑 61.3% 这种量级的门槛判定。"],
    "artifacts": {
        "panel": "research/selection_lab/llm_deep/panel.pkl",
        "deep_model": "research/selection_lab/llm_deep/deep_model.py",
        "llm_rules": "research/selection_lab/llm_deep/llm_rules.py",
        "eval": "research/selection_lab/llm_deep/run_deep.py / eval_lib.py",
        "results": "research/selection_lab/llm_deep/deep_results.json (2205 configs)",
        "baseline_repro": "research/selection_lab/llm_deep/baseline_repro.json",
        "preds": "research/selection_lab/llm_deep/deep_preds.pkl"},
}
OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print("wrote", OUT, OUT.stat().st_size)
# 导出 top 配置表（方便审阅）
top = sorted([r for r in recs if r["n"] >= 80 and r["ex_win"] is not None],
             key=lambda r: (-r["ex_win"], -r["n"]))[:30]
(ROOT / "research/selection_lab/llm_deep/top_configs_n80.json").write_text(
    json.dumps([slim(r) for r in top], ensure_ascii=False, indent=2), encoding="utf-8")
print("top ex_win:", top[0]["ex_win"], top[0]["name"])
