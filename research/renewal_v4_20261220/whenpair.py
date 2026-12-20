"""两种分支规则均以相同信号和实际路径验证。"""

from . import pair, timing


def run(data):
    return timing.run(data, pair.read(data))
