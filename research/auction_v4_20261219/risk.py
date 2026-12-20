"""事后配平决策与在线可知的风险预算分开计算。严禁把配平系数用于下单。"""

from __future__ import annotations
import numpy as np

from .config import HERE, filehash, STARTS, write, DIRECT, CUT
from .resilience import scenarios, quick
from .balance import MAIN, weighted
from .exposure import use, scale
from .guarded import History

PIN = "b7e043197c286f26f93c52fa99de9872a3f68d678509b7129968713ef633309f"
METRICS = ("mean", "vol", "es", "dd")


def returns(frame):
    return frame.nav / frame.nav.shift(fill_value=1.0) - 1.0


def loss(x):
    q = np.quantile(x, 0.05)
    return -np.mean(x[x <= q])


def diagnostics(frame):
    x = returns(frame).to_numpy()
    assert x.min() > -1.0
    return dict(
        mean=use(frame).mean(),
        vol=x.std(ddof=1) * np.sqrt(242),
        es=loss(x),
        dd=frame.drawdown.max(),
        downside=np.sqrt(np.mean(np.minimum(x, 0.0) ** 2) * 242),
        worst=-np.min(x),
        gain=frame.nav.iloc[-1] - 1,
    )


def response(frame):
    """每笔买入占用现金，交易期间不调整数量，基于该笔开始时的净值计算乘数响应。"""
    old = frame.nav.shift(fill_value=1.0)
    ref = old.where(frame.bought == 1).ffill().fillna(1.0)
    pnl = (frame.nav - old).to_numpy() / ref.to_numpy()
    profit = (old / ref - 1).to_numpy()

    def calc(k):
        r = k * pnl / (1.0 + k * profit)
        nav = np.cumprod(1.0 + r)
        peak = np.maximum.accumulate(np.maximum(nav, 1.0))
        return dict(
            vol=r.std(ddof=1) * np.sqrt(242),
            dd=(1 - nav / peak).max(),
            es=loss(r),
            gain=nav[-1] - 1,
        )

    result = calc(1.0)
    ref = diagnostics(frame)
    for key in result:
        np.testing.assert_allclose(result[key], ref[key], atol=1e-10, rtol=1e-10)
    return calc


def equalize(a, original, constant, rule, s, mode, target, kind):
    calc = response(original)
    low, high = 0.0, 2.0 / constant.max()
    if kind == "mean":
        k = target[kind] / use(original).mean()
        if k > high + 1.0e-12:
            return None
    else:
        if calc(high)[kind] < target[kind] - 1.0e-10:
            return None
        # 对每个标量单独求解，再完整回放校验。没有把标量经过仓位取整。
        for _ in range(42):
            mid = (low + high) * 0.5
            if calc(mid)[kind] < target[kind]:
                low = mid
            else:
                high = mid
        k = (low + high) * 0.5
    new = weighted(a, constant * min(k, 2.0 / constant.max())).frame(s, rule, mode)
    values = diagnostics(new)
    np.testing.assert_array_equal(new.bought, original.bought)
    np.testing.assert_allclose(
        [values["gain"], values[kind]],
        [calc(k)["gain"], target[kind]],
        rtol=1e-8,
        atol=1e-9,
    )
    return dict(scale=k, **values)


def realized(x, days, down=False):
    if down:
        return np.sqrt(x.clip(upper=0).pow(2).rolling(days).mean())
    return x.rolling(days).std()


def adaptive(
    a,
    s,
    mode,
    bundle,
    *,
    tags=("D20half", "D20", "active", "balance", "both_half", "mature"),
):
    """在 T 日收盘查看两个独立影子账户截至 T 的风险，只作用于 T+1 的新增委托。"""
    base = bundle["v4"][0].frame(s, bundle["v4"][1], mode)
    bx = returns(base)
    ref = diagnostics(base)
    rows = []
    for tag in tags:
        b, r, w = bundle[tag]
        shadow = b.frame(s, r, mode)
        sx = returns(shadow)
        choices = {
            "fixed95": np.full(len(a.days), 0.95),
            "fixed90": np.full(len(a.days), 0.9),
            "unchanged": np.ones(len(a.days)),
        }
        for days in (120, 240, 480):
            for down in (True, False):
                left = realized(bx, days, down)
                right = realized(sx, days, down)
                ok = (left > 1.0e-8) & (right > 1.0e-8)
                factor = (left / right).where(ok, 1.0).clip(0.5, 1.0)
                controls = factor.reindex(a.days, fill_value=1.0).to_numpy()
                assert ((controls >= 0.5) & (controls <= 1.0)).all()
                # 在每个信号日独立用截至当日的数组核查窗口。未到观察长度时为 1。
                for j in np.flatnonzero(shadow.order.to_numpy()):
                    if j < days - 1:
                        assert factor.iloc[j] == 1.0
                    else:

                        def spread(x):
                            raw = x.iloc[j + 1 - days : j + 1].to_numpy()
                            return (
                                np.sqrt(np.mean(np.minimum(0.0, raw) ** 2))
                                if down
                                else np.std(raw, ddof=1)
                            )

                        u, v = spread(bx), spread(sx)
                        ideal = np.clip(u / v, 0.5, 1.0) if min(u, v) > 1e-8 else 1.0
                        assert abs(ideal - factor.iloc[j]) < 1e-8
                choices[("down" if down else "vol") + str(days)] = controls
        for name, control in choices.items():
            candidate = weighted(a, scale(control * w)).frame(s, r, mode)
            np.testing.assert_array_equal(candidate.sold, shadow.sold)
            out = quick(candidate.to_numpy())
            d = diagnostics(candidate)
            rows.append(
                dict(
                    start=s,
                    tag=tag,
                    mode=mode,
                    rule=name,
                    **d,
                    win=out["win"],
                    relative=(1 + d["gain"]) / (1 + ref["gain"]) - 1,
                    higher_dd=d["dd"] - ref["dd"],
                    times=(candidate.fraction < shadow.fraction - 1.0e-10).sum(),
                )
            )
    return rows


def evaluate():
    assert filehash(HERE / "RISK_PLAN.md") == PIN
    comparison, online, snapshots = [], [], []
    for early in (False, True):
        a = History(early)
        bundle = scenarios(a)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            for mode in (
                ("matched", "direct", "miss", "late")
                if s in (MAIN, DIRECT, CUT)
                else ("matched",)
            ):
                base = bundle["v4"][0].frame(s, bundle["v4"][1], mode)
                baseline = diagnostics(base)
                online += adaptive(a, s, mode, bundle)
                for tag, (b, r, w) in bundle.items():
                    f = b.frame(s, r, mode)
                    target = diagnostics(f)
                    snapshots.append(dict(start=s, mode=mode, tag=tag, **target))
                    if tag == "v4":
                        continue
                    for kind in METRICS:
                        for adjust in ("v4", "candidate"):
                            if adjust == "v4":
                                ref = target
                                result = equalize(
                                    a,
                                    base,
                                    bundle["v4"][2],
                                    bundle["v4"][1],
                                    s,
                                    mode,
                                    ref,
                                    kind,
                                )
                            else:
                                ref = baseline
                                result = equalize(a, f, w, r, s, mode, ref, kind)
                            record = dict(
                                start=s,
                                tag=tag,
                                mode=mode,
                                adjust=adjust,
                                metric=kind,
                                target=ref[kind],
                            )
                            if result is not None:
                                ratio = (result["gain"] + 1) / (ref["gain"] + 1)
                                edge = (1 / ratio if adjust == "v4" else ratio) - 1
                                record.update(**result, edge=edge, available=True)
                            else:
                                record["available"] = False
                            comparison.append(record)
    write("risk_original", snapshots)
    write("risk_controls", online)
    v = write("risk_matching", comparison)
    print(
        v[v.start.eq(MAIN) & v["mode"].eq("matched") & v.adjust.eq("v4")]
        .pivot(index="tag", columns="metric", values="edge")
        .round(4)
        .to_string()
    )


if __name__ == "__main__":
    evaluate()
