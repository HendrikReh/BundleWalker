# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Text extraction worker. No workspace access, credentials or application imports."""

import resource
import socket
import ssl
import sys
from contextlib import closing
from html.parser import HTMLParser
from http.client import HTTPSConnection
from io import BytesIO
from ipaddress import ip_address
from urllib.parse import urlsplit

LIMIT = 3_000_000
MAX_TEXT = 1_000_000


class _Text(HTMLParser):
    # The end tag of a head is optional, so what is in it is named instead of the head.
    _ignore = frozenset(
        {"script", "style", "template", "noscript", "svg", "iframe", "object", "title"}
    )
    _blocks = frozenset(
        {
            "article",
            "section",
            "p",
            "li",
            "br",
            "div",
            "tr",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "pre",
            "hr",
        }
    )

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._ignore:
            self.hidden.append(tag)
        elif not self.hidden and tag in self._blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in self._blocks:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def html_text(data: bytes) -> str:
    parser = _Text()
    parser.feed(data.decode("utf-8-sig"))
    parser.close()
    return "\n".join(
        " ".join(line.split()) for line in "".join(parser.parts).splitlines() if line.strip()
    )


def _public_address(host: str) -> str:
    addresses = [
        ip_address(info[4][0]) for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ]
    if not addresses or any(
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_unspecified
        for ip in addresses
    ):
        raise ValueError
    return str(addresses[0])


def fetch(url: str) -> str:
    parsed = urlsplit(url)
    host = parsed.hostname
    if (
        len(url) > 2048
        or not url.isascii()
        or not url.isprintable()
        or " " in url
        or "\\" in url
        or parsed.scheme != "https"
        or not host
        or "%" in host
        or parsed.port not in (443, None)
        or parsed.username is not None
        or parsed.fragment
    ):
        raise ValueError
    address = _public_address(host)
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # Dial exactly the checked address. Keep the requested host for SNI, TLS and Host.
    with (
        closing(HTTPSConnection(host, timeout=6, context=context)) as client,
        socket.create_connection((address, 443), timeout=6) as connection,
    ):
        client.sock = context.wrap_socket(connection, server_hostname=host)
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        client.request(
            "GET", target, headers={"Accept": "text/html,text/plain", "Accept-Encoding": "identity"}
        )
        with client.getresponse() as response:
            media = response.headers.get_content_type()
            if (
                response.status != 200
                or media not in ("text/html", "text/plain")
                or response.getheader("Content-Encoding", "identity") != "identity"
            ):
                raise ValueError
            body = response.read(LIMIT + 1)
            if len(body) > LIMIT:
                raise ValueError
    text = html_text(body) if media == "text/html" else body.decode("utf-8-sig")
    if not text.strip():
        raise ValueError
    return f"Source: {url}\n\n{text}"


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    if not data.startswith(b"%PDF-"):
        raise ValueError
    pdf = PdfReader(BytesIO(data))
    if pdf.is_encrypted or len(pdf.pages) > 200:
        raise ValueError
    parts: list[str] = []
    length = 0
    for number, page in enumerate(pdf.pages, 1):
        content = page.extract_text().strip()
        length += len(content)
        if length > MAX_TEXT:
            raise ValueError
        if content:
            parts.append(f"Page {number}\n{content}")
    return "\n\n".join(parts)


def main() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
    data = sys.stdin.buffer.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError
    kind = sys.argv[1]
    result = (
        fetch(data.decode("ascii"))
        if kind == "url"
        else pdf_text(data)
        if kind == "pdf"
        else html_text(data)
    )
    if len(result) > MAX_TEXT or not result.strip() or "\0" in result:
        raise ValueError
    sys.stdout.buffer.write(result.encode("utf-8"))


if __name__ == "__main__":
    main()
