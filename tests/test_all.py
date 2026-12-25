import argparse
import functools
import importlib.util
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills/fmac/scripts"))
from fmc import browser, card, clients, gate, net, osm, overture, site  # noqa: E402

spec = importlib.util.spec_from_file_location("fmc_cli", ROOT / "skills/fmac/scripts/fmc.py")
fmc_cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fmc_cli)

EXAMPLE = ROOT / "examples/casa-marisol"
FILLER = "<p>" + "Fresh bread baked every morning in our own oven. " * 8 + "</p>"


def codes(html, year=2026):
    return [p["code"] for p in site.read_page(html, "https://a.test/", year)[0]]


class SiteCheck(unittest.TestCase):
    def test_good_page_has_no_problems(self):
        self.assertEqual(codes(f'<meta name=viewport content="width=device-width">{FILLER}<a href="tel:+1555">Call</a> © 2026'), [])

    def test_finds_problems(self):
        self.assertEqual(set(codes(f'{FILLER}<a href="/files/m1.pdf">Our menu</a> © 2019')),
                         {"not_for_phones", "menu_pdf", "old_year", "no_contact"})

    def test_last_year_is_not_old(self):
        self.assertNotIn("old_year", codes(f"{FILLER} © 2025"))

    def test_other_pdfs_are_not_menus(self):
        self.assertNotIn("menu_pdf", codes(f'{FILLER}<a href="/privacy.pdf">Privacy</a>'))

    def test_page_drawn_by_script_claims_nothing(self):
        self.assertEqual(codes('<div id=root></div><script src="app.js"></script>'), [])


    def test_our_own_network_block_is_not_their_problem(self):
        fetcher = mock.Mock()
        fetcher.request.side_effect = net.BlockedHere("Tunnel connection failed: 403")
        res = site.check("a.test", fetcher)
        self.assertEqual(res["problems"], [])
        self.assertTrue(res["unclear"])


class Safety(unittest.TestCase):
    def test_private_addresses_refused(self):
        with mock.patch.dict(os.environ, {"FMC_ALLOW_PRIVATE": ""}):
            for url in ("http://127.0.0.1/", "http://169.254.169.254/latest", "http://[::1]/", "http://10.0.0.1/", "file:///etc/passwd", "ftp://a.test/"):
                with self.assertRaises(net.FetchError, msg=url):
                    net.check_url(url)


    def test_same_site(self):
        for a, b, same in [("http://a.com", "https://www.a.com/x", True), ("http://a.com", "http://b.com", False),
                           ("http://a.co.uk", "http://b.co.uk", False), ("http://shop.a.co.uk", "http://a.co.uk", True),
                           ("http://127.0.0.1", "http://10.0.0.1", False), ("http://a.com", "http://a.com.evil.net", False)]:
            self.assertEqual(net.same_site(a, b), same, (a, b))

    def test_odd_redirects(self):
        self.assertTrue(site.odd_redirects([("/contact", "https://xyz.test/slot-gacor")]))
        self.assertTrue(site.odd_redirects([("/contact", "https://xyz.test/"), ("/reviews", "https://xyz.test/")]))
        for fine in ("https://booksy.com/a", "https://www.facebook.com/a", "https://partner.test/"):
            self.assertEqual(site.odd_redirects([("/book", fine)]), "", fine)

    def test_spam_words(self):
        def look(text):
            return site.looks_hacked(text, site.read_page(text, "https://a.test/")[1])
        self.assertTrue(look("<div style='display:none'>slot gacor hari ini, togel online</div>"))
        for fine in ("Our bar has slot machines and poker night", "The pharmacy stocks Viagra", "Alphabet cakes, best bets for lunch"):
            self.assertEqual(look(fine), "", fine)


class Finder(unittest.TestCase):
    def test_skips_chains_and_nameless(self):
        rows = osm.parse({"elements": [
            {"type": "node", "id": 1, "tags": {"name": "Casa Marisol", "website": "casa.test"}},
            {"type": "node", "id": 2, "tags": {"name": "Big Burger", "brand": "Big Burger"}},
            {"type": "node", "id": 3, "tags": {}}]})
        self.assertEqual([(r["id"], r["website"]) for r in rows], [("node/1", "http://casa.test")])

    def test_bad_type_never_reaches_the_query(self):
        for bad in ('shop="];out;', "nonsense"):
            with self.assertRaises(ValueError):
                osm.build_query(bad, 0, 0, 100)

    def test_a_group_is_one_request(self):
        q = osm.build_query("lodging", 1, 2, 100)
        self.assertEqual(q.count("nwr["), 1)
        self.assertIn('"tourism"~"^(hotel|motel|guest_house|chalet|', q)
        for kinds in osm.GROUPS.values():
            self.assertLessEqual(set(kinds), set(osm.CATEGORY_TAGS))
        self.assertIn('nwr["shop"="bicycle"]', osm.build_query("shop=bicycle", 1, 2, 100))

    def test_uses_next_server_when_one_is_busy(self):
        class Fake:
            calls = 0
            places = [{"lat": "30", "lon": "-97", "display_name": "Austin"}]

            def request(self, url, **_):
                if "nominatim" in url:
                    return net.Response(200, url, {}, json.dumps(self.places).encode())
                self.calls += 1
                if self.calls == 1:
                    return net.Response(504, url, {}, b"")
                return net.Response(200, url, {}, b'{"elements":[{"type":"way","id":9,"center":{"lat":30.01,"lon":-97},"tags":{"name":"X"}}]}')
        rows, where = osm.find(Fake(), "Austin", "restaurant", 1000)
        self.assertEqual((len(rows), rows[0]["km_away"]), (1, 1.1))
        self.assertEqual(where, {"place": "Austin", "radius_km": 3.0})  # one business is few, so it looked wider

    def test_postal_codes(self):
        for yes in ("78704", "78704-1234", "SW1A 1AA", "K1A 0B1", "600017", "110-0001"):
            self.assertTrue(osm.is_postal_code(yes), yes)
        for no in ("Austin", "Austin, Texas", "Paris 11", "100 Mile House"):
            self.assertFalse(osm.is_postal_code(no), no)

    def test_postal_code_in_two_countries_is_not_guessed(self):
        def hit(code, name):
            return {"lat": "1", "lon": "1", "display_name": name, "address": {"country_code": code, "country": name}}
        fetcher = mock.Mock()
        fetcher.request.return_value = net.Response(200, "", {}, json.dumps([hit("us", "United States"), hit("ua", "Ukraine")]).encode())
        with self.assertRaisesRegex(ValueError, "US .*UA"):
            osm.geocode(fetcher, "78704")
        self.assertEqual(osm.geocode(fetcher, "78704", "US")["name"], "United States")
        self.assertIn("countrycodes=us", fetcher.request.call_args[0][0])


class Overture(unittest.TestCase):
    AREA = {"lat": 36.0, "lon": -81.0, "name": "Here"}

    @staticmethod
    def place(n, **more):
        return {"id": str(n), "names": {"primary": f"Inn {n}"}, "taxonomy": {"hierarchy": ["lodging", "hotel"]},
                "websites": [f"https://inn{n}.test/"], "phones": ["+1555"], "emails": None, "brand": {"names": {"primary": None}},
                "addresses": [{"locality": "Town", "postcode": "1"}], "confidence": 0.9, "operating_status": "open",
                "bbox": {"xmin": -81.0, "ymin": 36.0}, **more}

    def test_keeps_open_independent_businesses_nearby(self):
        rows = [self.place(1), self.place(2, operating_status="permanently_closed"), self.place(3, confidence=0.2),
                self.place(4, brand={"names": {"primary": "Big Hotels"}}), self.place(5, bbox={"xmin": -81.0, "ymin": 36.2}),
                self.place(6, taxonomy={"hierarchy": ["shopping"]}), self.place(7, websites=["https://www.facebook.com/inn7"]),
                self.place(8, taxonomy=None), self.place(9, names=None)]
        found = {r["id"]: r for r in overture.parse(rows, {"lodging"}, self.AREA, 5000)}
        self.assertEqual(set(found), {"overture/1", "overture/7"})
        self.assertEqual((found["overture/7"]["website"], found["overture/7"]["only_found_on"]), ("", "https://www.facebook.com/inn7"))

    def test_many_listings_of_one_company_become_the_company(self):
        rows = [self.place(n, websites=[f"https://www.cabins.test/rentals/{n}"]) for n in range(4)]
        [only] = overture.parse(rows, {"lodging"}, self.AREA, 5000)
        self.assertEqual((only["name"], only["website"], only["listings_here"]), ("cabins.test", "https://www.cabins.test/", 4))

    def test_website_addresses_are_tidied(self):
        for given, want in (("a.test", "http://a.test"), ("http://HTTP://www.a.test/", "http://www.a.test/"),
                            ("https://a.test/x?utm_source=ig", "https://a.test/x"), ("https://a.test/?id=4", "https://a.test/?id=4")):
            self.assertEqual(overture.clean(given), want)

    def test_every_kind_has_a_match(self):
        self.assertEqual(set(osm.CATEGORY_TAGS) - set(overture.KINDS), set())
        self.assertEqual(overture.names_for("shop=bicycle"), {"bike_store"})
        self.assertIn("lodging", overture.names_for("lodging"))
        self.assertIn("plumbing", overture.names_for("home_services"))
        self.assertIsNone(overture.names_for("shop=cheese"))

    @unittest.skipUnless(overture.load(), "PyArrow is not installed")
    def test_reads_only_the_part_of_a_file_that_covers_the_area(self):
        import pyarrow as pa
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "part-0.parquet")
            far = [self.place(n, bbox={"xmin": 10.0, "ymin": 50.0}, emails=["x" * 50 + str(n)]) for n in range(100, 3000)]
            overture.load().write_table(pa.Table.from_pylist([self.place(1, emails=["a@b.test"]), *far]), path, row_group_size=1)
            body, asked = path.read_bytes(), []

            def request(url, headers=None, **_):
                if "list-type" in url:
                    key = "release/2026-01-01.0/theme=places/type=place/part-0.parquet"
                    text = (f"<Contents><Key>{key}</Key><Size>{len(body)}</Size></Contents>" if "theme" in url
                            else "<Prefix>release/2026-01-01.0/</Prefix>")
                    return net.Response(200, url, {}, text.encode())
                start, end = map(int, headers["Range"][6:].split("-"))
                asked.append(end + 1 - start)
                return net.Response(206, url, {}, body[start:end + 1])
            fetcher = mock.Mock(request=request)
            with mock.patch.object(overture, "HOME", Path(d)):
                self.assertEqual([r["id"] for r in overture.search(fetcher, self.AREA, "lodging", 5000)], ["overture/1"])
                index = len((Path(d, "overture/2026-01-01.0/part-0.parquet")).read_bytes())
                self.assertLess(sum(asked) - index, 20_000)
                asked.clear()
                overture.search(fetcher, self.AREA, "lodging", 5000)
                self.assertLess(sum(asked), 20_000)  # the index was kept

    def test_openstreetmap_steps_in_when_overture_fails(self):
        with tempfile.TemporaryDirectory() as d:
            a = argparse.Namespace(place="Here", country="", type="hotel", km=4.0, book=str(Path(d, "x/clients.json")))
            calls = []

            def find(*_, search=None):
                calls.append(search)
                if search:
                    raise net.FetchError("no answer")
                return [{"id": "node/1"}], {"place": "Here"}
            with mock.patch.object(overture, "load", return_value=True), mock.patch.object(osm, "find", find):
                rows, where = fmc_cli.businesses(a, None)
                self.assertEqual((rows[0]["id"], where["source"], where["overture_failed"]), ("node/1", "OpenStreetMap", "no answer"))
                fmc_cli.businesses(a, None)
            self.assertEqual(len(calls), 4)  # the second search tried Overture again


class Message(unittest.TestCase):
    def setUp(self):
        self.offer = json.loads((EXAMPLE / "offer/offer.json").read_text(encoding="utf-8"))
        self.good = (EXAMPLE / "offer/message.txt").read_text(encoding="utf-8")

    def test_good_message(self):
        self.assertEqual(gate.words_ok(self.good, self.offer), [])

    def test_bad_messages(self):
        for old, new, reason in [
            ("Casa Marisol", "restaurant", "never names"), ("$450", "a fair price", "price"),
            ("I made a sample", "I made a page", "sample"), ("I won't write again.", "", "promise"),
            ("Sam Rivera", "[your name]", "blank"), ("came out so small", "is losing customers, it is so small", "back up"),
            ("came out so small", "is guaranteed to put off 7 people", "7"), ("no problem.", "no problem. " + "word " * 150, "words")]:
            with self.subTest(new[:30]):
                bad = gate.words_ok(self.good.replace(old, new), self.offer)
                self.assertTrue(any(reason in b for b in bad), bad)


class Clients(unittest.TestCase):
    def test_log_and_stats(self):
        with tempfile.TemporaryDirectory() as d:
            book = Path(d, "x/clients.json")
            clients.log(book, "a", "ready", name="A", problem="menu_pdf")
            clients.log(book, "b", "sent", problem="menu_pdf")
            for stage in ("sent", "replied"):
                clients.log(book, "a", stage)
            clients.log(book, "a", "won", amount=450.0, currency="USD")
            s = clients.stats(clients.load(book))
            self.assertEqual((s["sent"], s["replied"], s["won"], s["earned"]), (2, 1, 1, {"USD": 450.0}))
            self.assertEqual(s["by_problem"]["menu_pdf"], {"sent": 2, "replied": 1, "won": 1})


def has_browser():
    try:
        return bool(browser.find_browser())
    except browser.BrowserError:
        return False


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


class Trap(Quiet):
    """A bakery site on 127.0.0.1 whose links lead to "localhost", standing in for a gambling site."""
    trapped: list = []

    def do_GET(self):
        port = self.server.server_port
        if self.headers["Host"].startswith("localhost"):
            Trap.trapped.append(self.path)
            return self.page("caught")
        bad = f"http://localhost:{port}/slot-gacor"
        if self.path in ("/contact", "/reviews"):
            self.send_response(302)
            self.send_header("Location", bad)
            return self.end_headers()
        if self.path == "/slow":
            time.sleep(20)
        if self.path == "/script":
            return self.page(FILLER + f"<script>setTimeout(() => location.href = '{bad}', 100)</script>")
        if self.path == "/download":
            return self.page(FILLER + "<script>const a = document.createElement('a'); a.href = 'data:application/octet-stream,x'; "
                             "a.download = 'fmc-trap.exe'; document.body.append(a); a.click()</script>")
        if self.path == "/hacked":
            return self.page(FILLER + '<a href="/contact">Contact</a><a href="/reviews">Reviews</a>')
        return self.page(FILLER + "© 2015")

    def page(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(("<title>Bakery</title>" + body).encode())


@unittest.skipUnless(has_browser(), "needs Chrome or Edge")
class Traps(unittest.TestCase):
    def setUp(self):
        Trap.trapped = []
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Trap)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.socket.close)
        self.addCleanup(server.shutdown)
        env = mock.patch.dict(os.environ, {"FMC_ALLOW_PRIVATE": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def test_hacked_links_are_spotted_and_not_opened(self):
        res = site.check(self.url + "/hacked", net.Fetcher())
        self.assertIn("localhost", res["danger"])
        self.assertEqual((res["problems"], Trap.trapped), ([], []))

    def test_browser_is_never_moved_to_another_site(self):
        with browser.Phone() as p:
            for path in ("/script", "/contact"):
                with self.subTest(path), self.assertRaises(browser.SentAway):
                    p.open(self.url + path)
            self.assertEqual(Trap.trapped, [])
            p.open(self.url + "/fine")  # still works afterwards

    def test_downloads_are_not_saved(self):
        with browser.Phone() as p:
            p.open(self.url + "/download")
            p.wait(1)
            saved = [f for d in (p.dir, Path.cwd(), Path.home() / "Downloads") if Path(d).is_dir() for f in Path(d).glob("fmc-trap*")]
            self.assertEqual(saved, [])

    def test_find_is_quick_and_keeps_hacked_sites_off_the_shortlist(self):
        paths = ["/a", "/b", "/hacked", "/script", "/slow", "/slow"]
        rows = [{"id": f"n/{i}", "name": f"Shop {i}", "website": self.url + p, "phone": ""} for i, p in enumerate(paths)]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osm, "find", return_value=(rows, {"place": "Here"})) as on_map, \
                mock.patch.object(fmc_cli, "show") as show:
            args = ["--book", f"{d}/clients.json", "find", "Here", "--seconds", "20"]
            start = time.monotonic()
            self.assertEqual(fmc_cli.main(args), 0)
            self.assertLess(time.monotonic() - start, 30)
            out = show.call_args[0][0]
            self.assertEqual({r["name"] for r in out["shortlist"]}, {"Shop 0", "Shop 1"})
            self.assertEqual({r["name"] for r in out["may_be_hacked"]}, {"Shop 2", "Shop 3"})
            self.assertTrue(all(Path(r["picture"]).exists() for r in out["shortlist"]))
            self.assertEqual(Trap.trapped, [])
            self.assertEqual(fmc_cli.businesses(argparse.Namespace(place="Here", country="", type="restaurant", km=4.0, book=f"{d}/clients.json"), None)[1]["place"], "Here")
            on_map.assert_called_once()  # the second time came from the kept copy


@unittest.skipUnless(has_browser(), "needs Chrome or Edge")
class WholeOffer(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.offer = Path(self.dir.name, "offer")
        self.live = Path(self.dir.name, "live")
        shutil.copytree(EXAMPLE / "live-site", self.live)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(self.live)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        env = mock.patch.dict(os.environ, {"FMC_ALLOW_PRIVATE": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.url = f"http://127.0.0.1:{server.server_port}/"
        self.use(EXAMPLE)

    def use(self, example):
        shutil.rmtree(self.offer, ignore_errors=True)
        shutil.rmtree(self.live)
        shutil.copytree(example / "offer", self.offer)
        shutil.copytree(example / "live-site", self.live)
        data = json.loads((self.offer / "offer.json").read_text(encoding="utf-8"))
        data["url"] = self.url
        (self.offer / "offer.json").write_text(json.dumps(data), encoding="utf-8")

    def failed(self):
        return [c["check"] for c in gate.run(self.offer)["checks"] if not c["ok"]]

    def test_example_passes_and_makes_a_picture(self):
        self.assertEqual(self.failed(), [])
        with browser.Phone() as p:
            p.open(self.url)
            p.shot(self.offer / "before.png", hide="Casa Marisol")
            self.assertNotIn("casa marisol", p.run("document.body.innerText").lower())
        card.make("Same menu", self.offer / "before.png", self.offer / "after.png", self.offer / "card.png")
        self.assertGreater((self.offer / "card.png").stat().st_size, 20_000)

    def test_every_example_passes(self):
        for name in ("brightwater-dental", "oak-street-bakery"):
            with self.subTest(name):
                self.use(ROOT / "examples" / name)
                self.assertEqual(self.failed(), [])

    def test_problem_already_fixed_is_caught(self):
        shutil.copy(self.offer / "sample/index.html", self.live / "index.html")
        self.assertEqual(self.failed(), ["The problem is real, checked again just now"])

    def test_bad_sample_is_caught(self):
        page = self.offer / "sample/index.html"
        page.write_text(page.read_text(encoding="utf-8").replace("<main>", '<main style="width:900px"><script>nope()</script>'), encoding="utf-8")
        self.assertEqual(self.failed(), ["The sample works on a phone"])


if __name__ == "__main__":
    unittest.main()
