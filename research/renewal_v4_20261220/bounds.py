"""在所有方案各自的第一根严格穿价分钟内估值，检查保守日界对横向比较的影响。"""

from __future__ import annotations

from types import FunctionType

import numpy as np

from . import catalog, inputs, ledger, pair, performance
from . import common as c


def local(fn, **names):
    # 以同一段 Python 交易代码另建函数对象，只在该副本中注入定价函数。
    # 不修改上一轮模块的全局对象或原来的 Numba 编译版本。
    assert not fn.__closure__ and not fn.__kwdefaults__
    return FunctionType(
        fn.__code__, dict(fn.__globals__, **names), fn.__name__, fn.__defaults__
    )


def replay(src, raw, b, k, p, mark, out):
    model = c.model(k)
    info = dict(tag=k, start=b, bound=mark)
    offsets = []
    missing = []

    def price(t, i, stock, mode, buy, bp, fail, restriction):
        q, x = model.match(t, i, stock, mode, buy, bp, fail, restriction)
        if x <= 0:
            return q, x
        open_px = t.bars[i, stock, 1]
        if t.bars[i, stock, 12] and (open_px < q if buy else open_px > q):
            assert x == open_px
            return q, x
        day = t.day[i]
        symbol = src.names[stock]
        prices = raw.get(f"{symbol}_{day}")
        if prices is None:
            # 额外价格或延卖可能走出原账户。无分钟则不假定成交，卖单排到下一日。
            assert mark not in ("same", "post")
            missing.append(
                dict(**info, day=day, symbol=symbol, buy=buy, limit=q, old=x)
            )
            return q, 0
        valid = prices[:, 3] < q if buy else prices[:, 2] > q
        assert valid.any()
        at = prices[np.argmax(valid)]
        ts, op, hi, lo = map(int, at[:4])
        # 严格穿价的第一根分钟内，按对买方尽量高、对卖方尽量低的价估算。
        bound = min(q, hi) if buy else max(q, lo)
        assert lo <= bound <= hi and (bound <= x if buy else bound >= x)
        alt = bound
        if mark == "same" or (mark == "post" and day < inputs.DIRECT):
            alt = x
        if mark == "bar_open":
            alt = min(q, op) if buy else max(q, op)
        if alt != x:
            assert lo <= alt <= hi and (alt <= q if buy else alt >= q)
            offsets.append(
                dict(
                    **info,
                    day=day,
                    symbol=symbol,
                    buy=buy,
                    limit=q,
                    old=x,
                    new=alt,
                    time=ts,
                    high=hi,
                    low=lo,
                )
            )
        return q, alt

    run = local(model.run, trade=local(model.trade.py_func, match=price))
    mode = "late" if mark == "bound_late" else "matched"
    s, y, bank, book = run(src, p, b, mode)
    if mark == "same":
        check, g, v, q = c.simulate(src, k, p, b)
        for left, right in ((check, s), (g, y), (v, bank), (q, book)):
            np.testing.assert_allclose(left, right, atol=1.0e-9, rtol=0)
    g = c.derive(y)
    out["summary"].append(performance.note(s, g, adjustments=len(offsets), **info))
    out["annual"].extend(ledger.annual(k, g, start=b, bound=mark))
    out["adjustments"].extend(offsets)
    out["missing"].extend(missing)


def run(data, raw):
    inputs.check()
    src = c.strict(data)
    out = c.collection()
    plans = {**c.base(src), **catalog.read(), **pair.read(src)}
    for b in (inputs.DIRECT, inputs.FIRST):
        for mark in ("same", "post", "all", "bar_open", "bound_late"):
            for k, p in plans.items():
                replay(src, raw, b, k, p, mark, out)
        print("首根穿价分钟", b, flush=True)
    result = c.join(out)
    x = result["summary"]
    check = x[(x.bound == "post") & (x.tag.isin(pair.TAGS))]
    assert check.adjustments.sum() == 0
    z = result["adjustments"]
    for k in ("L35", "L45_U"):
        v = z[(z.tag == k) & (z.bound == "post") & (z.start == inputs.DIRECT)]
        assert (
            len(v) == 1
            and v.day.item() == 20250923
            and v.old.item() == 8000
            and v.new.item() == 8700
        )
    return result
