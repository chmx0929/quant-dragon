"""逐股同群命名。交易信号生成后调用，中心股本人的标签只用于核验，不参与表决。"""

from collections import Counter
from .risk import resource
from .provider import check

FIELDS = ("concept", "etf", "commodity")


def describe(panel, stocks=None):
    stocks = resource("labels")["stocks"] if stocks is None else stocks
    tags = [stocks.get(code, ([], [], [])) for code in panel.codes]
    sizes = [Counter(v for row in tags for v in row[k]) for k in range(3)]
    results = {}
    for j, code in enumerate(panel.codes):
        if not panel.valid[j]:
            continue
        members = [int(i) for i in panel.members[j] if i >= 0]
        check(
            j not in members and len(members) == len(set(members)),
            "同群含本人或重复成员",
        )
        res = dict(peers=[str(panel.codes[i]) for i in members])
        for k, field in enumerate(FIELDS):
            votes = Counter(v for i in members for v in tags[i][k])
            label = min(votes, key=lambda v: (-votes[v], sizes[k][v], v), default="")
            support = votes[label]
            if support < 2 or support * 2 < len(members):
                label = ""
            res[field] = dict(
                name=label,
                votes=support if label else 0,
                match=(label in tags[j][k]) if label and tags[j][k] else None,
            )
        results[str(code)] = res
    return results
