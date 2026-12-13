# -*- coding: utf-8 -*-
"""旧模型的超额排序。P01 统一使用 engine.v7_rank。

2026-11-29 最终生产模型为 winmax LGBM h1：18 个 v5 生产兼容特征，预测 T+1 开盘→T+2
开盘（持有 1 日）相对上证超额；训练脚本 `research/selection_lab/final_winmax_validation.py`。
过滤：预测分>0、上证涨幅>0.5%、市场宽度>55%。
备份：`excess_ridge_prod.before_winmax_20261129.joblib`（h2 Ridge）等。
特征全部来自 T 日及以前；T+1 开盘可交易性由执行层处理。

失败降级：模型不存在、字段缺失或预测异常时返回 None，由调用方回退 c_all3；
绝不把缺失特征填成看似有效的模型预测。
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL_PATH = ROOT / "data" / "models" / "excess_ridge_prod.joblib"
_CACHE = None


def _load():
    global _CACHE
    if _CACHE is None:
        import joblib
        _CACHE = joblib.load(MODEL_PATH)
    return _CACHE


_FLOW_CACHE = None
_ROE_CACHE = {}


def _flow_panel():
    """资金流面板 {day: {code: {lg, elg, sm}}}（与训练端同一份 data/alt/flow_*.pkl）。

    文件缺失返回 None —— 调用方把 lg/lg_days 填 NaN（模型管线用训练折中位数填补），
    绝不把"没有资金流"伪装成 0。
    """
    global _FLOW_CACHE
    if _FLOW_CACHE is not None:
        return _FLOW_CACHE or None
    import pickle
    import re
    cands = []
    for p in (ROOT / "data" / "alt").glob("flow_*.pkl"):
        m = re.fullmatch(r"flow_(\d{8})-(\d{8})\.pkl", p.name)
        if m:
            cands.append((m.group(2), m.group(1), p))
    if not cands:
        print("[ridge] 缺资金流面板，lg/lg_days 走 NaN", file=sys.stderr)
        _FLOW_CACHE = {}
        return None
    latest_end = max(c[0] for c in cands)
    path = min((c for c in cands if c[0] == latest_end), key=lambda c: c[1])[2]
    _FLOW_CACHE = pickle.loads(path.read_bytes())
    return _FLOW_CACHE


def _flow_vals(panel: dict, as_of: str, code: str) -> tuple[float, float]:
    """(lg, lg_days)：当日大单净流入占比 + 连续净流入天数（自 as_of 往前，与训练同口径）。"""
    if not panel:
        return float("nan"), float("nan")
    days = sorted(panel)
    prev = [d for d in days if d <= as_of]
    if not prev:
        return float("nan"), float("nan")
    cur = (panel.get(prev[-1]) or {}).get(code) or {}
    lg = cur.get("lg")
    lg = float(lg) if lg is not None else float("nan")
    if lg != lg:
        return float("nan"), float("nan")
    cnt = 0
    for d in reversed(prev[-6:]):
        v = ((panel.get(d) or {}).get(code) or {}).get("lg")
        if v is not None and float(v) > 0:
            cnt += 1
        else:
            break
    return lg, float(cnt)


def _roe_map(as_of: str) -> dict:
    """PIT ROE（当日已公告的最新年报/季报）→ {code: roe}。失败返回空 dict。"""
    hit = _ROE_CACHE.get(as_of)
    if hit is not None:
        return hit
    try:
        from quant.screen.pit_fund import PitFund
        snap = PitFund().snapshot(as_of)
        out = {c: float(v["roe"]) for c, v in snap.items()
               if v.get("roe") is not None}
    except Exception as e:  # noqa: BLE001
        print(f"[ridge] ROE 快照不可用：{type(e).__name__}", file=sys.stderr)
        out = {}
    _ROE_CACHE[as_of] = out
    return out


def _pct_rank(vals: list[float]) -> list[float]:
    n = len(vals)
    order = sorted(range(n), key=lambda i: vals[i])
    out = [0.0] * n
    for pos, i in enumerate(order):
        out[i] = pos / (n - 1) if n > 1 else 0.5
    return out


def _c3_rank(rows: list[dict]) -> dict[str, float] | None:
    """c_all3 分位作为模型特征；同分按代码，与生产规则排序一致。

    ★ 训练端 `c3_rank` 用的是 **20 日均额**（`excess_model.py` 的 `lnamt`），
      这里曾误用当日 `amount_yi`，造成 train/serve 漂移（2026-11-07 审计）。
      成交额整体缩放不改变秩，但「当日额」与「20 日均额」的秩不同，必须同源。
    """
    def cm(r):
        return r.get("cand_metrics") or {}
    for r in rows:
        if cm(r).get("amount20_yi") is None:
            print("[ridge] 缺 amount20_yi（c3_rank 同源校验），整日回退 c_all3", file=sys.stderr)
            return None
    fs = [
        [abs(float(cm(r).get("dist_ma20_pct") or 99.0)) for r in rows],
        [-float(cm(r)["amount20_yi"]) for r in rows],
        [-float(cm(r).get("vol_ratio") or 0) for r in rows],
    ]
    rks = [_pct_rank(f) for f in fs]
    score = [sum(rk[i] for rk in rks) / 3 for i in range(len(rows))]
    order = sorted(range(len(rows)), key=lambda i: (score[i], str(rows[i].get("ts_code"))))
    return {rows[i]["ts_code"]: pos / max(len(rows) - 1, 1) for pos, i in enumerate(order)}


def sort_rows(rows: list[dict], pick: dict, env_info: dict) -> list[dict] | None:
    """返回按预测超额降序的新列表；任一必要字段缺失则返回 None。"""
    if not rows:
        return []
    if not MODEL_PATH.exists():
        print("[ridge] 模型不存在，回退 c_all3", file=sys.stderr)
        return None
    try:
        bundle = _load()
        model, features = bundle["model"], bundle["features"]
        ranks = _c3_rank(rows)
        if ranks is None:
            return None
        env = env_info or {}
        idx_pct = float(env.get("pct_chg") or 0)
        regime = str(env.get("regime") or "")
        themes = (pick.get("result") or pick).get("themes") or {}
        # ★ 2026-11-26：sel3 特征（lg / lg_days / roe）——只在模型确实需要时才加载面板。
        need_flow = any(f in features for f in ("lg", "lg_days"))
        need_roe = "roe" in features
        as_of = str(pick.get("as_of") or env.get("as_of") or "")
        flow_panel = _flow_panel() if need_flow else None
        roe_map = _roe_map(as_of) if (need_roe and as_of) else {}
        def _num(v):
            try:
                x = float(v)
                return x if math.isfinite(x) else float("nan")
            except (TypeError, ValueError):
                return float("nan")
        X = []
        for r in rows:
            cm = r.get("cand_metrics") or {}
            code = r["ts_code"]
            a20 = cm.get("amount20_yi")
            if a20 is None:
                print(f"[ridge] {code} 缺 amount20_yi，整日回退 c_all3", file=sys.stderr)
                return None
            dist = float(cm.get("dist_ma20_pct") or 0)
            circ_yi = cm.get("circ_mv_yi")
            if circ_yi is None:
                print(f"[ridge] {code} 缺 circ_mv_yi，整日回退 c_all3", file=sys.stderr)
                return None
            theme_blk = themes.get(r.get("theme")) or {}
            heat = float(((theme_blk.get("metrics") or {}).get("limit_count")) or 0)
            vals = {
                "dist20": dist, "ma20_abs": abs(dist),
                "lnamt": math.log(float(a20) * 1e5 + 1.0),
                "vr": float(cm.get("vol_ratio") or 0),
                "pct": float(cm.get("pct_chg") or 0), "heat": heat,
                "turnover": float(cm.get("turnover") or 0),
                # 训练用 ln(circ_mv)，circ_mv 单位是万元；生产字段是亿元，必须 ×1e4。
                "lncirc": math.log(max(float(circ_yi) * 1e4, 1.0)),
                "atr_pct": float(r.get("atr_pct") or 0),
                "idx_pct": idx_pct,
                "regime_up": float(regime == "up"), "regime_down": float(regime == "down"),
                "c3_rank": ranks[code],
                "mom3": _num(cm.get("mom3")), "ret5": _num(cm.get("ret5")),
                "close_pos": _num(cm.get("close_pos")), "gap": _num(cm.get("gap")),
                "rel_pct": _num(cm.get("rel_pct")),
            }
            if need_flow:
                _lg, _lgd = _flow_vals(flow_panel, as_of, code)
                vals["lg"] = _lg
                vals["lg_days"] = _lgd
            if need_roe:
                _r = roe_map.get(code)
                vals["roe"] = float(_r) if _r is not None else float("nan")
            X.append([vals[f] for f in features])
        scores = model.predict(X)
        flt = bundle.get("filter") or {}
        if flt:
            idx_pct = float(env.get("pct_chg") or -999.0)
            bd = env.get("breadth")
            score_min = float(flt.get("score_min") or 0.0)
            if (idx_pct < float(flt.get("idx_min") or 0.0)
                    or bd is None or float(bd) < float(flt.get("breadth_min") or 0.0)
                    or (len(scores) and float(max(scores)) <= score_min)):
                print(f"[ridge] 市场过滤未通过（idx {idx_pct:+.2f}% / breadth {bd}）⇒ 今日不出单",
                      file=sys.stderr)
                return []
        out = []
        for r, score in zip(rows, scores):
            nr = dict(r)
            nr["excess_score"] = round(float(score) * 100, 3)
            out.append(nr)
        out.sort(key=lambda r: (-r["excess_score"], str(r.get("ts_code"))))
        print(f"[ridge] 模型训练至 {bundle.get('trained_through')}，"
              f"样本 {bundle.get('n_samples')}；本日 {len(out)} 只完成超额排序", file=sys.stderr)
        return out
    except Exception as e:  # noqa: BLE001
        print(f"[ridge] 评分失败（{type(e).__name__}: {str(e)[:100]}），回退 c_all3", file=sys.stderr)
        return None


def model_meta() -> dict:
    if not MODEL_PATH.exists():
        return {}
    try:
        b = _load()
        return {"trained_through": b.get("trained_through"), "n_samples": b.get("n_samples"),
                "label": b.get("label"), "feature_spec": b.get("feature_spec")}
    except Exception:
        return {}
