"""Opens a page in the Chrome or Edge already on this computer, sized like a phone. No packages to install.

Talks to the browser over its DevTools connection, with a small WebSocket client below.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from .net import FetchError, check_url, same_site

WIDTH, HEIGHT = 390, 844
PHONE_UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/130.0.0.0 Mobile Safari/537.36")
# Sizes are what the eye sees: a page shrunk to fit a phone has its text shrunk too
MEASURE = """(() => {
  const scale = visualViewport.scale, w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let all = 0, tiny = 0, least = 99, n;
  while ((n = w.nextNode())) {
    const t = n.data.trim(), e = n.parentElement;
    if (!t || !e || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(e.tagName) || !e.checkVisibility({visibilityProperty: true, opacityProperty: true})) continue;
    const s = parseFloat(getComputedStyle(e).fontSize) * scale * (e.currentCSSZoom || 1);
    all += t.length; if (s < 11) tiny += t.length; if (t.length > 2) least = Math.min(least, s);
  }
  const page = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) * scale;
  const nav = performance.getEntriesByType('navigation')[0] || {};
  return {text: all, tiny_share: all ? tiny / all : 0, smallest: Math.round(least * 10) / 10, page_width: Math.round(page),
    status: nav.responseStatus || 0, title: document.title, words: document.body.innerText.slice(0, 20000),
    noindex: !!document.querySelector('meta[name=robots][content*=noindex i]'),
    secret_fields: document.querySelectorAll('input[type=password], input[autocomplete^=cc-]').length};
})()"""
HIDE = """((name) => {
  const rx = new RegExp(name.trim().split(/\\s+/).map(s => s.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&')).join('\\\\s+'), 'gi');
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n;
  while ((n = w.nextNode())) n.data = n.data.replace(rx, 'Local business');
  const css = document.createElement('style');
  css.textContent = 'header img, header svg, nav img, nav svg, img[src*=logo i], img[alt*=logo i], [class*=logo i] {filter: blur(14px) !important}';
  document.head.append(css);
})"""


class BrowserError(Exception):
    pass


class SentAway(BrowserError):
    """The page tried to send the phone to a different website. We stopped it."""


def find_browser() -> str:
    if os.environ.get("FMC_BROWSER"):
        return os.environ["FMC_BROWSER"]
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "chrome", "msedge"):
        if shutil.which(name):
            return shutil.which(name)
    places = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
              "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    for root in filter(None, (os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"))):
        places += [rf"{root}\Google\Chrome\Application\chrome.exe", rf"{root}\Microsoft\Edge\Application\msedge.exe"]
    for p in places:
        if os.path.exists(p):
            return p
    raise BrowserError("No Chrome or Edge found. Install one, or set FMC_BROWSER to its full path.")


class _Socket:
    """Just enough WebSocket for DevTools: text messages on this computer."""

    def __init__(self, url: str):
        u = urlparse(url)
        self.s = socket.create_connection((u.hostname, u.port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.buf = b""
        while b"\r\n\r\n" not in self.buf:
            self._more()
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise BrowserError("the browser refused the connection")

    def _more(self):
        part = self.s.recv(65536)
        if not part:
            raise BrowserError("the browser closed")
        self.buf += part

    def _take(self, n: int) -> bytes:
        while len(self.buf) < n:
            self._more()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text: str, op: int = 1):
        data = text.encode()
        n, mask = len(data), os.urandom(4)
        size = bytes([128 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n)
        pad = (mask * (n // 4 + 1))[:n]
        body = (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(n, "big")
        self.s.sendall(bytes([128 | op]) + size + mask + body)

    def recv(self) -> str:
        whole = b""
        while True:
            # Peek at the header first, so that a timeout never loses part of a message
            while len(self.buf) < 2:
                self._more()
            n, skip = self.buf[1] & 127, 2
            if n > 125:
                skip = 4 if n == 126 else 10
                while len(self.buf) < skip:
                    self._more()
                n = int.from_bytes(self.buf[2:skip], "big")
            while len(self.buf) < skip + n:
                self._more()
            first = self.buf[0]
            data = self._take(skip + n)[skip:]
            if first & 15 == 8:
                raise BrowserError("the browser closed")
            if first & 15 in (9, 10):
                continue
            whole += data
            if first & 128:
                return whole.decode()

START_WAIT = 30  # seconds


class Phone:
    """with Phone() as phone: phone.open(url); phone.shot("before.png")"""

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="fmc-")  # a clean profile: none of your logins or cookies
        args = [find_browser(), "--headless=new", f"--user-data-dir={self.dir}", "--remote-debugging-port=0", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions", "--incognito", "--disable-sync", "--mute-audio", "--hide-scrollbars", "about:blank"]
        if sys.platform.startswith("linux") and os.geteuid() == 0:
            args.insert(1, "--no-sandbox")  # Chrome will not start as root without it (containers)
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            port_file, end = Path(self.dir, "DevToolsActivePort"), time.monotonic() + START_WAIT
            while not (port_file.exists() and "\n" in port_file.read_text()):
                if self.proc.poll() is not None or time.monotonic() > end:
                    raise BrowserError("the browser did not start")
                time.sleep(0.05)
            port = port_file.read_text().split()[0]
            direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            end = time.monotonic() + START_WAIT  # its own time, because a slow computer may need most of the first part to start
            while True:
                with direct.open(f"http://127.0.0.1:{port}/json/list", timeout=10) as r:
                    page = next((t for t in json.load(r) if t["type"] == "page"), None)
                if page:
                    break
                if time.monotonic() > end:
                    raise BrowserError("the browser opened no page")
                time.sleep(0.1)
            self.ws, self.n, self.events = _Socket(page["webSocketDebuggerUrl"]), 0, []
            self.home, self.away, self.frame = "", "", page["id"]
            self.call("Page.enable")
            self.call("Runtime.enable")
            # Nothing a page offers is saved, and no page can move us to another website
            self.call("Browser.setDownloadBehavior", behavior="deny")
            self.call("Fetch.enable", patterns=[{"urlPattern": "*", "resourceType": "Document"}])
            self.size(WIDTH, HEIGHT)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        if hasattr(self, "ws"):
            self.ws.s.close()
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        shutil.rmtree(self.dir, ignore_errors=True)

    def size(self, width: int, height: int, mobile: bool = True, sharp: int = 2):
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=sharp if mobile else 1, mobile=mobile)
        if mobile:
            self.call("Emulation.setUserAgentOverride", userAgent=PHONE_UA)  # some sites send phones a different page

    def _send(self, method: str, **params) -> int:
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        return self.n

    def _read(self) -> dict:
        m = json.loads(self.ws.recv())
        if m.get("method") == "Fetch.requestPaused":
            p = m["params"]
            if self._may_open(p["request"]["url"], p["frameId"] == self.frame):
                self._send("Fetch.continueRequest", requestId=p["requestId"])
            else:
                self._send("Fetch.failRequest", requestId=p["requestId"], errorReason="Aborted")
        return m

    def _may_open(self, url: str, main: bool) -> bool:
        if not url.startswith(("http:", "https:")):
            return True
        if main and not same_site(self.home, url):
            self.away = self.away or url
            return False
        try:
            check_url(url)
            return True
        except FetchError:
            return False

    def wait(self, seconds: float):
        """Lets the page work for a while, still watching where it tries to go."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.ws.s.settimeout(left)
            try:
                self.events.append(self._read())
            except TimeoutError:
                return

    def call(self, method: str, **params):
        self.ws.s.settimeout(30)
        mine = self._send(method, **params)
        while True:
            m = self._read()
            if m.get("id") == mine:
                if "error" in m:
                    raise BrowserError(f"{method}: {m['error'].get('message')}")
                return m["result"]
            self.events.append(m)

    def run(self, js: str):
        r = self.call("Runtime.evaluate", expression=js, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise BrowserError("the page could not be measured")
        return r["result"].get("value")

    def open(self, url: str, settle: float = 1.0, patience: float = 20) -> dict:
        if not url.startswith("file:"):
            check_url(url)
        self.events, self.home, self.away = [], url, ""
        r = self.call("Page.navigate", url=url)
        self._stop_if_away()
        if r.get("errorText"):
            raise BrowserError(f"{url[:120]}: {r['errorText']}")
        end = time.monotonic() + patience
        while time.monotonic() < end and not any(e.get("method") == "Page.loadEventFired" for e in self.events):
            self.wait(0.1)
        pdf = self.run("document.contentType") == "application/pdf"
        if pdf:  # the PDF viewer draws at half size on a sharp screen, which would make the "before" look worse than it is
            self.size(WIDTH, HEIGHT, sharp=1)
            if "#" not in url:  # a phone shows the page alone, fitted to the width, with no side panel
                self.call("Page.navigate", url="about:blank")  # otherwise only the "#" part changes and nothing reloads
                self.wait(0.3)
                return self.open(url + "#toolbar=0&navpanes=0&view=FitH", settle)
        self.wait(max(settle, 2) if pdf else settle)
        self._stop_if_away()
        m = self.run(MEASURE)
        m["errors"] = [e["params"]["exceptionDetails"].get("exception", {}).get("description", "script error").split("\n")[0]
                       for e in self.events if e.get("method") == "Runtime.exceptionThrown"]
        return m

    def _stop_if_away(self):
        if self.away:
            raise SentAway(f"The page tried to send a phone to a different website, {urlparse(self.away).hostname}. It was stopped.")

    def shot(self, path, hide: str = "", y: int = 0):
        if hide:
            self.run(f"{HIDE}({json.dumps(hide)})")
        self.run(f"(scrollTo(0, {int(y)}), new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))).then(() => 1))")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"]))


def phone_problems(m: dict) -> list[dict]:
    from .site import problem
    out = []
    if m["page_width"] > WIDTH + 8:
        out.append(problem("phone_sideways", "People have to scroll sideways on a phone",
                           f"On a {WIDTH}-pixel phone screen the page is {m['page_width']} pixels wide."))
    if m["text"] > 80 and m["tiny_share"] > 0.3:
        out.append(problem("phone_tiny_text", "The text is too small to read on a phone",
                           f"{round(m['tiny_share'] * 100)}% of the text shows below 11 pixels. The smallest is {m['smallest']} pixels."))
    return out
