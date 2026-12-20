"""逐笔评估到期、续持、利润保护和慢侧分批。只修改这一笔的退出资格。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import numpy as np
import pandas as pd

from . import credible, cycles, effects, inputs, oracle, rules, storage, timing
from . import engine as e

# 下列方案是固定机制对照。next 完全保留原强度门，只把额外时间限制到一夜。
CASES = dict(
    normal={},
    expire={"extra": 0},
    next={"extra": 1},
    ignore={"strong": -100},
    bypass={"strong": -100, "extra": 1},
    unprotected={"protect": 0},
    together={"fallback": 2},
)


def change(plan, fields):
    if not fields:
        return plan
    if "fallback" in fields:
        return replace(plan, right=plan.right._replace(**fields))
    return replace(plan, left=plan.left._replace(**fields))


class Test:
    """方案在原买单信号时冻结，改动只对这一笔有效，保留实际各日调拨权重。"""

    def __init__(self, src, policy, info, beg, end, mode):
        self.src, self.policy, self.info = src, policy, info
        self.start, self.end, self.mode = beg, end, mode
        self.first = src.lo(beg)
        self.left = timing.prototype(policy).left
        self.right = timing.prototype(policy).right
        assert self.left.style == 4 and self.left.extra == 4 and self.left.share == 100
        assert self.left.surround == -10 and self.left.protect == 200
        assert self.right.fallback == 3 and self.right.share == 50
        self.ref = self.replay(policy)
        self.earn = effects.attr(src, self.ref)
        self.index = rules.book(src.t, policy)[3]
        self.parts = [p for _, p in rules.items(policy)]
        self.census = []
        self.probes = []

    def replay(self, p):
        return e.run(self.src, p, self.start, self.mode, end=self.end)

    def single(self, s, offset, **kw):
        t = self.src.t
        p = self.policy.copy()
        p[int(t.day[s])] = change(self.parts[self.index[s]], kw)
        p[int(t.day[s + 1])] = self.parts[self.index[s + 1]]
        out = self.replay(p)
        ref = self.ref
        # 决定当晚以前不应有任何改变。包括委托、持仓、冻结、历史和当晚的实际结算。
        for v in (1, 2, 3):
            x = out[v].to_numpy() if v == 1 else out[v]
            y = ref[v].to_numpy() if v == 1 else ref[v]
            assert np.array_equal(x[:offset], y[:offset])
        assert np.array_equal(out[3][offset, :, :18], ref[3][offset, :, :18])
        assert np.array_equal(out[2][offset, :, :2], ref[2][offset, :, :2])
        assert out[1].nav.iloc[offset] == ref[1].nav.iloc[offset]
        return out

    def compare(self, s, k, offset, kind, yes, no):
        def attr(z):
            return self.earn if z is self.ref else effects.attr(self.src, z)

        def sold(z):
            rows = z[3][:, k]
            mask = (rows[:, 0] == s + 1) & (rows[:, 2] > 0)
            if not mask.any():
                return 0, 0
            return z[1].index[mask][0], z[1].index[mask][-1]

        ay, by = sold(yes)
        an, bn = sold(no)
        a = attr(yes) - attr(no)
        result = a.sum()
        assert abs(result - np.log((1 + yes[0].gain) / (1 + no[0].gain))) < 1e-9
        q = self.ref[3][offset, k]
        i = self.first + offset
        j = k // 2
        t = self.src.t
        self.probes.append(
            dict(
                **self.info,
                kind=kind,
                signal=t.day[s],
                buy=t.day[s + 1],
                day=t.day[i],
                symbol=self.src.names[t.code[s]],
                wallet=j,
                leg=t.leg[s],
                age=i - s,
                h=q[29],
                m=q[31],
                extended=bool(q[32]),
                first_yes=ay,
                last_yes=by,
                first_no=an,
                last_no=bn,
                current=a[s, j],
                others=a[:i].sum() - a[s, j],
                later=a[i:].sum(),
                total=result,
                gain_yes=yes[0].gain,
                gain_no=no[0].gain,
                dd_yes=yes[0].dd,
                dd_no=no[0].dd,
                win_yes=yes[0].win,
                win_no=no[0].win,
                sharpe_yes=yes[0].sharpe,
                sharpe_no=no[0].sharpe,
            )
        )

    def examine(self, buy, k):
        t = self.src.t
        s = buy + self.first - 1
        j = k // 2
        leg = int(t.leg[s])
        lots = self.ref[3][:, k]
        assert lots[buy, 0] == s + 1 and lots[buy, 25] == 1
        part = np.flatnonzero(lots[:, 0] == s + 1)
        rule = self.left if j == 0 else self.right
        normal = rule.life_b if leg else rule.life
        due = buy + normal - 1
        trigger = part[np.any(lots[part, 18:20] > 0, axis=1)]
        renewed = part[lots[part, 32] > 0]
        first = int(trigger[0]) if len(trigger) else len(lots)
        case = "slow"
        h = m = np.nan
        nights = 0
        one = protect = split = False
        if j == 0:
            # 只处理没有预先在卖的持仓。被动延卖不改变发单资格。
            assert len(trigger) <= 1
            if first < due:
                case = "before"
            elif due >= len(lots):
                case = "censored"
            else:
                v = lots[due]
                h, m = v[29], v[31]
                assert v[0] == s + 1 and v[3] > 0
                protect_flag = (
                    self.src.feed.atr[s] > 0
                    and m < 0
                    and v[6] >= v[5] * (1 + 2 * self.src.feed.atr[s] * 0.01 - 1e-11)
                )
                if leg and t.bars[s + normal, t.code[s], 8] <= v[6] * (
                    1 - 0.01 * rule.trail + 1e-11
                ):
                    case = "draw"
                elif v[33]:
                    case = "better"
                elif m < rule.surround - 1e-9:
                    case = "market"
                elif h < rule.strong - 1e-9:
                    case = "strength"
                elif protect_flag:
                    case = "guard"
                else:
                    case = "yes"
                assert bool(v[32]) == (case == "yes")
                assert first >= due and (first > due) == bool(v[32])
                # 到期时去掉 H7 一道门，只允许再续一晚。其他条件一律按原规则办。
                if case in ("yes", "strength") and not protect_flag:
                    no = self.single(s, due, extra=0) if case == "yes" else self.ref
                    yes = self.single(s, due, extra=1, strong=-100)
                    assert yes[3][due, k, 32] and not no[3][due, k, 32]
                    assert no[3][due, k, 19] == 1
                    one = True
                    self.compare(s, k, due, "one", yes, no)
            if len(renewed):
                assert case == "yes"
                np.testing.assert_array_equal(
                    renewed, np.arange(due, due + len(renewed))
                )
                assert len(renewed) <= 4
                for extra, off in enumerate(renewed):
                    no = self.single(s, off, extra=extra)
                    assert no[3][off, k, 19] in (1, 9)
                    self.compare(s, k, off, "continue", self.ref, no)
                    if extra:
                        cut = self.single(s, off, extra=extra + 1)
                        assert cut[3][off, k, 32]
                        self.compare(s, k, off, "one_more", cut, no)
                nights = len(renewed)
            if len(trigger) and lots[first, 19] == 11:
                protect = True
                alt = self.single(s, first, protect=0)
                assert alt[3][first, k, 19] != 11
                self.compare(s, k, first, "guard", self.ref, alt)
        elif not leg:
            # 两份都用原第二份的三日转弱。若原来已同日触发，差额可能为零。
            candidates = part[(lots[part, 18] == 5) | (lots[part, 19] == 4)]
            if len(candidates):
                first_alt = int(candidates[0])
                alt = self.single(s, first_alt, fallback=2)
                split = bool(lots[first_alt, 18] == 0 or lots[first_alt, 19] == 0)
                self.compare(s, k, first_alt, "split", self.ref, alt)
        self.census.append(
            dict(
                **self.info,
                signal=t.day[s],
                buy=t.day[s + 1],
                symbol=self.src.names[t.code[s]],
                wallet=j,
                leg=leg,
                due=t.day[s + normal] if due < len(lots) else 0,
                original=t.day[first + self.first] if first < len(lots) else 0,
                h=h,
                m=m,
                reason=case,
                tested=one,
                nights=nights,
                guard=protect,
                split=split,
            )
        )

    def run(self):
        for buy, k in zip(*np.where(self.ref[3][:, :, 1] > 0), strict=True):
            self.examine(buy, k)
        x = pd.DataFrame(self.census)
        y = pd.DataFrame(self.probes)
        assert x.nights.sum() == self.ref[0].extended
        assert not x.duplicated(["signal", "wallet"]).any()
        assert len(y[y.kind == "one"]) == x.tested.sum()
        assert len(y[y.kind == "continue"]) == x.nights.sum()
        assert len(y[y.kind == "guard"]) == x.guard.sum()
        return x, y


def run(data, early, raw):
    strict = credible.strict(data)
    cases = defaultdict(list)
    saved = storage.get("gates", "summary").set_index(["tag", "source", "case"])
    for label, sample, beg, end, mode in (
        ("main", data, inputs.FIRST, None, "matched"),
        ("strict", strict, inputs.FIRST, None, "matched"),
        ("late", strict, inputs.FIRST, None, "joint_late"),
        ("recent", strict, inputs.DIRECT, None, "matched"),
        ("past", data, 20170101, 20230101, "matched"),
        ("early", early, 20110101, 20170101, "matched"),
    ):
        plans = cycles.scenarios(sample)
        for tag in ("L35", "L45_U"):
            info = dict(tag=tag, source=label)
            p = plans[tag]
            check = Test(sample, p, info, beg, end, mode)
            x, y = check.run()
            cases["census"].append(x)
            cases["trials"].append(y)
            runs = []
            for name, kw in CASES.items():
                plan = {a: change(v, kw) for a, v in p.items()}
                s = check.replay(plan)[0]
                if name == "normal":
                    np.testing.assert_allclose(
                        s,
                        saved.loc[tag, label, "normal"][e.FIELDS].to_numpy(float),
                        atol=1e-9,
                    )
                result = oracle.verify(
                    sample,
                    plan,
                    {} if label == "early" else raw,
                    start=beg,
                    mode=mode,
                    end=end,
                )
                cases["checks"].append(
                    pd.DataFrame([dict(**info, case=name, **result)])
                )
                runs.append(dict(**info, case=name, **s.to_dict()))
            cases["summary"].append(pd.DataFrame(runs))
            print("按仓位检查", label, tag, len(x), len(y), flush=True)
    return {k: pd.concat(v, ignore_index=True) for k, v in cases.items()}
