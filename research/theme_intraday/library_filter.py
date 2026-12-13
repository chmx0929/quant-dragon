"""用于现行角色库、展示和新增研究的统一过滤器。旧 corelab 的输入口径留在 core_filter。"""

from __future__ import annotations

import re
import unicodedata

from .core_filter import CLASS, REGION, REGION_EXTRA, TYPE_EXCLUDE, TYPE_KEEP

# 与输入文件分离。快照缺 type、没有“市”或“指数”后缀时也能拦截城市名称。
CITIES = frozenset(
    """
上海 上饶 东莞 东营 中山 临沂 乌鲁木齐 乐山 佛山 保定 克拉玛依 兰州 包头 北京 北海 南京
南宁 南平 南昌 南通 南阳 厦门 台州 合肥 吉林 呼和浩特 咸阳 哈尔滨 唐山 嘉兴 大连 天津
太原 威海 孝感 宁波 安阳 宜宾 宜昌 宜春 宝鸡 宣城 宿迁 岳阳 常州 常德 平顶山 广州 廊坊
徐州 德州 德阳 惠州 成都 扬州 拉萨 揭阳 新余 无锡 昆明 景德镇 杭州 柳州 株洲 桂林 梅州
武汉 汕头 江门 沈阳 沧州 泉州 泰安 泰州 洛阳 济南 济宁 海口 淄博 深圳 温州 湖州 湘潭
滁州 滨州 漳州 潍坊 潮州 烟台 焦作 珠海 益阳 盐城 石家庄 福州 绍兴 绵阳 聊城 肇庆 芜湖
苏州 荆州 荆门 蚌埠 衢州 襄阳 西宁 西安 许昌 贵阳 赣州 连云港 遂宁 邢台 郑州 郴州 重庆
金华 铜陵 银川 锦州 镇江 长春 长沙 青岛 鞍山 韶关 马鞍山 黄石 龙岩 新乡 东北 华北 华东
华南 华中 西北 西南
""".split()
)
REGIONAL = (
    *REGION,
    *REGION_EXTRA,
    "地方国企",
    "自贸港",
    "自由贸易区",
    "经济特区",
    "大湾区",
    "长江经济带",
    "振兴东北",
    "区域发展",
    "开发区",
    "沿海经济",
    "一带一路",
    "特色小镇",
    "中俄贸易",
)
INDEX = (
    "指数",
    "成份股",
    "成分股",
    "样本股",
    "全收益",
    "(A股)",
    "同花顺",
    "上证",
    "中证",
    "深证",
    "国证",
    "中字头",
    "中特估",
    "金仓",
    "红利",
    "宁组合",
    "A50",
    "沪深300",
    "科创50",
    "宽基",
    "MSCI",
    "富时",
    "标普",
    "沪股通",
    "深股通",
)
OTHER = (
    "持股",
    "重仓",
    "社保",
    "保险",
    "业绩",
    "养老金",
    "高ROE",
    "高成长股",
    "低市值",
    "低波动",
    "低换手",
    "PE股",
    "破发",
    "送转",
    "近期",
    "百日新高",
    "创收盘新高",
    "新高股",
    "连板",
    "炸板",
    "首板",
    "超跌股",
    "高贝塔",
    "股性",
    "上市首",
    "高商誉",
    "一季报",
    "三季报",
    "季报",
    "预降",
    "亏损股",
    "高应收",
    "股息",
    "拟并购",
    "并购重组",
    "重组概念",
    "国企改革",
    "国资改革",
    "央企改革",
    "地方国资",
    "控股股东",
    "行业龙头",
    "专精特新",
    "独角兽概念",
    "超级品牌",
    "人民币贬值受益",
    "俄乌冲突",
    "双十一",
    "复牌",
    "停牌",
    "股份回售",
    "员工激励",
    "股权激励",
    "股东人数",
    "新三板",
)
STATIC_CLASS = tuple(x.replace(" ", "").upper() for x in CLASS if x != "ST")


def exclusion_reason(name, code="", types=None):
    """空名称拒绝。先识别罗马数字，再规范全角、空白和大小写，避免 NFKC 丢失层级。"""
    if not isinstance(name, str) or not name.strip():
        return "缺少名称"
    if re.search("[ⅡⅢⅣⅱⅲⅳ]", name):
        return "指数/层级"
    key = re.sub(r"[\s\u200b\ufeff]+", "", unicodedata.normalize("NFKC", name)).upper()
    if key in TYPE_KEEP:
        return ""
    if (
        any(v in key for v in REGIONAL)
        or key in CITIES
        or any(
            key.startswith(v)
            and key[len(v) :]
            in (
                "市",
                "板块",
                "地区",
                "概念",
                "本地股",
                "国资",
                "国企",
                "市属国资",
                "国资改革",
            )
            for v in CITIES
        )
    ):
        return "地域/城市"
    if any(v in key for v in INDEX) or re.search(
        r"(?<=[\u4e00-\u9fff])(?:II|III|IV)$", key
    ):
        return "指数/成分/宽基"
    if (
        any(v in key for v in (*STATIC_CLASS, *OTHER))
        or re.search(r"(^|[^A-Z])ST($|[^A-Z])", key)
        or key
        in {
            "保险持仓",
            "股票分类",
            "证券分类",
            "外国公司",
            "中船系",
            "中信系",
            "光大系",
        }
    ):
        return "分类/事件/估值"
    typ = str((types or {}).get(code, "")).strip().upper()
    if typ in TYPE_EXCLUDE:
        return "类别-" + typ
    if re.fullmatch(r"\d{6}\.TI", str(code)) and not str(code).startswith(
        ("881", "884", "885", "886")
    ):
        return "非A股行业或主题代码"
    return ""


def excluded(name, code="", types=None):
    return bool(exclusion_reason(name, code, types))
