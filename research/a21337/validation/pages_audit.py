"""Verify per-day announcement pagination on filing-heavy dates without writing any live cache."""

from __future__ import annotations
from collections import Counter
from time import sleep

from online.a21337 import risk, provider as src
from .data import OUT, put

FIELDS = "ts_code,ann_date,title,rec_time"


def signatures(frame):
    return Counter(map(tuple, frame.fillna("").itertuples(index=False, name=None)))


def compare(pro, day, page_size):
    count = 0
    last = ""
    merged = Counter()
    edges = set()
    for _ in range(100):
        sleep(0.5)
        data = src.query(
            pro, "anns_d", FIELDS, ann_date=day, limit=page_size, offset=count
        )
        assert (
            len(data) <= page_size
            and data.ts_code.is_monotonic_decreasing
            and data.ann_date.eq(day).all()
        )
        if last:
            assert data.ts_code.iloc[0] == last
        if len(data) < page_size:
            merged.update(signatures(data))
            break
        last = data.ts_code.iloc[-1]
        edges.add(last)
        part = data[data.ts_code.ne(last)]
        assert not part.empty
        count += len(part)
        merged.update(signatures(part))
    else:
        raise ValueError("announcement overflow")
    return merged, edges


def run():
    pro = src.client()
    result = {}
    for d in ("20260430", "20260831", "20261216"):
        actual = risk.pages(pro, "anns_d", FIELDS, ann_date=d)
        direct = signatures(actual)
        reference, edges = compare(pro, d, 1427)
        targets = list(sorted(edges))[:: max(1, len(edges) // 5)][:5]
        diffs = 0
        checked = 0
        for sym in targets:
            sleep(0.5)
            other = src.query(pro, "anns_d", FIELDS, ann_date=d, ts_code=sym)
            checked += len(other)
            seen = signatures(actual[actual.ts_code.eq(sym)])
            diffs += sum((signatures(other) - seen).values()) + sum(
                (seen - signatures(other)).values()
            )
        result[d] = dict(
            rows=len(actual),
            reference=sum(reference.values()),
            issuers=actual.ts_code.nunique(),
            missed=sum((reference - direct).values()),
            unexpected=sum((direct - reference).values()),
            edges=len(edges),
            individually_checked=checked,
            individual_differences=diffs,
        )
        print(d, result[d], flush=True)
    put(OUT / "pages_audit.json", result)
    assert all(
        not (i["missed"] + i["unexpected"] + i["individual_differences"])
        for i in result.values()
    )


if __name__ == "__main__":
    run()
