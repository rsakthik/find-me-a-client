"""The checks every offer must pass before the freelancer sees it.

An offer is a folder with offer.json, message.txt and a sample page. See references/offer.md.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import site
from .browser import BrowserError, Phone, phone_problems
from .net import Fetcher

NEEDED = ("business", "problem", "claim", "price", "currency", "days", "included", "sample")
SEEN_BY_PERSON = {"no_website"}  # cannot be measured, so the offer must say how it was confirmed
OVERCLAIM = re.compile(r"guarantee|\d+\s?%|\bdouble\b|\btriple\b|losing (?:customers|money|sales)|rank(?:ed|ing)? (?:#|no\.? ?|number )?(?:1|one|first)\b|"
                       r"act now|last chance|urgent|limited time", re.I)
STOP = re.compile(r"won[’']t (?:write|contact|email|message|follow up)|no (?:more|further) (?:emails|messages)|tell me to stop|not (?:write|contact you) again", re.I)
BLANK = re.compile(r"\[[^\]\n]{1,40}\]|\{\{?[^}\n]{1,40}\}|<[a-z][^>\n]{0,40}>|\bTODO\b|\bXX+\b", re.I)


def words_ok(message: str, offer: dict) -> list[str]:
    """Reasons the message is not ready. An empty list means it passes."""
    bad = []
    n = len(message.split())
    if not 30 <= n <= 150:
        bad.append(f"The message is {n} words. Keep it between 30 and 150.")
    if offer["business"].casefold() not in message.casefold():
        bad.append("The message never names the business.")
    if BLANK.search(message):
        bad.append(f"A blank was left in the message: {BLANK.search(message).group(0)}")
    if OVERCLAIM.search(message):
        bad.append(f"The message says something we cannot back up: \"{OVERCLAIM.search(message).group(0)}\"")
    if not re.search(r"\bsample\b|\bmock-?up\b|\bdraft\b|\bexample\b", message, re.I):
        bad.append("The message must say that the fix is a sample.")
    if not STOP.search(message):
        bad.append("The message must promise not to write again if they are not interested.")
    # Every number must come from the offer itself, so none can be made up
    known = set(numbers(" ".join(str(offer.get(k, "")) for k in ("business", "claim", "price", "days", "included", "evidence", "signature"))))
    loose = [x for x in numbers(message) if x not in known]
    if loose:
        bad.append("These numbers are not in the offer: " + ", ".join(loose))
    if str(offer["price"]).replace(",", "") not in numbers(message):
        bad.append("The message does not give the price.")
    return bad


def numbers(text: str) -> list[str]:
    return [re.sub(r"\.0+$", "", x.replace(",", "")) for x in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)]


def sample_ok(m: dict) -> list[str]:
    bad = [f"{p['what']} ({p['evidence']})" for p in phone_problems(m)]
    if m["text"] < 100:
        bad.append("The sample page is almost empty.")
    if m["errors"]:
        bad.append("The sample has a script error: " + m["errors"][0][:150])
    if not re.search(r"\bsample\b", m["words"], re.I):
        bad.append("The sample must say on the page that it is a sample, so nobody takes it for the real site.")
    if not m["noindex"]:
        bad.append('The sample must stay out of search engines: add <meta name="robots" content="noindex">.')
    if m["secret_fields"]:
        bad.append("The sample must not ask for passwords or card numbers.")
    return bad


def still_there(offer: dict, phone: Phone, fetcher) -> list[str]:
    """Look at the live site again. A problem that was fixed, or was never there, must not be sent."""
    code = offer["problem"]
    if code in SEEN_BY_PERSON:
        return [] if len(str(offer.get("confirmed", ""))) >= 20 else [
            "Say in \"confirmed\" how you checked that there is no website, for example where you searched."]
    if not offer.get("url"):
        return ["The offer has no \"url\", so the problem cannot be checked again."]
    first = site.check(offer["url"], fetcher)
    if first["danger"]:
        return ["This site may have been hacked, so do not build an offer on it. " + first["danger"]]
    if code.startswith("phone_"):
        try:
            m = phone.open(offer["url"])
        except BrowserError as e:
            return [str(e)]
        if m["status"] in site.BLOCKED:
            return [f"The site refused the second check (HTTP {m['status']}), so the problem is not confirmed."]
        found = phone_problems(m)
    elif code in site.WEIGHT:
        if first["unclear"]:
            return [first["unclear"]]
        found = first["problems"]
    else:
        return [f"Unknown problem \"{code}\"."]
    return [] if code in {f["code"] for f in found} else ["The problem did not show up when the site was checked again."]


def run(folder: str, fetcher=None) -> dict:
    root = Path(folder).resolve()
    checks: list[dict] = []

    def add(name, bad):
        checks.append({"check": name, "ok": not bad, "why": bad})

    try:
        offer = json.loads((root / "offer.json").read_text(encoding="utf-8"))
        message = (root / "message.txt").read_text(encoding="utf-8").strip()
    except (OSError, ValueError) as e:
        add("The offer is complete", [str(e)])
        return finish(root, checks)
    missing = [k for k in NEEDED if not offer.get(k)]
    sample = (root / str(offer.get("sample", ""))).resolve()
    if missing:
        add("The offer is complete", ["Missing in offer.json: " + ", ".join(missing)])
        return finish(root, checks)
    if root not in sample.parents or not sample.is_file():
        add("The offer is complete", ["The sample page must be a file inside the offer folder."])
        return finish(root, checks)
    add("The offer is complete", [])
    with Phone() as phone:
        add("The problem is real, checked again just now", still_there(offer, phone, fetcher or Fetcher()))
        m = phone.open(sample.as_uri())
        add("The sample works on a phone", sample_ok(m))
        phone.shot(root / "after.png")
    add("The message only says what we can back up", words_ok(message, offer))
    return finish(root, checks)


def finish(root: Path, checks: list[dict]) -> dict:
    res = {"passed": all(c["ok"] for c in checks), "checks": checks}
    if root.is_dir():
        (root / "checks.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    return res
