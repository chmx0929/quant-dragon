"""周更多角色表离线预览。只写本轮研究目录，不读取任何远程工作簿。"""

import csv
from collections import Counter
from research.theme_intraday.scripts import build_core_history_full as history
from research.theme_intraday.library_filter import excluded

from .common import OUT, read, save


def main():
    # 通过本地转换器生成同版七列，不进入发布入口。
    from research.theme_intraday import library_table as sheet

    root = OUT / "display"
    target = root / "waves.json"
    history.main(target)
    data = read(target)
    types = {i["ts_code"]: i["type"] for i in history.load("ths/ths_index.pkl")}
    if any(excluded(row["theme"], row["code"], types) for row in data["rows"]):
        raise ValueError("发现未按现行规则排除的主题")
    rows = sheet.build_rows(
        data["rows"], history.load("alt/v7_security_master.pkl"), data["through"], types
    )
    if not rows or len({tuple(row[:3]) for row in rows}) != len(rows):
        raise ValueError("展示表为空或角色重复")
    with (root / "preview.csv").open("w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f)
        wr.writerow(sheet.HEADER)
        wr.writerows(rows)
    counts = Counter((row[0], row[2]) for row in rows)
    checks = dict(
        through=data["through"],
        rows=len(rows),
        themes=len({row[0] for row in rows}),
        overlap=sum(v > 1 for v in counts.values()),
        confirmed=sum(bool(w["confirmed"]) for w in data["rows"]),
        waves=len(data["rows"]),
        industries=len(data["checks"]["index_closes"]),
        published=False,
    )
    save(root / "checks.json", checks)
    print(checks)


if __name__ == "__main__":
    main()
