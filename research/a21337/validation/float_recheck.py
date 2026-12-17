"""Cross-check holder-heavy lock-up days using different windows and page sizes.

Never approve a candidate. Compare stock/date event sets with the locally
sealed disclosure list and record coverage only, without any holder details.
"""

from __future__ import annotations

from collections import Counter
from time import monotonic, sleep

from online.a21337 import provider as src, risk
from config import a21337 as cfg
from .data import OUT, put

FIELDS = "ts_code,ann_date,float_date,float_ratio"


def keys(frame):
    return Counter(
        frame[["ts_code", "ann_date", "float_date"]].itertuples(name=None, index=False)
    )


def relevant(bag):
    return {x for x in bag if risk.MAIN.fullmatch(x[0]) and x[1] <= cfg.PREVIOUS_DAY}


def run():
    pro = src.client()
    first = cfg.EFFECTIVE
    last = src.add("20261218", cfg.UNLOCK_DAYS)
    assert first == "20261217" and last == "20270117"
    total = Counter()
    affected = []
    cut = Counter()
    start = first
    before = monotonic()
    while start <= last:
        end = min(last, src.add(start, 2))
        f = risk.pages(pro, "share_float", FIELDS, start_date=start, end_date=end)
        assert f.float_date.between(start, end).all()
        records = keys(f)
        total.update(records)
        cut.update(keys(f.iloc[:10000]))
        if len(f) >= 10000:
            affected.append(
                dict(
                    start=start,
                    end=end,
                    all=len(f),
                    codes=f.ts_code.nunique(),
                    missing_main=sorted(
                        relevant(records) - relevant(keys(f.iloc[:10000]))
                    ),
                )
            )
        start = src.add(end, 1)
        sleep(0.18)
    # Independent traversal of one large range with incommensurate boundaries.
    wide = risk.float_pages(
        pro, FIELDS, widths=(9239, 7343), overlap=123, start_date=first, end_date=last
    )
    difference = (keys(wide) - total) + (total - keys(wide))
    near = sorted(relevant(total) - relevant(cut))
    source = {
        tuple(x)
        for x in risk.resource("risk")["unlocks"]
        if first <= x[2] <= last
        and risk.MAIN.fullmatch(x[0])
        and x[1] <= cfg.PREVIOUS_DAY
    }
    active = relevant(total)
    verify = []
    for code, ann, day in near:
        sleep(0.25)
        frame = src.query(
            pro, "share_float", FIELDS, ts_code=code, start_date=day, end_date=day
        )
        assert (code, ann, day) in keys(frame)
        verify.append([code, ann, day])
    evening = set(risk.releases(pro, "20261218", last))
    shifted = {x for x in active if x[2] > first}
    new = {x for x in evening if x[1] <= cfg.PREVIOUS_DAY}
    if shifted != new:
        raise AssertionError("window offset changed event set")
    info = dict(
        begin=first,
        end=last,
        asof=cfg.PREVIOUS_DAY,
        rows=sum(total.values()),
        events=len(total),
        different=sum(difference.values()),
        known_main=len(active),
        overflow=affected,
        shifted_known_main=len(shifted),
        survived=verify,
        missing_in_seed=sorted(active - source),
        absent_in_update=sorted(source - active),
        seconds=monotonic() - before,
    )
    put(OUT / "float_recheck.json", info)
    print(info, flush=True)
    assert not difference


if __name__ == "__main__":
    run()
