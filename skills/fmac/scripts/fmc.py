#!/usr/bin/env python3
"""find-me-a-client tools. Run with --help. Needs Python 3.10+ and Chrome or Edge, nothing else."""
from __future__ import annotations

import argparse
import hashlib
import json
import queue
import random
import sys
import threading
import time
from pathlib import Path

from fmc import card, clients, gate, osm, overture, site
from fmc.browser import BrowserError, Phone, SentAway, phone_problems
from fmc.net import FetchError, Fetcher

BOOK = "find-me-a-client/clients.json"


def show(x) -> None:
    print(json.dumps(x, indent=2, ensure_ascii=False))


def businesses(a, fetcher) -> tuple[list[dict], dict]:
    """From the map, or from the copy kept for a week, so a second search in the same area starts at once."""
    use_overture = bool(overture.names_for(a.type) and overture.load())
    key = hashlib.sha256(f"{a.place}|{a.country}|{a.type}|{a.km:g}|{use_overture}".lower().encode()).hexdigest()[:16]
    kept = Path(a.book).parent / ".cache" / f"{key}.json"
    if kept.exists() and time.time() - kept.stat().st_mtime < 7 * 86400:
        rows, where = json.loads(kept.read_text(encoding="utf-8"))
        random.shuffle(rows)
        return rows, where
    ask = (fetcher, a.place, a.type, int(a.km * 1000), a.country)
    try:
        if not use_overture:
            raise FetchError("not set up")
        rows, where = osm.find(*ask, search=overture.search)
        where["source"] = "Overture Maps"
    except FetchError as e:
        rows, where = osm.find(*ask)
        where["source"] = "OpenStreetMap"
        if use_overture:
            where["overture_failed"] = str(e)
            return rows, where  # not kept, so the next search tries the bigger map again
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps([rows, where], ensure_ascii=False), encoding="utf-8")
    return rows, where


def check_many(rows: list[dict], fetcher, end: float) -> list[dict]:
    """Checks many websites at once. Stops at the time limit, or when there are plenty of good ones."""
    todo, done = queue.Queue(), queue.Queue()
    for r in rows:
        todo.put(r)

    def work():
        while time.monotonic() < end:
            try:
                r = todo.get_nowait()
            except queue.Empty:
                return
            try:
                res = site.check(r["website"], fetcher, links=5)
            except Exception as e:  # one odd page must not stop the search
                res = {"problems": [], "danger": "", "unclear": f"Could not be checked: {e}"[:200]}
            done.put({**r, "problems": res["problems"], "danger": res["danger"], "unclear": res["unclear"], "score": site.score(res),
                      "website": res.get("final_url", r["website"])})

    for _ in range(min(12, len(rows))):
        threading.Thread(target=work, daemon=True).start()
    out = []
    while len(out) < len(rows) and time.monotonic() < end and sum(r["score"] >= 5 for r in out) < 8:
        try:
            out.append(done.get(timeout=max(0.05, end - time.monotonic())))
        except queue.Empty:
            break
    return out


def cmd_find(a):
    start = time.monotonic()
    known = {x.casefold() for r in clients.load(a.book) for x in (r["id"], r.get("name")) if x}  # names too: ids differ between maps
    fetcher = Fetcher(timeout=8)
    rows, where = businesses(a, fetcher)
    rows = [r for r in rows if not {r["id"].casefold(), r["name"].casefold()} & known]
    end = max(start + a.seconds - 15, time.monotonic() + 10)  # keep some time for the pictures
    checked = check_many([r for r in rows if r["website"]][:a.check], fetcher, end)
    if len(checked) > 2 and all(r["unclear"] or r["problems"][:1] and r["problems"][0]["code"] == "down" for r in checked):
        raise FetchError(f"none of {len(checked)} websites could be opened, so the trouble is probably this internet connection")
    unsafe = [r for r in checked if r["danger"]]
    ranked = sorted((r for r in checked if r["problems"] and not r["danger"]), key=lambda r: -r["score"])
    best, folder = [], Path(a.book).parent / "shortlist"
    if ranked:
        with Phone() as phone:
            for r in ranked[:a.limit * 2]:
                if len(best) == a.limit or best and time.monotonic() - start > a.seconds:
                    break
                try:
                    if not {"down", "certificate"} & {p["code"] for p in r["problems"]}:
                        m = phone.open(r["website"], patience=8)
                        r["problems"] += phone_problems(m)
                        r["picture"] = str(folder / f"{len(best) + 1}.png")
                        phone.shot(r["picture"])
                except SentAway as e:
                    unsafe.append({**r, "danger": str(e)})
                    continue
                except BrowserError as e:
                    r["unclear"] = str(e)
                best.append(r)
    show({"searched": where, "businesses": len(rows), "checked": len(checked), "seconds": round(time.monotonic() - start),
          "shortlist": best,
          "may_be_hacked": [{"name": r["name"], "phone": r["phone"], "why": r["danger"]} for r in unsafe],
          "no_website_listed": sorted((r for r in rows if not r["website"]), key=lambda r: not r["phone"])[:a.limit],
          "note": "Never open or link to a site under may_be_hacked. The map can be out of date, so confirm before you say a business has no website."})


def cmd_setup(a):
    show(overture.setup())


def cmd_check(a):
    res = site.check(a.url, Fetcher())
    if not a.quick and not res["danger"] and not res["unclear"].startswith("This network") and not any(p["code"] in ("down", "certificate") for p in res["problems"]):
        with Phone() as phone:
            try:
                m = phone.open(res["final_url"])
            except SentAway as e:
                res["danger"], res["problems"] = str(e), []
                return show(res)
            if m["status"] in site.BLOCKED:
                res["unclear"] = f"The site refused the phone check (HTTP {m['status']}). Look at it yourself."
            else:
                res["problems"] += phone_problems(m)
            if a.shot:
                phone.shot(a.shot)
                res["shot"] = a.shot
    show(res)


def cmd_shoot(a):
    if a.url.startswith("http"):
        res = site.check(a.url, Fetcher(), links=3)
        if res["danger"]:
            raise BrowserError("This site may have been hacked, so it was not opened. " + res["danger"])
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
    s.add_argument("--type", default="restaurant", help="lodging, food, health, home_services, one kind such as dentist, or a map tag such as shop=bicycle")
    s.add_argument("--km", type=float, default=4, help="how far to look from the centre, in kilometres")
    s.add_argument("--check", type=int, default=30, help="how many websites to check at most")
    s.add_argument("--limit", type=int, default=3, help="how many to put on the shortlist")
    s.add_argument("--seconds", type=int, default=60, help="aim to finish within this time")
    add("setup", cmd_setup, "download the free helper that reads the bigger map (once, about 80 to 115 MB with the map index)")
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
