"""Local businesses from OpenStreetMap (free, no account or key).

Adapted from LeadHound (MIT, Copyright (c) 2026 kalidatuna). See THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import math
import queue
import random
import re
import threading
import time
from urllib.parse import urlencode

from .net import FetchError

NOMINATIM = "https://nominatim.openstreetmap.org/search?"
OVERPASS_SERVERS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
                    "https://overpass.kumi.systems/api/interpreter")
RETRY_WAIT = 4
HEAD_START = 6  # seconds before the next map server is asked too

CATEGORY_TAGS = {
    # food and drink
    "restaurant": ("amenity", "restaurant"), "cafe": ("amenity", "cafe"), "bar": ("amenity", "bar"),
    "pub": ("amenity", "pub"), "fast_food": ("amenity", "fast_food"), "bakery": ("shop", "bakery"),
    "butcher": ("shop", "butcher"), "ice_cream": ("amenity", "ice_cream"), "wine": ("shop", "wine"),
    # health
    "dentist": ("amenity", "dentist"), "doctors": ("amenity", "doctors"), "clinic": ("amenity", "clinic"),
    "veterinary": ("amenity", "veterinary"), "pharmacy": ("amenity", "pharmacy"), "optician": ("shop", "optician"),
    "physiotherapist": ("healthcare", "physiotherapist"), "psychotherapist": ("healthcare", "psychotherapist"),
    # beauty and fitness
    "hairdresser": ("shop", "hairdresser"), "beauty": ("shop", "beauty"), "massage": ("shop", "massage"),
    "tattoo": ("shop", "tattoo"), "cosmetics": ("shop", "cosmetics"), "gym": ("leisure", "fitness_centre"),
    "sports_centre": ("leisure", "sports_centre"), "yoga": ("sport", "yoga"),
    # shops
    "clothes": ("shop", "clothes"), "shoes": ("shop", "shoes"), "jewelry": ("shop", "jewelry"), "florist": ("shop", "florist"),
    "furniture": ("shop", "furniture"), "bicycle": ("shop", "bicycle"), "car": ("shop", "car"), "car_repair": ("shop", "car_repair"),
    "car_parts": ("shop", "car_parts"), "electronics": ("shop", "electronics"), "mobile_phone": ("shop", "mobile_phone"),
    "hardware": ("shop", "hardware"), "pet": ("shop", "pet"), "toys": ("shop", "toys"), "books": ("shop", "books"),
    "gift": ("shop", "gift"), "photo_shop": ("shop", "photo"), "dry_cleaning": ("shop", "dry_cleaning"),
    "laundry": ("shop", "laundry"), "car_wash": ("amenity", "car_wash"), "funeral": ("shop", "funeral_directors"),
    # trades
    "plumber": ("craft", "plumber"), "electrician": ("craft", "electrician"), "carpenter": ("craft", "carpenter"),
    "painter": ("craft", "painter"), "roofer": ("craft", "roofer"), "hvac": ("craft", "hvac"), "locksmith": ("craft", "locksmith"),
    "tailor": ("craft", "tailor"), "photographer": ("craft", "photographer"),
    # offices and services
    "lawyer": ("office", "lawyer"), "accountant": ("office", "accountant"), "estate_agent": ("office", "estate_agent"),
    "insurance": ("office", "insurance"), "architect": ("office", "architect"), "travel_agency": ("shop", "travel_agency"),
    "it_company": ("office", "it"), "coworking": ("amenity", "coworking_space"),
    # lodging and education
    "hotel": ("tourism", "hotel"), "motel": ("tourism", "motel"), "guest_house": ("tourism", "guest_house"),
    "cabin": ("tourism", "chalet"), "campsite": ("tourism", "camp_site"), "hostel": ("tourism", "hostel"),
    "apartment": ("tourism", "apartment"), "kindergarten": ("amenity", "kindergarten"),
    "language_school": ("amenity", "language_school"), "music_school": ("amenity", "music_school"),
    "driving_school": ("amenity", "driving_school"), "dancing_school": ("leisure", "dance"),
}
GROUPS = {  # several kinds in one request
    "lodging": ("hotel", "motel", "guest_house", "cabin", "campsite", "hostel", "apartment"),
    "food": ("restaurant", "cafe", "bakery", "bar", "pub", "ice_cream"),
    "health": ("dentist", "doctors", "clinic", "physiotherapist", "optician", "veterinary"),
    "home_services": ("plumber", "electrician", "carpenter", "painter", "roofer", "hvac", "locksmith"),
}
TAG_PART = re.compile(r"^[a-z0-9_:.-]{1,60}$")


def category_tag(cat: str) -> tuple[str, str]:
    cat = cat.strip().lower()
    if "=" in cat:  # a raw map tag, such as shop=bicycle
        k, v = (x.strip() for x in cat.split("=", 1))
        if TAG_PART.match(k) and TAG_PART.match(v):  # these go into the map query
            return k, v
        raise ValueError(f"bad map tag '{cat[:40]}'. Use key=value, for example shop=bicycle")
    if cat not in CATEGORY_TAGS:
        raise ValueError(f"unknown type '{cat[:40]}'. Use one of: {', '.join([*GROUPS, *sorted(CATEGORY_TAGS)])}, or key=value")
    return CATEGORY_TAGS[cat]


def is_postal_code(place: str) -> bool:
    """78704, 78704-1234, SW1A 1AA, K1A 0B1, 600017, 110-0001"""
    p = place.strip()
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 -]{2,9}", p)) and any(c.isdigit() for c in p) and not re.search(r"[A-Za-z]{3}", p)


def category_tags(cat: str) -> dict[str, list[str]]:
    """The map tags for one kind or a group, by key: lodging is {"tourism": ["hotel", "motel", ...]}"""
    tags: dict[str, list[str]] = {}
    for one in GROUPS.get(cat.strip().lower(), (cat,)):
        k, v = category_tag(one)
        tags.setdefault(k, []).append(v)
    return tags


def geocode(fetcher, place: str, country: str = "") -> dict:
    """A postal code means different places in different countries, so an unclear one is an error, not a guess."""
    postal = is_postal_code(place)
    if country and not re.fullmatch(r"[A-Za-z]{2}", country):
        raise ValueError("country must be a two-letter code, such as US, GB or IN")
    code = re.sub(r"^(\d{5})-\d{4}$", r"\1", place.strip())  # US zip+4: the map only knows the first five
    query = {"format": "json", "limit": 10 if postal else 1, "addressdetails": 1, "accept-language": "en",
             "postalcode" if postal else "q": code}
    if country:
        query["countrycodes"] = country.lower()
    r = fetcher.request(NOMINATIM + urlencode(query))
    if r.status >= 400:
        raise FetchError(f"place search failed: HTTP {r.status}")
    hits = r.json()
    if not hits:
        raise ValueError(f"place not found: {place}. Try the town and country instead")
    if postal and not country:
        names = {}
        for h in hits:
            a = h.get("address", {})
            names.setdefault(a.get("country_code", "").upper(), a.get("country", "?"))
        if len(names) > 1:
            raise ValueError(f"{place} is a postal code in more than one country. Add --country with one of: "
                             + ", ".join(f"{k} ({v})" for k, v in names.items()))
    h = hits[0]
    return {"lat": float(h["lat"]), "lon": float(h["lon"]), "name": h.get("display_name", place)}


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a, b = math.radians(lat1), math.radians(lat2)
    x = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return round(12742 * math.asin(math.sqrt(x)), 1)


def build_query(category: str, lat: float, lon: float, radius: int) -> str:
    around = f"(around:{int(radius)},{lat},{lon})"
    parts = "".join(f'nwr["{k}"~"^({"|".join(map(re.escape, v))})$"]["name"]{around};' if len(v) > 1
                    else f'nwr["{k}"="{v[0]}"]["name"]{around};' for k, v in category_tags(category).items())
    return f"[out:json][timeout:20];({parts});out center tags 800;"


def parse(data: dict, near: dict | None = None) -> list[dict]:
    """Independent businesses only: a chain's local branch cannot buy a website."""
    out = []
    for el in data.get("elements", []):
        t = el.get("tags", {})
        if not t.get("name") or t.get("brand") or t.get("brand:wikidata"):
            continue
        site = (t.get("website") or t.get("contact:website") or t.get("url") or "").split(";")[0].strip()
        if site and not site.startswith(("http://", "https://")):
            site = "http://" + site
        osm = f"{el.get('type', 'node')}/{el.get('id')}"
        at = el if "lat" in el else el.get("center", {})
        away = distance_km(near["lat"], near["lon"], at["lat"], at["lon"]) if near and "lat" in at else None
        out.append({"id": osm, "name": t["name"], "website": site,
                    "phone": t.get("phone") or t.get("contact:phone") or "",
                    "email": t.get("email") or t.get("contact:email") or "",
                    "city": t.get("addr:city", ""), "postal_code": t.get("addr:postcode", ""), "km_away": away,
                    "map": f"https://www.openstreetmap.org/{osm}"})
    return out


def find(fetcher, place: str, category: str, radius: int, country: str = "", search=None) -> tuple[list[dict], dict]:
    """Businesses near a town or postal code, and where the search looked. Looks wider once if it finds very few."""
    search = search or globals()["search"]
    category_tags(category)  # a typo fails before any request
    g = geocode(fetcher, place, country)
    found = search(fetcher, g, category, radius)
    if len(found) < 8:
        try:
            wider = search(fetcher, g, category, radius * 3)
            found, radius = wider, radius * 3
        except FetchError:
            if not found:
                raise  # otherwise the few we have are still useful
    random.shuffle(found)  # so everyone in one town is not sent to the same first few businesses
    return found, {"place": g["name"], "radius_km": radius / 1000}


def search(fetcher, g: dict, category: str, radius: int, patience: float = 40) -> list[dict]:
    """The main map server is often busy, so a slow answer brings in the next server instead of being waited out."""
    body = urlencode({"data": build_query(category, g["lat"], g["lon"], radius)}).encode()
    answers: queue.Queue = queue.Queue()

    def ask(url):
        try:
            r = fetcher.request(url, method="POST", data=body, timeout=25)
            answers.put(parse(r.json(), g) if r.status < 400 else f"HTTP {r.status}")
        except Exception as e:  # whatever went wrong, the next server gets its turn
            answers.put(str(e)[-80:])

    errors, waiting, servers, end = [], 0, list(OVERPASS_SERVERS) * 2, time.monotonic() + patience
    while (servers or waiting) and time.monotonic() < end:
        if servers:
            if len(servers) == len(OVERPASS_SERVERS):  # each has been asked once, so give them a moment
                time.sleep(RETRY_WAIT)
            threading.Thread(target=ask, args=(servers.pop(0),), daemon=True).start()
            waiting += 1
        try:
            got = answers.get(timeout=max(0.1, min(HEAD_START if servers else patience, end - time.monotonic())))
        except queue.Empty:
            continue
        waiting -= 1
        if isinstance(got, list):
            return got
        errors.append(got)
    raise FetchError("the map servers are busy, try again in a minute (" + ("; ".join(errors) or "no answer") + ")")
