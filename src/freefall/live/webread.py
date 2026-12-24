"""Echo: `web.read "https://..." "https://..."`: the text of public pages, several at once, without the browser.

A research step that opened, waited for and read five pages one after another takes two seconds this way.
Only plain public http(s) pages: nothing on this PC or the home network, no cookies, no sign-ins, no forms.
A site that refuses or needs its scripts is opened in the browser instead, like before."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

from . import pagetext, pyrun
from .files import FileToolError

MAX_BYTES = 4_000_000
MAX_PAGES = 8
ALL_CHARS = 24_000
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; Echo desktop assistant, reads one page for its user)",
           "Accept": "text/html,text/plain,application/json;q=0.9", "Accept-Language": "en;q=0.9,*;q=0.5"}


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _public(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6:
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.sixtofour or ip.teredo or ip in _NAT64 or int(ip) < 2**32:  # an IPv4 address inside: not needed for a public page
            return False
    return ip.is_global and not ip.is_multicast


async def _check(url: str) -> None:
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.port not in (None, 80, 443):
        raise FileToolError(f"not a public web page: {url[:120]}")
    try:
        found = await asyncio.get_running_loop().getaddrinfo(u.hostname, u.port or 443)
    except OSError:
        raise FileToolError(f"no such site: {u.hostname}") from None
    if not found or not all(_public(a[4][0]) for a in found):
        raise FileToolError(f"{u.hostname} is not on the public internet: open it in the browser")


def _client(httpx):
    """Every connection goes to an address looked up and checked here, at the moment it is made: a name that
    points somewhere else a second later (DNS rebinding) does not reach this PC or the home network."""
    import httpcore
    from httpcore._backends.auto import AutoBackend

    class Checked(httpcore.AsyncNetworkBackend):
        inner = AutoBackend()

        async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            try:
                found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except OSError as e:
                raise httpcore.ConnectError(str(e)) from None
            addrs = [a[4][0] for a in found]
            if not addrs or not all(_public(a) for a in addrs):
                raise httpcore.ConnectError(f"{host} is not on the public internet")
            addrs.sort(key=lambda a: ":" in a)
            for i, addr in enumerate(addrs[:3], 1):
                try:
                    return await self.inner.connect_tcp(addr, port, timeout=min(timeout or 9, 4), local_address=local_address, socket_options=socket_options)
                except (httpcore.ConnectError, httpcore.ConnectTimeout):
                    if i == len(addrs[:3]):
                        raise

        async def connect_unix_socket(self, *a, **k):
            raise httpcore.ConnectError("not allowed")

        async def sleep(self, seconds):
            await asyncio.sleep(seconds)

    way = httpx.AsyncHTTPTransport(trust_env=False)
    way._pool = httpcore.AsyncConnectionPool(ssl_context=httpx.create_ssl_context(trust_env=False), max_connections=16, network_backend=Checked())
    return httpx.AsyncClient(headers=HEADERS, timeout=9, follow_redirects=False, transport=way, trust_env=False)


async def _one(client, url: str) -> tuple[str, str]:
    """("html" or "", what the site sent) or FileToolError. Redirects are followed here so that each address is checked."""
    for _ in range(6):
        await _check(url)
        async with client.stream("GET", url) as r:
            if r.is_redirect:
                url = urljoin(url, r.headers.get("location", ""))
                continue
            if r.status_code >= 400:
                raise FileToolError(f"the site answered {r.status_code}" + (" (it wants a real browser)" if r.status_code in (401, 403, 429, 503) else ""))
            kind = r.headers.get("content-type", "").lower()
            if kind and not re.match(r"text/|application/(?:json|xml|xhtml)", kind):
                raise FileToolError(f"it is not a page but {kind.split(';')[0]}")
            raw = b""
            async for part in r.aiter_bytes():
                raw += part
                if len(raw) > MAX_BYTES:
                    break
            src = raw.decode(r.charset_encoding or "utf-8", "replace")
            return ("html" if "html" in kind or src.lstrip()[:1] == "<" else ""), src
    raise FileToolError("too many redirects")


async def read(args: list[str], *, client=None) -> tuple[str, int]:
    """(the pages' texts for the planner, how many could be read). Arguments that are no address are words to look for."""
    import httpx

    urls = [a.strip() for a in args if re.match(r"https?://", a.strip(), re.I)]
    words = " | ".join(a for a in args if not re.match(r"https?://", a.strip(), re.I))
    urls = list(dict.fromkeys(urls))[:MAX_PAGES]
    if not urls:
        raise FileToolError('web.read needs addresses: web.read "https://en.wikipedia.org/wiki/Oslo"')
    own = client is None
    client = client or _client(httpx)

    async def get(url):
        try:
            async with asyncio.timeout(12):
                return *(await _one(client, url)), True
        except (FileToolError, httpx.HTTPError, TimeoutError, OSError, UnicodeError, LookupError, ValueError) as e:
            return "", why(e), False

    def why(e) -> str:
        return f"could not be read this way ({str(e)[:120] or type(e).__name__}): open it in the browser and write read"

    def text_of(kind, src, ok, pages):
        title, text = next(pages) if ok and kind else ("", src)
        if ok and (len(text) < 300 and re.search(r"javascript|enable|browser|captcha|robot|cookies", text, re.I) or len(text) < 40):
            return "", why("the page is empty without its scripts"), False
        return title, text, ok

    try:
        got = await asyncio.gather(*(get(u) for u in urls))
    finally:
        if own:
            await client.aclose()
    html = [src for kind, src, ok in got if ok and kind]
    if html:  # parsed in its own process with a time limit
        try:
            pages = iter((await asyncio.to_thread(pyrun._box, {"do": "pages", "pages": html}, 15))["pages"])
        except FileToolError as e:
            pages = iter([["", why(e)]] * len(html))
    else:
        pages = iter(())
    got = [text_of(*g, pages) for g in got]
    room = max(2500, ALL_CHARS // len(urls))
    out = []
    for url, (title, text, ok) in zip(urls, got):
        if ok:
            if words:
                text = text[:500].rsplit("\n", 1)[0] + "\n" + pagetext.find(text, words, limit=room)
            elif len(text) > room:
                text = text[:room].rsplit("\n", 1)[0] + f'\n[... {len(text) - room} more characters: web.read "{url}" "a word in it" shows other places]'
        out.append(f"--- {url} ({title})\n{text}")
    return "\n".join(out), sum(ok for *_, ok in got)
