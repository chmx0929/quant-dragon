"""用各窗口当时的分支建立同一套日历。"""

from . import eras, pair


def run(data, early):
    return eras.run(data, early, pair.read)
