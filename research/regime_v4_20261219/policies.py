"""候选生成单独接收收盘特征。所有切换指标采用信号日及以前的滚动窗口。"""

from __future__ import annotations
import numpy as np
from .inputs import NAMES
from .engine import SID, CAP, HOLD, TRAIL, PROFIT, NORMAL, LOW, WINDOW, EXIT, VETO, STOP


def core(
    x,
    route=None,
    ag=None,
    bg=None,
    ai=0,
    bi=1,
    ma=5.0,
    cap_a=-50,
    cap_b=0,
    hold_a=6,
    hold_b=4,
    trail_a=0,
    trail_b=3,
):
    m = x.frame
    if route is None:
        route = m.above20.to_numpy() >= 0.5
    if ag is None:
        ag = (m.score.to_numpy() >= 70) & (m["count"].to_numpy() >= 80)
    if bg is None:
        bg = (m.advance.to_numpy() > 0.50) & (m.market_vol.to_numpy() > 1.10)
    plan = np.zeros((len(m), 11), float)
    s = np.where(route, np.where(ag, x.ids[:, ai], 0), -np.where(bg, x.ids[:, bi], 0))
    ma5 = x.features[abs(s), 12]
    veto = (
        (s > 0) & ~(np.isfinite(ma5) & (ma5 >= ma))
        if ma > 0
        else np.zeros(len(m), bool)
    )
    plan[:, VETO] = veto
    plan[:, SID] = np.where(veto, 0, s)
    plan[:, CAP] = np.where(route, cap_a, cap_b)
    plan[:, HOLD] = np.where(route, hold_a, hold_b)
    plan[:, TRAIL] = np.where(route, trail_a, trail_b)
    plan[:, NORMAL] = 0.5
    plan[:, LOW] = 0.25
    plan[:, WINDOW] = 12
    return plan


def market_states(m):
    """返回指标数组及预设相邻阈值。滚动观察日以 T 结束，历史基准明确排除 T。"""
    result = {}
    cuts = {}

    def add(name, values, thresholds):
        a = np.asarray(values, dtype=np.float64)
        a[~np.isfinite(a)] = np.nan
        result[name] = a
        cuts[name] = tuple(thresholds)

    def ma(v, n):
        return v if n == 1 else v.rolling(n, min_periods=n).mean()

    def prior(v, n):
        return ma(v, n).shift(1).replace(0, np.nan)

    def rank(v, n):
        return v.rolling(n, min_periods=n).rank(pct=True)

    idx = m.sse
    lu = m["count"]
    vol = m.amount.where(m.amount > 0)
    each = m.per_amount
    add("index", idx, (2700, 2800, 2900, 3000, 3100, 3200, 3300, 3400, 3500, 3600))
    add("idx1", m.sse_1, (-1, -0.5, 0, 0.5, 1))
    for n in (5, 10, 20, 60, 120, 240):
        scale = 1 if n <= 10 else 2 if n <= 20 else 5
        add(
            f"idx_dev{n}",
            100 * (idx / prior(idx, n) - 1),
            (-2 * scale, -scale, 0, scale, 2 * scale),
        )
        add(
            f"idx_ret{n}",
            100 * (idx / idx.shift(n) - 1),
            (-2 * scale, -scale, 0, scale, 2 * scale),
        )
        add(
            f"idx_from_high{n}",
            100 * (idx / idx.rolling(n).max() - 1),
            (-4 * scale, -2 * scale, -scale, -0.5 * scale),
        )
        if n >= 20:
            add(f"idx_pct{n}", rank(idx, n), (0.25, 0.4, 0.5, 0.6, 0.75))
    for n in (5, 20, 60):
        add(f"idx_vol{n}", m.sse_1.rolling(n).std(), (0.6, 0.8, 1, 1.2, 1.5))
    add("idx_cross", ma(idx, 5) / ma(idx, 20), (0.98, 0.99, 1, 1.01, 1.02))
    add(
        "idx_volratio",
        m.sse_1.rolling(5).std() / m.sse_1.rolling(60).std(),
        (0.6, 0.8, 1.0, 1.2, 1.4),
    )
    for n in (1, 3, 5, 10, 20):
        add(f"hot{n}", ma(lu, n), (30, 40, 50, 60, 70, 80, 90, 100, 120))
        add(f"board{n}", ma(m.board, n), (4, 5, 6, 7, 8, 10, 12, 14))
        add(
            f"lu_share{n}",
            100 * ma(m.up_share, n),
            (0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3),
        )
        add(f"score{n}", ma(m.score, n), (35, 40, 45, 50, 55, 60, 65, 70, 75))
        add(f"lock{n}", ma(m.lock_ratio, n), (0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85))
        add(f"brok{n}", ma(m.broken, n), (10, 15, 20, 25, 30, 35, 40))
        add(f"wide{n}", ma(m.above20, n), (0.25, 0.35, 0.45, 0.5, 0.55, 0.65, 0.75))
        add(f"adv{n}", ma(m.advance, n), (0.3, 0.4, 0.45, 0.5, 0.55, 0.6, 0.7))
        add(f"short{n}", ma(m.breadth5, n), (0.25, 0.35, 0.45, 0.5, 0.55, 0.65, 0.75))
        add(f"win{n}", 100 * ma(m.strong_share, n), (1, 2, 3, 4, 5, 6))
        add(f"loss{n}", 100 * ma(m.drop_share, n), (0.5, 1, 2, 3, 4, 5))
        add(f"vol10_{n}", ma(m.market_vol, n), (0.85, 0.9, 0.95, 1, 1.05, 1.1, 1.15))
    for name, xs in (
        ("breadth", m.above20),
        ("score", m.score),
        ("lock", m.lock_ratio),
    ):
        for n in (1, 3, 5, 10, 20):
            add(
                f"chg_{name}{n}",
                (xs - xs.shift(n)) / (100 if name == "score" else 1),
                (-0.2, -0.1, 0, 0.1, 0.2),
            )
    for name, xs in (("amt", vol), ("unit", each), ("lim", lu), ("high", m.board)):
        for a, b in (
            (1, 20),
            (1, 60),
            (3, 20),
            (5, 20),
            (5, 60),
            (10, 60),
            (20, 60),
            (20, 120),
            (20, 240),
        ):
            # 分子为最近 a 日，分母为截止 T−1 的 b 日均值。两窗口可以重叠。
            add(
                f"{name}_ratio{a}_{b}",
                ma(xs, a) / prior(xs, b),
                (0.7, 0.8, 0.9, 0.95, 1.0, 1.05, 1.1, 1.2, 1.3, 1.5),
            )
        for a, b in ((1, 60), (5, 120), (20, 240)):
            add(
                f"{name}_pct{a}_{b}",
                rank(ma(xs, a), b),
                (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9),
            )
    return result, cuts


def sector(key):
    if key.startswith(("idx", "index")):
        return "index"
    if key.startswith(("vol", "amt", "unit")):
        return "amount"
    if key.startswith(("board", "high", "hot", "lim", "lu_")):
        return "leaders"
    if key.startswith(("score", "brok", "chg_score", "lock", "chg_lock")):
        return "sentiment"
    return "breadth"


class Book:
    """可读规则配置和收盘计划之间的唯一转换器。没有权力读取执行价格。"""

    def __init__(self, x):
        self.m = x.frame
        self.x = x
        self.values, self.levels = market_states(x.frame)
        self.base = core(x)
        self.bull = self.m.above20.to_numpy() >= 0.5
        self.gateA = (self.m.score.to_numpy() >= 70) & (
            self.m["count"].to_numpy() >= 80
        )
        self.gateB = (self.m.market_vol.to_numpy() > 1.1) & (
            self.m.advance.to_numpy() > 0.5
        )
        self.gated = np.where(self.bull, self.gateA, self.gateB)
        self.n = len(x.days)
        self.candidates = {}
        for i, name in enumerate(NAMES):
            candidate = core(
                x, ai=i if i % 2 == 0 else 0, bi=i if i % 2 else 1, ma=5 if i < 8 else 0
            )
            self.candidates[name] = candidate

    def cond(self, s):
        if not s:
            return np.ones(self.n, bool)
        if isinstance(s, dict):
            a = np.stack([self.cond(v) for v in s["states"]])
            return a.sum(axis=0) >= s["need"]
        key, cut, op = s
        v = self.values[key]
        return v >= cut if op == 1 else v < cut

    def pool(self, spec):
        if not spec:
            return self.base
        if "route" in spec:
            key, cut = spec["route"]
            v = self.values[key]
            route = np.where(np.isfinite(v), v >= cut, self.bull)
        else:
            route = self.bull
        if "A" in spec:
            sm, score, hot = spec["A"]
            gateA = (self.values[f"score{sm}"] >= score) & (
                self.values[f"hot{sm}"] >= hot
            )
        else:
            gateA = self.gateA
        if "B" in spec:
            sm, vol, adv = spec["B"]
            gateB = (self.values[f"adv{sm}"] > adv) & (self.values[f"vol10_{sm}"] > vol)
        else:
            gateB = self.gateB
        if "ga" in spec:
            gateA = self.cond(spec["ga"])
        if "gb" in spec:
            gateB = self.cond(spec["gb"])
        if "only" in spec:
            route = np.full(self.n, spec["only"] == "a", bool)
        return core(self.x, route=route, ag=gateA, bg=gateB, **spec.get("params", {}))

    def apply(self, p, rule):
        s = rule.get("if")
        mask = self.cond(s)
        side = rule.get("side", "all")
        if side != "all":
            mask &= p[:, SID] > 0 if side == "a" else p[:, SID] < 0
        op = rule["op"]
        if op == "skip":
            p[mask, SID] = 0
        elif op == "cut":
            # 限制总预留，绝不因状态调整提高原动态额度。
            a = rule.get("val", 0.25)
            p[mask, NORMAL] = np.minimum(p[mask, NORMAL], a)
            p[mask, LOW] = np.minimum(p[mask, LOW], a)
        elif op == "thin":
            a = rule.get("val", 0.5)
            p[mask, NORMAL] *= a
            p[mask, LOW] *= a
        elif op == "exit":
            p[mask, EXIT] = rule.get("val", 1)
        elif op == "cap":
            p[mask, CAP] = rule["val"]
        elif op == "cheaper":
            p[mask, CAP] -= rule["val"]
        elif op == "hold":
            p[mask, HOLD] = np.where(p[mask, SID] > 0, rule["val"][0], rule["val"][1])
        elif op in ("stop", "trail", "profit"):
            p[mask, {"stop": STOP, "trail": TRAIL, "profit": PROFIT}[op]] = rule["val"]
        elif op == "rank":
            a, b = rule["val"]
            for idx, bull in [(a, True), (b, False)]:
                if idx < 0:
                    continue
                use = mask & (self.bull == bull)
                alt = self.candidates[NAMES[idx]]
                p[use, SID] = alt[use, SID]
                p[use, VETO] = alt[use, VETO]
        elif op == "route":
            v = rule["val"]
            alt = self.pool(v)
            if rule.get("inactive"):
                mask &= ~self.gated
            p[mask, :] = alt[mask, :]
        elif op == "secondary":
            # 只在原市场门完全关闭时使用另一策略，禁止因原首名未通过而递补。
            idx = rule["val"]
            mask &= ~self.gated
            chosen = self.x.ids[:, idx]
            mask &= chosen != 0
            sign = 1 if idx % 2 == 0 else -1
            if idx < 8 and sign > 0:
                mask &= self.x.features[chosen, 12] >= 5
            p[mask, SID] = sign * chosen[mask]
            p[mask, VETO] = 0
            p[mask, CAP] = -50 if sign > 0 else 0
            p[mask, HOLD] = 6 if sign > 0 else 4
            p[mask, TRAIL] = 0 if sign > 0 else 3
        elif op == "memory":
            p[mask, WINDOW] = rule["val"]
        else:
            raise ValueError(op)
        return p

    def plan(self, spec):
        p = self.pool(spec.get("pool")).copy()
        for r in spec.get("rules", []):
            self.apply(p, r)
        return p


def singles(book):
    # 整条曲线上的各个相邻切点均保留，避免只报孤立最优点。
    for key, levels in book.levels.items():
        for side in ("all", "a", "b"):
            actions = [
                ("cut", 0.25),
                ("skip", 0),
                ("cheaper", 100),
                ("cap", 0),
                ("hold", [3, 2]),
                ("hold", [8, 6]),
                ("trail", 4),
                ("profit", 6),
            ]
            if side == "all":
                actions.extend(
                    [
                        ("exit", 1),
                        ("exit", 2),
                        ("rank", [2, 3]),
                        ("rank", [4, 5]),
                        ("rank", [6, 7]),
                    ]
                )
            for op, val in actions:
                for direction in (-1, 1):
                    for level in levels:
                        yield {
                            "rules": [
                                dict(
                                    op=op,
                                    val=val,
                                    side=side,
                                    **{"if": [key, level, direction]},
                                )
                            ]
                        }


def substitutions():
    for i in range(2, len(NAMES)):
        yield {"rules": [{"op": "rank", "val": [i, -1] if not i % 2 else [-1, i]}]}
    for side in ("all", "a", "b"):
        for op, vals in [
            ("memory", [0, 6, 8, 10, 14, 16, 20]),
            ("cap", [0, -25, -50, -75, -100, -125, -150, -200, -300, -400]),
            ("trail", [0, 2, 3, 4, 5, 6, 8, 10]),
            ("profit", [3, 5, 6, 8, 10, 12, 15]),
            ("stop", [3, 4, 5, 6, 8, 10]),
            ("hold", [[n, n] for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12)]),
        ]:
            for val in vals:
                yield {"rules": [dict(op=op, val=val, side=side)]}
    for ma in (0, 2, 3, 4, 6, 7, 8, 9, 10):
        yield {"pool": {"params": {"ma": ma}}}
    for side in ("a", "b"):
        yield {"pool": {"only": side}}
    for route in (
        "wide1",
        "wide3",
        "wide5",
        "wide10",
        "wide20",
        "short3",
        "short5",
        "adv5",
        "adv10",
        "adv20",
        "score3",
        "score5",
        "score10",
        "score20",
        "idx_dev20",
        "idx_dev60",
        "idx_dev120",
        "idx_cross",
        "index",
        "hot3",
        "hot5",
        "hot10",
        "board3",
        "board5",
        "amt_ratio5_20",
        "amt_ratio20_120",
    ):
        if route == "index":
            cuts = [2800, 3000, 3200, 3400, 3600]
        elif route.startswith("score"):
            cuts = [45, 50, 55, 60, 65]
        elif route.startswith("board"):
            cuts = [5, 6, 8, 10, 12]
        elif route.startswith("hot"):
            cuts = [30, 40, 50, 60, 70]
        elif route.startswith("amt") or route == "idx_cross":
            cuts = [0.9, 0.95, 1, 1.05, 1.1]
        elif route.startswith("idx"):
            cuts = [-4, -2, 0, 2, 4]
        else:
            cuts = [0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65]
        for cut in cuts:
            yield {"pool": {"route": [route, cut]}}
    for k in (1, 3, 5, 10, 20):
        for sc in (45, 50, 55, 60, 65, 70, 75, 80):
            for hot in (40, 50, 60, 70, 80, 90, 100):
                yield {"pool": {"A": [k, sc, hot]}}
        for v in (1, 1.025, 1.05, 1.075, 1.1, 1.125, 1.15, 1.2):
            for w in (0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7):
                yield {"pool": {"B": [k, v, w]}}
    for key, levels in (
        ("lu_share1", (1.25, 1.5, 1.75, 2, 2.25, 2.5)),
        ("lim_ratio1_60", (1.2, 1.4, 1.6, 1.8, 2.0)),
        ("lim_pct1_60", (0.65, 0.7, 0.75, 0.8, 0.85, 0.9)),
    ):
        for level in levels:
            for temp in (55, 60, 65, 70, 75):
                yield {
                    "pool": {
                        "ga": {
                            "states": [[key, level, 1], ["score1", temp, 1]],
                            "need": 2,
                        }
                    }
                }


def secondary():
    # 不同状态的附加策略仅用收盘数据。高低流动性、宽度反转和指数确认分别测试。
    for idx in (0, 1, 8, 9, 10, 11):
        for name, levels in [
            ("amt_ratio5_60", (0.8, 1.0, 1.2)),
            ("vol10_1", (1, 1.1, 1.2)),
            ("board5", (5, 8, 12)),
            ("hot5", (40, 60, 80)),
            ("wide5", (0.3, 0.5, 0.7)),
            ("idx_dev20", (-3, 0, 3)),
            ("idx_dev60", (-5, 0, 5)),
            ("idx_vol20", (0.8, 1, 1.2)),
            ("idx_pct120", (0.25, 0.5, 0.75)),
            ("chg_breadth5", (-0.1, 0, 0.1)),
        ]:
            for level in levels:
                for direction in (-1, 1):
                    for aux in [
                        ["score1", 70, 1],
                        ["hot1", 80, 1],
                        ["adv1", 0.7, 1],
                        ["win1", 5, 1],
                        ["idx1", 1, 1],
                        ["wide1", 0.25, -1],
                    ]:
                        r = {
                            "op": "secondary",
                            "val": idx,
                            "if": {
                                "states": [[name, level, direction], aux],
                                "need": 2,
                            },
                        }
                        yield {"rules": [r]}
