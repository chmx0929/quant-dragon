# -*- coding: utf-8 -*-
"""生产端 Ridge 超额排序：每日候选按「预测 T+3 相对上证超额」降序。

模型由 `scripts/excess_model.py --feature-set prod --save-model ...` 训练。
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
            }
            X.append([vals[f] for f in features])
        scores = model.predict(X)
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
