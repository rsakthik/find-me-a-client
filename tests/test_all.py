import functools
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills/find-me-a-client/scripts"))
from fmc import browser, card, clients, gate, net, osm, site  # noqa: E402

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
