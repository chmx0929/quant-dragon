"""当前目录过滤、同轮多股多角色、周更表资格和扩容。仅使用合成输入。"""

import pytest

from research.theme_intraday import library_filter, library_table, role_rules
from scripts.feishu_theme_core_sync import ensure_room


@pytest.mark.parametrize(
    "theme",
    [
        "佛山",
        "佛山指数",
        "乌鲁木齐",
        "临沂",
        "兰州",
        "包头",
        "中山",
        "东莞",
        "东莞市",
        "湖北",
        "贵州省指数",
        "市属地方国企",
        "长三角一体化",
        "自贸区",
        "成都都市圈",
        "环线城市群",
        "横琴新区",
        "海峡两岸",
        "西部大开发",
        "自由贸易港",
        "共同富裕示范区",
        "一带一路",
        "中俄贸易概念",
        "特色小镇",
        "全收益",
        "指数增强",
        "样本股",
        "成分股",
        "成份股",
        "主题（Ａ 股）",
        "半导体Ⅱ",
        "新能源Ⅲ",
        "化学制药Ⅳ",
        "同花顺AI",
        "上证180",
        "上证50",
        "上证380",
        "中证500",
        "中字头",
        "中特估",
        "A50",
        "Ａ５００",
        "金仓",
        "红利",
        "小市值",
        "茅指数",
        "宁组合",
        "一元股",
        "低价股",
        "高价股",
        "百元股",
        "微盘股",
        "大小盘",
        "超大盘",
        "低市盈率",
        "高市盈率",
        "低市净率",
        "高市净率",
        "低估值",
        "高估值",
        "低盈利",
        "高盈利",
        "低动量",
        "高动量",
        "高股息精选",
        "2026中报预增",
        "业绩预增",
        "预亏",
        "扭亏",
        "减持",
        "增持",
        "回购",
        "解禁",
        "历史新高",
        "昨日涨停",
        "成交",
        "换手",
        "振幅",
        "资金",
        "龙虎榜",
        "次新股",
        "高送转",
        "举牌",
        "参股",
        "定增",
        "增发",
        "基金重仓",
        "Qfii",
        "社保",
        "保险",
        "互联网保险",
        "保险重仓",
        "券商重仓",
        "沪股通",
        "深股通",
        "MSCI",
        "富时",
        "标普",
        "国家大基金持股",
        "股权转让",
        "员工持股",
        "*ST",
        "",
        None,
    ],
)
def test_current_catalog_rejects_unwanted_classifications(theme):
    assert library_filter.excluded(theme)
    assert library_filter.excluded(theme, "885000.TI", {"885000.TI": "N"})


def test_explicit_exception_and_label_boundaries():
    assert not library_filter.excluded(
        "同花顺算力主题精选", "700003.TI", {"700003.TI": "BB"}
    )
    assert library_filter.excluded("同花顺算力主题精选指数")
    assert library_filter.excluded("AI应用", "785123.TI")
    assert library_filter.excluded("任意名称", "886042.TI", {"886042.TI": "R"})
    for theme in [
        "储能",
        "智慧城市",
        "机器人概念",
        "证券",
        "MiniLED",
        "重组蛋白",
        "工业母机",
    ]:
        assert not library_filter.excluded(theme, "885000.TI")


def test_overlapping_roles_keep_ties_without_allocating_single_seats():
    rows = [
        dict(
            code=str(i),
            gain=0.15 if i < 3 else 0.085,
            end_gain=0.1 if i < 3 else 0.07,
            surge=0.1 if i < 3 else 0.04,
            avg_amt=100 if i < 3 else 40,
            first=2 if i == 0 else 3,
        )
        for i in range(15)
    ]
    masks = role_rules.assign(rows, 0.10)
    assert masks[:3] == [7, 15, 15]
    assert masks[3:] == [8] * 12
    assert role_rules.names(15) == ["龙头", "中军", "弹性", "小弟"]
    assert role_rules.assign(list(reversed(rows)), 0.1) == list(reversed(masks))
    with pytest.raises(ValueError, match="重复"):
        role_rules.assign(rows + [rows[0]], 0.1)


def test_listing_dates_and_confirmed_groups_are_respected(monkeypatch):
    monkeypatch.setattr(library_table, "eligible", lambda m, c, d: c != "bad")
    monkeypatch.setattr(library_table, "stock_name", lambda m, c, d: c)
    monkeypatch.setattr(library_table, "manual", {"样例": [("龙头", "hand")]})

    def wave(day, stocks, name="样例"):
        return dict(
            code="885000.TI",
            theme=name,
            start=day,
            peak=day,
            confirmed=day,
            cores=[dict(role=r, code=c) for r, c in stocks],
        )

    data = [
        wave(
            "20230606", [("龙头", "A"), ("小弟", "A"), ("小弟", "B"), ("小弟", "bad")]
        ),
        wave("20230607", [("小弟", "B"), ("弹性", "B"), ("小弟", "C")]),
        wave("20230610", [("龙头", "later")]),
        wave("20230606", [("小弟", "city")], "佛山"),
        wave("", [("小弟", "unverified")]),
    ]
    rows = library_table.build_rows(data, {"through": "20230607"}, "20230607")
    pairs = {(r[1], r[2]): r for r in rows}
    assert len(pairs) == len(rows) == 6
    assert ("小弟", "A") in pairs and ("龙头", "A") in pairs
    assert pairs["龙头", "A"][4] == "20230606~20230606"
    assert pairs["龙头", "hand"][4] == "仅人工"
    assert pairs["弹性", "B"][-1] == 2
    with pytest.raises(ValueError, match="过期"):
        library_table.build_rows(data, {"through": "20230606"}, "20230607")


def test_expand_display_without_deleting_or_overwriting_other_columns():
    tab = {
        "sheet_id": "local",
        "grid_properties": {"row_count": 1000, "column_count": 9},
    }
    calls = []

    def api(*args):
        calls.append(args)

    assert ensure_room(api, "offline", tab, 1000) == 1000 and not calls
    assert ensure_room(api, "offline", tab, 12101) == 1000
    assert [c[2]["dimension"]["length"] for c in calls] == [5000, 5000, 1101]
    assert all(
        c[0] == "POST"
        and c[1] == "offline/dimension_range"
        and c[2]["dimension"]["majorDimension"] == "ROWS"
        for c in calls
    )
    for malformed in (
        None,
        {},
        {"sheet_id": "x", "grid_properties": {"row_count": 1000, "column_count": 4}},
    ):
        with pytest.raises(ValueError):
            ensure_room(api, "offline", malformed, 2000)
    assert len(calls) == 3
