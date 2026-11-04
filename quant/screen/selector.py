#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材内选股器 —— 在 ok 池里回答「选哪一只」。

背景：为什么需要它
------------------
2026-09-30 起，全项目取票改为 `quant.screen.sampling.stable_sample`
（确定性随机抽样），因为实测「按 `candidate_score` 取 Top-N」在 3 个候选源 ×
3 个 N 上**全部为负**（Top5 −0.98pp / Top10 −0.98pp / Top20 −0.73pp）。

那个结论是对的，但**它只否掉了那一个打分函数**，不构成「选股不可能」的证据
——打分由「放量倍数 / 涨幅位置 / 成交额 / 换手 / 距 MA20」构成，
**全是"已发生过的强势"的度量**。实测（`artifacts/research_selector_alpha.py`，该脚本
已于 2026-11-02 清理移除、结论保留，
62,342 笔 / 6,829 个题材日）这些量在 5~60 日尺度上**方向反了**：
所有「强势度」因子的组内 Spearman IC **全部为负**（rev5 −0.067、bias20 −0.069、
vol20 −0.067 @ 5 日；−0.119 @ 60 日），即**越强势 → 未来越差**。

本模块用的是**反向的那一侧**，且只用两个有清晰经济含义的量：

1. `vol20` —— 近 20 日收益率标准差（低波动）。
   经济含义：同样的题材催化，波动越低的票，其后续收益分布越窄，
   算术均值转几何均值时的 `σ²/2` 拖累越小（README 2.5 已证明这是**唯一**
   能让逐笔优势在复利里活下来的路径）。
2. `bias20` —— 距 MA20 的偏离（贴近均线）。
   经济含义：低吸策略买的是「题材已启动、个股尚未拉升」。`bias20` 高 =
   已经拉升过 = 剩余空间小；`bias20` 略低于 0 = 贴着均线的回调位。

两者**都取低值优先**，组内按平均位次排序，取前 `k` 只。

证据（`artifacts/factor_research_multi_multi.json`，组合因子 `calm`）
------------------------------------------------------------------
组内取 1 只 · 几何均值增量（选 − 随机，pp）：

| 持有期 | IS(2024-01~2025-08) | OOS(2025-08~2026-10) | Δσ |
|---|---|---|---|
| 5 日  | +0.311 | +0.176 | −1.9pp |
| 20 日 | +0.768 | +1.069 | −2.0pp |
| 60 日 | +1.329 | +1.660 | −0.5pp |

**六格全正，且随持有期拉长单调增强**（是 OOS 强于 IS，不是反过来）。
σ 在三个持有期上均为负（降波动），不牺牲风险。

对照：同期「当日相对最强」（`rel_pct`，= 朴素龙头身位）在 5 日 OOS 为 **−0.158pp**，
在 20/60 日虽转正但增量只有 calm 的 1/3~1/5 ⇒ **「选最强」确实不是答案**。

为什么**不**用 `lnprice`（低价）与 `lnamt20`（小成交额）
------------------------------------------------------
它们的分桶价差比 calm 更大（60 日 +2.7~3.0pp），但：
- 都是**暴露**而非**能力** —— 换成中证 500 基准就消失；
- `lnamt20` 直接与策略容量冲突（项目已测容量上界 ≈ ¥1,546 万）；
- 60 日持有期下二者让 σ **上升** +1.96~+2.73pp，与「降波动」的目标相反。
⇒ 留在研究侧，不进生产。
"""
from __future__ import annotations

import statistics

VOL_WINDOW = 20        # vol20 的窗口（交易日）
BIAS_WINDOW = 20       # bias20 的均线窗口（交易日）

# 取票方式标识（写进产物，供审计 diff；与 sampling.py 的 "stable_sample" 并列）
SELECTOR_CALM = "calm"
SELECTOR_VOLATILE = "volatile"     # 反向对照：高波动优先（**仅用于诊断，未进生产**）
SELECTOR_PRUNE = "prune"           # 剔除最热尾部 + 保留随机（**仅用于诊断**）
SELECTOR_CHIPS = "chips"           # 筹码结构：上方套牢少 + 现价在成本区下沿
SELECTOR_CONC_TRIM = "conc_trim"   # 筹码集中度**过滤**：先剔除最分散的 X%，再按 small 抽样
SELECTOR_SMALL = "small"           # 成交额/流通盘偏小（挂单口径下 Δret −4.3pp）
SELECTOR_HIGHPOS = "highpos"       # 60 日位置偏高（事件标签下 Δret +0.95pp）
SELECTOR_SMALL_POS = "small_pos"   # small + 60日位置偏高（两个正交因子）
PRUNE_DROP = 0.25                  # prune 模式剔除的尾部比例
SELECTOR_RANDOM = "stable_sample"


def calm_features(closes: list[float]) -> dict:
    """从**升序**收盘价序列算 `vol20` / `bias20`。

    返回 `{}` 表示数据不足（调用方必须按「不可选」处理，不得回退成 0 ——
    `0` 在排序里意味着"最低波动、最贴均线"，正好是最优位，会把缺数据的票推到最前）。

    ★ `vol20` 用**日收益率**（不是 pct_chg 百分点）的标准差，无量纲，
      与 `artifacts/research_selector_alpha.py`（2026-11-02 已清理）里的定义同源
      （那里用 pct_chg 的
      百分点序列，标准差差一个 100 倍常数 —— **组内排序不受常数影响**）。
    """
    n = len(closes)
    if n < max(VOL_WINDOW, BIAS_WINDOW) + 1:
        return {}
    last = closes[-1]
    if last <= 0:
        return {}
    rets = []
    for k in range(n - VOL_WINDOW, n):
        prev, cur = closes[k - 1], closes[k]
        if prev <= 0 or cur <= 0:
            return {}
        rets.append(cur / prev - 1.0)
    ma = sum(closes[-BIAS_WINDOW:]) / BIAS_WINDOW
    if ma <= 0:
        return {}
    return {"vol20": statistics.pstdev(rets), "bias20": last / ma - 1.0}


def _rank_pct(vals: list[float]) -> list[float]:
    """平均秩百分位（0~1，并列取平均秩）。与研究工作同实现。"""
    n = len(vals)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: vals[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg = (i + j) / 2.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return [r / (n - 1) if n > 1 else 0.5 for r in ranks]


def calm_select(cands: list[dict], k: int) -> list[str]:
    """按 `calm` 复合分取前 `k` 只，返回**按分数降序（最优在前）的 code 列表**。

    args:
        cands: `[{"code": str, "vol20": float|None, "bias20": float|None}, ...]`
        k:     取几只（= per_theme）

    ★ 返回**有序**（第 1 个最好）—— 下游 `build_orders` 依赖这个顺序做「每题材留 1 只」，
      若像 `stable_sample` 那样返回升序，等于在这里白选一次。
    ★ 并列必须带 `code` 作 tiebreak —— 否则顺序随输入行序漂移，
      与本项目 `sampling.stable_sample` / `candidate.rank_candidates` 同一纪律。
    ★ 缺特征的票**不参与排序**（放最后），绝不当作 0 处理。
    """
    if k <= 0 or not cands:
        return []
    uniq = {c["code"]: c for c in cands}
    items = [uniq[c] for c in sorted(uniq)]

    ok = [c for c in items
          if isinstance(c.get("vol20"), (int, float))
          and isinstance(c.get("bias20"), (int, float))
          and c["vol20"] == c["vol20"] and c["bias20"] == c["bias20"]]  # 非 NaN
    miss = [c for c in items if c not in ok]

    if not ok:
        # 全部缺特征 ⇒ 退回确定性抽样，不制造"假最优"
        from quant.screen.sampling import stable_sample
        return stable_sample([c["code"] for c in items], k)

    rv = _rank_pct([float(c["vol20"]) for c in ok])
    rb = _rank_pct([float(c["bias20"]) for c in ok])
    # 两个因子都是「低值优先」⇒ 分数 = 1 - 位次，越高越好
    scored = sorted(
        ((0.5 * (1 - rv[i]) + 0.5 * (1 - rb[i]), c["code"]) for i, c in enumerate(ok)),
        key=lambda t: (-t[0], t[1]))
    # ★ 2026-10-21：**池 ≤ k 时也必须按偏好排序**。
    #   此前 `len(items) <= k` 直接 return 按 code 排序的全集 ⇒ 下游
    #   `build_orders(per_theme=1)` 按 `sel_rank=0` 取到的就是 **code 最小的**，
    #   而不是最优的，且**不报错**。实测 20261020 东数西算（3 只全部合格）就是这种情形。
    picked = [code for _s, code in scored]
    for c in miss:                      # 缺特征补在最后（确定性）
        picked.append(c["code"])
    return picked[:k]


def volatile_select(cands: list[dict], k: int) -> list[str]:
    """**诊断用**反向对照：组内 `vol20` **最高**优先。

    存在的唯一目的 = 检验「`calm` 在组合层变差」是否由 ATR 归一化几何造成。
    若本方向显著优于随机，则说明收益来源是「大波动 → 6×ATR 止盈空间大」，
    `calm` 与之结构冲突。
    """
    if k <= 0 or not cands:
        return []
    uniq = {c["code"]: c for c in cands}
    items = [uniq[c] for c in sorted(uniq)]
    ok = [c for c in items
          if isinstance(c.get("vol20"), (int, float)) and c["vol20"] == c["vol20"]]
    if not ok:
        from quant.screen.sampling import stable_sample
        return stable_sample([c["code"] for c in items], k)
    rv = _rank_pct([float(c["vol20"]) for c in ok])
    scored = sorted(((rv[i], c["code"]) for i, c in enumerate(ok)),
                    key=lambda t: (-t[0], t[1]))
    return [code for _s, code in scored][:k]


def prune_select(cands: list[dict], k: int, drop: float = PRUNE_DROP) -> list[str]:
    """**诊断用**：剔除「最热」尾部 `drop` 比例，再在剩余池里确定性抽样。

    动机：`calm`/`volatile` 都是「取极值」，实测在 `tp1_full`（触及 6×ATR 全清）
    几何下**两端都劣于随机**（+41.7% / +38.9% vs 随机 +87.0%）。
    若真正有用的是「避开左尾」而不是「挑右尾」，那么保留随机性 + 只切尾部
    应当既不牺牲分散度、又能抬高均值。
    """
    from quant.screen.sampling import stable_sample
    if k <= 0 or not cands:
        return []
    uniq = {c["code"]: c for c in cands}
    items = [uniq[c] for c in sorted(uniq)]
    if len(items) <= k:
        return [c["code"] for c in items]
    ok = [c for c in items
          if isinstance(c.get("vol20"), (int, float)) and c["vol20"] == c["vol20"]
          and isinstance(c.get("bias20"), (int, float)) and c["bias20"] == c["bias20"]]
    if len(ok) < k + 2:
        return stable_sample([c["code"] for c in items], k)
    rv = _rank_pct([float(c["vol20"]) for c in ok])
    rb = _rank_pct([float(c["bias20"]) for c in ok])
    comp = [0.5 * (rv[i] + rb[i]) for i in range(len(ok))]   # 越大 = 越热
    cutoff = 1.0 - drop
    keep = [ok[i]["code"] for i in range(len(ok)) if comp[i] <= cutoff]
    if len(keep) < k:
        keep = [c["code"] for c in ok]
    return stable_sample(keep, k)


def salted_random(cands: list[dict], k: int, salt: str) -> list[str]:
    """**诊断用**：带盐的确定性抽样 —— 用于测量「随机取票本身的收益离散度」。

    动机：单个 `stable_sample` 抽样只给出**一次**实现。若 20 个不同盐的实现
    收益分布在 40%~130%，那「calm 41.7% vs 随机 87.0%」根本不在可分辨范围内，
    任何"优化/劣化"的判断都不成立。
    """
    import hashlib
    if k <= 0 or not cands:
        return []
    items = sorted({c["code"] for c in cands})
    if len(items) <= k:
        return items
    if salt == "__plain__":
        # 与 `sampling.stable_sample` **逐字等价**的排序键（无盐）。
        # 用途：验证「某一次实现的高收益」是抽样运气，还是缓存/口径污染。
        items.sort(key=lambda c: hashlib.sha1(str(c).encode("utf-8")).hexdigest())
        return sorted(items[:k])
    items.sort(key=lambda c: hashlib.sha1(f"{salt}:{c}".encode("utf-8")).hexdigest())
    return items[:k]


def conc_trim_select(cands: list[dict], k: int, trim: float = 0.10) -> list[str]:
    """先**剔除筹码最分散的 `trim` 比例**，再对剩余做 small 抽样（确定性）。

    ★ 2026-11-05 实测背景：把筹码当**主选股器**（`chips`）是负增量
      （全窗口 +45.50% vs small +81.89%，样本外 −10.81% vs +15.91%）。
      但集中度（`cost85_dev − cost15_dev`，越大越分散）在**全窗口**上胜率单调：
      79.1% → 73.1% → 62.7%（n=201）；**样本外单调性消失**（71.4/78.6/71.4，n=84）。
      ⇒ 折中方案：只当**极端值剔除**（不参与排序、不顶掉量价主信号），
        看能否在"笔数只损失 5~10%"的前提下改善胜率。
    """
    if k <= 0 or not cands:
        return []
    from quant.screen.sampling import stable_sample
    uniq = {c["code"]: c for c in cands}
    items = [uniq[c] for c in sorted(uniq)]
    ok = [c for c in items
          if isinstance(c.get("cost85_dev"), (int, float))
          and isinstance(c.get("cost15_dev"), (int, float))
          and c["cost85_dev"] == c["cost85_dev"]
          and c["cost15_dev"] == c["cost15_dev"]]
    if not ok:
        return stable_sample([c["code"] for c in items], k)
    # 集中度：越大越分散
    ranked = sorted(ok, key=lambda c: (c["cost85_dev"] - c["cost15_dev"], c["code"]))
    cut = int(len(ranked) * min(max(trim, 0.0), 0.5))
    keep = ranked[:len(ranked) - cut] if cut else ranked
    # 未有筹码数据的票无法判断，保留（避免因缺数据误杀）
    ok_codes = {c["code"] for c in ok}
    pool = [c for c in items
            if c["code"] in {x["code"] for x in keep} or c["code"] not in ok_codes]
    # ★ 关键：剔除后仍走**原 small 逻辑**（成交额/流通盘由小到大），
    #   不能换成 stable_sample —— 那等于把选择器整个换掉（实测会把 +81.89% 打到 +7%）。
    return small_select(pool, k)


def chips_select(cands: list[dict], k: int) -> list[str]:
    """按**筹码结构**取前 `k` 只（Tushare `cyq_perf`，2026-10-20 首次接入）。

    两个量（均为「相对现价的偏离」，越大越该买）：
      · `cost85_dev` = cost_85pct / close − 1 —— **上方套牢盘的位置**。
        值大 ⇒ 85% 成本位靠近或高于现价 ⇒ 上方抛压薄、拉升阻力小。
      · `cost15_dev` = cost_15pct / close − 1 —— 现价相对**下方 15% 成本位**的位置。
        值大 ⇒ 现价离最便宜的那批筹码远 ⇒ 不是"刚起来"的位置，但也不在最底部。

    组内 Spearman IC（60 日，6,829 组）：`cost85_dev` +0.031（t=5.55）、
    `cost15_dev` +0.045（t=7.88）—— **弱但显著，且方向与「低吸」逻辑一致**。
    """
    if k <= 0 or not cands:
        return []
    uniq = {c["code"]: c for c in cands}
    items = [uniq[c] for c in sorted(uniq)]
    ok = [c for c in items
          if isinstance(c.get("cost85_dev"), (int, float))
          and isinstance(c.get("cost15_dev"), (int, float))
          and c["cost85_dev"] == c["cost85_dev"]
          and c["cost15_dev"] == c["cost15_dev"]]
    if not ok:
        from quant.screen.sampling import stable_sample
        return stable_sample([c["code"] for c in items], k)
    r85 = _rank_pct([float(c["cost85_dev"]) for c in ok])
    r15 = _rank_pct([float(c["cost15_dev"]) for c in ok])
    scored = sorted(
        ((0.5 * r85[i] + 0.5 * r15[i], c["code"]) for i, c in enumerate(ok)),
        key=lambda t: (-t[0], t[1]))
    return [code for _s, code in scored][:k]


def small_select(cands: list[dict], k: int) -> list[str]:
    """按**成交额/流通盘由小到大**取前 `k` 只（2026-10-20 事件标签研究）。

    为什么它之前没被发现：同一个 `lnamt20` 在 `fwd_ret`（T+1 开盘+固定持有）口径下
    Δret 只有 −0.30pp，而在**与实际下单一致的挂单口径**下是 **−4.28pp**
    （低桶 +3.28% vs 高桶 −1.00%）。这说明「换标签」比「加因子」重要。

    ⚠️ 已知代价（必须连同结论一起报）：
      · 低流动性 ⇒ **策略容量进一步下降**（项目原测容量 ≈ ¥1,546 万，选更小的票会更低）；
      · `la_check` 已要求成交额 ≥2 亿，本因子只在这条门槛**内部**再分档，
        所以选的是「2~5 亿」而非仙股。
    """
    if k <= 0 or not cands:
        return []
    uniq = {c["code"]: c for c in cands}
    items = [uniq[c] for c in sorted(uniq)]
    ok = [c for c in items
          if isinstance(c.get("lnamt20"), (int, float))
          and c["lnamt20"] == c["lnamt20"]]
    if not ok:
        from quant.screen.sampling import stable_sample
        return stable_sample([c["code"] for c in items], k)
    ra = _rank_pct([float(c["lnamt20"]) for c in ok])
    rc = _rank_pct([float(c["lncirc"]) if isinstance(c.get("lncirc"), (int, float))
                    else 0.5 for c in ok])
    # 两个都是「越小越好」⇒ 分数 = 1 − 平均秩
    scored = sorted(((0.5 * (1 - ra[i]) + 0.5 * (1 - rc[i]), c["code"])
                     for i, c in enumerate(ok)), key=lambda t: (-t[0], t[1]))
    return [code for _s, code in scored][:k]


def highpos_select(cands: list[dict], k: int) -> list[str]:
    """按 `pos60`（在 60 日高低区间中的位置）**由高到低**取前 `k` 只。

    ★ 方向与直觉相反、也与旧标签相反：
      · `fwd_ret` 口径：pos60 是**负向**（追高差）——这是「低吸=买弱势」的常识；
      · **事件标签**（挂单成交 × 反弹至止盈）：pos60 低桶 +0.91%、高桶 **+1.86%**，**正向**。
    解释：挂单口径赚的是「回踩后反弹」。接近高点的强势票，回踩买区通常是「强势中的回调」，
    反弹概率高于「下跌趋势中的反弹」。这是**标签换了才看得见**的符号反转。
    """
    if k <= 0 or not cands:
        return []
    uniq = {c["code"]: c for c in cands}
    items = [uniq[c] for c in sorted(uniq)]
    ok = [c for c in items
          if isinstance(c.get("pos60"), (int, float)) and c["pos60"] == c["pos60"]]
    if not ok:
        from quant.screen.sampling import stable_sample
        return stable_sample([c["code"] for c in items], k)
    rv = _rank_pct([float(c["pos60"]) for c in ok])
    return [code for _s, code in sorted(((rv[i], c["code"]) for i, c in enumerate(ok)),
                                        key=lambda t: (-t[0], t[1]))][:k]


def small_pos_select(cands: list[dict], k: int,
                     w_small: float = 0.6) -> list[str]:
    """`small`（0.6）+ `pos60`（0.4）复合。两个因子在事件标签下都显著且**正交**：
    一个关于「多大/多流动」，一个关于「在多高的位置」。"""
    if k <= 0 or not cands:
        return []
    uniq = {c["code"]: c for c in cands}
    items = [uniq[c] for c in sorted(uniq)]
    ok = [c for c in items
          if isinstance(c.get("lnamt20"), (int, float))
          and isinstance(c.get("pos60"), (int, float))
          and c["lnamt20"] == c["lnamt20"] and c["pos60"] == c["pos60"]]
    if not ok:
        from quant.screen.sampling import stable_sample
        return stable_sample([c["code"] for c in items], k)
    ra = _rank_pct([float(c["lnamt20"]) for c in ok])
    rc = _rank_pct([float(c.get("lncirc")) if isinstance(c.get("lncirc"), (int, float))
                    else 0.5 for c in ok])
    rp = _rank_pct([float(c["pos60"]) for c in ok])
    scored = sorted(
        ((w_small * (1 - 0.5 * (ra[i] + rc[i])) + (1 - w_small) * rp[i], c["code"])
         for i, c in enumerate(ok)), key=lambda t: (-t[0], t[1]))
    return [code for _s, code in scored][:k]


def select(cands: list[dict], k: int, mode: str = SELECTOR_CALM) -> list[str]:
    """统一入口。`mode="stable_sample"` 时回退到确定性抽样（对照/回滚用）。"""
    if mode == SELECTOR_RANDOM:
        from quant.screen.sampling import stable_sample
        return stable_sample([c["code"] for c in cands], k)
    if mode == SELECTOR_VOLATILE:
        return volatile_select(cands, k)
    if mode == SELECTOR_PRUNE:
        return prune_select(cands, k)
    if str(mode).startswith("conc_trim"):
        # 支持 "conc_trim"（默认 10%）与 "conc_trim:0.05"
        _r = str(mode).split(":", 1)[1] if ":" in str(mode) else "0.10"
        try:
            _trim = float(_r)
        except ValueError:
            _trim = 0.10
        return conc_trim_select(cands, k, _trim)
    if mode == SELECTOR_CHIPS:
        return chips_select(cands, k)
    if mode == SELECTOR_SMALL:
        return small_select(cands, k)
    if mode == SELECTOR_HIGHPOS:
        return highpos_select(cands, k)
    if mode == SELECTOR_SMALL_POS:
        return small_pos_select(cands, k)
    if mode.startswith("salt:"):
        return salted_random(cands, k, mode.split(":", 1)[1])
    return calm_select(cands, k)
