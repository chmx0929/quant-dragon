"""离线核心角色研究。单步复现前请阅读 CORE_METHOD.md 的输入要求与顺序。"""

import argparse
import sys

from .auction import auction
from .census import census
from .challenge import challenge
from .context import context
from .control import controls
from .evaluate import review
from .evidence import export
from .integrity import validate
from .joint import joint
from .neighborhood import bracket, neighborhood, weekly
from .pipeline import development, screening
from .placebo import placebo
from .pool_stress import pool_stress
from .pooled import pooled
from .pricing import pricing
from .query import query
from .ranking import ranking
from .report import report
from .reproduce import reproduce
from .robust import robust
from .stability import stability
from .verify import audit_development
from .waiting import waiting
from .walk import walk
from .waves import wave_check, waves


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "query":
        return query(sys.argv[2:])
    steps = {
        "develop": development,
        "check": lambda _: audit_development(),
        "screen": screening,
        "review": review,
        "census": census,
        "rank": ranking,
        "walk": walk,
        "robust": robust,
        "controls": controls,
        "neighborhood": neighborhood,
        "stability": stability,
        "placebo": placebo,
        "bracket": bracket,
        "weekly": weekly,
        "export": export,
        "context": context,
        "challenge": challenge,
        "waiting": waiting,
        "waves": waves,
        "wave_check": wave_check,
        "report": report,
        "validate": validate,
        "reproduce": reproduce,
        "pooled": pooled,
        "pool_stress": pool_stress,
        "joint": joint,
        "auction": auction,
        "pricing": pricing,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=[*steps, "query"])
    parser.add_argument("--threads", type=int, default=8)
    a = parser.parse_args()
    if a.threads <= 0:
        parser.error("线程数应为正")
    steps[a.step](a.threads)


if __name__ == "__main__":
    main()
