#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 消息 → 题材 映射层（政策/利好驱动选股的入口）。

为什么需要这一层
----------------
在 2026-09-30 之前，整条选股链路是**量价驱动**的：

    ladder（涨停梯队） → 题材名 → theme_pick → candidate.screen → low_absorb → levels

`data/news/news_<date>.jsonl` 每天都在写（2026-09-30 有 4,306 条，其中 positive 1,266 条），
但**没有任何下游消费者** —— 把整个 `data/news/` 移走后重跑 theme_pick，输出逐位一致。
即「政策利好」对推荐结果**零影响**，这与项目初衷（因为政策或利好去触发选股）不符。

本模块补上缺失的那一环：**把消息翻译成题材名**，让 `theme_pick` 可以从消息拿题材。

设计要点（每一条都对应一次实测教训）
------------------------------------
1. **门槛：positive 且命中政策工具**（用户 2026-09-30 定稿）。
   仅 `sentiment=='positive'` 不够 —— 1,266 条里大量是个股公告利好，
   与"政策主题材"无关。必须命中 `POLICY_TOOLS`（贴息/降准/PSL/再贷款/专项债…）
   或 `STRONG_POSITIVE` 政策短语。

2. **分层：strong vs weak**（用户 2026-09-30 定稿）。
   - `strong` = 命中 STRONG_POSITIVE（国常会/政治局会议/万亿/首次…）
     或（权威机构 POLICY_HINT + 政策工具）—— 允许**不等涨停**直接进入选股；
   - `weak` = 仅一般政策工具命中 —— 仍要求 ladder 有涨停确认（现状逻辑）。
   理由：强信号本身就是资金启动的充分条件（政策首日），弱信号需要量价确认。

3. **题材名必须是同花顺概念指数真名**。
   `stage.classify(theme, date)` 内部会 `find_ths_index(pro, theme)` 模糊匹配，
   传一个编出来的名字进去 → 匹配失败 → `题材指数数据缺失` → 该题材直接作废。
   因此本模块的词典**只写能命中 88x/86x 概念段的名字**。

4. **必须避开 700 段行业指数**（陷阱 134 的根因）。
   `find_ths_index("房地产")` 会返回 `700311.TI 房地产(A股)`（申万段，106 只），
   该指数口径偏宽、无炒作含义。本模块在候选里**优先 88x/86x 段**，
   并显式写出概念段真名（如"房地产开发"→ 需要实际校验）。

5. **别名表要全**（陷阱 134 实例）。
   别名漏词会把整条消息挂到**错误板块**：只有「房贷贴息」没有「购房贴息」时，
   购房贴息消息落不到房地产，反而可能被"购房"→"地下管网"之类的误伤命中。
   故本表对同一语义给出多个写法，且**长词优先**匹配（避免短词抢先）。

用法
----
    from quant.news.theme_map import build_map
    mp = build_map("20260930")
    print(mp["themes"])      # {题材名: {count, strong, max_score, ...}}
    print(mp["strong_themes"])  # 可不等涨停的题材名列表
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import NEWS_DIR  # noqa: E402
from quant.news.sentiment import (  # noqa: E402
    EXPECTATION_WORDS,
    POLICY_CONTEXT,
    POLICY_HINT,
    POLICY_SETTLED,
    STRONG_POSITIVE,
    _NOT_SETTLED,
    label_policy_tools,
)

# ---------------- 领域词典：语义标签 -> (同花顺题材名, 触发词元组) ----------------
#
# ★ 结构说明：
#   key   = 内部语义标签（用于回溯"这条消息被归到哪一类"）
#   value = (题材名, 触发词元组)
#     题材名  —— **必须是 find_ths_index 能命中的概念名**，且优先 88x/86x 概念段
#     触发词  —— 任一命中即归入该题材；**长词优先**（匹配时按长度降序）
#
# ★ 维护纪律：新增触发词时必须实际跑一次 `find_ths_index(pro, 题材名)` 验证命中，
#   否则该条映射等于死代码（消息被归类了，但题材选不出来）。
#
# ★ 覆盖范围（2026-10-23 盘点并补齐，避免「消息驱动只覆盖 8 个题材」被误读）：
#   本表 = **消息驱动路径能发现题材的全部入口**（`_map_themes` 匹配不到 ⇒ 该政策
#   消息被丢弃，见 build_map 的 `if not labels: continue`）。
#   当前 **28 个领域 → 26 个题材**（10 原有 + 4 P0 + 14 P1/P2，2026-10-23 补齐）：
#   房地产/银行/东数西算/家用电器/新能源汽车/证券/水利/半导体
#   + 低空经济/并购重组/人工智能/数据要素（P0）
#   + 商业航天/氢能源/储能/创新药/信创/国企改革/固态电池/机器人/养老/粮食/军工/
#     跨境电商/旅游/辅助生殖(生育)（P1/P2）。
#
#   ⚠️ 剩余未覆盖（低频/非政策，可后补）：房地产收储/城中村改造（并入「房地产」触发词）、
#   光伏（find_ths_index 只命中「光伏建筑一体化」，题材名不干净，暂不补）、
#   卫星互联网独立指数不存在（已并入「商业航天」）。
#   ★ 兜底：即便有遗漏，`llm_judge`（方案 C）会在关键词匹配不到时用 LLM 语义补上，
#     并落 `llm_discovered` 提示（未回测、不进选股闸门）。
DOMAIN_MAP: dict[str, tuple[str, tuple[str, ...]]] = {
    # ---- 房地产 / 购房（2026-09-29 购房贴息政策的直接受益方）----
    # ★ 题材名校正（实测 find_ths_index）：
    #   "房地产开发" 只命中 861292.TI（10 只）—— 太窄，会漏掉大部分地产股；
    #   "房地产"     命中 881153.TI 房地产（88 只，概念段）—— 这才是要的口径。
    "购房贴息": ("房地产", (
        "购房贴息", "房贷贴息", "居民购房贷款贴息", "个人住房贷款贴息",
        "购房贷款贴息", "住房贷款贴息", "贴息购房", "首套住房贷款",
        "现房销售", "预售资金监管", "购房补贴", "稳楼市", "楼市",
    )),
    "公积金": ("房地产", (
        "公积金贷款", "住房公积金", "公积金提取", "公积金政策",
    )),
    # ---- 银行（贴息经办方）----
    "银行贴息经办": ("银行", (
        "免申即享", "经办银行", "商业性个人住房贷款", "银行红利",
    )),
    # ---- 算力 / 数据中心（PSL 支持"六张网"，含算力网）----
    # ★ 题材名校正：写 "东数西算(算力)" 会命中失败 —— find_ths_index 用
    #   `str.contains(keyword)` **默认按正则解释**，括号被当成捕获组 → 搜不到。
    #   用无括号的 "东数西算" 即可模糊命中 `东数西算(算力)(885957.TI, 409只)`。
    "算力基建": ("东数西算", (
        "算力网", "六张网", "东数西算", "算力", "智算", "数据中心",
        "AIDC", "超算",
    )),
    # ---- 光模块 / CPO（2026-10-23 补：算力硬件核心，光通信龙头景气利好盲区）----
    # ★ 题材名用「CPO」而非「光模块」—— find_ths_index("光模块"/"光通信"/"光器件")
    #   均无命中，只有「共封装光学(CPO)」886033.TI（204 只）。触发词覆盖光通信全链条。
    "光模块": ("CPO", (
        "光模块", "CPO", "光通信", "光器件", "硅光", "800G", "1.6T",
        "光芯片", "高速光模块", "共封装光学",
    )),
    # ============ 2026-10-23 补第一批：算力硬件 + AI 产业链（政策/景气驱动）============
    # 题材名均 find_ths_index 验证命中；别名触发词映射到父题材（HBM→存储、碳化硅→第三代…）。
    "存储芯片": ("存储芯片", (
        "存储芯片", "HBM", "DRAM", "NAND", "高带宽内存",
    )),
    "汽车芯片": ("汽车芯片", (
        "汽车芯片", "车规芯片", "IGBT", "车用芯片",
    )),
    "第三代半导体": ("第三代半导体", (
        "第三代半导体", "碳化硅", "氮化镓", "SiC", "GaN",
    )),
    "光刻机": ("光刻机", (
        "光刻机", "光刻设备",
    )),
    "光刻胶": ("光刻胶", (
        "光刻胶",
    )),
    "先进封装": ("先进封装", (
        "先进封装", "Chiplet", "chiplet",
    )),
    "半导体设备": ("半导体设备", (
        "半导体设备", "刻蚀", "薄膜沉积", "EDA", "电子特气",
        "湿电子化学品", "靶材", "溅射靶材",
    )),
    "PCB": ("PCB概念", (
        "PCB", "覆铜板", "CCL", "电路板",
    )),
    "MLCC": ("MLCC概念", (
        "MLCC", "被动元件", "片式电容",
    )),
    "超级电容": ("超级电容", (
        "超级电容",
    )),
    "铜箔": ("PET铜箔", (
        "铜箔", "锂电铜箔",
    )),
    "光纤": ("光纤概念", (
        "光纤", "光缆",
    )),
    "5G": ("5G", (
        "5G-A", "5.5G", "5G",
    )),
    "6G": ("6G概念", (
        "6G",
    )),
    "铜缆高速连接": ("铜缆高速连接", (
        "铜缆高速连接", "高速铜缆", "铜连接",
    )),
    "云计算": ("云计算", (
        "云计算", "边缘计算", "云服务",
    )),
    "液冷服务器": ("液冷服务器", (
        "液冷服务器", "液冷",
    )),
    "机器视觉": ("机器视觉", (
        "机器视觉", "工业视觉",
    )),
    # ============ 2026-10-23 补第二批：新能源/电池/电力 + 军工/低空 ============
    "特高压": ("特高压", (
        "特高压", "高压输电",
    )),
    "智能电网": ("智能电网", (
        "智能电网", "电网改造",
    )),
    "光伏设备": ("光伏设备", (
        "光伏设备", "TOPCon", "光伏电池", "光伏",
    )),
    "风电": ("风电", (
        "风电", "风电设备", "风机", "海上风电",
    )),
    "核电": ("核电", (
        "核电", "核电设备", "核能",
    )),
    "可控核聚变": ("可控核聚变", (
        "可控核聚变", "核聚变", "人造太阳",
    )),
    "绿色电力": ("绿色电力", (
        "绿色电力", "绿电", "水电", "绿电交易",
    )),
    "锂电池": ("锂电池", (
        "锂电池", "锂电", "磷酸铁锂",
    )),
    "钠离子电池": ("钠离子电池", (
        "钠离子电池", "钠电池",
    )),
    "钒电池": ("钒电池", (
        "钒电池", "液流电池", "全钒液流",
    )),
    "钙钛矿电池": ("钙钛矿电池", (
        "钙钛矿", "钙钛矿电池",
    )),
    "HJT电池": ("HJT电池", (
        "HJT", "异质结", "HJT电池",
    )),
    "BC电池": ("BC电池", (
        "BC电池", "背接触电池",
    )),
    "军民融合": ("军民融合", (
        "军民融合", "军转民",
    )),
    "航空发动机": ("航空发动机", (
        "航空发动机", "航空", "航天航空", "航空航天",
    )),
    "大飞机": ("大飞机", (
        "大飞机", "C919", "国产大飞机",
    )),
    "海工装备": ("海工装备", (
        "海工装备", "船舶", "船舶制造", "造船",
    )),
    "军工电子": ("军工电子", (
        "军工电子", "军用电子",
    )),
    "毫米波雷达": ("毫米波雷达", (
        "毫米波", "毫米波雷达", "激光雷达",
    )),
    # ============ 2026-10-23 补第三批：消费/金融/基建/医药/金属/化工等 ============
    # 消费
    "白酒": ("白酒", ("白酒",)),
    "啤酒": ("啤酒", ("啤酒",)),
    "预制菜": ("预制菜", ("预制菜",)),
    "猪肉": ("猪肉", ("猪肉", "生猪")),
    "免税店": ("免税店", ("免税店", "免税", "退税商店")),
    "影视院线": ("影视院线", ("影视", "院线", "电影")),
    "游戏": ("游戏", ("游戏", "网络游戏")),
    "体育产业": ("体育产业", ("体育产业", "体育")),
    "白色家电": ("白色家电", ("白色家电", "白电")),
    "智能家居": ("智能家居", ("智能家居",)),
    "化妆品": ("化妆品", ("化妆品", "美妆")),
    "智能穿戴": ("智能穿戴", ("智能穿戴", "可穿戴")),
    "宠物经济": ("宠物经济", ("宠物经济", "宠物")),
    "谷子经济": ("IP经济", ("谷子经济", "IP经济", "盲盒经济")),
    # 金融
    "保险": ("保险", ("保险",)),
    "多元金融": ("多元金融", ("多元金融", "金融科技")),
    "互联网金融": ("互联网金融", ("互联网金融",)),
    "数字货币": ("数字货币", ("数字货币",)),
    "跨境支付": ("跨境支付", ("跨境支付", "CIPS")),
    # 基建
    "基础建设": ("基础建设", ("基础建设", "基建", "铁路基建", "轨道交通", "城市更新")),
    "PPP": ("PPP概念", ("PPP", "REITs")),
    "装配式建筑": ("装配式建筑", ("装配式建筑", "装配建筑")),
    "一带一路": ("一带一路", ("一带一路",)),
    # 医药
    "减肥药": ("减肥药", ("减肥药", "GLP-1")),
    "CRO": ("CRO概念", ("CRO", "CXO", "医药外包")),
    "基因测序": ("基因测序", ("基因测序", "AI制药")),
    "中药": ("中药", ("中药",)),
    "医疗器械": ("医疗器械", ("医疗器械",)),
    "医疗服务": ("医疗服务", ("医疗服务",)),
    "医美": ("医美概念", ("医美",)),
    # 农业
    "生猪养殖": ("生猪养殖", ("养殖", "生猪养殖", "鸡肉", "养殖业")),
    # 交运
    "航运": ("航运", ("航运", "港口", "航运港口")),
    "冷链物流": ("冷链物流", ("冷链物流", "冷链", "快递", "物流")),
    # 环保
    "碳交易": ("碳交易", ("碳交易", "碳市场")),
    "垃圾分类": ("垃圾分类", ("垃圾分类",)),
    # 金属
    "稀土永磁": ("稀土永磁", ("稀土", "稀土永磁", "钨", "锂矿", "小金属")),
    "黄金": ("黄金概念", ("黄金", "贵金属")),
    # 化工
    "磷化工": ("磷化工", ("磷化工", "磷矿")),
    "氟化工": ("氟化工", ("氟化工",)),
    "有机硅": ("有机硅", ("有机硅",)),
    "钛白粉": ("钛白粉", ("钛白粉",)),
    "培育钻石": ("培育钻石", ("培育钻石",)),
    "碳纤维": ("碳纤维", ("碳纤维",)),
    "石墨烯": ("石墨烯", ("石墨烯",)),
    "PEEK材料": ("PEEK材料", ("PEEK", "PEEK材料")),
    # 高端装备
    "工业母机": ("工业母机", ("工业母机", "机床")),
    "3D打印": ("3D打印", ("3D打印", "增材制造")),
    # 汽车
    "无人驾驶": ("无人驾驶", ("无人驾驶", "智能驾驶", "自动驾驶")),
    "一体化压铸": ("一体化压铸", ("一体化压铸",)),
    # 数字科技
    "元宇宙": ("元宇宙", ("元宇宙", "VR", "AR")),
    "量子科技": ("量子科技", ("量子科技", "量子计算")),
    "数字孪生": ("数字孪生", ("数字孪生",)),
    "车联网": ("车联网", ("车联网", "车路云", "车路协同")),
    "Web3.0": ("Web3.0", ("Web3.0", "Web3")),
    # 软件
    "网络安全": ("网络安全", ("网络安全",)),
    "智慧政务": ("智慧政务", ("智慧政务", "财税数字化")),
    "区块链": ("区块链", ("区块链",)),
    # 消费电子
    "AI手机": ("AI手机", ("AI手机",)),
    "AI眼镜": ("AI眼镜", ("AI眼镜",)),
    "OLED": ("OLED", ("OLED",)),
    "MiniLED": ("MiniLED", ("MiniLED", "Mini LED")),
    "MicroLED": ("MicroLED概念", ("MicroLED", "Micro LED")),
    "柔性屏": ("柔性屏", ("折叠屏", "柔性屏")),
    "无线耳机": ("无线耳机", ("无线耳机", "TWS")),
    # ---- 以旧换新 / 消费补贴 ----
    "以旧换新": ("家用电器", (
        "以旧换新", "消费补贴", "消费券", "家电补贴", "汽车补贴",
        "设备更新", "消费品以旧换新",
    )),
    # ---- 新能源车 / 动力电池 ----
    "新能源车电池": ("新能源汽车", (
        "动力电池更新", "新能源公交车", "新能源汽车", "动力电池",
        "充电桩", "换电",
    )),
    # ---- 货币宽松（★ 只认「政策性质」的货币政策，不认日常公开市场操作）----
    # ★ 2026-10-01 修正（重要）：原触发词含 `逆回购`/`MLF`/`流动性`，
    #   但**每日逆回购是央行的常规操作**，不是政策信号 ——
    #   实测后果：`货币宽松` 在一年 241 个交易日里触发 **221 天**（92%），
    #   把「央行开展6120亿元逆回购操作」当成政策题材天天送进选股，
    #   是跨期回测中 B 路径恶化的主因之一（见 MEMORY 纪律 14）。
    #   现在只保留**改变政策立场**的词：降准/降息/LPR 调整/准备金率。
    #   （MLF/逆回购**利率**调整仍算政策，故保留带「利率」的组合词。）
    "货币宽松": ("证券", (
        "降准", "降息", "存款准备金率", "下调LPR", "LPR下调",
        "贷款市场报价利率下调", "下调利率", "中期借贷便利利率",
        "逆回购利率", "下调MLF",
    )),
    # ---- 财政刺激（专项债/特别国债/财政支出）----
    # ★ 题材名校正：同花顺**没有**叫"基建"的题材指数（实测 find_ths_index("基建") = []）。
    #   财政发力的直接受益方向在 A 股炒作里是「水利」（885572，265 只）——
    #   专项债/特别国债的主要投向就是水利与交通基建。这是个**近似映射**，
    #   不是精确对应，报告里必须标注（见 build 输出的 labels 可回溯）。
    "财政刺激": ("水利", (
        "专项债", "特别国债", "超长期特别国债", "财政支出", "赤字率",
        "增发国债", "中央预算内投资",
    )),
    # ---- 资本市场（印花税/两融/平准基金）----
    "资本市场": ("证券", (
        "平准基金", "印花税", "融资融券", "两融", "转融通", "过户费",
        "交易费", "资本市场", "中长期资金入市",
    )),
    # ---- 科技自主可控（再贷款支持）----
    "科技自主可控": ("半导体", (
        "科技创新再贷款", "技术改造再贷款", "自主可控", "进口替代",
        "国产替代", "集成电路", "卡脖子",
    )),
    # ============ 2026-10-23 补 P0：近两年最活跃政策主线（原表缺口）============
    # ★ 触发词纪律同前：长词优先、只用「政策动作/产业名词」完整词，避免裸词误触发
    #   （「逆回购」「万亿」的前车之鉴）；题材名已逐条 `find_ths_index` 验证命中。
    # ---- 低空经济（2024 政府工作报告首提，近两年最活跃政策主线之一）----
    "低空经济": ("低空经济", (
        "低空经济", "飞行汽车", "eVTOL", "电动垂直起降", "通用航空",
        "低空空域", "城市空中交通", "低空物流", "低空旅游", "无人机",
    )),
    # ---- 并购重组（2024-09「并购六条」后的超级主线）----
    # ★ 题材名用「并购重组」而非「股权转让(并购重组)」——后者含括号会被正则误读；
    #   find_ths_index("并购重组") 可命中 885739.TI「股权转让(并购重组)」。
    "并购重组": ("并购重组", (
        "并购重组", "并购六条", "重大资产重组", "资产重组", "借壳上市",
        "资产注入", "跨界并购", "产业并购", "壳资源", "并购基金",
    )),
    # ---- 人工智能（「人工智能+」行动）----
    # ★ 刻意不写裸「AI」——会与「AIDC」「AI眼镜」等既有触发词/题材冲突；
    #   只收「人工智能」全称与模型/应用层的完整词。
    "人工智能": ("人工智能", (
        "人工智能+", "人工智能", "大模型", "智能体", "AIGC",
        "生成式人工智能", "通用人工智能", "具身智能", "AI应用", "多模态",
    )),
    # ---- 数据要素（数据要素市场化 / 数据资产入表）----
    "数据要素": ("数据要素", (
        "数据要素", "数据确权", "数据资产入表", "数据交易", "数据要素市场化",
        "公共数据", "数据产权", "数据要素×",
    )),
    # ============ 2026-10-23 补 P1/P2：产业政策 + 民生/国防（继续补齐缺口）============
    # 题材名均经 `find_ths_index` 验证命中；触发词沿用「完整词、避裸词」纪律。
    # ---- 商业航天 / 卫星互联网 ----
    "商业航天": ("商业航天", (
        "商业航天", "卫星互联网", "低轨星座", "卫星通信", "卫星导航",
        "航天发射", "星网", "北斗导航",
    )),
    # ---- 氢能源 / 燃料电池 ----
    "氢能源": ("氢能源", (
        "氢能", "氢能源", "燃料电池", "绿氢", "加氢站",
        "氢燃料电池", "电解水制氢",
    )),
    # ---- 储能 / 新型电力系统 ----
    "储能": ("储能", (
        "储能", "新型储能", "虚拟电厂", "新型电力系统", "抽水蓄能",
        "电网侧储能",
    )),
    # ---- 创新药 / 生物医药 ----
    "创新药": ("创新药", (
        "创新药", "生物医药", "创新药械", "医保谈判", "生物类似药",
        "创新药获批",
    )),
    # ---- 信创 / 国产软件 ----
    "信创": ("信创", (
        "信创", "国产软件", "国产操作系统", "信息技术应用创新", "国产数据库",
        "信创产业",
    )),
    # ---- 国企改革 / 央企市值管理 ----
    "国企改革": ("国企改革", (
        "国企改革", "央企市值管理", "市值管理考核", "中特估", "央企重组",
        "国有企业改革",
    )),
    # ---- 固态电池 ----
    "固态电池": ("固态电池", (
        "固态电池", "半固态电池", "全固态电池", "硫化物电解质",
    )),
    # ---- 机器人（人形机器人）----
    "机器人": ("机器人", (
        "人形机器人", "工业机器人", "机器人", "机器狗",
    )),
    # ---- 养老 / 银发经济 ----
    "养老": ("养老概念", (
        "养老", "银发经济", "长期护理", "养老服务", "个人养老金",
        "适老化改造",
    )),
    # ---- 粮食安全 / 种业（中央一号文件）----
    "粮食安全": ("粮食概念", (
        "粮食安全", "种业振兴", "转基因", "中央一号文件", "粮食产能",
        "种业",
    )),
    # ---- 军工 / 国防 ----
    "军工": ("军工", (
        "国防预算", "军工", "武器装备", "军队现代化", "国防军工",
        "军贸",
    )),
    # ---- 跨境电商 / 出海 ----
    "跨境电商": ("跨境电商", (
        "跨境电商", "海外仓", "跨境电商综试区", "外贸新业态", "跨境电商零售",
        "出海",
    )),
    # ---- 旅游 / 文旅 / 冰雪 ----
    "旅游文旅": ("旅游概念", (
        "文旅", "冰雪经济", "旅游消费", "服务消费", "文旅消费",
        "乡村旅游",
    )),
    # ---- 生育 / 育儿（★ 原 `_dedup_key` 注释自举的漏召回反例）----
    # 题材名用「辅助生殖」（生育政策最直接受益），「三孩」「婴童」无独立指数。
    "生育": ("辅助生殖", (
        "育儿补贴", "生育补贴", "辅助生殖", "三孩", "托育",
        "生育支持",
    )),
}

# ---------------- 个股公告噪声过滤器（★ 必加，否则整个映射被公告淹没）--------
#
# 实测（2026-09-30）：不做过滤时，「证券」题材 20 条里大部分是
#   「红塔证券：首次回购股份…」「凯普生物：累计回购 2157 万股」这类**个股公告** ——
#   它们靠正文里的"交易费用"命中了 POLICY_TOOLS 的 `交易费`，
#   再靠个股名里的"证券"或"资本市场"字样落进 `证券` 题材。
#   这不是政策，必须剔除，否则 playbook 会推一堆无关票。
#
# 判据（任一命中即视为个股公告/非政策消息）：
#   1. 标题形如「【某某公司：事件】」且公司名不含"部/委/行/局/院/会"等机构字
#   2. 命中个股事件关键词（回购/增持/减持/中标/订单/业绩预告/解禁/质押/停牌…）
_EVENT_KEYWORDS = (
    "回购股份", "累计回购", "首次回购", "增持计划", "减持计划", "拟减持",
    "中标", "签订合同", "签订框架", "获订单", "业绩预告", "业绩快报",
    "限售股上市流通", "解除限售", "股权质押", "补充质押", "股票交易异常波动",
    "收到问询函", "收到监管函", "收到警示函", "股东减持", "高管减持",
    "员工持股计划", "股权激励", "重大资产重组停牌", "筹划重大事项",
)

# 机构字：出现在公司位置时说明是**政府/监管机构**发布，不是企业公告
_ORG_CHARS = ("部", "委", "行", "局", "院", "会", "署", "厅", "办", "政府", "央行", "中央")

# 境外主体黑名单：这些央行的动作与 A 股主题材无关（2026-09-30 实测噪声主力，
# 39 条政策消息里 8 条是加拿大/欧洲/韩国/瑞典/野村，全被误判为 A 股政策）
# ★ 2026-11-11：政策「放宽」类词表 —— 情感模型常把这类判成 neutral，
#   但在 A 股语境下是明确利好（搁置禁令/豁免关税/放宽限制…）。
_POLICY_BENEFIT = (
    "搁置", "放宽", "松绑", "豁免", "取消", "暂缓", "解除", "推迟",
    "不再限制", "恢复供应", "放开",
)

_FOREIGN_SUBJECTS = (
    "美联储", "欧洲央行", "欧央行", "ECB", "日本央行", "日银", "BOJ",
    "加拿大央行", "英国央行", "英格兰银行", "BOE", "韩国央行", "韩国财政部",
    "瑞典央行", "瑞士央行", "澳洲联储", "新西兰联储", "印度央行", "巴西央行",
    # ★ 2026-10-01 补：实测跨期回测里「菲律宾央行年内连续第四次降息」
    #   曾被判为 A 股政策（因含"降息"且无境外主体识别）。
    "菲律宾央行", "印尼央行", "泰国央行", "越南央行", "马来亚银行", "马来央行",
    "俄罗斯央行", "土耳其央行", "墨西哥央行", "南非央行", "新加坡金管局",
    "沙特央行", "阿联酋央行", "以色列央行", "挪威央行", "丹麦央行",
    "美国财政部", "美国商务部", "白宫", "特朗普", "鲍威尔",
)


def _is_foreign_subject(text: str) -> bool:
    """判定消息主体是否为境外机构（与 A 股政策题材无关，需剔除）。

    注意：A 股要闻里常引用外资投行**观点**（如「摩根大通：首次覆盖奇瑞」），
    这类已在 `_is_company_announcement` 被拦。此处拦的是**境外央行的政策动作**。
    """
    return any(w in text for w in _FOREIGN_SUBJECTS)


def _is_company_announcement(rec: dict) -> bool:
    """判定是否为个股公告（非政策消息）。"""
    title = (rec.get("title") or "").strip()
    body = f"{title} {rec.get('content') or ''}"
    # 判据1：标题以「【XX：」开头，且冒号前那段没有机构字 → 企业公告格式
    if title.startswith("【") and "：" in title:
        head = title[1:title.index("：")]
        if head and not any(c in head for c in _ORG_CHARS):
            # 企业名往往 2~8 字，且不含"关于""印发""发布"等公文词
            if not any(w in head for w in ("关于", "通知", "公告", "政策", "意见", "规划")):
                if len(head) <= 10:
                    return True
    # 判据2：命中个股事件关键词
    if any(w in body for w in _EVENT_KEYWORDS):
        # 但若同时明确是政府部门发文，则不算公告
        if not any(w in title for w in ("国务院", "财政部", "央行", "人民银行",
                                        "证监会", "发改委", "住建部", "工信部",
                                        "金融监管总局", "国资委", "科技部")):
            return True
    return False


# ---------------- 题材名白名单 + **固定绑定**（★ 2026-10-13 结构化）----------------
#
# 纪律：任何写进 DOMAIN_MAP 的题材名**必须**在本白名单里，否则 selftest 失败。
# 原因：题材名写错不会报错 —— 它会静默让 `stage.classify` 走到
#      「题材指数数据缺失，无法判定」，该题材直接作废，而报告照样生成。
#      2026-09-30 实测踩过两次：
#        · "东数西算(算力)" → find_ths_index 用正则解释括号 → 命中失败
#        · "基建"           → 同花顺根本没有这个题材 → 命中失败
#
# ★★ 2026-10-13 升级：`ts_code` 由「人工注记」变为**机器可校验的固定绑定**。
#   背景（用户诉求「确保获取的舆情能正确对应到题材上」）：
#     · 旧形态是 `{"房地产": "881153.TI(88只)"}` —— **一段给人看的文本**，
#       下游每处仍各自 `find_ths_index` 做**子串模糊匹配**，同一个题材名可能在
#       不同位置落到不同指数（已知陷阱：医药→医药电商、芯片→存储芯片、
#       光伏→光伏建筑一体化；见 `reports/theme-source-20261013.html`）。
#     · 现在是 `{name: {ts_code, count, note}}`，配合
#       `quant.ths_concept.resolve.resolve_pinned` **逐次校验**四条判据
#       （A 股目录内 / 名字相符 / 段位白名单 / 新鲜度）；任一不过 ⇒ 该题材
#       **fail-closed 剔除**并记原因，绝不静默落到别的指数上。
#     · 校验入口：`verify_themes()`；开关：`build_map(verify=True)`（**仅线上路径打开**，
#       回测/离线统计保持 False —— 668 天 × 8 题材 = 5000+ 次调用，不可接受）。
THS_VERIFIED: dict[str, dict] = {
    "房地产":   {"ts_code": "881153.TI", "count": 88,
                 "note": "概念段；「房地产开发」只有 10 只太窄"},
    "银行":     {"ts_code": "881155.TI", "count": 42, "note": ""},
    "东数西算": {"ts_code": "885957.TI", "count": 409,
                 "note": "指数全名「东数西算(算力)」，必须用无括号写法"},
    "家用电器": {"ts_code": "885543.TI", "count": 183, "note": ""},
    "证券":     {"ts_code": "881157.TI", "count": 50, "note": ""},
    "新能源汽车": {"ts_code": "885431.TI", "count": 1061, "note": ""},
    "水利":     {"ts_code": "885572.TI", "count": 265,
                 "note": "财政刺激的近似映射（专项债主要投向）"},
    "半导体":   {"ts_code": "881121.TI", "count": 181, "note": ""},
    # ============ 2026-10-23 补 P0（与 DOMAIN_MAP 同步）============
    "低空经济": {"ts_code": "886067.TI", "count": 498, "note": ""},
    "并购重组": {"ts_code": "885739.TI", "count": 464,
                 "note": "指数全名「股权转让(并购重组)」，用无括号写法"},
    "人工智能": {"ts_code": "885728.TI", "count": 1082,
                 "note": "成分较宽（1082），仅消息发现用、不进回测池"},
    "数据要素": {"ts_code": "886041.TI", "count": 396, "note": ""},
    # ============ 2026-10-23 补 P1/P2（与 DOMAIN_MAP 同步）============
    "商业航天": {"ts_code": "886078.TI", "count": 502, "note": ""},
    "氢能源":   {"ts_code": "885823.TI", "count": 400, "note": ""},
    "储能":     {"ts_code": "885921.TI", "count": 894, "note": "成分较宽，仅消息发现用"},
    "创新药":   {"ts_code": "886015.TI", "count": 280, "note": ""},
    "信创":     {"ts_code": "886013.TI", "count": 302, "note": ""},
    "国企改革": {"ts_code": "886021.TI", "count": 1468, "note": "成分很宽（1468），仅消息发现用"},
    "固态电池": {"ts_code": "886032.TI", "count": 296, "note": ""},
    "机器人":   {"ts_code": "884218.TI", "count": 22, "note": "成分偏窄（22）"},
    "养老概念": {"ts_code": "885522.TI", "count": 221, "note": ""},
    "粮食概念": {"ts_code": "885995.TI", "count": 46, "note": "成分偏窄（46）"},
    "军工":     {"ts_code": "885700.TI", "count": 606, "note": ""},
    "跨境电商": {"ts_code": "885642.TI", "count": 339, "note": ""},
    "旅游概念": {"ts_code": "885497.TI", "count": 151, "note": ""},
    "辅助生殖": {"ts_code": "885909.TI", "count": 73, "note": "生育政策最直接受益（「三孩」无独立指数）"},
    # ============ 2026-10-23 补光通信盲区（与 DOMAIN_MAP 同步）============
    "CPO":     {"ts_code": "886033.TI", "count": 204, "note": "光模块无独立指数，用「共封装光学(CPO)」"},
    # ============ 2026-10-23 补第一批：算力硬件 + AI 产业链 ============
    "存储芯片":     {"ts_code": "886042.TI", "count": 200, "note": ""},
    "汽车芯片":     {"ts_code": "885945.TI", "count": 144, "note": ""},
    "第三代半导体": {"ts_code": "885908.TI", "count": 180, "note": "碳化硅/氮化镓归此"},
    "光刻机":       {"ts_code": "886054.TI", "count": 51, "note": ""},
    "光刻胶":       {"ts_code": "885864.TI", "count": 79, "note": ""},
    "先进封装":     {"ts_code": "886009.TI", "count": 203, "note": ""},
    "半导体设备":   {"ts_code": "884229.TI", "count": 25, "note": "成分偏窄（25）"},
    "PCB概念":      {"ts_code": "885959.TI", "count": 233, "note": "覆铜板归此"},
    "MLCC概念":     {"ts_code": "886112.TI", "count": 33, "note": "成分偏窄（33）"},
    "超级电容":     {"ts_code": "885886.TI", "count": 45, "note": ""},
    "PET铜箔":      {"ts_code": "886020.TI", "count": 50, "note": ""},
    "光纤概念":     {"ts_code": "886084.TI", "count": 109, "note": ""},
    "5G":           {"ts_code": "885556.TI", "count": 455, "note": "成分较宽"},
    "6G概念":       {"ts_code": "886037.TI", "count": 97, "note": ""},
    "铜缆高速连接": {"ts_code": "886073.TI", "count": 47, "note": ""},
    "云计算":       {"ts_code": "885362.TI", "count": 220, "note": "边缘计算归此"},
    "液冷服务器":   {"ts_code": "886044.TI", "count": 228, "note": ""},
    "机器视觉":     {"ts_code": "886002.TI", "count": 251, "note": ""},
    # ============ 2026-10-23 补第二批：新能源/电池/电力 + 军工/低空 ============
    "特高压":       {"ts_code": "885425.TI", "count": 133, "note": ""},
    "智能电网":     {"ts_code": "885311.TI", "count": 277, "note": ""},
    "光伏设备":     {"ts_code": "881279.TI", "count": 72, "note": "TOPCon 归此"},
    "风电":         {"ts_code": "885641.TI", "count": 441, "note": "风电设备归此"},
    "核电":         {"ts_code": "885571.TI", "count": 350, "note": ""},
    "可控核聚变":   {"ts_code": "886065.TI", "count": 116, "note": ""},
    "绿色电力":     {"ts_code": "885936.TI", "count": 427, "note": "绿电/水电归此"},
    "锂电池":       {"ts_code": "884309.TI", "count": 32, "note": "成分偏窄（32）"},
    "钠离子电池":   {"ts_code": "885928.TI", "count": 143, "note": ""},
    "钒电池":       {"ts_code": "886003.TI", "count": 38, "note": ""},
    "钙钛矿电池":   {"ts_code": "886006.TI", "count": 91, "note": ""},
    "HJT电池":      {"ts_code": "885878.TI", "count": 67, "note": "异质结归此"},
    "BC电池":       {"ts_code": "886053.TI", "count": 52, "note": ""},
    "军民融合":     {"ts_code": "885743.TI", "count": 245, "note": ""},
    "航空发动机":   {"ts_code": "885884.TI", "count": 97, "note": "航天航空停更，改用航空发动机"},
    "大飞机":       {"ts_code": "885566.TI", "count": 153, "note": ""},
    "海工装备":     {"ts_code": "885426.TI", "count": 273, "note": "船舶归此"},
    "军工电子":     {"ts_code": "881276.TI", "count": 62, "note": ""},
    "毫米波雷达":   {"ts_code": "886035.TI", "count": 127, "note": "激光雷达归此"},
    # ============ 2026-10-23 补第三批：消费/金融/基建/医药/金属/化工等 ============
    "白酒":         {"ts_code": "881273.TI", "count": 19, "note": ""},
    "啤酒":         {"ts_code": "884189.TI", "count": 7, "note": "成分窄（7）"},
    "预制菜":       {"ts_code": "885951.TI", "count": 101, "note": ""},
    "猪肉":         {"ts_code": "885573.TI", "count": 32, "note": ""},
    "免税店":       {"ts_code": "885898.TI", "count": 26, "note": ""},
    "影视院线":     {"ts_code": "884177.TI", "count": 20, "note": "指数全名「影视院线Ⅲ」"},
    "游戏":         {"ts_code": "881275.TI", "count": 24, "note": ""},
    "体育产业":     {"ts_code": "885615.TI", "count": 135, "note": ""},
    "白色家电":     {"ts_code": "881131.TI", "count": 44, "note": ""},
    "智能家居":     {"ts_code": "885478.TI", "count": 289, "note": ""},
    "化妆品":       {"ts_code": "884272.TI", "count": 14, "note": "成分偏窄（14）"},
    "智能穿戴":     {"ts_code": "885454.TI", "count": 239, "note": ""},
    "宠物经济":     {"ts_code": "886012.TI", "count": 127, "note": ""},
    "IP经济":       {"ts_code": "886095.TI", "count": 196, "note": "谷子经济/盲盒经济归此"},
    "保险":         {"ts_code": "881156.TI", "count": 5, "note": "成分窄（5）"},
    "多元金融":     {"ts_code": "881283.TI", "count": 26, "note": "金融科技归此"},
    "互联网金融":   {"ts_code": "885456.TI", "count": 215, "note": ""},
    "数字货币":     {"ts_code": "885866.TI", "count": 91, "note": ""},
    "跨境支付":     {"ts_code": "885966.TI", "count": 73, "note": "指数全名「跨境支付(CIPS)」"},
    "基础建设":     {"ts_code": "884067.TI", "count": 27, "note": "铁路/轨交/城市更新归此"},
    "PPP概念":      {"ts_code": "885690.TI", "count": 199, "note": "REITs 归此"},
    "装配式建筑":   {"ts_code": "885760.TI", "count": 107, "note": ""},
    "一带一路":     {"ts_code": "885494.TI", "count": 787, "note": "成分很宽（787）"},
    "减肥药":       {"ts_code": "886051.TI", "count": 65, "note": ""},
    "CRO概念":      {"ts_code": "885927.TI", "count": 76, "note": ""},
    "基因测序":     {"ts_code": "885578.TI", "count": 71, "note": "AI制药归此"},
    "中药":         {"ts_code": "881141.TI", "count": 68, "note": ""},
    "医疗器械":     {"ts_code": "881144.TI", "count": 140, "note": ""},
    "医疗服务":     {"ts_code": "881175.TI", "count": 56, "note": ""},
    "医美概念":     {"ts_code": "885913.TI", "count": 95, "note": ""},
    "生猪养殖":     {"ts_code": "884275.TI", "count": 11, "note": "鸡肉归此，成分窄"},
    "航运":         {"ts_code": "884191.TI", "count": 19, "note": "港口归此"},
    "冷链物流":     {"ts_code": "885502.TI", "count": 155, "note": "快递归此"},
    "碳交易":       {"ts_code": "885986.TI", "count": 121, "note": ""},
    "垃圾分类":     {"ts_code": "885854.TI", "count": 98, "note": ""},
    "稀土永磁":     {"ts_code": "885343.TI", "count": 65, "note": "稀土/钨/锂矿/小金属归此"},
    "黄金概念":     {"ts_code": "885530.TI", "count": 81, "note": ""},
    "磷化工":       {"ts_code": "885863.TI", "count": 68, "note": ""},
    "氟化工":       {"ts_code": "884036.TI", "count": 10, "note": "成分窄（10）"},
    "有机硅":       {"ts_code": "884211.TI", "count": 12, "note": "成分窄（12）"},
    "钛白粉":       {"ts_code": "884209.TI", "count": 5, "note": "成分窄（5）"},
    "培育钻石":     {"ts_code": "885937.TI", "count": 19, "note": ""},
    "碳纤维":       {"ts_code": "885650.TI", "count": 81, "note": ""},
    "石墨烯":       {"ts_code": "885355.TI", "count": 77, "note": ""},
    "PEEK材料":     {"ts_code": "886063.TI", "count": 54, "note": ""},
    "工业母机":     {"ts_code": "885930.TI", "count": 115, "note": ""},
    "3D打印":       {"ts_code": "885537.TI", "count": 140, "note": ""},
    "无人驾驶":     {"ts_code": "885736.TI", "count": 407, "note": "智能驾驶归此"},
    "一体化压铸":   {"ts_code": "886000.TI", "count": 54, "note": ""},
    "元宇宙":       {"ts_code": "885934.TI", "count": 181, "note": "VR/AR 归此"},
    "量子科技":     {"ts_code": "885730.TI", "count": 115, "note": ""},
    "数字孪生":     {"ts_code": "885820.TI", "count": 209, "note": ""},
    "车联网":       {"ts_code": "885662.TI", "count": 297, "note": "车路云归此，指数名「车联网(车路协同)」"},
    "Web3.0":       {"ts_code": "886017.TI", "count": 65, "note": ""},
    "网络安全":     {"ts_code": "885459.TI", "count": 195, "note": ""},
    "智慧政务":     {"ts_code": "885956.TI", "count": 219, "note": "财税数字化归此"},
    "区块链":       {"ts_code": "885757.TI", "count": 261, "note": ""},
    "AI手机":       {"ts_code": "886070.TI", "count": 40, "note": ""},
    "AI眼镜":       {"ts_code": "886085.TI", "count": 192, "note": ""},
    "OLED":         {"ts_code": "885738.TI", "count": 156, "note": ""},
    "MiniLED":      {"ts_code": "885875.TI", "count": 107, "note": ""},
    "MicroLED概念": {"ts_code": "885987.TI", "count": 81, "note": ""},
    "柔性屏":       {"ts_code": "885809.TI", "count": 108, "note": "折叠屏归此，指数名「柔性屏(折叠屏)」"},
    "无线耳机":     {"ts_code": "885868.TI", "count": 99, "note": ""},
}


def pinned_ts_code(name: str) -> str:
    """题材名 → 固定绑定的同花顺指数代码（未登记返回空串）。"""
    e = THS_VERIFIED.get(str(name or "").strip()) or {}
    return str(e.get("ts_code") or "")


def verify_themes(pro, date: str, names: list[str] | None = None, *,
                  max_age_days: int = 0) -> dict[str, dict]:
    """逐条校验 `DOMAIN_MAP` 题材名 → 固定指数的绑定是否**当前可用**。

    返回 `{题材名: {ok, ths_code, name, exact, fresh, latest, reason}}`。
    ⇒ 这是「舆情能正确对应到题材」的**机器判据**：只要 `ok=True`，
      该题材名在本日就确定落在唯一一个 A 股同花顺指数上。
    """
    from quant.ths_concept.resolve import resolve_pinned

    names = list(names) if names is not None else theme_names()
    out: dict[str, dict] = {}
    for n in names:
        code = pinned_ts_code(n)
        if not code:
            out[n] = {"ok": False, "ths_code": "", "name": "",
                      "exact": False, "fresh": False, "latest": "",
                      "reason": "未登记固定绑定（THS_VERIFIED 缺该题材名）"}
            continue
        r = resolve_pinned(pro, n, code, date, max_age_days=max_age_days)
        out[n] = {
            "ok": bool(r.ok), "ths_code": r.ths_code, "name": r.name,
            "exact": bool(r.exact), "fresh": bool(r.fresh), "latest": r.latest,
            "reason": r.reason,
        }
        if r.ok:
            print(f"[theme_map] ✓ 绑定校验 {n} → {r.ths_code} {r.name}"
                  f"（{r.count} 只，最新 {r.latest}）", file=sys.stderr)
        else:
            print(f"[theme_map] ✗ 绑定校验失败 {n} → {code}：{r.reason}",
                  file=sys.stderr)
    return out


def theme_names() -> list[str]:
    """DOMAIN_MAP 里全部题材名（去重、确定性排序）。"""
    return sorted({v[0] for v in DOMAIN_MAP.values()})


def unverified_themes() -> list[str]:
    """返回**不在** THS_VERIFIED 白名单里的题材名（应为空）。"""
    return [n for n in theme_names() if n not in THS_VERIFIED]


# 所有触发词 -> 语义标签（按触发词长度降序，长词优先）
def _trigger_index() -> list[tuple[str, str]]:
    """把 `DOMAIN_MAP` 摊平成 `[(触发词, 语义标签)]`，按「长词优先 + 同长字典序」排列。

    ★ 长词优先是为了让「储能电池」不被「电池」抢先命中；
      同长按字典序是为了**确定性**（否则排序随 dict 插入序变化，映射结果会漂）。
    ★ 触发词在全表内必须唯一（由模块级断言/自检保证），否则同一句话会命中两个题材。
    """
    pairs: list[tuple[str, str]] = []
    for label, (_, words) in DOMAIN_MAP.items():
        for w in words:
            pairs.append((w, label))
    pairs.sort(key=lambda x: (-len(x[0]), x[0]))   # 长词优先，同长按字典序（确定性）
    return pairs


_TRIGGERS = _trigger_index()


def _load_news(date: str, news_dir: "Path | str | None" = None) -> list[dict]:
    """读某日的消息。

    查找顺序（**实盘优先**，回补助攻）：
      1. data/news/news_<date>.jsonl            ← 实盘抓取（含 flash 快讯）
      2. data/news/news_<YYYY-MM-DD>.jsonl      ← 实盘，另一种命名
      3. data/news/backfill/news_<date>.jsonl   ← 历史回补（major_news 通道）
      4. data/news/backfill/news_<YYYY-MM-DD>.jsonl
    兼容 `news_2026-09-30.jsonl` 与 `news_20260930.jsonl` 两种命名。

    ★ 实盘与回补**不混用**：有实盘就用实盘。理由 —— 两通道口径不同
      （flash 是快讯全文，major_news 是通讯标题），混读会让同一日的
      `count` 语义漂移。
    ★ 传 news_dir 时**只在该目录里找**（回测用），不去碰默认查找链，
      这是纪律 10「派生物要用显式口径」的落地。
    """
    iso = f"{date[:4]}-{date[4:6]}-{date[6:]}"
    if news_dir is not None:
        base = Path(news_dir)
        cands = [base / f"news_{date}.jsonl", base / f"news_{iso}.jsonl"]
    else:
        cands = [
            NEWS_DIR / f"news_{date}.jsonl",
            NEWS_DIR / f"news_{iso}.jsonl",
            NEWS_DIR / "backfill" / f"news_{date}.jsonl",
            NEWS_DIR / "backfill" / f"news_{iso}.jsonl",
        ]
    for p in cands:
        if p.exists():
            rows = []
            with p.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        try:
                            rows.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
            if rows:
                return rows
    return []


# ★ 行业景气信号（2026-10-23 补光通信盲区）：非政策、但「行业级景气利好」——
#   券商/机构研报上调预期、龙头集体经营公告。只作**弱驱动**（strong=False，
#   不豁免涨停确认），且**必须同时命中题材词**（_map_themes 非空）才放行，
#   避免「券商天天发研报」噪声（没题材词的研报不放行）。
_INDUSTRY_BROKER = (
    "证券", "高盛", "摩根", "瑞银", "花旗", "美银", "大摩", "野村", "中金",
)
_INDUSTRY_BULLISH = (
    # 券商/机构观点
    "上调", "看好", "增持", "买入评级", "目标价", "业绩超预期",
    # 行业景气
    "景气", "需求旺盛", "订单饱满", "持续放量", "产能利用率", "扩产",
    # ★ 全面利好（2026-10-23 用户要求扩：价格/订单/业绩/技术/事件）
    "涨价", "提价", "中标", "订单", "业绩预增", "预增", "技术突破",
    "突破", "量产", "放量", "供不应求", "涨价函", "涨价通知",
)


def _is_policy_positive(rec: dict) -> tuple[bool, bool, list[str]]:
    """判定一条消息是否够格作为**政策驱动**来源。

    门槛（三重，逐层收紧）：
      1. `sentiment == positive`（方向层已判过）
      2. **不是个股公告** —— 否则「XX公司：首次回购股份」会靠"首次"+正文里的
         "交易费用"混进来（2026-09-30 实测噪声主力）
      3. **有政策级证据** —— 命中 POLICY_TOOLS，且（命中权威机构 POLICY_HINT
         或 category=='policy'）。只命中工具但不知道是谁发的 → 不算政策。

    返回 (是否够格, 是否强信号, 命中的政策工具列表)。
    """
    if (rec.get("sentiment") or "neutral") != "positive":
        # ★ 2026-11-11：政策「放宽/搁置/豁免」类被情感模型判成 neutral，
        #   实测漏掉「微软促美政府搁置中国光收发器禁令」这条光模块大涨的核心催化。
        #   这类词在 A 股语境下明确是利好，直接视为 positive。
        _txt = f"{rec.get('title') or ''} {rec.get('content') or ''}"
        if str(rec.get("category") or "") == "policy" and any(
                w in _txt for w in _POLICY_BENEFIT):
            pass
        else:
            return False, False, []
    if _is_company_announcement(rec):
        return False, False, []

    text = f"{rec.get('title') or ''} {rec.get('content') or ''}"
    # 境外主体的政策动作与 A 股主题材无关，剔除
    if _is_foreign_subject(rec.get("title") or ""):
        return False, False, []

    text = f"{rec.get('title') or ''} {rec.get('content') or ''}"
    tools = label_policy_tools(text)
    has_strong = any(w in text for w in STRONG_POSITIVE)
    has_authority = any(w in text for w in POLICY_HINT)
    has_context = any(w in text for w in POLICY_CONTEXT)
    is_policy_cat = str(rec.get("category") or "") == "policy"

    # ★ 行业景气信号（2026-10-23 补光通信盲区）：券商/机构研报上调、龙头集体经营公告
    #   —— 非政策、但「行业级景气利好」。**必须同时命中题材词**（_map_themes 非空）才放行，
    #   避免「券商天天研报」噪声。只作弱驱动（strong=False，不豁免涨停确认）。
    #   ★ 刻意放在「预期过滤」**之前**：「券商上调光模块**预期**」的「预期」是券商观点，
    #   不是政策预期，不该被 EXPECTATION_WORDS 误伤。
    _is_bullish = (any(w in text for w in _INDUSTRY_BROKER)
                   and any(w in text for w in _INDUSTRY_BULLISH))
    if _is_bullish and _map_themes(text):
        return True, False, []

    # ★ 预期/评论过滤（2026-10-01）：谈「政策预期」≠ 政策事件。
    #   实测反例：「降息**预期**升温」「市场**押注**降息」「机构**预计**将降准」——
    #   它们命中工具词，但讲的是市场预期/海外市场，不是 A 股政策落地。
    #   把预期当政策送进选股 = 用情绪冒充事件。
    #   判定：有预期词 **且** 无落地词 → 剔除（宁可少召回，不可把情绪当政策）。
    has_expect = any(w in text for w in EXPECTATION_WORDS)
    has_settled = any(w in text for w in POLICY_SETTLED)
    # 未然语气（"或将实施"/"拟实施"/"央行或实施"）本身就是预期信号 ——
    #   ★ 必须**并入** has_expect，不能只用来否决 has_settled：
    #     2026-10-01 实测「年底前央行或实施新一轮降息降准」不含任何
    #     EXPECTATION_WORDS 词，只有"或实施"，若不并入就会被放行。
    has_unsettled = any(w in text for w in _NOT_SETTLED)
    if has_unsettled:
        has_expect = True
        has_settled = False
    if has_expect and not has_settled:
        return False, False, []

    # 政策级证据（★ 2026-10-01 扩为三通道）：
    #   必须有工具，且满足下列任一 ——
    #     a. 有权威/执行主体（POLICY_HINT）
    #     b. 是政策分类（category=='policy'）
    #     c. 命中政策语境词（POLICY_CONTEXT）—— 覆盖「政策二级传播」
    #   三通道都要求**工具先行**，所以「美国国债收益率」这类无工具词的消息仍被拦。
    if not tools:
        return False, False, []
    if not (has_authority or is_policy_cat or has_context):
        return False, False, []

    # 强信号：STRONG_POSITIVE 短语，或（权威机构 + 政策工具）。
    #   ★ 刻意**不**把 has_context 算作强信号 —— 语境通道只是二级传播，
    #     证据强度不足以豁免涨停确认（fail-closed 纪律）。
    strong = has_strong or (has_authority and bool(tools))
    return True, strong, tools


def _dedup_key(text: str) -> str:
    """跨源重复消息的归一化指纹。

    背景（2026-10-01 实测）：一条「中央财政下达育儿补贴补助资金999亿元」
    会被 9 家媒体同时转载，全部通过门槛 ⇒ 题材 `count` 被虚高 9 倍，
    排序时压过真正的题材。**同一条消息只能算一条**。

    做法：去掉全部非中文字符 + 空白，取前 16 字为指纹。
    ⚠️ 前缀长度是调出来的：太长（30字）会漏掉「正文加后缀」的转载变体，
       实测「…资金999亿元」与「…资金999亿元支持实施育儿补贴制度」需在
       16 字处才合并；太短（<10字）会把不同消息误并成一条。
    不用 hash（纪律 7：跨进程随机化）；直接用字符串，确定性。
    """
    import re as _re
    norm = _re.sub(r"[^\u4e00-\u9fff]", "", text or "")
    return norm[:16]


def _map_themes(text: str) -> list[str]:
    """把一段文本映射到内部语义标签（长词优先，去重保序）。"""
    labels: list[str] = []
    for w, label in _TRIGGERS:
        if w in text and label not in labels:
            labels.append(label)
    return labels


# ★ 常规公开市场操作（2026-10-23 补）：逆回购/MLF 等是央行**日常**操作，不是政策信号。
#   关键词层已正确不把它们归入「货币宽松」（触发词只保留「逆回购利率」等带利率组合词），
#   所以 `_map_themes` 对它们返回 []。但引入 LLM 兜底后，它们会被 LLM 捞回来提示
#   「券商/银行」——每天逆回购都提示，纯噪声 + 浪费调用。故在 LLM 兜底前排除。
_ROUTINE_OMO_WORDS = (
    "逆回购", "正回购", "MLF", "中期借贷便利", "SLF", "常备借贷便利",
    "央行票据", "国库现金", "国债买卖", "公开市场操作",
)
# 政策立场词：命中这些说明是「利率调整/降准降息」，仍算政策，不排除
_ROUTINE_OMO_POLICY = ("利率", "降息", "降准", "调整", "下调", "加息", "LPR")


def _routine_omo(text: str) -> bool:
    """是否「纯常规公开市场操作」（逆回购/MLF 等日常操作，非政策立场变化）。"""
    if not any(w in text for w in _ROUTINE_OMO_WORDS):
        return False
    return not any(w in text for w in _ROUTINE_OMO_POLICY)


def build_map(date: str, use_ths: bool = False, news_dir: "Path | str | None" = None,
              *, verify: bool = False, llm_only: bool = False, llm_judge: bool = False,
              llm_cache: "dict | None" = None, pro=None) -> dict:
    """构建某日的「消息 → 题材」映射。

    参数
    ----
    date     : YYYYMMDD
    use_ths  : True 时额外用 ths_index 校验题材名能否命中（需联网，慢）。**仅打印**。
    news_dir : ★ 显式指定消息目录（用于回测指定 `data/news/backfill/`）。
               不传则走默认查找链（实盘优先）。**回测必须显式传**，
               否则会静默读到实盘数据、把两套口径混在一起（纪律 10）。
    verify   : ★ 2026-10-13 新增。True 时对每个题材名执行**固定绑定校验**
               （`verify_themes`：A 股目录内 / 名字相符 / 段位白名单 / 新鲜度），
               不通过的题材**从结果里剔除**并记入 `unresolved`（fail-closed）。
               **只有线上路径（`engine.theme_pick.resolve_themes`）打开它**；
               回测/离线统计保持 False（668 天 × 8 题材 = 5000+ 次调用，不可接受）。
    pro      : 可注入的 tushare pro（便于测试）；不传则用 `datahub.rate_limit.get_pro()`。

    返回新增字段
    ------------
    themes[t]["ths_code"]      : 该题材固定绑定的同花顺指数（**声明值**，离线也有）
    themes[t]["ths_verified"]  : 该绑定本次是否通过机器校验（仅 verify=True 时为 True）
    unresolved                 : 被 fail-closed 剔除的题材 + 原因
    """
    # ★ 2026-11-11 纯 LLM 模式：不走关键词、不走政策工具识别，
    #   由 LLM 直接输出「题材 + 个股 + 利好/利空」，本地把题材名映射到同花顺代码。
    if llm_only:
        from quant.news.llm_theme import build_map_llm, resolve_ths  # noqa: PLC0415
        _lm = build_map_llm(date, [], max_news=int(os.environ.get("LLM_MAX_NEWS", "400")),
                            workers=int(os.environ.get("LLM_WORKERS", "8")))
        _themes: dict[str, dict] = {}
        _unresolved: list[dict] = []
        for _nm, _v in (_lm.get("themes") or {}).items():
            _r = resolve_ths(_nm, pro=pro)
            if not _r:
                _unresolved.append({"theme": _nm, "reason": "同花顺无同名/近名题材"})
                continue
            _k = _r["name"]
            _cur = _themes.get(_k)
            if _cur:
                _cur["count"] += _v["count"]
                _cur["strong"] += _v["strong"]
            else:
                _themes[_k] = {"theme": _k, "count": _v["count"], "strong": _v["strong"],
                               "max_score": 4.0 if _v["strong"] else 2.0,
                               "ths_code": _r["ts_code"], "ths_size": _r["count"],
                               "samples": _v["samples"][:3], "llm_only": True,
                               "labels": [], "tools": [], "by_label": {}}
        _strong = [k for k, d in _themes.items() if d["strong"] > 0]
        return {
            "date": date, "news_file_rows": (_lm.get("meta") or {}).get("n_news", 0),
            "policy_positive": (_lm.get("meta") or {}).get("n_hit", 0),
            "matched_rows": (_lm.get("meta") or {}).get("n_hit", 0),
            "themes": _themes, "strong_themes": _strong, "all_themes": list(_themes),
            "unresolved": _unresolved,
            "stocks": _lm.get("stocks") or {},
            "llm_only": True, "llm_meta": _lm.get("meta") or {},
            "llm_judge": True,
        }

    rows = _load_news(date, news_dir=news_dir)
    # ★ 先做跨源去重（同一消息被多家媒体转载 → 只算一条）
    #   保留优先级：强信号 > 早发布（publish_ts 字符串可比较）。
    #   用 dict 保序 + 显式比较，不依赖输入顺序，也不依赖 hash（纪律 7）。
    best: dict[str, tuple[int, str, dict]] = {}
    for rec in rows:
        ok, strong, _t = _is_policy_positive(rec)
        if not ok:
            continue
        k = _dedup_key(rec.get("title") or "")
        if not k:
            continue
        cur = (1 if strong else 0, str(rec.get("publish_ts") or ""), rec)
        prev = best.get(k)
        # 更优 = 强信号更多；同强度取 publish_ts 更早（空字符串视为最晚）
        if prev is None:
            best[k] = cur
        else:
            if cur[0] > prev[0]:
                best[k] = cur
            elif cur[0] == prev[0]:
                p_ts = prev[1] or "~"
                c_ts = cur[1] or "~"
                if c_ts < p_ts:
                    best[k] = cur

    themes: dict[str, dict] = {}
    matched = 0
    llm_discovered: list[dict] = []
    llm_crosscheck: list[dict] = []
    # ★ LLM 结果缓存（按 dedup_key）：同一新闻只调一次 LLM，跨日期复用（省 token）。
    _lcache: dict = llm_cache if llm_cache is not None else {}

    def _llm(text: str, k: str):
        """读缓存 / 调 LLM 判断利好板块。返回 [{theme,conf}]，失败或无 key 返回 []。"""
        if k in _lcache:
            return _lcache[k]
        from quant.news.llm_judge import judge_theme
        out = judge_theme(text)
        _lcache[k] = out
        return out

    for _k in sorted(best):                     # 确定性遍历顺序
        _sflag, _ts, rec = best[_k]
        ok, strong, tools = _is_policy_positive(rec)
        if not ok:
            continue
        text = f"{rec.get('title') or ''} {rec.get('content') or ''}"
        title = (rec.get("title") or "").strip().replace("\n", " ")
        labels = _map_themes(text)
        if not labels:
            # ★ 常规公开市场操作（逆回购/MLF 等日常操作）不是政策信号：关键词层已正确
            #   不归入任何题材，LLM 兜底也不该把它们捞回来（否则每天逆回购都提示券商）。
            if _routine_omo(text):
                continue
            # ★ 方案 C（2026-10-23）：关键词匹配不到时，可选 LLM 兜底语义判断。
            #   定位：**只作发现/展示层**——未回测、不进选股闸门、不改写关键词映射。
            #   结果进 `llm_discovered`（独立字段，下游不读则完全透明）。
            if llm_judge:
                sugg = _llm(text, _k)
                if sugg:
                    llm_discovered.append({"title": title[:90], "suggested": sugg})
            continue                     # 政策消息但无法定位题材 → 不进入关键词主流程
        matched += 1
        # ★ 交叉验证（2026-10-23）：关键词已分类的消息，也用 LLM 复核一遍。
        #   只记录「一致 / 分歧」，**不改写**关键词分类（关键词仍是主判据）。
        if llm_judge:
            sugg = _llm(text, _k)
            if sugg:
                kw_themes = sorted({DOMAIN_MAP[l][0] for l in labels})
                llm_names = {s.get("theme") for s in sugg}
                agree = any(
                    any(kw in ln or ln in kw for ln in llm_names)
                    for kw in kw_themes)
                llm_crosscheck.append({
                    "title": title[:90],
                    "keyword_themes": kw_themes,
                    "llm_suggested": sugg,
                    "agree": bool(agree),
                })
        sc = float(rec.get("sentiment_score") or 0)
        for label in labels:
            theme, _ = DOMAIN_MAP[label]
            d = themes.setdefault(theme, {
                "theme": theme, "count": 0, "strong": 0, "max_score": 0.0,
                "labels": [], "tools": [], "samples": [], "strong_samples": [],
                "by_label": {},
            })
            d["count"] += 1
            if strong:
                d["strong"] += 1
                if len(d["strong_samples"]) < 5:
                    d["strong_samples"].append(title[:90])
            d["max_score"] = max(d["max_score"], sc)
            if label not in d["labels"]:
                d["labels"].append(label)
            for t in tools:
                if t not in d["tools"]:
                    d["tools"].append(t)
            if len(d["samples"]) < 5:
                d["samples"].append(title[:90])
            # ★ 按语义标签分别留样例 —— 报告里要能说清「这条消息凭什么归到这个题材」
            bl = d["by_label"].setdefault(label, [])
            if len(bl) < 3:
                bl.append(title[:90])

    # 排序：强信号条数 → 消息条数 → 题材名（确定性 tiebreak，见纪律 7）
    out_themes = dict(sorted(
        themes.items(),
        key=lambda kv: (-kv[1]["strong"], -kv[1]["count"], kv[0])))

    # ★ 2026-10-13：给每个题材挂上**声明绑定**（离线也拿得到，不联网）。
    #   下游 `theme_pick` 用它把题材名钉到确定的指数上，避免各处再子串模糊匹配。
    for _t, _d in out_themes.items():
        _d["ths_code"] = pinned_ts_code(_t)

    # ---- 固定绑定校验（fail-closed）----
    unresolved: list[dict] = []
    if verify and out_themes:
        if pro is None:
            from datahub.rate_limit import get_pro
            pro = get_pro()
        checks = verify_themes(pro, date, list(out_themes.keys()))
        for _t in list(out_themes.keys()):
            c = checks.get(_t) or {}
            if c.get("ok"):
                out_themes[_t]["ths_code"] = c["ths_code"]
                out_themes[_t]["ths_name"] = c["name"]
                out_themes[_t]["ths_exact"] = bool(c["exact"])
                out_themes[_t]["ths_latest"] = c["latest"]
                out_themes[_t]["ths_verified"] = True
            else:
                d = out_themes.pop(_t)
                unresolved.append({
                    "theme": _t, "ts_code": pinned_ts_code(_t),
                    "reason": c.get("reason") or "绑定校验未执行",
                    "news_count": d.get("count"), "news_strong": d.get("strong"),
                })
                print(f"[theme_map] ✗ 剔除题材「{_t}」：{c.get('reason')}",
                      file=sys.stderr)
    for _t, _d in out_themes.items():
        _d.setdefault("ths_verified", False)

    strong_themes = [t for t, d in out_themes.items() if d["strong"] > 0]

    if use_ths and out_themes:
        _verify_ths(list(out_themes.keys()))

    return {
        "date": date,
        "news_file_rows": len(rows),
        "policy_positive": sum(1 for r in rows if _is_policy_positive(r)[0]),
        "matched_rows": matched,
        "themes": out_themes,
        "strong_themes": strong_themes,
        "all_themes": list(out_themes.keys()),
        # ★ 保留剔除前的名单与原因，报告/闸门可核对「哪些题材被 fail-closed 了」
        "unresolved": unresolved,
        "verify": bool(verify),
        # ★ 方案 C（2026-10-23）：LLM 兜底发现（只展示、未回测、不进选股闸门）
        "llm_discovered": llm_discovered,
        # ★ 交叉验证（2026-10-23）：关键词已分类消息的 LLM 复核（一致/分歧，只提示）
        "llm_crosscheck": llm_crosscheck,
        "llm_judge": bool(llm_judge),
    }


def _verify_ths(names: list[str]) -> None:
    """校验题材名能否被 find_ths_index 命中（离线自检 / 排障用）。"""
    try:
        from datahub.rate_limit import get_pro
        from quant.limit_up.ths_index import find_ths_index
        pro = get_pro()
        for n in names:
            hit = find_ths_index(pro, n)
            tag = hit[0] if hit else None
            print(f"[theme_map] 校验 {n:16s} -> {tag}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[theme_map] 题材名校验失败（跳过）: {e}", file=sys.stderr)


def main() -> int:
    """CLI：把某交易日的消息映射成题材并打印（`--verify` 额外联网校验题材名可命中）。

    ★ 这是**排障入口**，不是第二套选股：线上链路用 `resolve_themes()`。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--verify", action="store_true", help="联网校验题材名能否命中")
    args = ap.parse_args()

    date = args.date
    if not date:
        from config.settings import resolve_trade_date
        date, src = resolve_trade_date(None)
        print(f"[theme_map] 目标交易日 {date}（{src}）", file=sys.stderr)

    mp = build_map(date, use_ths=args.verify)
    print(json.dumps(mp, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
