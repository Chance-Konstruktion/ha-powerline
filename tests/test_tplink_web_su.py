"""Web restart over the encrypted web interface (TL-WPA8631P v4, #125).

``FakeSu`` answers like the login API read from the original TL-WPA8631P(EU)
V4 firmware: no handler for the legacy ``POST /?code=7`` (HTTP 501), a login
page that calls ``login?form=auth``, RSA keys from ``form=keys`` and
``form=auth``, and AES-encrypted, RSA-signed requests after that. The fake
decrypts and checks everything the client sends -- signature, sequence
number, hash and password -- the way the adapter has to. Nothing here talks to
real hardware.
"""

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

rsa = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")

from custom_components.powerline import tplink_web as web  # noqa: E402

PASSWORD = "geheim-8631"
SEQ = 734512

LOGIN_PAGE = (
    "<html><head><title>TL-WPA8631P</title>"
    '<script type="text/javascript" src="/js/libs/tpEncrypt.js"></script>'
    "</head><body><script>var URL_AUTH = $.su.url(\"/login?form=auth\");"
    "</script></body></html>"
)


# TL-WPA8631P(EU) V4 260120: the start page only loads scripts, the marker is
# in none of the files the page names. Shortened from the original.
NEW_START_PAGE = (
    '<!DOCTYPE html><html lang="en-US"><head><title>Opening...</title>'
    '<script type="module" crossorigin src="./js/index-CtgRBW6o.js"></script>'
    '</head><body><div id="app"></div></body></html>'
)


def _keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    nums = key.private_numbers()
    n = nums.public_numbers.n
    return {"n": n, "d": nums.d, "nn": format(n, "x"), "ee": format(65537, "x")}


PW_KEY = _keypair()
SIGN_KEY = _keypair()


def _rsa_decrypt(hex_text: str, key) -> str:
    """Undo TP-Link's padding-free RSA: decrypt, drop the zero fill."""
    m = pow(int(hex_text, 16), key["d"], key["n"])
    size = (key["n"].bit_length() + 7) // 8
    return m.to_bytes(size, "big").rstrip(b"\0").decode("ascii")


def _check_signature(sign: str, key) -> str:
    width = len(key["nn"])
    assert len(sign) % width == 0
    return "".join(
        _rsa_decrypt(sign[pos:pos + width], key) for pos in range(0, len(sign), width)
    )


class FakeSu:
    """Answers like the TL-WPA8631P v4 web interface."""

    def __init__(self, password=PASSWORD, is_default=False, page=LOGIN_PAGE,
                 reboot_ok=True, busy=False, keys=None):
        self.keys = keys  # fixed (status, body) for form=keys
        self.busy = busy  # another browser session is logged in
        self.password = password
        self.is_default = is_default
        self.page = page
        self.reboot_ok = reboot_ok
        self.requests = []
        self.bodies = []
        self.cookies = []
        self.reboots = 0
        self.logouts = 0
        self.session = None  # (key, iv, hash) after a successful login
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status, body, ctype="application/json", cookie=None):
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802 - http.server naming
                fake.requests.append(("GET", self.path))
                self._send(200, fake.page, "text/html")

            def do_POST(self):  # noqa: N802 - http.server naming
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode()
                fake.requests.append(("POST", self.path))
                fake.bodies.append(raw)
                fake.cookies.append(self.headers.get("Cookie"))
                form = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}
                status, body, cookie = fake.answer(self.path, form)
                self._send(status, body, cookie=cookie)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # the adapter's side

    def _plain(self, data):
        return 200, json.dumps({"success": True, "data": data}), None

    def _encrypted(self, key, iv, answer, cookie=None):
        return 200, json.dumps({"data": web.su_aes_encrypt(json.dumps(answer), key, iv)}), cookie

    def answer(self, path, form):
        if path.startswith("/?code="):
            return 501, "No RPM for this combination of URL and method", None
        if path == "/login?form=keys" and self.keys is not None:
            return *self.keys, None
        if path == "/login?form=keys":
            assert form == {"operation": "read"}
            return self._plain({"password": [PW_KEY["nn"], PW_KEY["ee"]]})
        if path == "/login?form=check_factory_default":
            return self._plain({"is_default": self.is_default})
        if path == "/login?form=auth":
            return self._plain({"key": [SIGN_KEY["nn"], SIGN_KEY["ee"]], "seq": str(SEQ)})
        if path == "/login?form=login":
            signed = dict(p.split("=", 1) for p in _check_signature(form["sign"], SIGN_KEY).split("&"))
            assert int(signed["s"]) == SEQ + len(form["data"])
            key, iv = signed["k"], signed["i"]
            assert len(key) == 16 and len(iv) == 16
            fields = parse_qs(web.su_aes_decrypt(form["data"], key, iv))
            assert fields["operation"] == ["login"]
            password = _rsa_decrypt(fields["password"][0], PW_KEY)
            expected_hash = hashlib.md5(password.encode()).hexdigest()
            assert signed["h"] == expected_hash
            if self.busy:
                return self._encrypted(key, iv, {"success": False, "errorcode": "timeout"})
            if password != self.password:
                return self._encrypted(key, iv, {
                    "success": False, "errorcode": "login failed",
                    "data": {"failureCount": 1, "attemptsAllowed": 9},
                })
            self.session = (key, iv, expected_hash)
            return self._encrypted(key, iv, {"success": True}, cookie="sysauth=s3ss10n; path=/")
        if path in ("/admin/reboot.json", "/admin/logout.htm"):
            if self.session is None:
                return 200, json.dumps({"success": False, "errorcode": "timeout"}), None
            key, iv, hash_ = self.session
            signed = dict(p.split("=", 1) for p in _check_signature(form["sign"], SIGN_KEY).split("&"))
            assert set(signed) == {"h", "s"}
            assert signed["h"] == hash_
            assert int(signed["s"]) == SEQ + len(form["data"])
            assert web.su_aes_decrypt(form["data"], key, iv) == "operation=write"
            if path == "/admin/logout.htm":
                self.logouts += 1
                return self._encrypted(key, iv, {"success": True})
            if not self.reboot_ok:
                return self._encrypted(key, iv, {"success": False, "errorcode": "permission denied"})
            self.reboots += 1
            return self._encrypted(key, iv, {"success": True})
        return 404, "{}", None


@pytest.fixture
def su():
    fake = FakeSu()
    yield fake
    fake.close()


def _posts(fake):
    return [path for method, path in fake.requests if method == "POST"]


# -- the conversation -------------------------------------------------------------

def test_reboot_falls_back_to_the_encrypted_interface_and_reboots(su):
    web.reboot(su.host, PASSWORD, timeout=2)
    assert su.reboots == 1
    assert _posts(su) == [
        "/?code=7&asyn=1",
        "/login?form=keys",
        "/login?form=check_factory_default",
        "/login?form=auth",
        "/login?form=login",
        "/admin/reboot.json",
    ]


def test_check_login_never_reboots_and_logs_out(su):
    web.check_login(su.host, PASSWORD, timeout=2)
    assert su.reboots == 0
    assert su.logouts == 1
    assert "/admin/reboot.json" not in _posts(su)


def test_password_never_goes_over_the_wire_in_clear(su):
    web.reboot(su.host, PASSWORD, timeout=2)
    assert not any(PASSWORD in body for body in su.bodies)


def test_session_cookie_is_sent_back(su):
    web.reboot(su.host, PASSWORD, timeout=2)
    # Before the login only the (empty) cookie the login page sets.
    assert su.cookies[1] == "Authorization="
    assert "sysauth=s3ss10n" in su.cookies[-1]


def test_wrong_password_is_a_login_error_and_no_reboot(su):
    with pytest.raises(web.WebError) as err:
        web.reboot(su.host, "falsch", timeout=2)
    assert err.value.stage == web.STAGE_LOGIN
    assert "login failed" in err.value.detail
    assert "falsch" not in str(err.value)
    assert su.reboots == 0


def test_active_browser_session_is_named_not_a_wrong_password():
    # #125 (dan-el): with the web page still open, the login answers "timeout".
    fake = FakeSu(busy=True)
    try:
        with pytest.raises(web.WebError) as err:
            web.reboot(fake.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_LOGIN
        assert "another one is active" in err.value.detail
        assert "log out" in err.value.detail
        assert "password rejected" not in err.value.detail
        assert fake.reboots == 0
    finally:
        fake.close()


def test_unit_without_password_is_never_given_one():
    fake = FakeSu(is_default=True)
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(fake.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_LOGIN
        posts = _posts(fake)
        assert "/login?form=initial_login" not in posts
        assert "/login?form=login" not in posts
    finally:
        fake.close()


def test_refused_reboot_is_an_error():
    fake = FakeSu(reboot_ok=False)
    try:
        with pytest.raises(web.WebError) as err:
            web.reboot(fake.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_REBOOT
        assert "permission denied" in err.value.detail
    finally:
        fake.close()


def test_new_start_page_without_marker_still_logs_in_and_reboots():
    fake = FakeSu(page=NEW_START_PAGE)
    try:
        assert web.SU_LOGIN_MARKER not in NEW_START_PAGE
        web.reboot(fake.host, PASSWORD, timeout=2)
        assert fake.reboots == 1
        web.check_login(fake.host, PASSWORD, timeout=2)
        assert fake.reboots == 1 and fake.logouts == 1
    finally:
        fake.close()


def test_new_start_page_wrong_password_is_a_login_error():
    fake = FakeSu(page=NEW_START_PAGE)
    try:
        with pytest.raises(web.WebError) as err:
            web.reboot(fake.host, "falsch", timeout=2)
        assert err.value.stage == web.STAGE_LOGIN
        assert fake.reboots == 0
    finally:
        fake.close()


@pytest.mark.parametrize("keys", [
    (404, "{}"),
    (200, "<html>login</html>"),
    (200, "[]"),
    (200, json.dumps({"success": False})),
    (200, json.dumps({"success": True, "data": {}})),
    (200, json.dumps({"success": True, "data": {"password": ["", ""]}})),
    (200, json.dumps({"success": True, "data": {"password": ["xyz", "10001"]}})),
    (200, json.dumps({"success": True, "data": {"password": ["0", "10001"]}})),
])
def test_501_without_the_encrypted_interface_stays_an_http_error(keys):
    fake = FakeSu(page="<html><title>something else</title></html>", keys=keys)
    try:
        with pytest.raises(web.WebError) as err:
            web.check_login(fake.host, PASSWORD, timeout=2)
        assert err.value.stage == web.STAGE_HTTP
        assert err.value.status == 501
        # one question for the public key, never the password
        assert _posts(fake) == ["/?code=7&asyn=1", "/login?form=keys"]
        assert not any(PASSWORD in body for body in fake.bodies)
    finally:
        fake.close()


# -- the building blocks -------------------------------------------------------------

def test_rsa_is_padding_free_and_hex_of_key_length():
    out = web.su_rsa("ab", PW_KEY["nn"], PW_KEY["ee"])
    assert len(out) == len(PW_KEY["nn"])
    size = (PW_KEY["n"].bit_length() + 7) // 8
    m = int.from_bytes(b"ab" + bytes(size - 2), "big")
    assert int(out, 16) == pow(m, 65537, PW_KEY["n"])


def test_rsa_keeps_the_javascripts_byte_order_for_non_ascii():
    # nopadding writes (c & 63) | 128 before (c >> 6) | 192.
    assert web._su_text_bytes("aä") == [0x61, 0xA4, 0xC3]
    assert web._su_text_bytes("€") == [0xAC, 0x82, 0xE2]


def test_rsa_refuses_text_longer_than_the_key():
    with pytest.raises(web.WebError):
        web.su_rsa("x" * 200, PW_KEY["nn"], PW_KEY["ee"])


def test_aes_matches_cryptojs_cbc_pkcs7():
    # CryptoJS.AES.encrypt("operation=read", Utf8("1234567890123456"),
    # {iv: Utf8("6543210987654321"), mode: CBC, padding: Pkcs7}).toString()
    # is standard AES-128-CBC; check against cryptography directly.
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    import base64

    key, iv = "1234567890123456", "6543210987654321"
    padder = padding.PKCS7(128).padder()
    data = padder.update(b"operation=read") + padder.finalize()
    enc = Cipher(algorithms.AES(key.encode()), modes.CBC(iv.encode())).encryptor()
    expected = base64.b64encode(enc.update(data) + enc.finalize()).decode()
    assert web.su_aes_encrypt("operation=read", key, iv) == expected
    assert web.su_aes_decrypt(expected, key, iv) == "operation=read"


def test_aes_keys_are_16_digits():
    session = web.SuSession("127.0.0.1", 1)
    assert len(session.key) == 16 and session.key.isdigit()
    assert len(session.iv) == 16 and session.iv.isdigit()


# -- diagnostics -----------------------------------------------------------------

def test_probe_reports_the_encrypted_interface_without_key_values(su):
    report = web.probe(su.host, timeout=2)
    assert "POST /login?form=keys (operation=read)" in report
    assert "POST /login?form=auth (operation=read)" in report
    assert "JSON {success: True, data: {password: [text(256), text(5)]}}" in report
    assert "is_default: False" in report
    assert PW_KEY["nn"] not in report and SIGN_KEY["nn"] not in report
    assert str(SEQ) not in report
    assert su.reboots == 0 and "/login?form=login" not in _posts(su)

def test_probe_asks_the_encrypted_interface_behind_the_new_start_page():
    fake = FakeSu(page=NEW_START_PAGE)
    try:
        report = web.probe(fake.host, timeout=2)
        assert "JSON {success: True, data: {password: [text(256), text(5)]}}" in report
        assert PW_KEY["nn"] not in report
        assert fake.reboots == 0 and "/login?form=login" not in _posts(fake)
    finally:
        fake.close()
