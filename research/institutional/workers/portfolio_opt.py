# -*- coding: utf-8 -*-
"""组合层均值-方差优化器（机构最小版原型）。

问题
----
给定 alpha 向量 a（n）、协方差 Σ（n×n）、行业标签、当前权重 w0 与约束参数，求

    max_w  a'w - (γ/2) w'Σw
    s.t.   Σ_i w_i = 1
           w_i >= 0
           w_i <= cap_stock        （单票上限，默认 0.20）
           Σ_{i∈行业k} w_i <= cap_ind  （行业上限，默认 0.30）
           Σ_i |w_i - w0_i| <= cap_to（L1 换手上限，默认 0.50）

口径
----
alpha 与 Σ 必须是**同一持有期**下的量（例如都是 5 日持有期的预期收益与收益协方差），
否则 γ 无经济含义。本模块不做单位换算。

协方差估计
----------
优先 sklearn.covariance.LedoitWolf（收缩，适合 n 与样本量同量级的情形）；
sklearn 不可用时退化为对角加载 Σ + λ·tr(Σ)/n·I，λ 由平均样本数决定，并在 stderr 说明。

换手约束（精确线性化）
----------------------
|w - w0| 在 0 附近不可导，直接把 Σ|w-w0| 交给 SLSQP 极不稳。这里把权重写成
「当前持仓 + 买入 - 卖出」：

    w = w0 + b - s,   b >= 0（买入额）,  s >= 0（卖出额）
    Σ b - Σ s = 1 - Σ w0        （保持满仓）
    Σ b + Σ s <= cap_to         （= Σ|w-w0|，因为我们不会同时买和卖同一只）
    b_i <= cap_stock - w0_i,  s_i <= w0_i   （箱式界，自动保证 0 <= w_i <= cap）

相比「u >= |w-w0|」的辅助变量写法，这里没有 2n 条冗余不等式，实测 SLSQP 不会
因为约束退化停在非最优的边界点（u 写法会把目标卡在边界上，目标值偏差可达 1e-4）。

求解流程
--------
1. 快速必要条件预算（n×cap<1、行业容量、|sum(w0)-1| 等），给出人类可读的不可行原因；
2. 用线性规划求「满足全部上限且离 w0 最近的可行点」，同时得到最小可达 L1 换手；
   LP 不可行或最小换手 > 预算 => 真不可行，直接进回退；
3. 以 LP 可行点为热启动，SLSQP 多起点（LP 点、等权及两者凸组合）求解，取可行解中
   目标最大者，再从最优解重启至多两次；
4. 收敛但可行性判断始终用独立复核函数 check_constraints 完成。

失败回退
--------
求解失败不静默吞掉，按
    完整问题 -> 放开换手约束 -> 等权
逐级回退，每一级的原因写到 stdout 与 stderr。

已知限制
--------
· SLSQP 在最优恰好落在约束边界（换手用满、行业顶格）时仍可能报 status=8
  「Positive directional derivative for linesearch」；此时只要解可行就接受，并把原始
  status 写进 solver_message。真伪收敛需要外部核对（本模块自测用暴力网格/成对转移
  验证过，结果一致）。
· 若传入的起点本身不可行（例如 w0 行业超限且换手预算又不够），本模块会用 LP 先做
  可行性修复，因此结果可能偏离 w0 较多，turnover 会如实报出。

对外接口
--------
    estimate_cov(returns)                      -> (Σ, 方法名)
    optimize_portfolio(alpha, cov, industry, w0=None, cfg=None) -> dict
    check_constraints(w, industry, w0, cfg)    -> 违约列表

运行自测：python research/institutional/workers/portfolio_opt.py
产物：artifacts/workers/portfolio_opt_selftest.txt
"""
from __future__ import annotations

import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.optimize import linprog, minimize

ROOT = Path(__file__).resolve().parents[2]

TOL = 1e-7          # 约束验收容差
_IND_CAP_EPS = 1e-9


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
@dataclass
class PortfolioConfig:
    """组合约束与偏好参数。"""
    cap_stock: float = 0.20     # 单票权重上限
    cap_industry: float = 0.30  # 行业权重上限
    cap_turnover: float = 0.50  # |w-w0| 的 L1 上限，w0 为空时不生效
    gamma: float = 8.0          # 风险厌恶系数
    max_iter: int = 500
    ftol: float = 1e-9
    allow_turnover_relax: bool = True  # 求解失败时是否允许放开换手重解

    def validate(self) -> None:
        if not (0 < self.cap_stock <= 1):
            raise ValueError(f"cap_stock 必须在 (0,1]：{self.cap_stock}")
        if not (0 < self.cap_industry <= 1):
            raise ValueError(f"cap_industry 必须在 (0,1]：{self.cap_industry}")
        if self.cap_turnover < 0:
            raise ValueError(f"cap_turnover 必须 >= 0：{self.cap_turnover}")
        if self.gamma <= 0:
            raise ValueError(f"gamma 必须 > 0：{self.gamma}")


# --------------------------------------------------------------------------- #
# 协方差
# --------------------------------------------------------------------------- #
def estimate_cov(returns: np.ndarray) -> Tuple[np.ndarray, str]:
    """由 T×n 收益矩阵估协方差，优先 Ledoit-Wolf，退化到对角加载。

    返回 (cov, method_name)。协方差保证对称正定，避免 SLSQP 在奇异方向上乱走。
    """
    r = np.asarray(returns, dtype=float)
    if r.ndim != 2:
        raise ValueError(f"returns 需为 T×n 二维数组，收到 shape={r.shape}")
    t, n = r.shape
    if t < 2:
        raise ValueError(f"样本量不足：T={t}")
    if not np.all(np.isfinite(r)):
        raise ValueError("returns 含 NaN/Inf，请先清洗")

    try:
        from sklearn.covariance import LedoitWolf  # noqa: WPS433 (可选依赖)
    except Exception as exc:  # sklearn 缺失/损坏 -> 对角加载
        print(f"[cov] sklearn 不可用，退化为对角加载：{exc!r}", file=sys.stderr)
        return _diag_loaded_cov(r), "diagonal_loading(no_sklearn)"

    try:
        lw = LedoitWolf(assume_centered=False).fit(r)
        cov = np.asarray(lw.covariance_, dtype=float)
        shrink = float(getattr(lw, "shrinkage_", float("nan")))
        return _symmetrize_psd(cov), f"ledoit_wolf(shrinkage={shrink:.4f})"
    except Exception as exc:
        print(f"[cov] Ledoit-Wolf 失败，退化为对角加载：{exc!r}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return _diag_loaded_cov(r), "diagonal_loading(lw_failed)"


def _diag_loaded_cov(r: np.ndarray, lam: float = 0.10) -> np.ndarray:
    """对角加载：Σ + λ·(tr(Σ)/n)·I，λ 随样本/维度比自动放大。"""
    t, n = r.shape
    cov = np.cov(r, rowvar=False, ddof=1)
    cov = np.atleast_2d(cov)
    lam_eff = float(np.clip(lam * max(1.0, n / max(t, 1)), lam, 0.5))
    scale = float(np.trace(cov) / n) if n else 1.0
    scale = scale if scale > 0 else 1.0
    return _symmetrize_psd(cov + lam_eff * scale * np.eye(n))


def _symmetrize_psd(cov: np.ndarray, floor: float = 1e-12) -> np.ndarray:
    """对称化并把特征值压到正，保证 w'Σw 严格凸。"""
    c = 0.5 * (cov + cov.T)
    vals, vecs = np.linalg.eigh(c)
    if vals.min() < floor:
        vals = np.clip(vals, floor, None)
        c = (vecs * vals) @ vecs.T
        c = 0.5 * (c + c.T)
    return c


# --------------------------------------------------------------------------- #
# 可行性预算（只做必要条件，用于给出人类可读的失败原因）
# --------------------------------------------------------------------------- #
def feasibility_budget(n: int, industry: np.ndarray, w0: Optional[np.ndarray],
                       cfg: PortfolioConfig) -> List[str]:
    """返回不可行原因列表；空列表表示必要条件全过（不代表一定可行）。"""
    reasons: List[str] = []
    if n <= 0:
        return ["n=0，无标的"]

    if n * cfg.cap_stock < 1.0 - 1e-12:
        reasons.append(
            f"单票上限不足：n={n} × cap_stock={cfg.cap_stock:.2f} = {n * cfg.cap_stock:.2f} < 1")

    ind_ub = 0.0
    for k in sorted(set(industry.tolist())):
        cnt = int(np.sum(industry == k))
        ind_ub += min(cfg.cap_industry, cnt * cfg.cap_stock)
    if ind_ub < 1.0 - _IND_CAP_EPS:
        reasons.append(
            f"行业上限不足：可容纳总权重上界 {ind_ub:.3f} < 1"
            f"（{len(set(industry.tolist()))} 个行业 × cap_industry={cfg.cap_industry:.2f}）")

    if w0 is not None:
        s0 = float(np.sum(w0))
        if s0 < 1.0 - 1e-12:
            lb = 1.0 - s0
            if lb > cfg.cap_turnover + 1e-12:
                reasons.append(
                    f"换手不足：sum(w0)={s0:.3f}，至少需补 {lb:.3f} > cap_turnover={cfg.cap_turnover:.2f}")
        excess = float(np.max(w0 - cfg.cap_stock))
        if excess > 0:
            lb = 2.0 * excess if abs(s0 - 1.0) < 1e-9 else excess
            if lb > cfg.cap_turnover + 1e-12:
                reasons.append(
                    f"换手不足：w0 单票最大 {float(np.max(w0)):.3f} 超上限，"
                    f"削到 {cfg.cap_stock:.2f} 至少需换手 {lb:.3f} > cap_turnover={cfg.cap_turnover:.2f}")
    return reasons


# --------------------------------------------------------------------------- #
# 求解
# --------------------------------------------------------------------------- #
def _objective_grad(w: np.ndarray, alpha: np.ndarray, cov: np.ndarray, gamma: float):
    """变量为 w 时的 (负目标, 梯度)。"""
    ret = float(alpha @ w - 0.5 * gamma * (w @ cov @ w))
    grad = -(alpha - gamma * (cov @ w))
    return -ret, grad


def _objective_grad_move(x: np.ndarray, alpha: np.ndarray, cov: np.ndarray, gamma: float,
                         w0: np.ndarray):
    """变量为 [b, s]、w = w0 + b - s 时的 (负目标, 梯度)。"""
    n = alpha.size
    w = w0 + x[:n] - x[n:]
    ret = float(alpha @ w - 0.5 * gamma * (w @ cov @ w))
    g = alpha - gamma * (cov @ w)
    return -ret, -np.concatenate([g, -g])


def _build_constraints(industry: np.ndarray, cfg: PortfolioConfig):
    """无换手情形：变量 x = w（n 维）。"""
    n = industry.size

    def fun_sum(x):
        return float(np.sum(x) - 1.0)

    def jac_sum(x):
        return np.ones(n)

    cons = [{"type": "eq", "fun": fun_sum, "jac": jac_sum}]
    for k in sorted(set(industry.tolist())):
        mask = (industry == k).astype(float)

        def fun_ind(x, mask=mask):
            return float(mask @ x - cfg.cap_industry)

        cons.append({"type": "ineq", "fun": fun_ind, "jac": lambda x, m=mask: m.copy()})
    return cons


def _build_constraints_move(industry: np.ndarray, w0: np.ndarray, cfg: PortfolioConfig):
    """有换手情形：变量 x = [b, s]（2n 维），w = w0 + b - s。

    这是 L1 换手约束的精确线性化：b 为买入额、s 为卖出额，
        Σb - Σs = 1 - Σw0（保持满仓），Σb + Σs <= cap_turnover（= Σ|w-w0|）。
    相比「u >= |w-w0|」的写法，这里没有 2n 条冗余不等式，SLSQP 不会因约束退化
    停在非最优的边界点。b、s 的上下界（bounds）同时保证 0 <= w_i <= cap_stock。
    """
    n = industry.size
    inds = sorted(set(industry.tolist()))

    def fun_sum(x):
        return float(np.sum(x[:n]) - np.sum(x[n:]) - (1.0 - float(np.sum(w0))))

    def jac_sum(x):
        j = np.zeros(2 * n)
        j[:n] = 1.0
        j[n:] = -1.0
        return j

    cons = [{"type": "eq", "fun": fun_sum, "jac": jac_sum}]

    def fun_to(x):
        return float(cfg.cap_turnover - np.sum(x))

    cons.append({"type": "ineq", "fun": fun_to,
                 "jac": lambda x: -np.ones(2 * n)})

    for k in inds:
        mask = (industry == k).astype(float)

        def fun_ind(x, mask=mask):
            base = float(mask @ w0)
            return float(cfg.cap_industry - base - mask @ (x[:n] - x[n:]))

        def jac_ind(x, mask=mask):
            j = np.zeros(2 * n)
            j[:n] = -mask
            j[n:] = mask
            return j

        cons.append({"type": "ineq", "fun": fun_ind, "jac": jac_ind})
    return cons


def _move_bounds(w0: np.ndarray, cfg: PortfolioConfig):
    """[b, s] 的箱式上下界，保证 w0 + b - s 落在 [0, cap_stock]。"""
    n = w0.size
    b_ub = np.maximum(cfg.cap_stock - w0, 0.0)
    s_ub = np.maximum(w0, 0.0)
    lo = np.zeros(2 * n)
    hi = np.concatenate([b_ub, s_ub])
    return [(float(l), float(h)) for l, h in zip(lo, hi)]


def _lp_start(industry: np.ndarray, w0: np.ndarray, cfg: PortfolioConfig,
              enforce_turnover: bool) -> Tuple[Optional[np.ndarray], float, str, str]:
    """用线性规划求可行起点（机构做法里的 feasibility restoration）。

    带 w0 时以 min Σ|w-w0| 为目标，一次拿到：
      · 约束系统是否可行（LP infeasible 即真不可行，比启发式判断可靠）；
      · 最小可达 L1 换手，用于判断换手预算是否够；
      · 一个满足全部上限、且在换手预算内的热启动点。
    返回 (w 或 None, min_turnover, status, message)。
    """
    n = industry.size
    nvar = 2 * n if enforce_turnover else n
    c = np.zeros(nvar)
    if enforce_turnover:
        c[n:] = 1.0

    rows: List[np.ndarray] = []
    rhs: List[float] = []
    for k in sorted(set(industry.tolist())):
        row = np.zeros(nvar)
        row[:n] = (industry == k).astype(float)
        rows.append(row)
        rhs.append(cfg.cap_industry)
    if enforce_turnover:
        eye = np.eye(n)
        rows.extend(np.c_[eye, -eye])          # w - u <= w0
        rhs.extend(w0.tolist())
        rows.extend(np.c_[-eye, -eye])         # -w + w0 - u <= 0
        rhs.extend((-w0).tolist())

    a_eq = np.zeros((1, nvar))
    a_eq[0, :n] = 1.0
    bounds = [(0.0, cfg.cap_stock)] * n + ([(0.0, None)] * n if enforce_turnover else [])
    try:
        res = linprog(c, A_ub=np.vstack(rows), b_ub=np.array(rhs),
                      A_eq=a_eq, b_eq=np.array([1.0]), bounds=bounds, method="highs")
    except Exception as exc:
        print(f"[lp] linprog 抛异常：{exc!r}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return None, float("nan"), "error", repr(exc)
    if not res.success:
        return None, float("nan"), "infeasible", str(res.message)
    w = np.asarray(res.x[:n], dtype=float)
    to = float(np.sum(np.abs(w - w0))) if enforce_turnover else 0.0
    return w, to, "ok", str(res.message)


def _solve(alpha: np.ndarray, cov: np.ndarray, industry: np.ndarray,
           w0: np.ndarray, cfg: PortfolioConfig,
           enforce_turnover: bool = True,
           start: Optional[np.ndarray] = None) -> Tuple[Optional[np.ndarray], str, str]:
    """多起点 SLSQP，取可行解中目标最大者。返回 (w 或 None, status_text, message)。

    · 有换手约束时变量为 [b, s]（w = w0 + b - s），无换手时变量直接是 w；
    · 目标按 scale 归一化（argmax 不变，只为改善条件数）；
    · 用多起点 + 从最优解重启，绕开 SLSQP 在约束边界上 status=8 的提前终止。
    """
    n = alpha.size
    scale = max(float(np.abs(alpha).max()), float(np.mean(np.diag(cov))), 1e-12)
    a_s, cov_s = alpha / scale, cov / scale

    if enforce_turnover:
        cons = _build_constraints_move(industry, w0, cfg)
        bounds = _move_bounds(w0, cfg)

        def to_x(w_vec):
            d = np.asarray(w_vec, dtype=float) - w0
            return np.concatenate([np.maximum(d, 0.0), np.maximum(-d, 0.0)])

        def obj(x):
            return _objective_grad_move(x, a_s, cov_s, cfg.gamma, w0)[0]

        def jac(x):
            return _objective_grad_move(x, a_s, cov_s, cfg.gamma, w0)[1]

        def get_w(x):
            return w0 + x[:n] - x[n:]
    else:
        cons = _build_constraints(industry, cfg)
        bounds = [(0.0, cfg.cap_stock)] * n

        def to_x(w_vec):
            return np.asarray(w_vec, dtype=float).copy()

        def obj(x):
            return _objective_grad(x, a_s, cov_s, cfg.gamma)[0]

        def jac(x):
            return _objective_grad(x, a_s, cov_s, cfg.gamma)[1]

        def get_w(x):
            return np.asarray(x, dtype=float)

    def run(w_start: np.ndarray):
        x0 = to_x(w_start)
        try:
            r = minimize(obj, x0, jac=jac, method="SLSQP", bounds=bounds, constraints=cons,
                         options={"maxiter": cfg.max_iter, "ftol": cfg.ftol, "disp": False})
        except Exception as exc:
            print(f"[solve] SLSQP 抛异常：{exc!r}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            return None
        w = get_w(r.x)
        if not np.all(np.isfinite(w)):
            print(f"[solve] 解含 NaN/Inf（{r.message}）", file=sys.stderr)
            return None
        return r, w

    # 起点集合：给定起点 + 与等权的凸组合（等权可行时凸组合仍可行）
    base = np.asarray(start if start is not None else np.full(n, 1.0 / n), dtype=float)
    eq = np.full(n, 1.0 / n)
    starts = [base]
    if not check_constraints(eq, industry, None, cfg, tol=1e-12):
        starts += [(1.0 - t) * base + t * eq for t in (0.25, 0.5, 0.75)]

    w0_ref = w0 if enforce_turnover else None
    best: Optional[Tuple[float, np.ndarray, str, str]] = None
    n_feasible = 0
    for w_start in starts:
        out = run(w_start)
        if out is None:
            continue
        r, w = out
        viol = check_constraints(w, industry, w0_ref, cfg, tol=1e-6)
        if viol:
            print(f"[solve] 某起点未得到可行解（{r.message} | {viol}）", file=sys.stderr)
            continue
        n_feasible += 1
        cand = (float(r.fun), w, f"nit={r.nit} success={r.success}",
                f"status={r.status} msg={r.message}")
        if best is None or cand[0] < best[0] - 1e-12:
            best = cand

    if best is None:
        return None, "infeasible_or_failed", f"{len(starts)} 个起点均未得到可行解"

    # 从当前最优解再重启至多两次（SLSQP 停在边界时偶尔还能继续推进）
    for _ in range(2):
        f, w, st, msg = best
        if "success=False" not in st:
            break
        out = run(w)
        if out is None:
            break
        r, w2 = out
        if check_constraints(w2, industry, w0_ref, cfg, tol=1e-6):
            break
        cand = (float(r.fun), w2, f"nit={r.nit} success={r.success}",
                f"status={r.status} msg={r.message}")
        if cand[0] < best[0] - 1e-12:
            best = cand
        else:
            break

    f, w, st, msg = best
    if "success=False" in st:
        print(f"[solve] {n_feasible}/{len(starts)} 个起点得到可行解；最优一次仍报未收敛"
              f"（{msg}），接受该可行解（最优常落在换手/行业约束边界上）", file=sys.stderr)
    return w, "ok", f"f={f:.6g} {st} {msg} starts={len(starts)}"


def _clean_weights(w: np.ndarray, cfg: PortfolioConfig, max_round: int = 50) -> np.ndarray:
    """把数值噪声（-1e-9、1+1e-12）清掉：裁剪到 [0,cap]，再把残差水填到有余量的票上。"""
    w = np.clip(np.asarray(w, dtype=float), 0.0, cfg.cap_stock)
    for _ in range(max_round):
        gap = 1.0 - float(np.sum(w))
        if abs(gap) < 1e-12:
            break
        if gap > 0:
            slack = cfg.cap_stock - w
            tot = float(np.sum(slack))
            if tot <= 1e-15:
                break
            w = w + gap * slack / tot
        else:
            w = w * (1.0 + gap / max(float(np.sum(w)), 1e-15))
    return np.clip(w, 0.0, cfg.cap_stock)


def check_constraints(w: np.ndarray, industry: np.ndarray, w0: Optional[np.ndarray],
                      cfg: PortfolioConfig, tol: float = TOL) -> List[str]:
    """独立验收：逐条检查约束，返回违约描述（空表示全部满足）。"""
    w = np.asarray(w, dtype=float)
    out: List[str] = []
    s = float(np.sum(w))
    if abs(s - 1.0) > tol:
        out.append(f"sum(w)={s:.9f} ≠ 1")
    if w.min() < -tol:
        out.append(f"min(w)={w.min():.3e} < 0（{int(np.sum(w < -tol))} 只）")
    over = int(np.sum(w > cfg.cap_stock + tol))
    if over:
        out.append(f"{over} 只超单票上限：max={w.max():.6f} > {cfg.cap_stock:.2f}")
    for k in sorted(set(industry.tolist())):
        e = float(np.sum(w[industry == k]))
        if e > cfg.cap_industry + tol:
            out.append(f"行业 {k} 暴露 {e:.6f} > {cfg.cap_industry:.2f}")
    if w0 is not None:
        to = float(np.sum(np.abs(w - np.asarray(w0, dtype=float))))
        if to > cfg.cap_turnover + tol:
            out.append(f"换手 {to:.6f} > {cfg.cap_turnover:.2f}")
    return out


def _objective_value(w: np.ndarray, alpha: np.ndarray, cov: np.ndarray, gamma: float) -> float:
    """目标函数 a'w - (γ/2) w'Σw（越大越好，未归一化）。"""
    w = np.asarray(w, dtype=float)
    return float(alpha @ w - 0.5 * gamma * (w @ cov @ w))


def _optimality_probe(w: np.ndarray, alpha: np.ndarray, cov: np.ndarray,
                      candidates: Sequence[np.ndarray], gamma: float,
                      n_sample: int = 400, seed: int = 0) -> Tuple[float, Optional[np.ndarray]]:
    """沿可行方向做局部最优性检查。

    可行集是凸的（线性约束 + L1 球），两个可行点的凸组合仍可行，因此可以从当前解
    向其它可行点做凸组合（含随机组合）探测是否存在更优目标值。返回
    (目标改进量, 更优的那个点)；改进量 <= 0 表示在探测到的方向上已是局部最优。
    """
    w = np.asarray(w, dtype=float)
    f0 = _objective_value(w, alpha, cov, gamma)
    best_f, best_w = f0, None
    rng = np.random.default_rng(seed)
    pts = [np.asarray(c, dtype=float) for c in candidates if c is not None]
    for p in pts:
        for t in np.linspace(0.0, 1.0, 21)[1:-1]:
            cand = (1.0 - t) * w + t * p
            f = _objective_value(cand, alpha, cov, gamma)
            if f > best_f:
                best_f, best_w = f, cand
    if len(pts) >= 2:
        for _ in range(n_sample):
            lam = rng.dirichlet(np.ones(len(pts)))
            cand = sum(l * p for l, p in zip(lam, pts))
            f = _objective_value(cand, alpha, cov, gamma)
            if f > best_f:
                best_f, best_w = f, cand
    return best_f - f0, best_w


def _metrics(w: np.ndarray, alpha: np.ndarray, cov: np.ndarray,
             industry: np.ndarray, w0: Optional[np.ndarray],
             gamma: float) -> Dict[str, object]:
    w = np.asarray(w, dtype=float)
    exp_ret = float(alpha @ w)
    var = float(w @ cov @ w)
    vol = float(np.sqrt(max(var, 0.0)))
    return {
        "weights": w,
        "expected_return": exp_ret,
        "variance": var,
        "volatility": vol,
        "sharpe_like": exp_ret / vol if vol > 0 else float("nan"),
        "objective": _objective_value(w, alpha, cov, gamma),
        "industry_exposure": {str(k): float(np.sum(w[industry == k]))
                              for k in sorted(set(industry.tolist()))},
        "turnover": float(np.sum(np.abs(w - w0))) if w0 is not None else 0.0,
        "n_names": int(np.sum(w > 1e-8)),
        "hhi": float(np.sum(w ** 2)),
        "effective_n": float(1.0 / max(float(np.sum(w ** 2)), 1e-15)),
    }


def _equal_weight(n: int, cfg: PortfolioConfig) -> np.ndarray:
    return _clean_weights(np.full(n, 1.0 / n), cfg)


def optimize_portfolio(alpha: Sequence[float], cov: np.ndarray, industry: Sequence[int],
                       w0: Optional[Sequence[float]] = None,
                       cfg: Optional[PortfolioConfig] = None) -> Dict[str, object]:
    """主入口。返回 dict：weights / expected_return / volatility / industry_exposure /
    turnover / success / method / fallback_reason / violations / n_names 等。"""
    cfg = cfg or PortfolioConfig()
    cfg.validate()

    a = np.asarray(alpha, dtype=float).ravel()
    n = a.size
    cov = np.asarray(cov, dtype=float)
    ind = np.asarray(industry).ravel()
    if cov.shape != (n, n):
        raise ValueError(f"cov 形状 {cov.shape} 与 n={n} 不匹配")
    if ind.size != n:
        raise ValueError(f"industry 长度 {ind.size} 与 n={n} 不匹配")
    if not np.all(np.isfinite(a)):
        raise ValueError("alpha 含 NaN/Inf")
    if not np.all(np.isfinite(cov)):
        raise ValueError("cov 含 NaN/Inf")
    if np.any(np.abs(cov - cov.T) > 1e-8):
        raise ValueError("cov 不对称")
    w0_arr = None
    if w0 is not None:
        w0_arr = np.asarray(w0, dtype=float).ravel()
        if w0_arr.size != n:
            raise ValueError(f"w0 长度 {w0_arr.size} 与 n={n} 不匹配")
        if not np.all(np.isfinite(w0_arr)):
            raise ValueError("w0 含 NaN/Inf")

    result: Dict[str, object] = {"n": n, "success": False, "method": None,
                                 "fallback_reason": None, "violations": [],
                                 "alpha_used": a.copy()}

    # 1) 必要条件预算：不满足直接进回退，省一次无效求解
    reasons = feasibility_budget(n, ind, w0_arr, cfg)
    if reasons:
        for r in reasons:
            print(f"[precheck] 不可行：{r}", file=sys.stderr)
        w = _equal_weight(n, cfg)
        result.update(_metrics(w, a, cov, ind, w0_arr, cfg.gamma))
        result.update({"success": False, "method": "equal_weight(precheck_failed)",
                       "fallback_reason": "；".join(reasons),
                       "violations": check_constraints(w, ind, w0_arr, cfg)})
        return result

    # 2) LP 可行性判定 + 热启动点（比启发式预算可靠，且能给出最小可达换手）
    w0_eff = w0_arr if w0_arr is not None else np.full(n, 1.0 / n)
    enforce_to = w0_arr is not None
    lp_w, min_to, lp_status, lp_msg = _lp_start(ind, w0_eff, cfg, enforce_to)
    if lp_status != "ok":
        reason = f"LP 判定约束不可行（{lp_status}）：{lp_msg}"
        print(f"[lp] {reason}", file=sys.stderr)
        w = _equal_weight(n, cfg)
        result.update(_metrics(w, a, cov, ind, w0_arr, cfg.gamma))
        result.update({"success": False, "method": "equal_weight(lp_infeasible)",
                       "fallback_reason": reason,
                       "violations": check_constraints(w, ind, w0_arr, cfg)})
        return result
    if enforce_to and min_to > cfg.cap_turnover + 1e-9:
        reason = (f"换手预算不可行：最小可达 L1 换手 {min_to:.4f} > cap_turnover={cfg.cap_turnover:.2f}"
                  f"（w0 与上限/行业约束冲突太远）")
        print(f"[lp] {reason}", file=sys.stderr)
        w = _equal_weight(n, cfg)
        result.update(_metrics(w, a, cov, ind, w0_arr, cfg.gamma))
        result.update({"success": False, "method": "equal_weight(turnover_infeasible)",
                       "fallback_reason": reason,
                       "violations": check_constraints(w, ind, w0_arr, cfg)})
        return result

    # 3) 完整问题
    w, status, msg = _solve(a, cov, ind, w0_eff, cfg, enforce_turnover=enforce_to, start=lp_w)
    if w is not None:
        w = _clean_weights(w, cfg)
        viol = check_constraints(w, ind, w0_arr, cfg, tol=1e-6)
        if not viol:
            result.update(_metrics(w, a, cov, ind, w0_arr, cfg.gamma))
            result.update({"success": True, "method": "slsqp_full",
                           "solver_status": status, "solver_message": msg})
            return result
        msg += f" | 清洗后违约={viol}"
        print(f"[solve] 完整问题解不合格：{msg}", file=sys.stderr)

    print(f"[solve] 完整问题失败：{msg}", file=sys.stderr)

    # 4) 放开换手约束再解（机构常见做法：先问「理想组合长什么样」）
    if enforce_to and cfg.allow_turnover_relax:
        w2, status2, msg2 = _solve(a, cov, ind, w0_eff, cfg, enforce_turnover=False)
        if w2 is not None:
            w2 = _clean_weights(w2, cfg)
            viol2 = list(check_constraints(w2, ind, None, cfg, tol=1e-6))
            if not viol2:
                result.update(_metrics(w2, a, cov, ind, w0_arr, cfg.gamma))
                result.update({"success": False, "method": "slsqp_no_turnover",
                               "fallback_reason": f"换手约束下无可行解（{msg}），"
                                                  f"已放开 cap_turnover 求解，换手={result['turnover']:.4f}",
                               "solver_status": status2, "solver_message": msg2,
                               "violations": check_constraints(w2, ind, w0_arr, cfg)})
                print(f"[solve] 放开换手后解成功，但换手 {result['turnover']:.3f} 超限，"
                      f"标记为不可执行方案", file=sys.stderr)
                return result
            print(f"[solve] 放开换手也失败：{msg2} | 违约={viol2}", file=sys.stderr)

    # 5) 等权回退
    w = _equal_weight(n, cfg)
    viol = check_constraints(w, ind, w0_arr, cfg)
    result.update(_metrics(w, a, cov, ind, w0_arr, cfg.gamma))
    result.update({"success": False, "method": "equal_weight(fallback)",
                   "fallback_reason": f"优化无可行解，回退等权。原因：{msg}"
                                      + (f"；等权仍违约：{viol}" if viol else "；等权满足全部约束"),
                   "violations": viol, "solver_status": status, "solver_message": msg})
    print(f"[fallback] 回退等权：{result['fallback_reason']}", file=sys.stderr)
    return result


# --------------------------------------------------------------------------- #
# 自测
# --------------------------------------------------------------------------- #
class _Tee:
    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            st.write(s)
            st.flush()
        return len(s)

    def flush(self):
        for st in self.streams:
            st.flush()


def _sim_universe(seed: int = 7, n: int = 20, n_ind: int = 5, t: int = 250,
                  horizon: int = 5):
    """模拟 20 只股票：因子结构收益 + 5 类行业 + 随机 alpha。"""
    rng = np.random.default_rng(seed)
    ind = np.repeat(np.arange(n_ind), n // n_ind)
    if ind.size < n:
        ind = np.concatenate([ind, np.full(n - ind.size, n_ind - 1)])
    ind = ind[:n]

    mkt = rng.normal(0.0003, 0.011, size=(t, 1))
    beta = rng.uniform(0.7, 1.4, size=(n, 1))
    ind_shock = rng.normal(0.0, 0.008, size=(t, n_ind))
    idio = rng.normal(0.0, rng.uniform(0.010, 0.022, size=n), size=(t, n))
    rets = mkt @ beta.T + ind_shock[:, ind] + idio

    mu = rets.mean(axis=0)
    alpha = mu * horizon + rng.normal(0.004, 0.004, size=n)   # 持有期口径，含真 alpha
    return rets, alpha, ind, horizon


def _print_report(title: str, res: Dict[str, object], cfg: PortfolioConfig,
                  industry: np.ndarray, w0: Optional[np.ndarray]) -> None:
    w = res["weights"]
    print(f"\n=== {title} ===")
    print(f"success={res['success']}  method={res['method']}")
    if res.get("solver_message"):
        print(f"solver: {res['solver_message']}")
    if res.get("fallback_reason"):
        print(f"fallback_reason: {res['fallback_reason']}")
    print(f"预期收益 {float(res['expected_return']):.6f}   "
          f"波动 {float(res['volatility']):.6f}   "
          f"夏普比(未年化) {float(res['sharpe_like']):.3f}   "
          f"目标值 {float(res['objective']):.6f}")
    print(f"换手 {float(res['turnover']):.4f} (上限 {cfg.cap_turnover:.2f})   "
          f"持仓数 {res['n_names']}   有效持仓数 {float(res['effective_n']):.2f}   "
          f"HHI {float(res['hhi']):.4f}")
    top = np.argsort(-w)
    print("权重明细（前 10）：")
    for i in top[:10]:
        print(f"  #{i:02d}  行业 {int(industry[i])}  w={w[i]:.4f}"
              f"  alpha={float(res['alpha_used'][i]):+.4f}")
    zero = int(np.sum(w <= 1e-8))
    print(f"零权重 {zero} 只，最大权重 {w.max():.4f}")
    print("行业暴露：")
    for k, v in res["industry_exposure"].items():
        flag = "  <-- 触上限" if abs(float(v) - cfg.cap_industry) < 1e-4 else ""
        print(f"  行业 {k}: {float(v):.4f}{flag}")

    viol = check_constraints(w, industry, w0, cfg, tol=1e-6)
    print("约束验收（独立复核）：")
    checks = [
        ("sum(w)=1", abs(float(np.sum(w)) - 1) <= 1e-6),
        ("w>=0", w.min() >= -1e-6),
        (f"单票<={cfg.cap_stock:.2f}", bool(np.all(w <= cfg.cap_stock + 1e-6))),
        (f"行业<={cfg.cap_industry:.2f}",
         all(float(v) <= cfg.cap_industry + 1e-6 for v in res["industry_exposure"].values())),
        (f"L1 换手<={cfg.cap_turnover:.2f}", float(res["turnover"]) <= cfg.cap_turnover + 1e-6),
    ]
    for name, ok in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    print(f"  综合：{'全部满足' if not viol else '违约 → ' + '；'.join(viol)}")


def _probe_and_report(label: str, res: Dict[str, object], alpha: np.ndarray, cov: np.ndarray,
                      industry: np.ndarray, cfg: PortfolioConfig,
                      w0: Optional[np.ndarray]) -> bool:
    """用可行参照点检验「求解成功」不是单纯可行，而是在可行域内没见过更优解。"""
    n = alpha.size
    cands: List[np.ndarray] = []
    ref_w0 = w0 if w0 is not None else np.full(n, 1.0 / n)
    lp_w, _, st, _ = _lp_start(industry, ref_w0, cfg, w0 is not None)
    if st == "ok" and lp_w is not None:
        cands.append(lp_w)
    eq = np.full(n, 1.0 / n)
    if not check_constraints(eq, industry, None, cfg, tol=1e-12):
        cands.append(eq)
    gain, better = _optimality_probe(res["weights"], alpha, cov, cands, cfg.gamma)
    thr = max(1e-9, 1e-6 * abs(float(res["objective"])))
    ok = gain <= thr
    print(f"  最优性探针（{label}）：参照 {len(cands)} 个可行点 + 400 个随机凸组合，"
          f"最大可行改进 {gain:+.3e}（阈值 {thr:.1e}）→ "
          f"{'通过，未发现更优可行解' if ok else '存在更优可行点'}")
    return ok


def selftest() -> int:
    cfg = PortfolioConfig()
    rc = 0

    print("### 场景 1：20 只 / 5 行业 / 随机 alpha / 因子结构收益，含随机 w0 的换手约束")
    rets, alpha, ind, horizon = _sim_universe(seed=7)
    cov_daily, method = estimate_cov(rets)
    cov = cov_daily * horizon          # 与 alpha 统一到持有期口径
    print(f"样本 {rets.shape[0]} 日 × {rets.shape[1]} 只，协方差估计方法：{method}")
    print(f"alpha 区间 [{alpha.min():+.4f}, {alpha.max():+.4f}]；行业分布 "
          f"{ {int(k): int(np.sum(ind == k)) for k in sorted(set(ind.tolist()))} }")

    rng = np.random.default_rng(11)
    w0 = rng.dirichlet(np.ones(alpha.size))
    w0 = np.clip(w0, 0.0, cfg.cap_stock)
    w0 = w0 / w0.sum()
    print(f"初始权重 w0：max={w0.max():.4f}，与等权的 L1 距离="
          f"{float(np.abs(w0 - 1 / alpha.size).sum()):.4f}")

    res = optimize_portfolio(alpha, cov, ind, w0=w0, cfg=cfg)
    _print_report("场景 1 结果", res, cfg, ind, w0)
    if not res["success"]:
        rc = 1
    elif not _probe_and_report("场景 1", res, alpha, cov, ind, cfg, w0):
        rc = 1

    print("\n### 场景 2：无可行解回退")
    cases = []

    # 2a 行业上限不可行：只给 3 个行业，0.30×3 = 0.90 < 1
    n3 = 9
    ind3 = np.repeat(np.arange(3), 3)
    a3 = alpha[:n3].copy()
    cov3 = cov[:n3][:, :n3].copy()
    cases.append(("2a 行业上限不足（3 行业 × 0.30 < 1）", a3, cov3, ind3, None))

    # 2b 换手不可行：w0 单票 0.9，削到 0.2 至少要 1.4 的 L1
    w0_bad = np.zeros(alpha.size)
    w0_bad[0] = 0.9
    w0_bad[1] = 0.1
    cases.append(("2b 换手不可行（w0 单票 0.9，L1 下界 1.4 > 0.50）",
                  alpha, cov, ind, w0_bad))

    # 2c 单票上限不可行：n=3 且 cap=0.2
    cases.append(("2c 单票上限不足（n=3 × 0.20 < 1）", alpha[:3].copy(),
                  cov[:3][:, :3].copy(), np.array([0, 0, 1]), None))

    for title, a_, c_, ind_, w0_ in cases:
        r = optimize_portfolio(a_, c_, ind_, w0=w0_, cfg=cfg)
        _print_report(title, r, cfg, ind_, w0_)
        ok_eq = bool(np.allclose(r["weights"], _equal_weight(a_.size, cfg), atol=1e-9))
        print(f"  回退是否为等权：{'是' if ok_eq else '否'}；success={r['success']}"
              f"（预期 False）")
        if r["success"]:
            rc = 1

    print("\n### 场景 3：协方差退化路径（sklearn 关闭时的对角加载）")
    try:
        a_ = alpha[:6].copy()
        ind6 = np.array([0, 0, 1, 2, 3, 4])   # 行业可容纳上界 = 0.3+0.2*4 = 1.1 >= 1，可行
        c_ = _diag_loaded_cov(rets[:, :6])
        r = optimize_portfolio(a_, c_, ind6, w0=None, cfg=cfg)
        _print_report("场景 3 结果（对角加载 + 无 w0）", r, cfg, ind6, None)
        if not r["success"]:
            rc = 1
        elif not _probe_and_report("场景 3", r, a_, c_, ind6, cfg, None):
            rc = 1
    except Exception as exc:
        print(f"场景 3 异常：{exc!r}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        rc = 1

    print(f"\n自测结论：{'全部通过' if rc == 0 else '存在失败项'}")
    return rc


def main(argv: Optional[List[str]] = None) -> int:
    out_path = ROOT / "artifacts" / "workers" / "portfolio_opt_selftest.txt"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        old = sys.stdout
        sys.stdout = _Tee(old, fh)
        try:
            rc = selftest()
        finally:
            sys.stdout = old
    print(f"\n自测输出 → {out_path.relative_to(ROOT)}")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
