# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import ssl
from base64 import b64encode
from pathlib import Path
from unittest.mock import patch

import pytest

from bundlewalker.application import capture_worker as worker
from tests.interfaces.web.conftest import AuthenticatedWebClient

PREVIEW = "/api/v1/capture"


def _pdf() -> bytes:
    text = b"BT /F1 14 Tf 50 700 Td (Test paper) Tj ET"
    objects = [
        b"/Type /Catalog /Pages 2 0 R",
        b"/Type /Pages /Kids [3 0 R] /Count 1",
        b"/Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R",
        b"/Type /Font /Subtype /Type1 /BaseFont /Helvetica",
        b"/Length %d >>\nstream\n" % len(text) + text + b"\nendstream",
    ]
    doc = b"%PDF-1.4\n"
    offsets = b"0000000000 65535 f \n"
    for i, body in enumerate(objects, 1):
        offsets += b"%010d 00000 n \n" % len(doc)
        doc += b"%d 0 obj\n<< " % i + body + (b"" if i == 5 else b" >>") + b"\nendobj\n"
    return (
        doc
        + b"xref\n0 6\n"
        + offsets
        + b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % len(doc)
    )


def test_capture_previews_readable_data_without_persisting_it(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    for kind, body, expected in (
        (
            "html",
            b"<style>private</style><script>private</script><p>A &amp; B</p><p>More</p>",
            "A & B\nMore",
        ),
        ("pdf", _pdf(), "Test paper"),
    ):
        result = authenticated_client.post_json(
            PREVIEW, {"kind": kind, "data": b64encode(body).decode()}
        )
        assert result.status_code == 200
        assert expected in result.json()["content"]
        assert "private" not in result.text
    assert not list((tmp_path / "knowledge" / "raw").glob("*.txt"))


@pytest.mark.parametrize(
    "document",
    [
        "<html><head><title>private</title></head><body><p>Hello</p></body></html>",
        "<html><head><title>private</title><body><p>Hello</p></body></html>",
        "<html><head><meta charset=utf-8><title>private</title><p>Hello</p></html>",
        "<head><title>private</title><script>private</script>Hello",
        "<title>private</title><p>Hello",
        "<p>Hello</p><svg><title>private</title><text>private</text></svg>",
    ],
)
def test_html_text_does_not_need_the_optional_head_tags(document: str) -> None:
    assert worker.html_text(document.encode()) == "Hello"


@pytest.mark.parametrize(
    "kind,data",
    [
        ("url", "http://example.org"),
        ("url", "https://127.0.0.1/secret"),
        ("url", "https://[::1]/"),
        ("url", "https://person:token@example.org/"),
        ("url", "file:///private"),
        ("html", "@@"),
        ("pdf", "YWJj"),
    ],
)
def test_capture_rejects_unsafe_input(
    authenticated_client: AuthenticatedWebClient, kind: str, data: str
) -> None:
    response = authenticated_client.post_json(PREVIEW, {"kind": kind, "data": data})
    assert response.status_code == 422
    assert data not in response.text


def test_public_preview_pins_resolution_and_does_not_follow_redirects() -> None:
    url = "https://example.org/article?a=b"
    with (
        patch.object(
            worker.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]
        ) as dns,
        patch.object(worker.socket, "create_connection") as dial,
        patch.object(worker.ssl, "create_default_context") as tls,
        patch.object(worker, "HTTPSConnection") as https,
    ):
        response = https.return_value.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "text/html"
        response.getheader.return_value = "identity"
        response.read.return_value = b"<p>Local example</p>"
        assert worker.fetch(url) == f"Source: {url}\n\nLocal example"
        assert tls.return_value.minimum_version == ssl.TLSVersion.TLSv1_2
        dial.assert_called_once_with(("93.184.216.34", 443), timeout=6)
        tls.return_value.wrap_socket.assert_called_once_with(
            dial.return_value.__enter__.return_value, server_hostname="example.org"
        )
        assert https.return_value.request.call_args.args == ("GET", "/article?a=b")
        response.status = 302
        with pytest.raises(ValueError):
            worker.fetch(url)
        assert https.return_value.request.call_count == 2
        dns.return_value.append((2, 1, 6, "", ("192.168.1.1", 443)))
        with pytest.raises(ValueError):
            worker.fetch(url)
        assert dial.call_count == 2


def test_preview_keeps_hostname_and_certificate_verification() -> None:
    with (
        patch.object(
            worker.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]
        ),
        patch.object(worker.socket, "create_connection"),
        patch.object(ssl.SSLContext, "wrap_socket", side_effect=ssl.SSLError),
        patch.object(worker, "HTTPSConnection") as https,
        pytest.raises(ssl.SSLError),
    ):
        worker.fetch("https://example.org")
    context = https.call_args.kwargs["context"]
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert context.check_hostname
    assert context.verify_mode == ssl.CERT_REQUIRED
    https.return_value.request.assert_not_called()
