"""Web restart for TP-Link Wi-Fi adapters (#123): protocol and options flow.

A small fake adapter (``FakeWpa``) answers like the TL-WPA4220 V5 web
interface: it hands out a nonce and a dictionary, accepts only the session id
computed from the right password, and counts reboots. Nothing here talks to
real hardware.
"""

import asyncio
import socket
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from custom_components.powerline import config_flow as cf
from custom_components.powerline import tplink_web as web
from custom_components.powerline.const import (
    CONF_SCAN_INTERVAL,
    CONF_WEB_ACCESS,
    CONF_WEB_ACCESS_SETUP,
    CONF_WEB_ADAPTER,
    CONF_WEB_HOST,
    CONF_WEB_PASSWORD,
    CONF_WEB_REMOVE,
)

PASSWORD = "geheim-123"
NONCE = "a1B2c3D4e5F6"
DICTIONARY = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJ"


# -- the encoding ---------------------------------------------------------------

def _reference_encode(a: str, b: str, c: str) -> str:
    """The JavaScript securityEncode, transcribed step by step (ASCII input)."""
    out = ""
    for m in range(max(len(a), len(b))):
        k = l = 187
        if m >= len(a):
            l = ord(b[m])
        elif m >= len(b):
            k = ord(a[m])
        else:
            k, l = ord(a[m]), ord(b[m])
        out += c[(k ^ l) % len(c)]
    return out


@pytest.mark.parametrize(
    "text,key",
    [
        ("admin", web.AUTH_KEY),
        ("a-much-longer-password-than-the-key", web.AUTH_KEY),
        ("", web.AUTH_KEY),
        (NONCE, "short"),
    ],
)
def test_security_encode_matches_the_javascript(text, key):
    assert web.security_encode(text, key, web.AUTH_DICTIONARY) == _reference_encode(
        text, key, web.AUTH_DICTIONARY
    )


def test_security_encode_length_is_the_longer_input():
    assert len(web.security_encode("ab", web.AUTH_KEY, DICTIONARY)) == len(web.AUTH_KEY)
    assert len(web.security_encode("x" * 40, "ab", DICTIONARY)) == 40


def test_security_encode_known_value():
    """Hand-computed: 'A'(65) ^ 'B'(66) = 3 -> dictionary[3]; then 187 ^ 'C'(67)
    = 248, 248 % 10 = 8 -> dictionary[8]."""
    assert web.security_encode("A", "BC", "0123456789") == "38"


def test_security_encode_refuses_empty_dictionary():
    with pytest.raises(ValueError):
        web.security_encode("a", "b", "")


def test_org_auth_pwd_uses_tp_links_fixed_key():
    assert web.org_auth_pwd(PASSWORD) == _reference_encode(
        PASSWORD, web.AUTH_KEY, web.AUTH_DICTIONARY
    )


# -- host field -----------------------------------------------------------------

@pytest.mark.parametrize(
    "raw,expected",
    [
        ("192.168.0.4", "192.168.0.4"),
        (" 192.168.0.4 ", "192.168.0.4"),
        ("http://192.168.0.4/", "192.168.0.4"),
        ("wpa4220.local:8080", "wpa4220.local:8080"),
    ],
)
def test_normalize_host_accepts_plain_addresses(raw, expected):
    assert web.normalize_host(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "192.168.0.4/cgi", "user@192.168.0.4", "https://192.168.0.4",
     "192.168.0.4:99999", "192.168.0.4:abc", "a b"],
)
def test_normalize_host_rejects_urls_and_junk(raw):
    with pytest.raises(web.WebError) as err:
        web.normalize_host(raw)
    assert err.value.stage == web.STAGE_HOST


# -- the conversation against a fake adapter -------------------------------------

class FakeWpa:
    """Answers like a TL-WPA4220 V5 web interface."""

    def __init__(self, password=PASSWORD, token_reply=None, reboot_reply="00000",
                 login_status=200, token_status=200):
        self.password = password
        self.token_status = token_status
        self.token_reply = token_reply
        self.reboot_reply = reboot_reply
        self.login_status = login_status
        self.reboots = 0
        self.requests = []
        self.headers = []
        self.session = web.security_encode(
            NONCE, web.org_auth_pwd(password), DICTIONARY
        )
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server naming
                fake.requests.append(self.path)
                fake.headers.append(dict(self.headers))
                query = parse_qs(urlparse(self.path).query)
                code = query.get("code", [""])[0]
                asyn = query.get("asyn", [""])[0]
                sid = query.get("id", [""])[0]
                if code == "7" and asyn == "0" and fake.login_status != 200:
                    self.send_response(fake.login_status)
                    self.send_header("WWW-Authenticate", 'Basic realm="TL-WPA4220"')
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if code == "7" and asyn == "1":
                    body = fake.token_reply or "\r\n".join(
                        ["00007", "00004", "00000", NONCE, DICTIONARY, "0"]
                    )
                elif code == "7" and asyn == "0":
                    body = "00000" if sid == fake.session else "00007"
                elif code == "6" and asyn == "1":
                    if sid != fake.session:
                        body = "00007"
                    else:
                        fake.reboots += 1
                        body = fake.reboot_reply
                else:
                    body = "00001"
                data = body.encode()
                status = fake.token_status if (code, asyn) == ("7", "1") else 200
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def wpa():
    fake = FakeWpa()
    yield fake
    fake.close()


def test_reboot_logs_in_and_reboots(wpa):
    web.reboot(wpa.host, PASSWORD, timeout=2)
    assert wpa.reboots == 1
    assert [p.split("&id=")[0] for p in wpa.requests] == [
        "/?code=7&asyn=1",
        "/?code=7&asyn=0",
        "/?code=6&asyn=1",
    ]


def test_password_never_goes_over_the_wire_in_clear(wpa):
    web.reboot(wpa.host, PASSWORD, timeout=2)
    assert not any(PASSWORD in p for p in wpa.requests)


def test_check_login_never_reboots(wpa):
    web.check_login(wpa.host, PASSWORD, timeout=2)
    assert wpa.reboots == 0
    assert not any("code=6" in p for p in wpa.requests)


def test_wrong_password_is_a_login_error_and_no_reboot(wpa):
    with pytest.raises(web.WebError) as err:
        web.reboot(wpa.host, "falsch", timeout=2)
    assert err.value.stage == web.STAGE_LOGIN
    assert wpa.reboots == 0
    assert "falsch" not in str(err.value)


def test_unexpected_token_reply_is_reported_as_unsupported():
    fake = FakeWpa(token_reply="<html>other firmware</html>")
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(fake.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_TOKEN
    finally:
        fake.close()


def test_refused_reboot_is_an_error():
    fake = FakeWpa(reboot_reply="00003")
    try:
        with pytest.raises(web.WebError) as err:
            web.reboot(fake.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_REBOOT
    finally:
        fake.close()


def test_closed_port_is_reported_as_refused():
    # Port 9 (discard) on localhost: nothing listens there in CI.
    with pytest.raises(web.WebError) as err:
        web.check_login("127.0.0.1:9", PASSWORD, timeout=5)  # Windows retries ~2 s
    assert err.value.stage == web.STAGE_REFUSED


class _Silent:
    """Accepts connections but never answers -- a hanging web interface."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.host = f"127.0.0.1:{self.sock.getsockname()[1]}"

    def close(self):
        self.sock.close()


def test_silent_host_is_reported_as_timeout():
    silent = _Silent()
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(silent.host, PASSWORD, timeout=0.5)
        assert err.value.stage == web.STAGE_TIMEOUT
    finally:
        silent.close()


class _Status:
    """A web server that answers every POST with a fixed HTTP status."""

    def __init__(self, status, location=None):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server naming
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.mark.parametrize("status", [403, 404, 500])
def test_non_200_answer_names_the_http_status(status):
    srv = _Status(status)
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(srv.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_HTTP
        assert err.value.status == status
        assert f"HTTP {status}" in err.value.detail
    finally:
        srv.close()


def test_requests_carry_the_headers_of_the_adapters_web_page(wpa):
    web.reboot(wpa.host, PASSWORD, timeout=2)
    assert len(wpa.headers) == 3
    for headers in wpa.headers:
        assert headers["User-Agent"] == web.USER_AGENT
        assert headers["Referer"] == f"http://{wpa.host}/"
        assert headers["Content-Type"] == "text/plain;charset=UTF-8"
        assert headers["Accept"] == "text/plain, */*; q=0.01"
        assert headers["X-Requested-With"] == "XMLHttpRequest"


def test_http_error_on_the_first_request_names_the_token_step():
    srv = _Status(401)
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(srv.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_HTTP
        assert err.value.detail.startswith(web.STEP_TOKEN + ": HTTP 401")
    finally:
        srv.close()


def test_http_401_on_login_is_a_rejected_password():
    # The original firmware refuses a wrong password with 401 (frame.js).
    fake = FakeWpa(login_status=401)
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(fake.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_LOGIN
        assert err.value.status == 401
        assert err.value.detail.startswith(web.STEP_LOGIN + ": password rejected")
        assert 'expects Basic realm="TL-WPA4220"' in err.value.detail
        assert PASSWORD not in str(err.value)
        assert fake.reboots == 0
    finally:
        fake.close()


def test_key_lines_in_a_401_reply_are_used_like_the_firmware_does():
    # WPA4220 V5 1.0.12: the key request is answered with HTTP 401 and the six
    # lines; the web page reads key and dictionary from that refusal (#123).
    fake = FakeWpa(token_status=401)
    try:
        web.reboot(fake.host, PASSWORD, timeout=2)
        assert fake.reboots == 1
    finally:
        fake.close()


@pytest.mark.parametrize("status_line", ["00004", "00006", "00000", "00005"])
def test_key_reply_with_any_status_in_line_two_logs_in(status_line):
    # The same WPA4220 V5 answered 00004 on one day and 00006 the next (#123);
    # the firmware's web page logs in with key and dictionary either way.
    reply = "\r\n".join(["00007", status_line, "00000", NONCE, DICTIONARY, "0"])
    fake = FakeWpa(token_status=401, token_reply=reply)
    try:
        web.reboot(fake.host, PASSWORD, timeout=2)
        assert fake.reboots == 1
    finally:
        fake.close()


def test_locked_adapter_is_reported_without_a_login_attempt():
    reply = "\r\n".join(["00007", "00001", "00000", NONCE, DICTIONARY, "0"])
    fake = FakeWpa(token_status=401, token_reply=reply)
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(fake.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_LOGIN
        assert "locked" in err.value.detail
        assert fake.reboots == 0
    finally:
        fake.close()


def test_401_without_key_and_dictionary_stays_an_http_error():
    fake = FakeWpa(token_status=401, token_reply="00007\r\n00006\r\n00000")
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(fake.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_HTTP
    finally:
        fake.close()


def test_empty_401_on_the_key_request_stays_an_http_error():
    srv = _Status(401)
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(srv.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_HTTP
    finally:
        srv.close()


def test_transport_errors_name_the_step_too():
    with pytest.raises(web.WebError) as err:
        web.check_login("127.0.0.1:9", PASSWORD, timeout=5)
    assert err.value.detail.startswith(web.STEP_TOKEN + ": ")


def test_redirect_names_its_target():
    srv = _Status(302, location="/webpages/login.html")
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(srv.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_HTTP
        assert "/webpages/login.html" in err.value.detail
    finally:
        srv.close()


def test_unsupported_reply_describes_its_shape_without_the_password():
    fake = FakeWpa(token_reply="<html>other firmware</html>")
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(fake.host, PASSWORD, timeout=2)
        assert "1 line(s)" in err.value.detail
        assert "<html>other firmware" in err.value.detail
        assert PASSWORD not in str(err.value)
    finally:
        fake.close()


def test_web_access_step_shows_the_http_detail():
    srv = _Status(403)
    try:
        flow = _flow()
        asyncio.run(flow.async_step_init(_general(**{CONF_WEB_ACCESS_SETUP: True})))
        result = asyncio.run(flow.async_step_web_access({
            CONF_WEB_ADAPTER: MAC, CONF_WEB_HOST: srv.host, CONF_WEB_PASSWORD: PASSWORD,
        }))
        assert result["errors"] == {"base": "web_http"}
        assert "HTTP 403" in result["description_placeholders"]["detail"]
    finally:
        srv.close()


def test_every_stage_has_a_translated_message():
    import json
    import pathlib

    base = pathlib.Path(cf.__file__).parent
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        errors = json.loads((base / name).read_text(encoding="utf-8"))["options"]["error"]
        for key in cf._WEB_ERRORS.values():
            assert key in errors, (name, key)


# -- options flow -----------------------------------------------------------------

MAC = "50:C7:BF:00:00:01"


class FakeHass:
    def __init__(self):
        self.data = {}

    async def async_add_executor_job(self, func, *args):
        return func(*args)


def _flow(options=None):
    flow = cf.TpLinkPowerlineOptionsFlow()
    flow.config_entry = types.SimpleNamespace(
        entry_id="e1",
        options=options or {},
        data={"devices": [{"mac": MAC.lower(), "model": "TL-WPA4220"}]},
    )
    flow.hass = FakeHass()
    return flow


def _general(**extra):
    return {CONF_SCAN_INTERVAL: 120, **extra}


def test_init_form_offers_the_web_access_checkbox():
    result = asyncio.run(_flow().async_step_init())
    # Mit echtem voluptuous ist data_schema ein vol.Schema, im Stub ein dict.
    schema = result["data_schema"]
    keys = getattr(schema, "schema", schema)
    assert CONF_WEB_ACCESS_SETUP in [str(k) for k in keys]


def test_saving_general_options_keeps_existing_web_access():
    stored = [{"mac": MAC, CONF_WEB_HOST: "10.0.0.5", CONF_WEB_PASSWORD: "x"}]
    flow = _flow({CONF_WEB_ACCESS: stored})
    result = asyncio.run(flow.async_step_init(_general()))
    assert result["type"] == "create_entry"
    assert result["data"][CONF_WEB_ACCESS] == stored
    assert CONF_WEB_ACCESS_SETUP not in result["data"]


def test_web_access_step_checks_login_and_stores_target(wpa):
    flow = _flow()
    form = asyncio.run(flow.async_step_init(_general(**{CONF_WEB_ACCESS_SETUP: True})))
    assert form["step_id"] == "web_access"
    result = asyncio.run(flow.async_step_web_access({
        CONF_WEB_ADAPTER: MAC, CONF_WEB_HOST: wpa.host, CONF_WEB_PASSWORD: PASSWORD,
    }))
    assert result["type"] == "create_entry"
    assert result["data"][CONF_SCAN_INTERVAL] == 120
    assert result["data"][CONF_WEB_ACCESS] == [
        {"mac": MAC, CONF_WEB_HOST: wpa.host, CONF_WEB_PASSWORD: PASSWORD}
    ]
    assert wpa.reboots == 0  # the check only logs in


def test_web_access_step_reports_wrong_password(wpa):
    flow = _flow()
    asyncio.run(flow.async_step_init(_general(**{CONF_WEB_ACCESS_SETUP: True})))
    result = asyncio.run(flow.async_step_web_access({
        CONF_WEB_ADAPTER: MAC, CONF_WEB_HOST: wpa.host, CONF_WEB_PASSWORD: "falsch",
    }))
    assert result["type"] == "form"
    assert result["errors"] == {"base": "web_login_failed"}


def test_empty_password_keeps_the_stored_one(wpa):
    stored = [{"mac": MAC, CONF_WEB_HOST: "10.0.0.5", CONF_WEB_PASSWORD: PASSWORD}]
    flow = _flow({CONF_WEB_ACCESS: stored})
    asyncio.run(flow.async_step_init(_general(**{CONF_WEB_ACCESS_SETUP: True})))
    result = asyncio.run(flow.async_step_web_access({
        CONF_WEB_ADAPTER: MAC, CONF_WEB_HOST: wpa.host, CONF_WEB_PASSWORD: "",
    }))
    assert result["type"] == "create_entry"
    assert result["data"][CONF_WEB_ACCESS][0][CONF_WEB_PASSWORD] == PASSWORD


def test_remove_drops_the_target_without_contacting_the_adapter():
    stored = [{"mac": MAC, CONF_WEB_HOST: "10.0.0.5", CONF_WEB_PASSWORD: "x"}]
    flow = _flow({CONF_WEB_ACCESS: stored})
    asyncio.run(flow.async_step_init(_general(**{CONF_WEB_ACCESS_SETUP: True})))
    result = asyncio.run(flow.async_step_web_access({
        CONF_WEB_ADAPTER: MAC, CONF_WEB_HOST: "10.0.0.5", CONF_WEB_REMOVE: True,
    }))
    assert result["type"] == "create_entry"
    assert result["data"][CONF_WEB_ACCESS] == []


def test_web_access_entries_ignores_junk():
    assert cf.web_access_entries({CONF_WEB_ACCESS: ["x", {"mac": ""}, {"mac": "aa"}]}) == []
    assert cf.web_access_entries({}) == []


# -- web probe (developer beta) ---------------------------------------------------

class _RefererWpa:
    """A web interface with a referer check, like the firmware's httpRefererAuth.

    ``GET /`` serves a login page with two scripts; the token request is only
    answered when the Referer is exactly ``http://<host>/``, otherwise 401.
    """

    def __init__(self):
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status, body=b"", headers=()):
                self.send_response(status)
                for key, value in headers:
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802 - http.server naming
                fake.requests.append(("GET", self.path))
                if self.path == "/":
                    page = (
                        "<html><head><title>TL-WPA4220</title>"
                        '<script src="/js/lib.js"></script>'
                        '<script src="js/login.js"></script>'
                        '<script src="https://cdn.example/x.js"></script>'
                        "</head><body>login</body></html>"
                    )
                    self._send(200, page.encode(), [
                        ("Server", "TP-LINK HTTPD"),
                        ("Set-Cookie", "JSESSIONID=deadbeefcafe; path=/"),
                    ])
                elif self.path == "/js/lib.js":
                    self._send(200, b"function securityEncode(a,b,c){} var orgAuthPwd;")
                elif self.path == "/js/login.js":
                    self._send(200, b"$.post('/?code=7&asyn=1')")
                else:
                    self._send(404)

            def do_POST(self):  # noqa: N802 - http.server naming
                fake.requests.append(("POST", self.path))
                query = parse_qs(urlparse(self.path).query)
                if query.get("code") == ["7"] and query.get("asyn") == ["1"]:
                    if self.headers.get("Referer") != f"http://{fake.host}/":
                        self._send(401, b"<html><body>401 Unauthorized</body></html>")
                        return
                    body = "\r\n".join(["00007", "00004", "00000", NONCE, DICTIONARY, "0"])
                    self._send(200, body.encode())
                else:
                    self._send(200, b"00001")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def referer_wpa():
    fake = _RefererWpa()
    yield fake
    fake.close()


def test_probe_reads_the_login_page_and_its_scripts(referer_wpa):
    report = web.probe(referer_wpa.host, timeout=2)
    assert "GET /\n  HTTP 200 OK" in report
    assert "title: 'TL-WPA4220'" in report
    assert "Server: TP-LINK HTTPD" in report
    assert "/js/lib.js: HTTP 200" in report
    assert "markers: securityEncode, orgAuthPwd" in report
    assert "js/login.js: HTTP 200" in report and "code=7, asyn" in report
    assert "cdn.example" not in report  # foreign scripts are not fetched


def test_probe_shows_which_token_variant_the_adapter_accepts(referer_wpa):
    report = web.probe(referer_wpa.host, timeout=2)
    blocks = report.split("/?code=7&asyn=1 (")[1:]
    by_label = {b.split(")", 1)[0]: b for b in blocks}
    assert "HTTP 200 OK, 6 line(s), codes 00007 00004 00000" in by_label[
        "POST as the login sends it"
    ]
    assert "HTTP 401" in by_label["POST without Referer"]
    assert "401 Unauthorized" in by_label["POST without Referer"]
    assert "HTTP 401" in by_label["POST, Referer without slash"]


def test_probe_report_leaks_no_session_values_address_or_cookie(referer_wpa):
    report = web.probe(referer_wpa.host, timeout=2)
    assert NONCE not in report
    assert DICTIONARY not in report
    assert "127.0.0.1" not in report and "<host>" in report
    assert "deadbeefcafe" not in report
    assert "Set-Cookie (names only): JSESSIONID" in report


def test_probe_never_logs_in_or_reboots(referer_wpa):
    web.probe(referer_wpa.host, timeout=2)
    paths = [p for _, p in referer_wpa.requests]
    assert not any("asyn=0" in p or "code=6" in p for p in paths)


def test_probe_survives_an_unreachable_adapter():
    # Refused on Linux, a timeout on Windows (which retries a closed port).
    report = web.probe("127.0.0.1:9", timeout=0.5)
    assert report.startswith("Powerline web probe")
    assert "GET /\n  failed: " in report
    assert report.count("  failed: ") == 6


def test_probe_rejects_a_bad_address_without_contacting_anything():
    assert web.probe("http://x/y").startswith("web probe: invalid address")


def test_failed_check_with_http_error_posts_a_probe_notification():
    srv = _Status(401)
    try:
        flow = _flow()
        asyncio.run(flow.async_step_init(_general(**{CONF_WEB_ACCESS_SETUP: True})))
        result = asyncio.run(flow.async_step_web_access({
            CONF_WEB_ADAPTER: MAC, CONF_WEB_HOST: srv.host, CONF_WEB_PASSWORD: PASSWORD,
        }))
        assert result["errors"] == {"base": "web_http"}
        notes = flow.hass.notifications
        assert len(notes) == 1
        assert notes[0]["notification_id"] == cf.WEB_PROBE_NOTIFICATION
        assert "Powerline web probe" in notes[0]["message"]
        assert PASSWORD not in notes[0]["message"]
    finally:
        srv.close()


def test_wrong_password_posts_no_probe_notification(wpa):
    flow = _flow()
    asyncio.run(flow.async_step_init(_general(**{CONF_WEB_ACCESS_SETUP: True})))
    asyncio.run(flow.async_step_web_access({
        CONF_WEB_ADAPTER: MAC, CONF_WEB_HOST: wpa.host, CONF_WEB_PASSWORD: "falsch",
    }))
    assert not getattr(flow.hass, "notifications", [])


class _CodeOn401:
    """Answers every POST with 401 and a numeric body, like the web page expects."""

    def __init__(self, body):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server naming
                data = body.encode()
                self.send_response(401)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_401_with_a_numeric_body_names_the_reply_code():
    srv = _CodeOn401("00007\r\nsecret-session-value")
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(srv.host, PASSWORD, timeout=2)
        assert err.value.detail.endswith("HTTP 401 Unauthorized, reply code 00007")
        assert "secret-session-value" not in err.value.detail
    finally:
        srv.close()


def test_probe_shows_codes_of_a_401_body_but_no_values():
    srv = _CodeOn401("00007\r\n00002\r\nsecret-session-value")
    try:
        report = web.probe(srv.host, timeout=2)
        assert "HTTP 401 Unauthorized, 3 line(s), codes 00007 00002, then 1 value(s) of length 20" in report
        assert "secret-session-value" not in report
    finally:
        srv.close()


def test_probe_tries_the_web_page_headers_and_the_minimal_ones(referer_wpa):
    report = web.probe(referer_wpa.host, timeout=2)
    assert "(POST as the login sends it)" in report
    assert "(POST with Referer and User-Agent only)" in report
    assert NONCE not in report and DICTIONARY not in report
