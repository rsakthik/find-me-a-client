"""Runs every example through the real checks, then makes the pictures and samples the website shows.

    python3 docs/build_examples.py
"""
import functools
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills/find-me-a-client/scripts"))
from fmc import card, gate  # noqa: E402
from fmc.browser import Phone  # noqa: E402

HEADLINES = {"casa-marisol": "The same menu, on the same phone", "brightwater-dental": "From sideways scrolling to a few taps",
             "oak-street-bakery": "From a PDF to a menu you can use"}
SHOW = {"oak-street-bakery": "menu.pdf"}  # the page to photograph, when it is not the home page


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def build(name: str) -> None:
    folder, out = ROOT / "examples" / name, ROOT / "docs/examples" / name
    out.mkdir(parents=True, exist_ok=True)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(folder / "live-site")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp, "offer")
        shutil.copytree(folder / "offer", work)
        offer = json.loads((work / "offer.json").read_text(encoding="utf-8"))
        offer["url"] = base
        (work / "offer.json").write_text(json.dumps(offer), encoding="utf-8")
        res = gate.run(work)
        if not res["passed"]:
            sys.exit(f"{name} did not pass: {res['checks']}")
        with Phone() as phone:
            phone.open(base + SHOW.get(name, ""))
            phone.shot(out / "before.png")
        shutil.copy(work / "after.png", out / "after.png")
        shutil.copy(work / "sample/index.html", out / "sample.html")
        card.make(HEADLINES[name], out / "before.png", out / "after.png", out / "card.png")
    server.shutdown()
    print("built", name)


if __name__ == "__main__":
    os.environ["FMC_ALLOW_PRIVATE"] = "1"
    for name in HEADLINES:
        build(name)
