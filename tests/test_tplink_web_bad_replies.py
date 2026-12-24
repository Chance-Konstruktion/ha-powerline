"""Hostile input for ``tplink_web``: it must end as ``WebError``, never as a crash."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from custom_components.powerline import tplink_web as web

SU_PAGE = b"<html><body>login?form=auth</body></html>"


@pytest.fixture
def adapter():
    """Local web server: a fixed page for GET, ``server.reply`` for every POST."""

    class Handler(BaseHTTPRequestHandler):
        def _send(self, data):
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802 - http.server naming
            self._send(SU_PAGE)

        def do_POST(self):  # noqa: N802 - http.server naming
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self._send(self.server.reply)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.reply = b"{}"
    server.host = f"127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("raw", ["127.0.0.1:²", "127.0.0.1:٣", "127.0.0.1:８０"])
def test_port_must_be_ascii_digits(raw):
    # str.isdigit() accepts these; int() then raises for some and converts others.
    with pytest.raises(web.WebError) as err:
        web.normalize_host(raw)
    assert err.value.stage == web.STAGE_HOST


def test_deeply_nested_json_is_a_web_error(adapter):
    adapter.reply = b"[" * 20000 + b"]" * 20000
    with pytest.raises(web.WebError) as err:
        web.SuSession(adapter.host, 2).post(
            "/login?form=keys", {"operation": "read"}, web.STEP_SU_KEYS
        )
    assert err.value.stage == web.STAGE_TOKEN


def test_deeply_nested_encrypted_json_is_a_web_error(adapter, monkeypatch):
    adapter.reply = b'{"data": "x"}'
    monkeypatch.setattr(web, "su_aes_decrypt", lambda *_: "[" * 20000 + "]" * 20000)
    session = web.SuSession(adapter.host, 2)
    session.sign_key = ("ab" * 128, "10001")
    with pytest.raises(web.WebError) as err:
        session.call("/login?form=login", {"operation": "login"}, web.STEP_SU_LOGIN)
    assert err.value.stage == web.STAGE_TOKEN


@pytest.mark.parametrize("depth", [500, 600])
def test_probe_survives_deeply_nested_json(adapter, depth):
    adapter.reply = b'{"a":' * depth + b"1" + b"}" * depth
    assert web.probe(adapter.host, timeout=2).startswith("Powerline web probe")
