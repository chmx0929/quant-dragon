"""终止上市时的持仓处置。结算表只用于已开仓头寸，绝不改动候选、特征或买入许可。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
from ..settings import require
from . import labels

BASE = "https://static.cninfo.com.cn/finalpage/"
# 普通无限售 A 股，按合并后新增股份实际上市日、最终换股比例处理。
SWAPS = {
    "002013.SZ": (
        "600372.SH",
        "20230419",
        0.6647,
        "2023-03-17/1216135561.PDF#page=2",
        "2024-05-10/1220021012.PDF#page=56",
    ),
    "600837.SH": (
        "601211.SH",
        "20250317",
        0.62,
        "2025-03-14/1222789138.PDF",
        "2025-03-14/1222789432.PDF#page=2",
    ),
    "601059.SH": (
        "601995.SH",
        "20261029",
        0.521,
        "2026-10-27/1225627350.PDF#page=3",
        "2026-10-27/1225627350.PDF#page=33",
    ),
    "601198.SH": (
        "601995.SH",
        "20261029",
        0.4376,
        "2026-10-27/1225627350.PDF#page=3",
        "2026-10-27/1225627350.PDF#page=33",
    ),
}
# 假设无限售股东按公告申报现金选择权，保守到摘牌日释放现金，按标准退出费扣费。
CASH = {
    "000666.SZ": (9.24, "2023-10-18/1218062022.PDF#page=3"),
    "600705.SH": (3.54, "2025-03-29/1222951441.PDF#page=4"),
    "601028.SH": (13.20, "2025-04-17/1223108413.PDF#page=1"),
    "603056.SH": (19, "2026-01-31/1224960240.PDF#page=1"),
}


def settle(p, q=None):
    if q is None:
        q = labels.quotes(p)
    op = p.aopen.copy()
    mark = p.mark.copy()
    sale = q.sell.copy()
    positions = {c: j for j, c in enumerate(p.codes)}
    rows = []
    events = {}
    cap = np.full(len(p.codes), q.stop, np.int32)
    for j in np.flatnonzero(p.delisted[q.stop - 1]):
        day = int(np.argmax(p.delisted[:, j]))
        code = p.codes[j]
        available = np.flatnonzero(p.close[:day, j] > 0)
        if not len(available) or day <= q.begin:
            continue
        prior = available[-1]
        factor = p.factor[prior, j]
        require(np.isfinite(factor) and factor > 0, "退市股复权因子缺少")
        to = src = also = ""
        if code in SWAPS:
            to, start, ratio, src, also = SWAPS[code]
            d = p.pos[start]
            k = positions[to]
            require(d >= day and p.factor[d, k] > 0, "换股日无效")
            unit = ratio * factor / p.factor[d, k]
            op[d:, j] = p.aopen[d:, k] * unit
            mark[d:, j] = p.mark[d:, k] * unit
            sale[day:d, j] = False
            sale[d:, j] = sale[d:, k]
            kind = "换股"
        else:
            ratio, src = CASH.get(code, (0.0, ""))
            d = day
            # 没有经核对的可收回款项时按无法变现的全部损失压力情形处理。
            kind = "行权" if ratio else "无法变现"
            op[d:, j] = ratio * factor
            mark[d:, j] = ratio * factor
            sale[d:, j] = True
            cap[j] = d
        rows.append(
            dict(
                j=int(j),
                code=code,
                last=p.days[prior],
                delist=p.days[day],
                kind=kind,
                recovery=ratio,
                target=to,
                earliest=p.days[d],
                source=BASE + src if src else "",
                trading=BASE + also if also else "",
            )
        )
        events[j] = (d, kind, ratio, to)
    ix = np.arange(q.stop, dtype=np.int32)[:, None]
    offers = np.minimum.accumulate(np.where(sale[: q.stop], ix, q.stop)[::-1], axis=0)[
        ::-1
    ].copy()
    offers = np.vstack([offers, np.full((1, len(p.codes)), q.stop, np.int32)])
    offers = np.minimum(offers, cap)
    # 后续只给退出矩阵查询，开仓的 gap、buy 和传入面板均保持不变。
    quote = SimpleNamespace(**{**vars(q), "offers": offers})
    return SimpleNamespace(
        opening=op,
        mark=mark,
        quotes=quote,
        events=events,
        log=pd.DataFrame(rows),
        sale=sale,
    )
