"""重新穷举三天同步拒买，用相同的 134 日表评价富余现金改变后的各账户。"""

from . import funds, triple


def run(env):
    bank, _ = funds.attach(env)
    triple.partial.restored(env)
    return triple.test(env, (*triple.REFERENCES, *bank))
