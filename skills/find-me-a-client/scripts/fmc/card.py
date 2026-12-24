"""The before-and-after picture."""
from __future__ import annotations

import base64
import html
from pathlib import Path

from .browser import Phone

PAGE = """<!doctype html><meta charset=utf-8><style>
*{box-sizing:border-box}body{margin:0;width:1200px;height:1200px;background:#f0357c;color:#fff;font-family:system-ui,'Segoe UI',Roboto,Arial,sans-serif;
padding:54px 60px 0;overflow:hidden}h1{font-size:54px;line-height:1.1;margin:0 0 34px;height:120px;display:flex;align-items:center}
main{display:grid;grid-template-columns:1fr 1fr;justify-items:center}figure{margin:0;text-align:center}figcaption{font-size:32px;font-weight:800;margin-bottom:18px}
img{width:404px;height:874px;object-fit:cover;object-position:top;border-radius:44px;border:12px solid #1b1016;background:#fff;display:block}
footer{position:absolute;left:0;right:0;bottom:0;background:#1b1016;font-size:26px;font-weight:600;padding:18px 60px;text-align:center}</style>
<h1>%s</h1><main><figure><figcaption>Before</figcaption><img src="%s"></figure><figure><figcaption>After</figcaption><img src="%s"></figure></main>
<footer>Made with find-me-a-client</footer>"""


def data_uri(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def make(headline: str, before, after, out) -> None:
    out = Path(out).resolve()
    page = out.with_suffix(".tmp.html")
    page.write_text(PAGE % (html.escape(headline), data_uri(Path(before)), data_uri(Path(after))), encoding="utf-8")
    try:
        with Phone() as p:
            p.size(1200, 1200, mobile=False)
            p.open(page.as_uri(), settle=0.2)
            p.shot(out)
    finally:
        page.unlink(missing_ok=True)
