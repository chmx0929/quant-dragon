"""识别解禁常见的不同词序。命中仅表示需要核对，不能直接推断上市日。"""

import re
import unicodedata

# 旧公告常把“上市流通”写成“流通股上市”或“流通上市”。
VESTING = re.compile(
    r"限售.{0,28}上市|解除.{0,10}限售|解锁.{0,10}上市|限售股份解除日期|"
    r"授予.{0,10}登记.{0,3}完成|完成.{0,10}授予.{0,10}(?:登记|限制性股票)|"
    r"配售.{0,10}上市流通|(?:首发|非公开发行|定向增发).{0,14}上市流通"
)
PLEDGE = re.compile("解除.{0,12}(?:质押|冻结)|(?:质押|冻结).{0,10}解除")
CANCEL = re.compile("回购.{0,15}注销|注销.{0,12}(?:完成|登记|回购)")
LISTING = re.compile(
    "上市|解除限售.{0,12}(?:条件|成就|流通)|已获准解禁|解锁条件成就|限售期满"
)


def compact(title):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", title))


def additional(title):
    cleaned = compact(title)
    if PLEDGE.search(cleaned) and not LISTING.search(cleaned):
        return False
    return bool(VESTING.search(cleaned))


def only_cancelled(title):
    cleaned = compact(title)
    # 同一公告明确还有其他解锁安排时仍阻断。
    if LISTING.search(cleaned):
        return False
    return bool(
        CANCEL.search(cleaned)
        and "授予完成" not in cleaned
        and not re.search("解除限售|解锁条件|限制性股票授予登记|成功授予", cleaned)
    )
