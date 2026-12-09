# 知乎经验蒸馏 ZH-DISTILL-v1

- 语料：`artifacts/zhihu_corpus/`（本次 34 条高相关回答/文章，402 候选，部分 API 失败）；
- `auction_p01.py`：P01 156 笔的次日集合竞价分组；
- `huimaqiang.py`：涨停回马枪（收盘确认版）；
- `huimaqiang_1450.py`：14:50 分钟价入场版；
- `huimaqiang_1450_real.py`：14:50 前可见数据复核；
- `huimaqiang_nextopen.py`：次日开盘入场对照；
- 结果：`reports/zhihu_huimaqiang*.json`；
- 结论：仅“涨停回马枪+尾盘入场”有初步正收益；样本 46，不进入 P01；详见 `docs/ZHIHU_DISTILL_V1.md`。
