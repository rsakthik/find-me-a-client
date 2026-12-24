#!/usr/bin/env python3
"""find-me-a-client tools. Run with --help. Needs Python 3.10+ and Chrome or Edge, nothing else."""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from fmc import card, clients, gate, osm, site
from fmc.browser import BrowserError, Phone, phone_problems
from fmc.net import FetchError, Fetcher

BOOK = "find-me-a-client/clients.json"


def show(x) -> None:
    print(json.dumps(x, indent=2, ensure_ascii=False))


def cmd_find(a):
    known = {r["id"] for r in clients.load(a.book)}
    fetcher = Fetcher()
    rows, where = osm.find(fetcher, a.place, a.type, int(a.km * 1000), a.country)
    rows = [r for r in rows if r["id"] not in known]
    with_site = [r for r in rows if r["website"]][:a.check]
    with ThreadPoolExecutor(6) as pool:
        for r, res in zip(with_site, pool.map(lambda r: site.check(r["website"], fetcher), with_site)):
            r["problems"], r["unclear"], r["score"] = res["problems"], res["unclear"], site.score(res)
    if len(with_site) > 2 and all(r["unclear"] or r["problems"][:1] and r["problems"][0]["code"] == "down" for r in with_site):
        raise FetchError(f"none of {len(with_site)} websites could be opened, so the trouble is probably this internet connection")
    ranked = sorted((r for r in with_site if r["problems"]), key=lambda r: -r["score"])
    show({"searched": where, "businesses": len(rows), "checked": len(with_site), "best": ranked[:a.limit],
          "no_website_listed": [r for r in rows if not r["website"]][:a.limit],
          "note": "The map can be out of date. Open a site, or search for one, before you say anything about it."})


def cmd_check(a):
    res = site.check(a.url, Fetcher())
    if not a.quick and not res["unclear"].startswith("This network") and not any(p["code"] in ("down", "certificate") for p in res["problems"]):
        with Phone() as phone:
            m = phone.open(res["final_url"])
            if m["status"] in site.BLOCKED:
                res["unclear"] = f"The site refused the phone check (HTTP {m['status']}). Look at it yourself."
            else:
                res["problems"] += phone_problems(m)
            if a.shot:
                phone.shot(a.shot)
                res["shot"] = a.shot
    show(res)


def cmd_shoot(a):
    with Phone() as phone:
        m = phone.open(a.url)
        phone.shot(a.out, hide=a.hide, y=a.scroll)
    show({"shot": a.out, "status": m["status"], "title": m["title"], "problems": phone_problems(m)})


def cmd_gate(a):
    res = gate.run(a.folder)
    for c in res["checks"]:
        print(("PASS  " if c["ok"] else "FAIL  ") + c["check"])
        for why in c["why"]:
            print("      " + why)
    print("\nReady to show." if res["passed"] else "\nNot ready. Fix what failed, then run this again.")
    return 0 if res["passed"] else 1


def cmd_card(a):
    card.make(a.headline, a.before, a.after, a.out)
    show({"card": a.out})


def cmd_log(a):
    show(clients.log(a.book, a.id, a.stage, name=a.name, problem=a.problem, amount=a.amount, currency=a.currency))


def cmd_stats(a):
    show(clients.stats(clients.load(a.book)))


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # Windows consoles default to an older encoding
    p = argparse.ArgumentParser(prog="fmc", description=__doc__)
    p.add_argument("--book", default=BOOK, help="the file that remembers clients")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, text):
        s = sub.add_parser(name, help=text)
        s.set_defaults(fn=fn)
        return s

    s = add("find", cmd_find, "find local businesses whose website has a problem you can show")
    s.add_argument("place", help='a postal code or a town: 78704, "Austin, Texas"')
    s.add_argument("--country", default="", help="two-letter country code, such as US or IN. Use it with a postal code")
    s.add_argument("--type", default="restaurant", help="restaurant, dentist, plumber... or a map tag such as shop=bicycle")
    s.add_argument("--km", type=float, default=4, help="how far to look from the centre, in kilometres")
    s.add_argument("--check", type=int, default=20, help="how many websites to check")
    s.add_argument("--limit", type=int, default=5)
    s = add("check", cmd_check, "check one website, on a phone too")
    s.add_argument("url")
    s.add_argument("--quick", action="store_true", help="skip the phone check")
    s.add_argument("--shot", help="save a phone screenshot here")
    s = add("shoot", cmd_shoot, "take a phone screenshot")
    s.add_argument("url")
    s.add_argument("out")
    s.add_argument("--hide", default="", help="replace this business name and blur logos, for a picture you will share")
    s.add_argument("--scroll", type=int, default=0)
    s = add("gate", cmd_gate, "run the checks an offer must pass")
    s.add_argument("folder")
    s = add("card", cmd_card, "make the before-and-after picture")
    for x in ("headline", "before", "after", "out"):
        s.add_argument(x)
    s = add("log", cmd_log, "remember what happened with a business")
    s.add_argument("id")
    s.add_argument("stage", choices=clients.STAGES)
    s.add_argument("--name")
    s.add_argument("--problem")
    s.add_argument("--amount", type=float)
    s.add_argument("--currency")
    add("stats", cmd_stats, "what got replies")
    a = p.parse_args(argv)
    try:
        return a.fn(a) or 0
    except (FetchError, BrowserError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
