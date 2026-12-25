"""Local businesses from Overture Maps (free, no account or key), read straight from its public files.

The files are far too big to download, but they are sorted by place. Reading the index at the end of each file
shows which small parts cover an area, so a search fetches only those. Reading them needs PyArrow, which `setup`
installs in this tool's own folder.
"""
from __future__ import annotations

import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlparse

from .net import FetchError, same_site
from .osm import CATEGORY_TAGS, GROUPS, distance_km

BUCKET = "https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com/"
HOME = Path(os.environ.get("FMC_HOME") or Path.home() / ".cache/find-me-a-client")
LIBRARY = HOME / f"python{sys.version_info[0]}.{sys.version_info[1]}"
COLUMNS = ["id", "names", "taxonomy", "websites", "phones", "emails", "brand.names.primary", "addresses", "confidence",
           "operating_status", "bbox.xmin", "bbox.ymin"]
MOST_PARTS = 40  # of the files. Enough for all of New York within 12 km
KEEP = 500

# Our names for kinds of business, in Overture's words. A name also covers everything under it in Overture's tree.
KINDS = {
    "restaurant": "restaurant", "cafe": "cafe coffee_shop", "bar": "bar", "pub": "pub", "fast_food": "fast_food_restaurant",
    "bakery": "bakery", "butcher": "butcher_shop", "ice_cream": "ice_cream_shop", "wine": "beer_wine_spirits_store winery",
    "dentist": "dental_clinic", "doctors": "doctors_office", "clinic": "primary_care_or_general_clinic walk_in_clinic urgent_care_clinic",
    "veterinary": "veterinary_care", "pharmacy": "pharmacy", "optician": "eyewear_store vision_or_eye_care_clinic",
    "physiotherapist": "physical_therapy", "psychotherapist": "behavioral_or_mental_health_clinic",
    "hairdresser": "hair_salon", "beauty": "beauty_salon", "massage": "massage_therapy", "tattoo": "tattoo_and_piercing",
    "cosmetics": "cosmetics_and_fragrance_store", "gym": "gym", "sports_centre": "sport_or_fitness_facility", "yoga": "yoga_studio",
    "clothes": "clothing_store", "shoes": "shoe_store", "jewelry": "jewelry_store", "florist": "florist", "furniture": "furniture_store",
    "bicycle": "bike_store", "car": "auto_dealer", "car_repair": "automotive_repair auto_body_shop", "car_parts": "auto_parts_store",
    "electronics": "electronics_store", "mobile_phone": "mobile_phone_store", "hardware": "hardware_store", "pet": "pet_store",
    "toys": "toy_store", "books": "bookstore", "gift": "gift_shop", "photo_shop": "camera_and_photography_store",
    "dry_cleaning": "dry_cleaning", "laundry": "laundry_service", "car_wash": "car_wash", "funeral": "funeral_service",
    "plumber": "plumbing", "electrician": "electrician", "carpenter": "carpenter", "painter": "painting", "roofer": "roofing",
    "hvac": "hvac_service", "locksmith": "key_and_locksmith", "tailor": "tailor", "photographer": "photography_service",
    "lawyer": "attorney_or_law_firm", "accountant": "accountant", "estate_agent": "real_estate_agent", "insurance": "insurance_agency",
    "architect": "architect", "travel_agency": "travel_agent", "it_company": "it_service_and_computer_repair", "coworking": "coworking_space",
    "hotel": "hotel", "motel": "motel", "guest_house": "bed_and_breakfast inn", "cabin": "cabin lodge holiday_rental_home",
    "campsite": "campground rv_park", "hostel": "hostel", "apartment": "service_apartment", "kindergarten": "preschool day_care_preschool",
    "language_school": "language_school", "music_school": "music_school", "driving_school": "driving_school", "dancing_school": "dance_studio",
    "lodging": "lodging",
}
# Pages on these belong to the platform or the chain, so they are not a website that a freelancer can offer to fix.
NOT_THEIR_OWN = """facebook.com fb.com instagram.com linkedin.com twitter.com x.com tiktok.com youtube.com linktr.ee google.com goo.gl
yelp.com tripadvisor.com foursquare.com opentable.com doordash.com ubereats.com grubhub.com airbnb.com vrbo.com booking.com expedia.com
hotels.com homeaway.com evolve.com evolvevacationrental.com vacasa.com healthgrades.com zocdoc.com booksy.com vagaro.com fresha.com square.site
hilton.com marriott.com ihg.com hyatt.com wyndhamhotels.com choicehotels.com bestwestern.com redroof.com motel6.com
statefarm.com allstate.com farmers.com remax.com coldwellbanker.com kw.com""".split()


def load():
    """PyArrow, from this tool's folder or the user's own Python. None if it is not there."""
    if LIBRARY.is_dir() and str(LIBRARY) not in sys.path:
        sys.path.append(str(LIBRARY))
    try:
        import pyarrow.parquet
        return pyarrow.parquet
    except ImportError:
        return None


def setup() -> dict:
    """Puts PyArrow in this tool's own folder, so the user's Python stays as it was."""
    if not load():
        done = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--only-binary=:all:",
                               "--no-deps", "--target", str(LIBRARY), "pyarrow>=21,<28"], capture_output=True, text=True)
        if done.returncode or not load():
            raise FetchError("PyArrow could not be installed: " + (done.stderr.strip()[-300:] or "it does not load on this computer"))
    return {"ready": True, "folder": str(HOME)}


def names_for(category: str) -> set[str] | None:
    """Overture's names for a kind, a group or a raw map tag. None if there is no match."""
    cat = category.strip().lower()
    if "=" in cat:
        tag = tuple(x.strip() for x in cat.split("=", 1))
        cat = next((k for k, v in CATEGORY_TAGS.items() if v == tag), cat)
    kinds = [cat] if cat in KINDS else GROUPS.get(cat, ())
    return {n for k in kinds for n in KINDS[k].split()} or None


class _Remote(io.RawIOBase):
    """A file on the web that reads only the parts asked for. `tail` is the end of the file, already here."""

    def __init__(self, fetcher, key: str, size: int, tail: bytes):
        self.fetcher, self.key, self.size, self.tail, self.at = fetcher, key, size, tail, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.at

    def seek(self, offset, whence=0):
        self.at = offset + (0, self.at, self.size)[whence]
        return self.at

    def read(self, n=-1):
        start, end = self.at, self.size if n is None or n < 0 else min(self.at + n, self.size)
        self.at = end
        here = self.size - len(self.tail)
        return self.tail[start - here:end - here] if start >= here else part(self.fetcher, self.key, start, end)


def part(fetcher, key: str, start: int, end: int) -> bytes:
    if end <= start:
        return b""
    r = fetcher.request(BUCKET + quote(key, safe="/=.-_"), headers={"Range": f"bytes={start}-{end - 1}"}, timeout=30, most=end - start)
    if r.status != 206 or len(r.body) != end - start:
        raise FetchError(f"the Overture files could not be read (HTTP {r.status})")
    return r.body


def newest(fetcher) -> tuple[str, list[tuple[str, int]]]:
    """The newest release, and its files with their sizes."""
    def listing(query):
        r = fetcher.request(BUCKET + "?list-type=2&" + query)
        if r.status >= 400:
            raise FetchError(f"the Overture file list could not be read (HTTP {r.status})")
        return r.text()
    releases = re.findall(r"<Prefix>release/(\d{4}-\d\d-\d\d\.\d+)/</Prefix>", listing("prefix=release/&delimiter=/"))
    for release in sorted(releases, reverse=True)[:2]:  # a new release can be listed before its files are there
        text = listing(f"prefix=release/{release}/theme%3Dplaces/type%3Dplace/")
        files = [(k, int(n)) for k, n in re.findall(r"<Key>([^<]+\.parquet)</Key>.*?<Size>(\d+)</Size>", text, re.S)]
        if files:
            return release, files
    raise FetchError("no Overture release was found")


def file_ends(fetcher, release: str, files: list[tuple[str, int]]) -> list[tuple[str, int, bytes]]:
    """The index at the end of every file, about 50 MB together. Kept until the next monthly release."""
    folder = HOME / "overture" / release
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.parent.iterdir():
        if old.is_dir() and old != folder and re.fullmatch(r"\d{4}-\d\d-\d\d\.\d+", old.name):
            shutil.rmtree(old, ignore_errors=True)

    def end_of(file):
        key, size = file
        kept = folder / Path(key).name
        if kept.exists():
            return key, size, kept.read_bytes()
        last = part(fetcher, key, size - 8, size)
        if last[4:] != b"PAR1":
            raise FetchError("an Overture file has an unexpected format")
        tail = part(fetcher, key, size - 8 - int.from_bytes(last[:4], "little"), size)
        tmp = kept.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_bytes(tail)
        os.replace(tmp, kept)
        return key, size, tail
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(end_of, files))


def search(fetcher, g: dict, category: str, radius: int) -> list[dict]:
    pq, wanted = load(), names_for(category)
    if not pq or not wanted:
        raise FetchError("Overture cannot search for this")
    high = radius / 111_000
    wide = high / max(0.05, math.cos(math.radians(g["lat"])))
    west, east, south, north = g["lon"] - wide, g["lon"] + wide, g["lat"] - high, g["lat"] + high
    try:
        ends = file_ends(fetcher, *newest(fetcher))
        parts = []
        for end in ends:
            meta = pq.read_metadata(_Remote(fetcher, *end))
            col = {meta.schema.column(i).path: i for i in range(meta.num_columns)}
            for n in range(meta.num_row_groups):
                lon, lat = (meta.row_group(n).column(col[c]).statistics for c in ("bbox.xmin", "bbox.ymin"))
                if lon.min <= east and lon.max >= west and lat.min <= north and lat.max >= south:
                    parts.append((end, n))
        random.shuffle(parts)

        def read(job):
            end, n = job
            table = pq.ParquetFile(_Remote(fetcher, *end), pre_buffer=True).read_row_group(n, columns=COLUMNS)
            near = [i for i, b in enumerate(table["bbox"].to_pylist()) if west <= b["xmin"] <= east and south <= b["ymin"] <= north]
            return table.take(near).to_pylist()
        with ThreadPoolExecutor(8) as pool:
            rows = [r for group in pool.map(read, parts[:MOST_PARTS]) for r in group]
    except FetchError:
        raise
    except Exception as e:  # PyArrow has many kinds of error, and all mean that the other map should be used
        raise FetchError(f"the Overture files could not be read: {e}"[:200]) from e
    found = parse(rows, wanted, g, radius)
    random.shuffle(found)
    return found[:KEEP]


def clean(url: str) -> str:
    """http://HTTP://a.test and a.test become http://a.test, and advert tracking codes are dropped."""
    scheme, rest = re.fullmatch(r"(?:(https?)://)*(.*)", url.strip(), re.I | re.S).groups()
    if re.search(r"utm_|y_source|clid=", rest):
        rest = rest.split("?")[0]
    return f"{(scheme or 'http').lower()}://{rest}"


def parse(rows: list[dict], wanted: set[str], g: dict, radius: int) -> list[dict]:
    """Open, independent businesses only, and each website once."""
    out, by_site = [], {}
    for r in rows:
        name = (r.get("names") or {}).get("primary")
        kinds = set((r.get("taxonomy") or {}).get("hierarchy") or [])
        if not name or not kinds & wanted or ((r.get("brand") or {}).get("names") or {}).get("primary"):
            continue
        if "closed" in (r.get("operating_status") or "") or (r.get("confidence") or 0) < 0.5:
            continue
        lat, lon = r["bbox"]["ymin"], r["bbox"]["xmin"]
        away = distance_km(g["lat"], g["lon"], lat, lon)
        if away > radius / 1000:
            continue
        sites = [clean(u) for u in r.get("websites") or [] if u]
        own = [u for u in sites if urlparse(u).hostname and not any(same_site(u, "http://" + p) for p in NOT_THEIR_OWN)]
        at = (r.get("addresses") or [{}])[0]
        row = {"id": "overture/" + r["id"], "name": name, "website": own[0] if own else "",
               "phone": (r.get("phones") or [""])[0], "email": (r.get("emails") or [""])[0],
               "city": at.get("locality") or "", "postal_code": at.get("postcode") or "", "km_away": away,
               "map": f"https://www.openstreetmap.org/?mlat={lat:.5f}&mlon={lon:.5f}#map=18/{lat:.5f}/{lon:.5f}"}
        if sites and not own:
            row["only_found_on"] = sites[0]
        if own:
            by_site.setdefault(urlparse(own[0]).hostname.lower().removeprefix("www."), []).append(row)
        else:
            out.append(row)
    for host, group in by_site.items():
        row = min(group, key=lambda x: len(x["website"]))
        if len(group) > 2:  # one company with many listings, such as a cabin rental firm: the client is the company
            u = urlparse(row["website"])
            row = {**row, "name": host, "website": f"{u.scheme}://{u.netloc}/", "listings_here": len(group)}
        out.append(row)
    return out
