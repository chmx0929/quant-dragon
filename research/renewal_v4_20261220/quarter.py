"""三年历史滚动训练，季初切换。"""

from . import rolling


def run(data):
    return rolling.quarter(data)
