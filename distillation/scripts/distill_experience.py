# -*- coding: utf-8 -*-
"""把六UPTop主题/规则整理为候选假设清单；只读分析文件，不改生产。"""
import json
from pathlib import Path
D=Path(__file__).resolve().parents[1];a=json.loads((D/"analysis/analysis_11up.json").read_text(encoding="utf-8"))
out={"version":"distillation-v4","generated_at":"2026-12-15","production":False,"base26":a.get("base26"),"common11_dates":a.get("common11_dates"),"hypotheses":[
 {"id":"D1","name":"多UP风险共识","source":["擒龙先生","来去由心","牛散赵哥","土豆看财报","海螺复盘","_向阳阳阳阳"],"mapping":"P01市场门/仓位节流","status":"rejected","priority":"P1","evidence":"2026各UP风险词样本；六UP共同日仅9日","test":"2026文本标签→2022-2026全路径/样本外；只做降风险，不做硬清仓"},
 {"id":"D2","name":"国家队/韭菜指数市场情绪","source":["土豆看财报","海螺复盘"],"mapping":"P01市场门/情绪","status":"research","priority":"P1","evidence":"土豆2026韭菜/国家队词95/17；海螺国家队38","test":"先把口述数据转日序列（持仓/散户数/变化），再做PIT与增量"},
 {"id":"D3","name":"中军净额/龙头开板提前","source":["来去由心","牛散赵哥","_向阳阳阳阳"],"mapping":"角色R1/R2退出或买前避弱","status":"research","priority":"P1","evidence":"来去中军/开板；赵哥炸板/开板；向阳开板/放量","test":"moneyflow净额+limit_list.open_times；对比同群弱卖点增量"},
 {"id":"D4","name":"题材阶段过滤","source":["六位"],"mapping":"P01板块/概念层","status":"research","priority":"P2","evidence":"六位共同高频：AI/算力/半导体/机器人/消费","test":"THS概念+行业ETF PIT映射；阶段标签作为过滤/排序，不做硬门"},
 {"id":"D5","name":"分时抗跌/主动修复","source":["来去由心","_向阳阳阳阳"],"mapping":"开盘买前确认","status":"research","priority":"P2","evidence":"来去分时/回流；向阳放量/缩量/盘面","test":"分钟PIT；只做买前过滤或开盘放弃"},
 {"id":"D6","name":"观察清单/关注度","source":["_向阳阳阳阳","牛散赵哥"],"mapping":"排序/标签","status":"research","priority":"P3","evidence":"向阳每日观察清单；非推荐","test":"文本提及频次与角色同群对照；避免当股票池"},
 {"id":"D7","name":"5日线/MA5/7金叉死叉","source":["来去由心","牛散赵哥"],"mapping":"买卖点","status":"rejected","priority":"—","evidence":"MA5/7回测：替代卖点+296%、叠加+642%、金叉过滤+15.63%，均弱于基准+1255.99%","test":"不再重复"},
 {"id":"D8","name":"标题情绪指数择时","source":["擒龙先生"],"mapping":"市场门","status":"rejected","priority":"—","evidence":"标题情绪3日衰减；样本小、事后标签","test":"不再重复"},
 {"id":"D9","name":"放量/缩量过左峰突破质量","source":["陈小群o"],"mapping":"个股买点/排序","status":"rejected","priority":"P1","evidence":"陈小群116条：涨停65、放量42、缩量35、左峰13；已有UP_DISTILL简单规则未通过","test":"左峰=N日高点；量能/前N日均量；过峰后3/5/10日；对比P01放量突破增量"},
 {"id":"D10","name":"汇金/国家队卖出风险","source":["股林盟主_","土豆看财报","海螺复盘"],"mapping":"市场门","status":"blocked_data","priority":"P1","evidence":"股林25条：汇金4、国家队4、机构15、ETF14；土豆/海螺国家队语料","test":"结构化国家队持仓/汇金变动；做PIT市场门增量"},
 {"id":"D11","name":"涨停/炸板/连板温度","source":["桃哥复盘-","牛散赵哥","来去由心"],"mapping":"市场门/角色情绪","status":"research","priority":"P1","evidence":"桃哥1500条：涨停136、炸板23、开板13、连板6；与P01情绪门重叠","test":"对比已有涨停家数/情绪门；只测增量，不重复加门"},
 {"id":"D12","name":"竞价/主力图形经验","source":["财经导师大将之风"],"mapping":"分时/开盘确认","status":"research","priority":"P2","evidence":"大将之风161条：竞价抓涨停、主力运作图形、空中盘旋等；主观性强","test":"只提取可量化竞价/分时字段；先做事件研究，不做个股池"},
 {"id":"D13","name":"指数/成交额/主线轮动数据化复盘","source":["新晋作手"],"mapping":"市场门/题材阶段","status":"research","priority":"P2","evidence":"新晋作手561条：AI140、半导体115、涨停127、放量118、缩量94；标题含指数/成交额/板块","test":"把标题中的指数/成交额/板块转为日度结构化；只测市场门/题材增量；后台补齐后重算"}
]}
(D/"analysis/distilled_rules.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8");print("saved",D/"analysis/distilled_rules.json")
