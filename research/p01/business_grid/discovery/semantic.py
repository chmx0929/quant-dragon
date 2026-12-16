"""逐个复核财务分项与概念的词义。原始分类保留用于审计，后续只读修订版。"""

from contextlib import contextmanager
from unittest.mock import patch
import re
import unicodedata

import numpy as np
import pandas as pd
from . import earnings, lagged
from .. import disclosures, receipts
from ..settings import OUT, require
from .common import ROOT, init, table, dump, digest

DIR = ROOT / "reviewed"
FILES = DIR / "filings"
LINKS = DIR / "membership"

# 完整分项语义优先。含主题词的其他产品、设备销售与混合分部不视为独立收入。
EXCLUDE = {
    "稀土永磁": "发光|荧光|光纤|催化|稀土化工",
    "云计算": "云计算业务:网络游戏|凌云服务",
    "煤化工概念": "副产品",
    "固废处理": "焚烧烟气",
    "污水处理": "污水泵",
    "文化传媒概念": "有线电视(?:光纤|电缆|工程)|传媒安|广播电视设备|有线电视设备|广告设备",
    "特钢概念": "不锈钢(?:泵|器皿|真空|厨具|水槽|保温|液压|装饰|护栏|炉具)|不锈钢非",
    "天然气": "保温|聚氨酯|外贸LNG|运输|天然气机|气门|车载|发动机|催化剂|设备|装置|安装管网|液化模块|LNG模块|天然气发电|气瓶",
    "乳业": "豆奶|包装|淡奶粉",
    "旅游概念": "房地产|旅游文创|旅游休闲船艇|船舶制造|景区空间|酒店饮食|酒店餐饮|旅游餐饮",
    "白酒概念": "酒糟|饲料",
    "黄金概念": "五金|冶金矿|合金锭|电解金属|黄金等副产品|黄金租赁",
    "光伏概念": "未使用|处置收入|半导体用单晶硅片|光伏风电",
    "医疗器械概念": "钣金|结构件|医疗器械物流|医疗器械租赁|医疗器械包装|医疗设备部件",
    "家用电器": "拆解|中央空调工程|商用空调|家电玻璃|家电涂料|家电阻燃|冰箱门|洗衣机减|配套塑料|冰箱塑|空调客|汽车空调",
    "氟化工概念": "注射|药品|原料药|甲素",
    "高铁": "媒体",
    "网络游戏": "非网络游戏",
    "风电": "风电及工程机械",
    "PPP概念": "利息",
    "军工": "军工医|军品民|核电军工|军工核电",
    "农机": "座椅",
    "航运概念": "罐箱|智慧航运|航运信息|船舶出租|油轮出租|集装箱运输设备|集装箱运输车辆",
    "芯片概念": "基因芯片|生物芯片|芯片卡|晶体振荡|芯片承载",
    "啤酒概念": "啤酒花|啤酒瓶|啤酒设备|啤酒酿造设备",
    "水泥概念": "水泥缓凝|水泥窑|水泥构件|水泥注|水泥技术|水泥用|水泥建材|水泥生产线",
    "消费电子概念": "涂料|铝合金|高端消费电子领域:其他",
    "农业种植": "口腔|牙科|种植体|种植牙|林木|牙种|农作物等非主",
    "磷化工": "注射|胞苷|腺苷|克林霉素|双磷酸|正极材料|磷酸铁|电池|药物",
    "流感": "交流感|电流感|流感嗜血杆菌|流感应|流感测",
    "煤炭概念": "非煤|煤机|煤矿(?:安全|装备|托管|井下|顶板)|煤炭(?:发电|电力|洗选装备|安全|系统|铁精粉|化工|等大宗|焦炭)|运输|能源物流|仓储|煤炭及相关制品|煤炭副产品|煤炭附产品",
    "物业管理": "物业管理房地产销售",
    "工业母机": "其他业务|机床工具|机床材料|机床配件|机床铸件|零部件",
    "绿色电力": "证书|维修|系统|设备|塔架|水冷|预测|传动|机组|滚动开发|开发业务|BT业务|产品及服务|相关服务|工程|建设|电站开发",
    "东数西算(算力)": "温控|算力贸易|网络营销",
    "净水概念": "纯净水销售",
    "化肥": "化肥助|化肥化工|化肥相关|化肥合|化肥水泥",
    "粮食概念": "白酒|仓储信息化|行业.*设备",
    "维生素": "斑蝥酸|注射液",
}
COMMON = "非主营|非主业|所持股权|已终止|闲置|未使用|股权投资收益|其他业务$|撤销|不涉及|非相关"
EXACT_NEG = {
    "黄金概念": {"合金锭", "金矿产品贸易", "黄金等副产品"},
    "天然气": {"成品油及销售天然气"},
    "水泥概念": {"水泥制品"},
}


def rejected(name, item):
    text = unicodedata.normalize("NFKC", str(item)).replace(" ", "")
    if re.search(COMMON, text):
        return "不单独确认主营"
    if text in EXACT_NEG.get(name, ()):
        return "非单一业务口径"
    if name in EXCLUDE and re.search(EXCLUDE[name], text, re.I):
        return "其他词义、混合分部或间接配套"
    if name == "黄金概念" and not re.search(
        "黄金|金精矿|金锭|金条|矿产金|金矿|合质金|标准金|冶炼金|成品金|足金|电解金$|^金(?:产品)?$",
        text,
    ):
        return "黄金产品证据不足"
    if name == "稀土永磁" and not re.search("钕铁硼|永磁|磁材", text):
        return "仅可证实稀土原料或回收"
    return ""


def filtered():
    book = pd.read_csv(earnings.DIR / "inventory.csv", dtype={"period": str}).set_index(
        ["period", "source"]
    )
    with patch.object(disclosures, "file", earnings.source):
        data = pd.concat(
            [
                receipts.period_data(t, book)
                for t in sorted(set(earnings.OLD + disclosures.PERIODS))
            ],
            ignore_index=True,
        )
    data = data[data.code.str.match(r"^(?:[036]\d{5})\.(?:SH|SZ)$")].copy()
    raw = pd.read_parquet(earnings.DIR / "mapping.parquet")
    raw["reject"] = [rejected(t.concept, t.bz_item) for t in raw.itertuples()]
    require(
        raw.loc[raw.bz_item.eq("五金矿产"), "reject"].ne("").all(), "术语歧义未拦截"
    )
    counts = data.groupby("bz_item").size()
    raw["occurrences"] = raw.bz_item.map(counts)
    table(FILES / "dictionary.csv", raw)
    mapped = raw[raw.reject.eq("")].drop(columns=["reject", "occurrences"])
    table(FILES / "mapping.parquet", mapped)
    sales = data.merge(mapped, on="bz_item", how="inner")
    sales = (
        sales.sort_values(
            ["period", "k", "code", "bz_sales", "bz_code", "bz_item"],
            ascending=[True, True, True, False, False, True],
            kind="stable",
        )
        .drop_duplicates(["period", "k", "code"])
        .reset_index(drop=True)
    )
    sales["valid"] = ~(
        (sales.code == "603199.SH")
        & (sales.period == "20230630")
        & (sales.bz_item == "索道缆车业务")
    )
    sales["id"] = np.arange(1, len(sales) + 1)
    require(
        sales.announced.gt(sales.period).all() and sales.bz_sales.gt(0).all(),
        "财报披露或分项金额有误",
    )
    original = pd.read_parquet(earnings.DIR / "receipts.parquet")
    same = ["period", "k", "code", "bz_item", "bz_sales"]
    changed = original.merge(sales[same], on=same, how="left", indicator=True)
    changed = changed[changed._merge.eq("left_only")].drop(columns="_merge")
    changed["reject"] = [rejected(t.concept, t.bz_item) for t in changed.itertuples()]
    require(changed.reject.ne("").all(), "没有记载的删除")
    static = pd.read_parquet(OUT / "financial_evidence.parquet")
    affected = changed.merge(static[same], on=same)
    table(FILES / "withdrawn.csv", changed)
    table(FILES / "prior_overlap.csv", affected)
    dest = FILES / "receipts.parquet"
    table(dest, sales)
    info = dict(
        items=len(data),
        retained=len(sales),
        removed=len(changed),
        replaced=len(sales) - len(original) + len(changed),
        products=len(mapped),
        excluded=len(raw) - len(mapped),
        earlier=len(affected),
        periods=sales.period.nunique(),
        stocks=sales.code.nunique(),
        themes=sales.k.nunique(),
        sha256=digest(dest),
    )
    dump(FILES / "summary.json", info)
    print(info, flush=True)


@contextmanager
def use():
    with patch.object(earnings, "DIR", FILES), patch.object(lagged, "DIR", LINKS):
        yield


def main():
    init()
    filtered()


if __name__ == "__main__":
    main()
