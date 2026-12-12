"""重放两组已固定的探索候选，输出本地方向报告。默认只读行情缓存。"""
import argparse

from research.discovery import dataset, report, small, study


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true", help="从源行情重建两份矩阵")
    parser.add_argument("--fetch-limits", action="store_true", help="通过既有行情接口补缺失证券的价格边界")
    args = parser.parse_args()
    rebuild = args.rebuild or not (dataset.PANEL.exists() and (dataset.OUT / "inputs.json").exists())
    if rebuild:
        dataset.prepare()
    if rebuild or not (small.CAP.exists() and (dataset.OUT / "cap_inputs.json").exists()):
        small.prepare()
    for stage in ("develop", "select", "verify"):
        for family in study.CANDIDATES:
            study.run(family, stage, fetch=args.fetch_limits)
    report.write()


if __name__ == "__main__":
    main()
