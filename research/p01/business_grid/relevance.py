"""第 9 项。概念、价格群和经主营或有业务证据的规模龙头须落在同一条边。"""

import math
import re

import numpy as np
import pandas as pd
from numba import njit

from . import peers, themes
from .settings import OUT, check, csv, require

# 别名仅扩展同义业务或直接产品，避免用“电池”证明固态电池、用“AI”证明某厂商。
TERMS = {
    "物联网": "IoT",
    "稀土永磁": "稀土 永磁材料 钕铁硼",
    "智能医疗": "智慧医疗 医疗信息化",
    "固废处理": "固体废物 固体废弃物 固废处置 固废治理",
    "污水处理": "污水治理 废水处理 水污染治理",
    "文化传媒概念": "影视制作 影视剧 电影发行 电视节目 广播电视 广告传媒 文化传播",
    "安防": "视频监控 安全防范",
    "海工装备": "海洋工程装备 海洋工程设备 海洋平台",
    "特钢概念": "特殊钢 特种钢",
    "天然气": "LNG 液化天然气",
    "新能源汽车": "新能源整车 电动汽车 纯电动汽车",
    "智能穿戴": "可穿戴 智能手表 智能手环",
    "手机游戏": "手游 移动游戏",
    "网络安全": "信息安全 网络空间安全",
    "充电桩": "充电设施 充电站 充电设备",
    "乳业": "牛奶 乳制品 奶粉 酸奶 液态奶 乳品 生鲜乳",
    "在线教育": "网络教育 在线学习",
    "民营医院": "医院经营 医院管理 医疗机构 医疗服务 专科医院 综合医院",
    "旅游概念": "景区 旅行社 旅客游览",
    "冷链物流": "冷链 冷藏运输",
    "禽流感": "禽流行性感冒",
    "机器人概念": "机器人",
    "养老概念": "老年护理 养老服务",
    "白酒概念": "茅台酒 五粮液酒 浓香型酒 酱香型酒 清香型酒 大曲酒",
    "黄金概念": "金矿 黄金冶炼 金锭 金条",
    "光伏概念": "太阳能电池 光伏组件",
    "3D打印": "增材制造",
    "医疗器械概念": "医疗设备 医用耗材 医用器械 体外诊断试剂",
    "家用电器": "家电 电冰箱 洗衣机 空调器 厨房电器",
    "汽车电子": "车载电子",
    "氟化工概念": "氟化物 含氟材料 氟制冷剂",
    "小金属概念": "稀有金属 稀散金属",
    "高铁": "高速铁路 高速动车组",
    "无人机": "无人驾驶航空器",
    "大飞机": "大型客机 大型飞机 民用飞机",
    "期货概念": "期货经纪",
    "核电": "核能发电 核电站",
    "水利": "水电工程 水利工程 防洪工程",
    "猪肉": "生猪 肉猪 商品猪 猪屠宰",
    "卫星导航": "北斗 GNSS GPS定位",
    "基因测序": "高通量测序",
    "网络游戏": "网游 在线游戏 移动游戏",
    "风电": "风力发电 风力发电机 风力发电设备 风力发电场 风能发电",
    "跨境电商": "跨境电子商务",
    "钛白粉概念": "二氧化钛",
    "医药电商": "互联网医药 网上药店",
    "车联网(车路协同)": "车路协同 车联网络 V2X",
    "地下管网": "地下管廊 综合管廊 地下管道",
    "军工": "军用 军品 国防装备 军事装备",
    "农机": "农业机械 农用机械 拖拉机 收割机",
    "虚拟现实": "VR设备",
    "锂电池概念": "锂离子电池 锂电材料 锂电正极 锂电负极 锂电池材料",
    "人工智能": "机器学习 深度学习 人工智能算法",
    "量子科技": "量子通信 量子计算",
    "航运概念": "海运 水路运输 水上运输 船舶运输 远洋运输 海上运输 港口运输 远洋 沿海运输 油轮运输",
    "无人驾驶": "自动驾驶 智能驾驶",
    "化债概念(AMC概念)": "不良资产处置 不良资产管理",
    "芯片概念": "集成电路",
    "细胞免疫治疗": "免疫细胞治疗 CAR-T",
    "语音技术": "语音合成 语音识别 语音软件 语音支撑",
    "燃料电池": "氢燃料电池",
    "水泥概念": "水泥熟料",
    "养鸡": "肉鸡 种鸡 蛋鸡 鸡肉",
    "柔性屏(折叠屏)": "折叠屏 柔性显示",
    "农业种植": "农作物种植 粮食种植 种植业",
    "氢能源": "氢能 制氢 储氢 加氢站",
    "眼科医疗": "眼科 眼科医院",
    "生物疫苗": "人用疫苗 疫苗制品",
    "动物疫苗": "兽用疫苗 兽用生物制品",
    "烟草": "卷烟 烟叶",
    "磷化工": "磷肥 磷酸盐 磷矿",
    "金属钴": "钴矿 钴盐 电解钴",
    "数据中心(AIDC)": "数据中心 IDC AIDC",
    "抖音概念(字节概念)": "字节跳动",
    "新型烟草(电子烟)": "电子烟 雾化电子烟",
    "医美概念": "医疗美容 整形美容",
    "煤炭概念": "煤炭 采煤 煤矿 原煤 焦煤 动力煤",
    "钠离子电池": "钠电池 钠离子正极",
    "第三代半导体": "氮化镓 碳化硅 GaN",
    "工业母机": "机床 加工中心",
    "绿色电力": "风力发电 光伏发电 水力发电 太阳能发电",
    "动力电池回收": "废旧锂电池回收 电池梯次利用",
    "东数西算(算力)": "算力 数据中心 IDC",
    "PCB概念": "印制电路板 印刷电路板 印制线路板",
    "民爆概念": "民用爆破 工业炸药 爆破器材",
    "净水概念": "净水器 净水设备",
    "跨境支付(CIPS)": "CIPS",
    "化肥": "复合肥 磷肥 钾肥 氮肥 尿素肥 复混肥",
    "金属镍": "镍矿 镍铁 镍盐 电解镍",
    "金属锌": "锌矿 铅锌 锌锭 电解锌 锌冶炼",
    "金属铅": "铅矿 铅锌 铅锭 铅冶炼 再生铅",
    "金属铜": "铜矿 电解铜 阴极铜 铜冶炼 铜精矿",
    "两轮车": "电动自行车 电动摩托车",
    "生物质能发电": "生物质发电",
    "钙钛矿电池": "钙钛矿",
    "减速器": "减速机 谐波减速 RV减速",
    "先进封装": "芯片封装 集成电路封装 半导体封装",
    "空气能热泵": "空气源热泵",
    "宠物经济": "宠物食品 宠物用品 宠物医疗",
    "创新药": "新药研发 新药的研发",
    "PET铜箔": "复合铜箔",
    "共封装光学(CPO)": "CPO 共封装光学 光电共封装",
    "存储芯片": "存储器芯片 DRAM NAND闪存",
    "液冷服务器": "液冷 散热液冷",
    "MR(混合现实)": "混合现实",
    "减肥药": "减重药 GLP-1 司美格鲁肽",
    "PEEK材料": "聚醚醚酮",
    "飞行汽车(eVTOL)": "eVTOL",
    "低空经济": "无人机 通用航空 通航服务 低空飞行 eVTOL",
    "商业航天": "卫星制造 卫星运营 卫星应用 运载火箭 航天产品 航天器",
    "光纤概念": "光缆 光纤光缆",
    "AI眼镜": "智能眼镜",
    "IP经济(谷子经济)": "谷子经济",
    "DeepSeek概念": "深度求索",
    "雅下水电概念": "雅鲁藏布江下游",
    "MLCC概念": "多层陶瓷电容器 片式多层陶瓷电容器",
}
OVERRIDE = {
    "苹果概念": "苹果公司 苹果产业链 Apple公司",
    "小米概念": "小米集团 小米手机 小米公司",
    "华为海思概念股": "华为海思 海思芯片",
    "煤炭概念": "煤炭 采煤 煤矿 原煤 焦煤 动力煤",
    "黄金概念": "黄金 金矿 黄金冶炼 金锭 金条",
    "AI PC": "AI PC AIPC",
    "华为数字能源": "华为数字能源",
    "百度概念": "百度公司 百度集团",
    "中芯国际概念": "中芯国际",
    "生物疫苗": "人用疫苗 疫苗制品 生物疫苗",
}


def words(data, name):
    base = data.clean(name)
    if name in OVERRIDE:
        extra = OVERRIDE[name].split()
        if name == "AI PC":
            extra = ["AI PC", "AIPC"]
    else:
        extra = [base, *TERMS.get(name, "").split()]
    return list(dict.fromkeys(sorted(extra, key=lambda x: -len(x))))


def mentioned_only(name, kw, clause, before, after):
    """对自述业务补充语境约束。与分项收入的短科目词典分开。"""
    if re.search(
        "进军$|产业链[，,]?向$|保障$|向往$|试图$|仅作为$|还涉及$|计划进入$|拟开展$",
        before,
    ):
        return True
    if re.match(
        "工业基地|集团公司|有限责任公司|生产企业[、，,]|业的伙伴|重大专项|等终端领域|建设推荐品牌",
        after,
    ):
        return True
    if name == "期货概念":
        return bool(
            re.search("为$|英大$|鲁证$", before) or after.startswith("公司提供中间介绍")
        )
    if name == "信托概念":
        return bool(re.search("英大$|牌照|拥有证券", clause) or "牌照" in after)
    if name == "航运概念":
        return bool(re.search("捕捞|捕鱼|渔业", after))
    if name == "养老概念":
        return after.startswith("保险")
    if name == "绿色电力":
        return bool(re.search("设备|机组|零部件|施工|勘测", after))
    if name == "先进封装":
        return kw != "先进封装"
    if name == "煤炭概念":
        return bool(re.match("物流|装备|运输|机械|综合采掘设备|采掘设备", after))
    if name == "民营医院":
        return kw == "医疗服务" and not re.search(
            "医院|眼科|口腔|综合医疗", clause + after
        )
    if name == "商业航天":
        return kw in ("航天产品", "卫星应用") and "商业" not in clause + after
    if name == "文化传媒概念":
        return after.startswith("台、") or "投资者" in after
    if name == "智慧城市":
        return "推荐品牌" in after
    if name == "特钢概念":
        return after.startswith("铁有限")
    if name == "烟草":
        return after.startswith("生产企业")
    if name == "智能家居":
        return "等应用" in after
    return False


def evidence(text, keys, *, profile=None, locations=None):
    if not text:
        return ""
    for kw in keys:
        key = re.escape(kw)
        if kw.isascii():
            key = r"(?<![A-Za-z0-9])" + key + r"(?![A-Za-z0-9])"
        for hit in re.finditer(key, text, flags=re.I):
            before = text[max(0, hit.start() - 12) : hit.start()]
            after = text[hit.end() : hit.end() + 14]
            clause = re.split(
                r"[。；;，,\r\n]", text[max(0, hit.start() - 64) : hit.start()]
            )[-1]
            if profile and mentioned_only(profile, kw, clause, before, after):
                continue
            if re.search(
                "股东|客户名单|参股|供应商名单|投资还涉及|主要客户|投资对象|所持股权|集团旗下|上市公司.*PMI",
                clause,
            ):
                continue
            if after.startswith(("集团", "有限公司", "股份有限公司")):
                continue
            if re.search(
                "不涉及|没有|尚未|尚不|未开展|不从事|不包括|不含|除外|正在布局|逐步向|参股|投资$|布局$|客户|仅限",
                before,
            ):
                continue
            # 公司名称、客户名单、地理位置、所投公司与真实经营业务分开。
            if re.match(
                r"[^，,。；;、（）()]{0,9}(?:有限公司|股份公司)|区域附近|附近|行业中的客户|领域的国际一流客户|的可追溯性|领域拓展|行业用纸",
                after,
            ):
                continue
            if kw == "家电" and before.endswith("国"):
                continue
            if kw == "算力" and before.endswith("高") and after.startswith("智能模组"):
                continue
            if (
                kw
                in (
                    "腾讯",
                    "阿里巴巴",
                    "华为",
                    "小米",
                    "百度",
                    "宁德时代",
                    "英伟达",
                    "富士康",
                    "比亚迪",
                )
                and "、" in before + after
            ):
                continue
            if re.search(
                "采矿权评估|等优质资产|逐步转型为|作为客户|国际一流客户|等各类客户",
                after,
            ):
                continue
            if kw == "煤矿" and re.match("瓦斯治理|及其他矿山投资|首采区采矿权", after):
                continue
            if kw == "航运" and after.startswith("公司、"):
                continue
            if kw == "超导" and before.endswith("西部"):
                continue
            if kw == "稀土" and after.startswith("工业基地"):
                continue
            if kw == "家电" and after.startswith("产品服务"):
                continue
            if kw == "煤化工" and after.startswith("集团"):
                continue
            if locations is not None:
                locations.append(hit.start())
            return kw
    return ""


def excerpt(text, hit, locations=None):
    if not hit:
        return ""
    i = locations[0] if locations else text.lower().find(hit.lower())
    return text[max(0, i - 32) : i + len(hit) + 45]


def business(df, p):
    """逐概念核定主营，同日市值降序决定龙头名次。禁止用行业替代或跨概念借证据。"""
    data, keep, _, _ = themes.source()
    mv = np.load(OUT / "daily_cap.npy", mmap_mode="r")
    member = np.zeros((len(keep), len(p.codes)), np.bool_)
    pairs = pd.read_parquet(OUT / "edges.parquet")
    pairs = pairs.sort_values(["rid", "k"]).reset_index(drop=True)
    info = []
    evidence_rows = []
    for k, (ticker, name) in enumerate(keep):
        members = sorted(data.CM[name])
        keys = words(data, name)
        cols = [p.all_col[c] for c in members if c in p.all_col]
        stock = {p.all_codes[col]: i for i, col in enumerate(cols)}
        n = max(3, min(10, math.ceil(len(members) * 0.10)))
        sub = pairs.loc[pairs.k == k]
        seen = sub.code.unique()
        hits = {}
        for c in members:
            if c in p.col:
                member[k, p.col[c]] = True
            comp = data.comp.get(c, {})
            main = comp.get("main_business") or ""
            intro = comp.get("introduction") or ""
            mp, zp = [], []
            m = evidence(main, keys, profile=name, locations=mp)
            # 去掉常见的公司名称及证券简称，避免“海运”来自公司抬头。
            clean = re.sub(r"^[^，,。；;]{1,55}?股份有限公司", "", intro)
            clean = re.sub(r"[（(](?:简称|以下简[称写])[^）)]{1,50}[）)]", "", clean)
            z = evidence(clean, keys, profile=name, locations=zp)
            hits[c] = (m, z)
            if c in seen and (m or z):
                evidence_rows.append(
                    dict(
                        k=k,
                        code=c,
                        name=name,
                        main_kw=m,
                        intro_kw=z,
                        main_text=excerpt(main, m, mp),
                        intro_text=excerpt(clean, z, zp),
                    )
                )
        times, inv = np.unique(sub.t.to_numpy(), return_inverse=True)
        size = mv[np.ix_(times, cols)]
        rank = np.argsort(np.argsort(-size, axis=1, kind="stable"), axis=1) + 1
        mine = [stock[c] for c in sub.code]
        require(
            np.isfinite(size[inv, mine]).all() and (size[inv, mine] > 0).all(),
            "信号股票总市值缺失",
        )
        actual = rank[inv, mine]
        require(np.array_equal(sub.leader.to_numpy(), actual <= n), "市值龙头名次不符")
        pairs.loc[sub.index, "cap_rank"] = actual
        pairs.loc[sub.index, "max_rank"] = n
        info.append(
            dict(
                k=k,
                name=name,
                code=ticker,
                keys="、".join(keys),
                members=len(members),
                main=sum(bool(v[0]) for v in hits.values()),
                intro=sum(bool(v[1]) for v in hits.values()),
                leader_cap=n,
            )
        )
    csv("business_terms.csv", pd.DataFrame(info))
    proof = pd.DataFrame(evidence_rows)
    csv("business_excerpts.csv", proof)
    pairs["old_text"] = pairs.text
    pairs = pairs.drop(columns=["main_kw", "intro_kw"]).merge(
        proof[["k", "code", "main_kw", "intro_kw"]],
        on=["k", "code"],
        how="left",
        validate="many_to_one",
    )
    pairs[["main_kw", "intro_kw"]] = pairs[["main_kw", "intro_kw"]].fillna("")
    pairs["direct"] = pairs.main_kw != ""
    pairs["leading"] = pairs.leader & (pairs.intro_kw != "")
    pairs["cap_rank"] = pairs.cap_rank.astype(int)
    pairs["max_rank"] = pairs.max_rank.astype(int)
    pairs["qualified"] = pairs.direct | pairs.leading
    require(
        not set(pairs.loc[pairs.qualified & (pairs.code == "002342.SZ"), "k"])
        & {i for i, (_, name) in enumerate(keep) if name == "白酒概念"},
        "索具业务误纳白酒",
    )
    return pairs, member


@njit(cache=True)
def peers_in_theme(rids, themes, signals, rel, cols, times, invalid, state, member):
    count = np.zeros(len(rids), np.int32)
    other = np.full(len(rids), -1, np.int32)
    for i in range(len(rids)):
        t, own = signals[rids[i]]
        wave = rel[rids[i], 0]
        if wave < 0:
            continue
        for j in cols[wave]:
            if j < 0:
                break
            if j == own or invalid[t, j] >= times[wave] or not state[t, j]:
                continue
            if member[themes[i], j]:
                if other[i] < 0:
                    other[i] = j
                count[i] += 1
    return count, other


def attach(pairs, p, member, reg, signals, rel):
    from research.p01.roles.group import prices

    x = pairs.copy()
    rid = x.rid.to_numpy()
    cnt, other = peers_in_theme(
        rid,
        x.k.to_numpy(),
        signals,
        rel,
        reg.cols,
        reg.times,
        reg.invalid,
        prices(p),
        member,
    )
    x["other_n"] = cnt
    x["other"] = np.array([*p.codes, ""])[other]
    x["wave"] = rel[rid, 0]
    x["age"] = rel[rid, 2]
    x["role"] = rel[rid, 1]
    x["link"] = (x.wave >= 0) & (x.age >= 1) & (x.other_n >= 1)
    x["match"] = x.link & x.qualified
    return x


VARIANTS = {
    "joint": "replace",
    "joint_bull": "bull",
    "joint_strict": "strict",
    "joint_fast": "fast",
    "joint_slow": "slow",
    "joint_main": "replace",
    "joint_two": "replace",
    "joint_four": "replace",
    "joint_cap": "replace",
    "joint_lead": "replace",
    "joint_top2": "top2",
    "joint_visible": "replace",
    "joint_vol": "official_vol",
    "joint_250": "full250",
    "joint_role": "replace",
}


def choose(q, mode):
    x = q
    if mode == "joint_main":
        x = q[q.direct]
    if mode == "joint_two":
        x = q[q.other_n >= 2]
    if mode == "joint_four":
        x = q[q.other_n >= 4]
    if mode == "joint_role":
        x = q[q.role > 0]
    if mode == "joint_visible":
        x = q[q.observed]
    if mode == "joint_cap":
        x = q.assign(match=q.link & (q.direct | q.leader))
    if mode == "joint_lead":
        x = q[q.direct | (q.leading & ((q.role & 1) > 0))]
    selected = themes.pick(x, VARIANTS[mode])
    add = x.set_index(["rid", "k"])[
        [
            "direct",
            "leading",
            "cap_rank",
            "max_rank",
            "other_n",
            "other",
            "wave",
            "age",
            "role",
            "link",
            "qualified",
        ]
    ]
    selected = (
        selected.reset_index()
        .join(add, on=["rid", "k"], validate="one_to_one")
        .set_index("rid")
    )
    if mode != "joint_cap":
        require(selected.qualified.all(), "业务不合格")
    require(selected.link.all() and (selected.other_n >= 1).all(), "缺少同概念同伴")
    return selected


def main():
    check()
    p, base = peers.load_panel()
    df = pd.read_parquet(OUT / "universe.parquet")
    signals = df[["t", "j"]].to_numpy(np.int32)
    pairs, member = business(df, p)
    np.save(OUT / "members.npy", member)
    pairs.to_parquet(OUT / "proof.parquet", index=False)
    for book in peers.BOOKS:
        reg = peers.registry(p, peers.waves_for(p, base, book))
        rel = peers.group.relations(
            reg.cols, reg.mask, reg.times, reg.invalid, signals, 1, 120
        )
        x = attach(pairs, p, member, reg, signals, rel)
        x.to_parquet(OUT / f"joint_edges_{book}.parquet", index=False)
        for mode in VARIANTS:
            q = choose(x, mode)
            q.to_parquet(OUT / f"chosen_{book}_{mode}.parquet")
            print(book, mode, len(q), int(q.direct.sum()), flush=True)


if __name__ == "__main__":
    main()
