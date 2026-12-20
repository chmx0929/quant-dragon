"""在独立研究进程中补齐已发单的分钟核验。只读旧样本、历史压缩日和本地逐股分钟。"""

from __future__ import annotations
from contextlib import contextmanager
from hashlib import sha256
from unittest.mock import patch

import numpy as np
import pandas as pd
from research.auction_v4_20261219 import penetration, tranches
from research.auction_v4_20261219.verify import minute_book
from research.auction_v4_20261219.minutes import local, archived, fields, ALL_OK


class MinuteEvidence:
    def __init__(self, p):
        self.stocks = {c: i for i, c in enumerate(p.codes)}
        self.p = p
        self.data = minute_book()
        self.accepted = {}
        self.extra = {}
        self.log = {}
        self.used = set()

    def get(self, key):
        if key in self.data:
            self.used.add(key)
            return self.data[key]
        if key in self.accepted:
            return self.accepted[key]
        code, s = key.split("_")
        day = int(s)
        p = self.p
        i = p.days.searchsorted(day)
        assert p.days[i] == day and day <= 20261204
        j = self.stocks[code]
        q = p.bars(np.array([i]), np.array([j]))[0]
        source = 2
        raw = archived(code, day)
        if raw is None and day >= 20220101:
            # 只在成交或盯市校验器访问了这个证券日后才补读。其他日期不影响本次判定。
            source = 3
            if code not in self.extra:
                self.extra[code] = local(code, p.days[p.days >= 20220101])
            raw = self.extra[code].get(day)
        good = False
        digest = ""
        n = 0
        if raw is not None and len(raw):
            n = len(raw)
            digest = sha256(raw.astype("<i8").tobytes()).hexdigest()
            good = bool(fields(raw, q, source)[ALL_OK])
            if good:
                assert np.isin(raw[:, 0], self.clock()).all()
                assert (raw[:, 1:] <= q[5]).all() and (raw[:, 1:] >= q[6]).all()
        self.log[key] = dict(
            day=day,
            code=code,
            source=source if n else 0,
            rows=n,
            coherent=good,
            sha256=digest,
        )
        self.accepted[key] = raw if good else None
        return self.accepted[key]

    @staticmethod
    def clock():
        return [
            t for t in range(930, 1501) if t % 100 < 60 and (t <= 1130 or t >= 1300)
        ]

    def coverage(self):
        return pd.DataFrame(
            sorted(self.log.values(), key=lambda v: (v["day"], v["code"]))
        )


@contextmanager
def supplement(p):
    """只给本轮两个事后查证函数传入补充读取器，退出时恢复。封存字典和线上代码不变。"""
    proof = MinuteEvidence(p)
    with (
        patch.object(tranches, "minute_book", lambda: proof),
        patch.object(penetration, "minute_book", lambda: proof),
    ):
        yield proof
    assert penetration.minute_book is tranches.minute_book is minute_book
