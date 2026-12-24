"""Website check. Reports only problems an owner can see for themselves, with the evidence for each.

Adapted from LeadHound (MIT, Copyright (c) 2026 kalidatuna). See THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from .net import BlockedHere, CertificateError, FetchError

BLOCKED = (401, 403, 406, 429, 503)  # the site refuses robots; people probably see it fine
COPYRIGHT = re.compile(r"(?:©|copyright)\s*(?:\d{4}\s*[-–]\s*)?((?:19|20)\d{2})", re.I)
CONTACT = re.compile(r"contact|kontakt|contacto|contato|contatti|email us|call us|\(\d{3}\)\s?\d{3}|\d{3}[-.]\d{3}[-.]\d{4}", re.I)
MENU = re.compile(r"menu|carta|speisekarte|carte", re.I)
# Higher means easier to show in a before-and-after picture
WEIGHT = {"menu_pdf": 5, "not_for_phones": 5, "error_page": 4, "certificate": 4, "down": 3, "broken_links": 3,
          "not_secure": 3, "no_contact": 2, "old_year": 1}


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.viewport = False
        self.title, self.links, self.words, self.forms = "", [], [], 0
        self._skip = 0
        self._in_title = False
        self._link = None

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "meta" and a.get("name", "").lower() == "viewport":
            self.viewport = True
        elif tag == "title":
            self._in_title = True
        elif tag in ("script", "style"):
            self._skip += 1
        elif tag == "form":
            self.forms += 1
        elif tag == "a" and a.get("href"):
            self._link = [a["href"].strip(), a.get("aria-label", "")]
            self.links.append(self._link)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag == "a":
            self._link = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.words.append(data)
            if self._link:
                self._link[1] += data

    @property
    def text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.words)).strip()


def problem(code: str, what: str, evidence: str) -> dict:
    return {"code": code, "what": what, "evidence": evidence[:300]}


def read_page(html: str, url: str, year: int | None = None) -> tuple[list[dict], Page]:
    year = year or time.localtime().tm_year
    p = Page()
    p.feed(html[:1_000_000])
    out = []
    if len(p.text) < 200 and "<script" in html.lower():
        return out, p  # drawn by JavaScript: this check sees nothing, so it claims nothing
    if not p.viewport:
        out.append(problem("not_for_phones", "The site is not set up for phones",
                           "The page has no mobile viewport setting, so phones shrink the whole desktop page."))
    pdf = next((h for h, label in p.links if urlparse(h).path.lower().endswith(".pdf") and MENU.search(h + " " + label)), None)
    if pdf:
        out.append(problem("menu_pdf", "The menu is a PDF", urljoin(url, pdf)))
    years = [int(y) for y in COPYRIGHT.findall(p.text)]
    if years and max(years) < year - 1:
        out.append(problem("old_year", f"The footer still says {max(years)}", f"Latest copyright year on the page: {max(years)}"))
    if not (p.forms or CONTACT.search(p.text + " ".join(h for h, _ in p.links))
            or any(h.lower().startswith(("tel:", "mailto:")) for h, _ in p.links)):
        out.append(problem("no_contact", "No clear way to get in touch", "No phone, email, form or contact link on the first page."))
    return out, p


def broken_links(p: Page, url: str, fetcher, limit: int) -> list[str]:
    host, seen, bad = urlparse(url).netloc, set(), []
    for href, _ in p.links:
        u = urljoin(url, href).split("#")[0]
        if urlparse(u).netloc != host or u in seen or u.rstrip("/") == url.split("#")[0].rstrip("/"):
            continue
        if len(seen) >= limit:
            break
        seen.add(u)
        try:
            if fetcher.request(u, timeout=10).status in (404, 410):
                bad.append(u)
        except FetchError:
            pass  # one slow link proves nothing
    return bad


def check(url: str, fetcher, links: int = 6) -> dict:
    if "://" not in url:
        url = "https://" + url
    res = {"url": url, "final_url": url, "title": "", "unclear": "", "problems": []}
    add = res["problems"].append
    try:
        r = fetcher.request(url)
    except BlockedHere as e:
        res["unclear"] = f"This network does not allow the site, so it was not checked. {e}"
        return res
    except CertificateError as e:
        add(problem("certificate", "Browsers show a security warning before the site opens", str(e)))
        return res
    except FetchError as e:
        add(problem("down", "The site did not open", str(e)))
        return res
    res["final_url"] = r.url
    if r.status in BLOCKED:
        res["unclear"] = f"The site refused an automated check (HTTP {r.status}). Look at it yourself before saying anything about it."
        return res
    if r.status >= 400:
        add(problem("error_page", "The home page shows an error", f"{r.url} returned HTTP {r.status}"))
        return res
    if r.url.startswith("http://"):
        add(problem("not_secure", "Browsers mark the site Not secure", f"{r.url} opens without HTTPS"))
    found, p = read_page(r.text(), r.url)
    res["problems"] += found
    res["title"] = p.title.strip()[:120]
    bad = broken_links(p, r.url, fetcher, links) if links else []
    if bad:
        add(problem("broken_links", f"{len(bad)} link{'s' if len(bad) > 1 else ''} on the home page {'go' if len(bad) > 1 else 'goes'} to a missing page", ", ".join(bad)))
    if len(p.text) < 200 and not found:
        res["unclear"] = "The page is mostly drawn by JavaScript. Use the phone check."
    res["problems"].sort(key=lambda f: -WEIGHT.get(f["code"], 0))
    return res


def score(res: dict) -> int:
    return sum(WEIGHT.get(f["code"], 0) for f in res["problems"])
