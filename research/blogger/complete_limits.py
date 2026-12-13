"""仅为本次微博研究补充缺失的历史涨跌停价。单独运行才联网，不改共享缓存。"""

import json
from math import isfinite

from config.v7 import research_allowed
from research.blogger.entry_timing import END, OUT, START
from research.blogger.blogger_common import full_code


def missing(rows):
    """从上一轮诊断取实际缺失的证券代码及日期，不传送正文、作者或试验收益。"""
    need = {}
    for r in rows:
        days = {d for d, status in r.get("deferred", []) if status == "no_bounds"}
        if r["status"] == "no_bounds":
            days.add(r["entry"])
        if not days:
            continue
        code = r["code"]
        if not code or full_code(code) != code or any(not START <= d <= END for d in days):
            raise ValueError("缺口不属于本次研究范围")
        need.setdefault(code, set()).update(days)
    return need


def validated_limits(code, rows):
    result = {}
    for row in rows:
        day = str(row.trade_date)
        if row.ts_code != code or not day.isdigit() or len(day) != 8 or not START <= day <= END:
            raise ValueError(f"{code} 数据代码或日期不符")
        up, down = float(row.up_limit), float(row.down_limit)
        if not (isfinite(up) and 0 < down < up):
            raise ValueError(f"{code} {day} 价格边界无效")
        if day in result and result[day] != [up, down]:
            raise ValueError(f"{code} {day} 价格边界冲突")
        result[day] = [up, down]
    return result


def main():
    from datahub.rate_limit import get_pro

    if not research_allowed(END, "tuning")[0]:
        raise ValueError("不能补入封存期数据")
    need = missing(json.loads((OUT / "events.json").read_text(encoding="utf8")))
    dest = OUT / "limits"
    dest.mkdir(exist_ok=True)
    for code, days in sorted(need.items()):
        path = dest / f"{code}.json"
        if path.exists() and days <= json.loads(path.read_text(encoding="utf8")).keys():
            continue
        data = get_pro().stk_limit(ts_code=code, start_date=START, end_date=END,
                                   fields="trade_date,ts_code,up_limit,down_limit")
        if data is None:
            raise RuntimeError(f"{code} 请求失败")
        limits = validated_limits(code, data.itertuples())
        if not days <= limits.keys():
            raise ValueError(f"{code} 仍有缺口 {sorted(days - limits.keys())}")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(limits, allow_nan=False, sort_keys=True), encoding="utf8")
        tmp.replace(path)
    print(f"已核对 {len(need)} 只，{sum(map(len,need.values()))} 个缺失证券日")


if __name__ == "__main__":
    main()
