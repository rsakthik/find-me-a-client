"""Local businesses from OpenStreetMap (free, no account or key).

Adapted from LeadHound (MIT, Copyright (c) 2026 kalidatuna). See THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import random
import re
from urllib.parse import quote, urlencode

from .net import FetchError

NOMINATIM = "https://nominatim.openstreetmap.org/search?format=json&limit=1&q={}"
OVERPASS_SERVERS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
                    "https://overpass.kumi.systems/api/interpreter")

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
    "hotel": ("tourism", "hotel"), "guest_house": ("tourism", "guest_house"), "hostel": ("tourism", "hostel"),
    "apartment": ("tourism", "apartment"), "kindergarten": ("amenity", "kindergarten"),
    "language_school": ("amenity", "language_school"), "music_school": ("amenity", "music_school"),
    "driving_school": ("amenity", "driving_school"), "dancing_school": ("leisure", "dance"),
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
        raise ValueError(f"unknown type '{cat[:40]}'. Use one of: {', '.join(sorted(CATEGORY_TAGS))}, or key=value")
    return CATEGORY_TAGS[cat]


def geocode(fetcher, place: str) -> dict:
    r = fetcher.request(NOMINATIM.format(quote(place)))
    if r.status >= 400:
        raise FetchError(f"place search failed: HTTP {r.status}")
    hits = r.json()
    if not hits:
        raise ValueError(f"place not found: {place}")
    return {"lat": float(hits[0]["lat"]), "lon": float(hits[0]["lon"]), "name": hits[0].get("display_name", place)}


def build_query(category: str, lat: float, lon: float, radius: int) -> str:
    k, v = category_tag(category)
    return f'[out:json][timeout:60];nwr["{k}"="{v}"]["name"](around:{int(radius)},{lat},{lon});out center tags 800;'


def parse(data: dict) -> list[dict]:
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
        out.append({"id": osm, "name": t["name"], "website": site,
                    "phone": t.get("phone") or t.get("contact:phone") or "",
                    "email": t.get("email") or t.get("contact:email") or "",
                    "city": t.get("addr:city", ""), "map": f"https://www.openstreetmap.org/{osm}"})
    return out


def find(fetcher, place: str, category: str, radius: int) -> tuple[list[dict], str]:
    category_tag(category)  # a typo fails before any request
    g = geocode(fetcher, place)
    body = urlencode({"data": build_query(category, g["lat"], g["lon"], radius)}).encode()
    errors = []
    for url in OVERPASS_SERVERS:  # the main server is often busy: try the next
        try:
            r = fetcher.request(url, method="POST", data=body, timeout=70)
            if r.status < 400:
                found = parse(r.json())
                random.shuffle(found)  # so everyone in one city is not sent to the same first few businesses
                return found, g["name"]
            errors.append(f"HTTP {r.status}")
        except (FetchError, ValueError) as e:
            errors.append(str(e)[-80:])
    raise FetchError("the map servers are busy, try again in a minute (" + "; ".join(errors) + ")")
