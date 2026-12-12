"""默认刷新博主项目的板块追踪页。--dry-run 仅本地核对。
按行情末日资格过滤当前成分，再回看历史分位。该成员表不可当作历史逐日选股输入。"""

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.blogger_common import eligible_name, full_code, load_pickle, names_on_day, sync_table

TAB = "板块追踪"
HDR = [
    "更新日期",
    "类别",
    "板块/概念",
    "板块当前历史分位(%)",
    "高弹性票",
    "代码",
    "个股当前历史分位(%)",
    "向上弹性",
    "年化波动",
    "板块位置",
    "个股位置",
    "当前板块价",
    "当前个股价",
]
REGION = (
    "北京",
    "天津",
    "上海",
    "重庆",
    "河北",
    "山西",
    "辽宁",
    "吉林",
    "黑龙江",
    "江苏",
    "浙江",
    "安徽",
    "福建",
    "江西",
    "山东",
    "河南",
    "湖北",
    "湖南",
    "广东",
    "海南",
    "四川",
    "贵州",
    "云南",
    "陕西",
    "甘肃",
    "青海",
    "台湾",
    "内蒙古",
    "广西",
    "西藏",
    "宁夏",
    "新疆",
    "香港",
    "澳门",
    "深圳",
    "广州",
    "杭州",
    "南京",
    "苏州",
    "无锡",
    "宁波",
    "青岛",
    "厦门",
    "福州",
    "济南",
    "郑州",
    "武汉",
    "长沙",
    "成都",
    "西安",
    "合肥",
    "南昌",
    "沈阳",
    "大连",
    "哈尔滨",
    "长春",
    "昆明",
    "贵阳",
    "南宁",
    "海口",
    "太原",
    "石家庄",
    "兰州",
    "西宁",
    "银川",
    "乌鲁木齐",
    "呼和浩特",
    "拉萨",
    "淄博",
    "唐山",
    "温州",
    "东莞",
    "佛山",
    "珠海",
    "中山",
    "惠州",
    "泉州",
    "烟台",
    "潍坊",
    "徐州",
    "常州",
    "南通",
    "绍兴",
    "嘉兴",
    "台州",
    "金华",
    "保定",
    "廊坊",
    "沧州",
    "邯郸",
    "洛阳",
    "襄阳",
    "宜昌",
    "岳阳",
    "株洲",
    "赣州",
    "九江",
    "芜湖",
    "蚌埠",
    "绵阳",
    "宜宾",
    "泸州",
    "遵义",
    "曲靖",
    "大理",
    "咸阳",
    "宝鸡",
    "天水",
    "酒泉",
    "敦煌",
)


def pct(v):
    return round(float((v <= v[-1]).mean() * 100), 1)


def status(p):
    if p is None:
        return ""
    return "低位" if p < 30 else ("高位" if p > 70 else "中位")


def cat(t):
    for k, c in [
        ("DeepSeek", "AI/算力"),
        ("深度求索", "AI/算力"),
        ("AI", "AI/算力"),
        ("算力", "AI/算力"),
        ("芯片", "半导体"),
        ("半导体", "半导体"),
        ("光刻", "半导体"),
        ("证券", "金融"),
        ("多元金融", "金融"),
        ("银行", "金融"),
        ("保险", "金融"),
        ("军工", "军工"),
        ("机器人", "机器人"),
        ("汽车", "汽车"),
        ("光伏", "新能源"),
        ("锂", "新能源"),
        ("电池", "新能源"),
        ("储能", "新能源"),
        ("风电", "新能源"),
        ("医药", "医药"),
        ("医疗", "医药"),
        ("白酒", "消费"),
        ("食品", "消费"),
        ("养殖", "农业"),
        ("猪肉", "农业"),
        ("鸡", "农业"),
        ("种业", "农业"),
        ("煤炭", "周期"),
        ("有色", "周期"),
        ("铜", "周期"),
        ("黄金", "周期"),
        ("化工", "周期"),
        ("钢铁", "周期"),
        ("石油", "周期"),
        ("电力", "公用"),
        ("通信", "科技"),
        ("计算机", "科技"),
        ("软件", "科技"),
        ("传媒", "传媒"),
        ("游戏", "传媒"),
        ("房地产", "地产"),
        ("建筑", "建筑"),
        ("机械", "制造"),
        ("家电", "消费"),
    ]:
        if k in t:
            return c
    return "其他"


bad = (
    "昨日",
    "成交前十",
    "换手前十",
    "样本股",
    "全收益",
    "B股",
    "转债",
    "次新",
    "融资融券",
    "沪股通",
    "深股通",
    "MSCI",
    "标普",
    "富时",
    "央企",
    "国企改革",
    "地方国企",
    "城市群",
    "自贸区",
    "一带一路",
    "高价股",
    "同花顺A50",
    "市指数",
    "省指数",
    "自治区指数",
    "地区指数",
    "城市指数",
    "县指数",
)


def nb(t):
    return re.sub(r"(Ⅲ|Ⅱ|概念|板块|指数)$", "", re.sub(r"\((A股|B股)\)", "", t)).strip()


def leader(prices):
    """首日归一的等权代理。保留缺失日，使板块和个股收益按同一交易日对齐。"""
    if prices.shape[1] < 121:
        return None
    mask = np.isfinite(prices) & (prices > 0)
    prices = np.where(mask, prices, np.nan)
    first = prices[np.arange(len(prices)), mask.argmax(axis=1)]
    ratios = prices / first[:, None]
    n = mask.sum(axis=0)
    proxy = np.nansum(ratios, axis=0) / np.where(n, n, np.nan)
    sector = proxy[1:] / proxy[:-1] - 1
    stocks = prices[:, 1:] / prices[:, :-1] - 1
    valid = np.isfinite(stocks) & np.isfinite(sector)
    ups = valid & (sector > 0)
    total_up = np.where(ups, sector, 0).sum(axis=1)
    capture = np.where(ups, stocks, 0).sum(axis=1) / np.where(total_up > 0, total_up, np.nan)
    count = valid.sum(axis=1)
    vol = np.sqrt(np.where(valid, stocks**2, 0).sum(axis=1) * 252 / np.maximum(1, count))
    score = np.where((count >= 120) & mask[:, -1], capture + 0.1 * vol, np.nan)
    if not np.isfinite(score).any():
        return None
    best = int(np.nanargmax(score))
    return best, float(capture[best]), float(vol[best]), proxy[n > 0], prices[best, mask[best]]


def build_rows(indices, members, market, names):
    days = sorted(market)
    # 每只股票只读一次；同一股票可属于多个概念。
    prices = {}
    candidates = {}
    for item in indices:
        theme = item.get("name") or ""
        if not theme or any(k in theme for k in bad + REGION):
            continue
        codes = list(
            dict.fromkeys(
                code
                for code in members.get(item.get("ts_code"), []) or []
                if full_code(code) and eligible_name(names.get(code))
            )
        )
        key = nb(theme)
        if len(codes) >= 5 and (key not in candidates or len(codes) > len(candidates[key][1])):
            candidates[key] = (theme, codes)
    rows = []
    for theme, codes in candidates.values():
        for code in codes:
            if code not in prices:
                prices[code] = np.array([market[d].get(code, {}).get("close") for d in days], dtype=float)
        result = leader(np.stack([prices[code] for code in codes]))
        if result is None:
            continue
        i, cap, vol, proxy, series = result
        code = codes[i]
        sector_pct, stock_pct = pct(proxy), pct(series)
        rows.append(
            [
                days[-1],
                cat(theme),
                theme,
                sector_pct,
                names[code],
                code,
                stock_pct,
                round(cap, 2),
                round(vol * 100, 1),
                status(sector_pct),
                status(stock_pct),
                round(float(proxy[-1]), 4),
                round(float(series[-1]), 2),
            ]
        )
    return sorted(rows, key=lambda row: (row[3], row[6]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    market = load_pickle("data/backtest/cache/marketx_live.pkl")
    names = names_on_day(load_pickle("data/alt/v7_security_master.pkl"), max(market))
    rows = build_rows(
        load_pickle("data/ths/ths_index.pkl"),
        load_pickle("data/ths/ths_member.pkl"),
        market,
        names,
    )
    if not rows:
        raise ValueError("板块追踪未生成数据，保留上次输出")
    if not args.dry_run:
        sync_table(TAB, HDR, rows, 2500)
    print(
        json.dumps(
            {
                "tab": TAB,
                "date": rows[0][0],
                "rows": len(rows),
                "low": sum(r[9] == "低位" for r in rows),
                "dry_run": args.dry_run,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
