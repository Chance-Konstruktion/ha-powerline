"""Reboot TP-Link Wi-Fi powerline adapters through their own web interface (#123).

Some TP-Link powerline adapters with Wi-Fi (TL-WPA4220 V5 is the confirmed
case) restart the *whole* unit -- powerline chip and Wi-Fi -- only through
their web interface. Nothing on the powerline side (layer 2) does that, so
this module speaks the adapter's small HTTP API instead. It is only used for
an adapter the user explicitly configured with its IP address and web-admin
password in the integration options.

The API (firmware family of the TL-WPA4220 V5, 1.0.12 Build 230309):

1. ``POST /?code=7&asyn=1`` returns six lines: ``00007``, ``00004``,
   ``00000``, a nonce, a per-session dictionary and one more value. The
   original 1.0.12 firmware sends them with HTTP 401 -- its own web page reads
   them from that refusal (checked in the firmware's frame.js, #123).
2. The session id is ``security_encode(nonce, org_auth_pwd(password),
   dictionary)``; ``POST /?code=7&asyn=0&id=<id>`` answers ``00000`` when the
   password was right.
3. ``POST /?code=6&asyn=1&id=<id>`` answers ``00000`` and the unit reboots.

``security_encode`` is TP-Link's own password obfuscation from the JavaScript
the adapter serves to every browser (``securityEncode`` / ``orgAuthPwd``). It
has been described publicly for TP-Link devices since 2019; the call sequence
for the WPA4220 V5 was first described by tarokker and later checked against
the adapter's original firmware. This file is an independent implementation
-- no third-party code is copied. Note that the encoding is obfuscation, not
encryption: on the LAN the password is only as safe as plain HTTP allows.

A second, encrypted web interface (TL-WPA8631P v4, #125) is described at
``su_login`` below; it is tried only when the unit refuses the request above
as unknown and its login page shows that interface.

Blocking -- the integration calls it from the executor, like the raw-socket
HomePlug code. Standard library only, except AES for the encrypted web
interface, which comes from ``cryptography`` (part of every Home Assistant).
"""

from __future__ import annotations

import base64
import errno
import hashlib
import http.client
import json
import re
import secrets
import socket
from urllib.parse import quote, urlencode

# Fixed values from TP-Link's web interface (orgAuthPwd). Not a secret: every
# adapter serves them to any browser in its login page's JavaScript, and they
# are the same on every unit -- hence the allow marker for the secret scan.
AUTH_KEY = "RDpbLfCPsJZ7fiv"  # gitleaks:allow
AUTH_DICTIONARY = (
    "yLwVl0zKqws7LgKPRQ84Mdt708T1qQ3Ha7xv3H7NyU84p21BriUWBU43odz3iP4rBL3cD02KZ"
    "ciXTysVXiV8ngg6vL48rPJyAUw0HurW20xqxv9aYb4M9wK1Ae0wlro510qXeU07kV57fQMc8L"
    "6aLgMLwygtc0F10a0Dg70TOoouyFhdysuRMO51yY5ZlOZZLEal1h0t9YQW0Ko7oBwmCAHoic"
    "4HYbUyVeU3sfQ1xtXcPcf1aT303wAQhv66qzW"
)

REPLY_OK = "00000"
# First line of the key reply: EUNAUTH (7). The next two lines are status
# codes that change from request to request (00004 and 00006 both seen on the
# same WPA4220 V5, #123); the web page does not require any particular value.
TOKEN_ERROR = "00007"
# Status 1 in the second line: login locked after 10 wrong passwords for two
# hours (the login page shows ``loginLock`` for it).
TOKEN_LOCKED = "00001"
DEFAULT_TIMEOUT = 5.0

# A browser User-Agent -- Python sends none by default.
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36"
)

# The headers the adapter's own web page sends with these requests (from the
# JavaScript in the original 1.0.12 Build 230309 firmware). The firmware's web
# server also checks the Referer against its own address.
WEB_PAGE_HEADERS = {
    "Content-Type": "text/plain;charset=UTF-8",
    "Accept": "text/plain, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
}


def _request_headers(host: str) -> dict[str, str]:
    """Headers of one request, as the adapter's web page sends them."""
    return {
        "Referer": f"http://{host}/",
        "User-Agent": USER_AGENT,
        **WEB_PAGE_HEADERS,
        "Content-Length": "0",
    }

# The three requests of the conversation, named in every error so a report
# says which one failed.
STEP_TOKEN = "token request (code=7&asyn=1)"
STEP_LOGIN = "login (code=7&asyn=0)"
STEP_REBOOT = "reboot request (code=6&asyn=1)"

# Stages a failure can come from -- the button and the options flow map them
# to user-facing messages. The password never appears in any of them.
STAGE_HOST = "host"
STAGE_CONNECT = "connect"  # any other transport failure (detail names it)
STAGE_TIMEOUT = "timeout"  # nothing answered in time
STAGE_REFUSED = "refused"  # host answered, but nothing listens on that port
STAGE_NO_ROUTE = "no_route"  # host or network not reachable at all
STAGE_HTTP = "http"  # a web server answered, but not with HTTP 200
STAGE_TOKEN = "token"
STAGE_LOGIN = "login"
STAGE_REBOOT = "reboot"


class WebError(Exception):
    """A step of the web conversation failed; ``stage`` says which one."""

    def __init__(self, stage: str, detail: str = "", status: int | None = None) -> None:
        super().__init__(f"{stage}: {detail}" if detail else stage)
        self.stage = stage
        self.detail = detail
        self.status = status


def _transport_error(err: BaseException) -> WebError:
    """Name the transport failure precisely, so a report says what happened."""
    if isinstance(err, (socket.timeout, TimeoutError)):
        return WebError(STAGE_TIMEOUT, "no answer within the timeout")
    if isinstance(err, ConnectionRefusedError):
        return WebError(STAGE_REFUSED, "connection refused")
    if isinstance(err, OSError) and err.errno is not None:
        name = errno.errorcode.get(err.errno, str(err.errno))
        if name in ("EHOSTUNREACH", "ENETUNREACH", "EHOSTDOWN", "ENETDOWN",
                    "EADDRNOTAVAIL") or isinstance(err, socket.gaierror):
            return WebError(STAGE_NO_ROUTE, name)
        return WebError(STAGE_CONNECT, f"{type(err).__name__} {name}")
    if isinstance(err, socket.gaierror):
        return WebError(STAGE_NO_ROUTE, "name not resolved")
    return WebError(STAGE_CONNECT, type(err).__name__)


def _shape(lines: list[str]) -> str:
    """Describe an unexpected reply without echoing session values."""
    first = lines[0][:40] if lines else ""
    return f"{len(lines)} line(s), first: {first!r}"


def _code_units(text: str) -> list[int]:
    """UTF-16 code units, the way JavaScript's ``charCodeAt`` sees a string."""
    data = text.encode("utf-16-le")
    return [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]


def security_encode(text: str, key: str, dictionary: str) -> str:
    """TP-Link ``securityEncode``: XOR two strings, map through a dictionary.

    For every position up to the longer of ``text`` and ``key``, both code
    units default to 187; where a string still has a character, its code
    unit is used instead. The XOR of the pair, modulo the dictionary length,
    picks the output character.
    """
    if not dictionary:
        raise ValueError("empty dictionary")
    a = _code_units(text)
    b = _code_units(key)
    out = []
    for i in range(max(len(a), len(b))):
        x = a[i] if i < len(a) else 187
        y = b[i] if i < len(b) else 187
        out.append(dictionary[(x ^ y) % len(dictionary)])
    return "".join(out)


def org_auth_pwd(password: str) -> str:
    """TP-Link ``orgAuthPwd``: the password as the web interface sends it."""
    return security_encode(password, AUTH_KEY, AUTH_DICTIONARY)


def normalize_host(host: str) -> str:
    """Accept ``192.168.0.4``, ``192.168.0.4:8080`` or ``http://192.168.0.4/``.

    Returns ``host[:port]``. Anything with a path, a query, credentials or
    whitespace inside is rejected -- the field is an address, not a URL.
    """
    value = (host or "").strip()
    if value.lower().startswith("http://"):
        value = value[7:]
    value = value.rstrip("/")
    if (
        not value
        or any(ch in value for ch in "/?#@ \t")
        or value.lower().startswith("https:")
    ):
        raise WebError(STAGE_HOST, "not a plain host or host:port")
    name, _, port = value.partition(":")
    if not name or (port and (not (port.isascii() and port.isdigit()) or not 0 < int(port) < 65536)):
        raise WebError(STAGE_HOST, "invalid port")
    return value


def _post(
    host: str, query: str, timeout: float, step: str, key_reply: bool = False
) -> str:
    """POST an empty body to ``http://host/<query>`` and return the body text.

    With ``key_reply`` an HTTP 401 that carries a body is returned too: the
    original firmware hands out the login key and dictionary exactly in such
    a refusal (``MERProxy.error`` reads them from the 401 body).

    Raises ``WebError`` with a precise stage for every failure; its detail
    starts with ``step``, the name of the request that failed.
    """
    name, _, port = host.partition(":")
    conn = http.client.HTTPConnection(name, int(port) if port else 80, timeout=timeout)
    try:
        return _exchange(conn, host, query, key_reply)
    except WebError as err:
        raise WebError(err.stage, f"{step}: {err.detail}", status=err.status) from None
    except (OSError, http.client.HTTPException) as err:
        plain = _transport_error(err)
        raise WebError(plain.stage, f"{step}: {plain.detail}") from err
    finally:
        conn.close()


def _exchange(
    conn: http.client.HTTPConnection, host: str, query: str, key_reply: bool = False
) -> str:
    conn.request(
        "POST",
        "/" + query,
        body=b"",
        headers=_request_headers(host),
    )
    resp = conn.getresponse()
    body = resp.read(4096)
    if key_reply and resp.status == 401:
        text = body.decode("utf-8", errors="replace")
        lines = _lines(text)
        # Only the key reply itself counts; any other 401 stays an HTTP error.
        if _is_key_reply(lines):
            return text
    if resp.status != 200:
        detail = f"HTTP {resp.status} {resp.reason}".strip()
        location = resp.getheader("Location")
        if location:
            detail += f", redirect to {location[:80]}"
        # On 401 the server names the login scheme it expects (Basic, Digest
        # with its realm, ...) -- exactly what a different firmware needs.
        challenge = resp.getheader("WWW-Authenticate")
        if challenge:
            detail += f", expects {challenge[:80]}"
        # The web page reads a numeric error code from such a body -- say it.
        codes = _leading_codes(_lines(body.decode("utf-8", errors="replace")))
        if codes:
            detail += f", reply code {' '.join(codes)}"
        raise WebError(STAGE_HTTP, detail, status=resp.status)
    return body.decode("utf-8", errors="replace")


def _lines(body: str) -> list[str]:
    return [line.strip() for line in body.strip().splitlines()]


def _is_key_reply(lines: list[str]) -> bool:
    """True for the reply that carries key and dictionary.

    Like the firmware's web page (``errorAndDataSplit`` plus ``authInfo[3]`` /
    ``authInfo[4]``): error code 7, two status codes of any value, then the
    key and the dictionary, both non-empty.
    """
    return (
        len(lines) >= 5
        and lines[0] == TOKEN_ERROR
        and len(_leading_codes(lines)) == 3
        and bool(lines[3])
        and bool(lines[4])
    )


def _leading_codes(lines: list[str], limit: int = 3) -> list[str]:
    """The five-digit status codes a reply starts with (never later values)."""
    codes = []
    for line in lines[:limit]:
        if len(line) != 5 or not line.isdigit():
            break
        codes.append(line)
    return codes


# Characters JavaScript's encodeURIComponent leaves alone.
_URI_SAFE = "!*'()-_.~"


def _session_query(code: int, asyn: int, session_id: str) -> str:
    return f"?code={code}&asyn={asyn}&id={quote(session_id, safe=_URI_SAFE)}"


def login(host: str, password: str, timeout: float = DEFAULT_TIMEOUT) -> str:
    """Log in and return the session id. Raises ``WebError`` on any failure."""
    host = normalize_host(host)
    # The firmware answers this request with HTTP 200 or -- WPA4220 V5,
    # 1.0.12 Build 230309 -- with HTTP 401; both bodies carry the same lines.
    # The web page drops the first line (errorAndDataSplit) and reads key
    # and dictionary from the 3rd and 4th of the rest (authInfo[3]/[4]),
    # i.e. lines 4 and 5 of the whole body. Lines 2 and 3 are status codes
    # whose value varies (00004, 00006 ...); only a lock stops us here.
    tokens = _lines(_post(host, "?code=7&asyn=1", timeout, STEP_TOKEN, key_reply=True))
    if not _is_key_reply(tokens):
        raise WebError(STAGE_TOKEN, f"{STEP_TOKEN}: {_shape(tokens)}")
    if tokens[1] == TOKEN_LOCKED:
        # Another login attempt cannot succeed while the adapter is locked.
        raise WebError(
            STAGE_LOGIN,
            f"{STEP_TOKEN}: login locked by the adapter after too many wrong "
            "passwords, try again in two hours",
        )
    nonce, dictionary = tokens[3], tokens[4]
    # The page sends encrypt(key, encrypt(password), dictionary): the password
    # field's own encrypt with the built-in defaults is org_auth_pwd.
    session_id = security_encode(nonce, org_auth_pwd(password), dictionary)
    try:
        reply = _lines(_post(host, _session_query(7, 0, session_id), timeout, STEP_LOGIN))
    except WebError as err:
        # A wrong password is refused with 401 just like the key request.
        if err.stage == STAGE_HTTP and err.status == 401:
            raise WebError(
                STAGE_LOGIN, f"{STEP_LOGIN}: password rejected ({err.detail})", status=401
            ) from None
        raise
    # The page accepts any reply whose first line is error code 0.
    if not reply or reply[0] != REPLY_OK:
        raise WebError(STAGE_LOGIN, f"{STEP_LOGIN}: password rejected ({_shape(reply)})")
    return session_id


def check_login(host: str, password: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    """Prove host and password work, without changing anything on the unit."""
    host = normalize_host(host)
    try:
        login(host, password, timeout)
    except WebError as err:
        if not _try_su(host, timeout, err):
            raise
        session = su_login(host, password, timeout)
        session.logout()


def reboot(host: str, password: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    """Log in and reboot the whole unit. Raises ``WebError`` on any failure."""
    host = normalize_host(host)
    try:
        session_id = login(host, password, timeout)
    except WebError as err:
        if not _try_su(host, timeout, err):
            raise
        su_login(host, password, timeout).reboot()
        return
    try:
        reply = _lines(_post(host, _session_query(6, 1, session_id), timeout, STEP_REBOOT))
    except WebError as err:
        if err.stage == STAGE_HTTP:
            raise
        # The unit may cut the connection as it goes down -- say so honestly.
        raise WebError(
            STAGE_REBOOT,
            f"no reply, the adapter may already be restarting ({err.detail})",
        ) from err
    if not reply or reply[0] != REPLY_OK:
        raise WebError(STAGE_REBOOT, f"{STEP_REBOOT}: reboot refused ({_shape(reply)})")


# -- encrypted web interface (TL-WPA8631P v4, #125) -------------------------------
#
# Newer Wi-Fi adapters (TL-WPA8631P v4 is the reported case) serve another
# web interface: its web server has no handler for ``POST /?code=7`` at all
# (HTTP 501 "No RPM for this combination of URL and method"), and the login
# page instead loads ``tpEncrypt.js`` and talks JSON to ``/login?form=...``.
# The sequence below is read from the login page and scripts of the original
# firmware (TL-WPA8631P(EU) V4 220510; the reporter's adapter serves the same
# scripts with the same sizes):
#
# 1. ``POST /login?form=keys`` (``operation=read``) -> ``data.password`` =
#    ``[n, e]``, the RSA key for the password.
# 2. ``POST /login?form=check_factory_default`` -> ``data.is_default``. A unit
#    without a password would set one with ``initial_login`` -- we never do
#    that and stop instead.
# 3. ``POST /login?form=auth`` -> ``data.key`` = ``[n, e]`` (signing key) and
#    ``data.seq``.
# 4. The page makes a random AES key and IV (16 characters each),
#    ``hash = MD5("" + password)`` (the user name is empty), and sends
#    ``POST /login?form=login`` with ``data`` = AES-128-CBC (PKCS#7, base64)
#    of ``operation=login&password=<RSA(password)>`` and ``sign`` = RSA of
#    ``k=<key>&i=<iv>&h=<hash>&s=<seq + len(data)>`` in 64-character pieces.
# 5. Every later request is sent the same way, signed with
#    ``h=<hash>&s=<seq + len(data)>``; the reboot is ``POST /admin/reboot.json``
#    with ``operation=write``. Answers are ``{"data": <AES base64>}`` around
#    ``{"success": ..., "errorcode": ..., "data": ...}``.
#
# "RSA" is TP-Link's: no padding, the text's bytes left-aligned and filled
# with zero bytes to the key length, the result as lower-case hex padded to
# the length of ``n``. The URL carries no ``stok`` (it is empty in this
# firmware); the session lives in the web server, so cookies it sets are kept
# and sent back like a browser does.

STEP_SU_KEYS = "password key request (login?form=keys)"
STEP_SU_DEFAULT = "factory default check (login?form=check_factory_default)"
STEP_SU_AUTH = "signing key request (login?form=auth)"
STEP_SU_LOGIN = "login (login?form=login)"
STEP_SU_REBOOT = "reboot request (admin/reboot.json)"
STEP_SU_LOGOUT = "logout (admin/logout.htm)"

# The login page of this web interface contains this call; the WPA4220 page
# does not. TL-WPA8631P(EU) V4 260120 keeps the API but serves a new start page
# that only loads scripts -- there ``_su_answers`` asks the API itself.
SU_LOGIN_MARKER = "login?form=auth"

# Answers the legacy key request gets from a web server that does not know it.
_SU_FALLBACK_STATUS = (404, 501)

_SU_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
}

_DIGITS = "0123456789"


def _try_su(host: str, timeout: float, err: WebError) -> bool:
    """True when the legacy key request failed because the unit speaks the
    encrypted web interface instead (checked on its login page, or by asking
    that interface for its public key)."""
    if err.stage != STAGE_HTTP or err.status not in _SU_FALLBACK_STATUS:
        return False
    if not err.detail.startswith(STEP_TOKEN):
        return False
    try:
        status, _, _, body = _raw_request(
            host, "GET", "/", {"User-Agent": USER_AGENT}, timeout
        )
    except WebError:
        return False
    if status == 200 and SU_LOGIN_MARKER in body.decode("utf-8", errors="replace"):
        return True
    return _su_answers(host, timeout)


def _su_answers(host: str, timeout: float) -> bool:
    """True when the unit hands out the encrypted interface's password key.

    A plain read without the password; any other answer means "not this one".
    """
    try:
        data = SuSession(host, timeout).read_plain("/login?form=keys", STEP_SU_KEYS)
        n_hex, e_hex = _su_key(data.get("password"), STEP_SU_KEYS)
        return int(n_hex, 16) > 0 and int(e_hex, 16) > 0
    except (WebError, ValueError):
        return False


def _su_text_bytes(text: str) -> list[int]:
    """The bytes TP-Link's ``nopadding`` makes of a string.

    ASCII stays as it is. For other characters the JavaScript writes the
    UTF-8 bytes of each character in reverse order -- reproduced as it is,
    because the adapter decodes what its own page sends.
    """
    out: list[int] = []
    for c in _code_units(text):
        if c < 128:
            out.append(c)
        elif c < 2048:
            out += [(c & 63) | 128, (c >> 6) | 192]
        else:
            out += [(c & 63) | 128, ((c >> 6) & 63) | 128, (c >> 12) | 224]
    return out


def su_rsa(text: str, n_hex: str, e_hex: str) -> str:
    """TP-Link's ``$.su.encrypt(text, [n, e], 0)``: raw RSA without padding."""
    try:
        n = int(n_hex, 16)
        e = int(e_hex, 16)
    except (TypeError, ValueError):
        raise WebError(STAGE_TOKEN, "RSA key is not hexadecimal") from None
    if n <= 0 or e <= 0:
        raise WebError(STAGE_TOKEN, "RSA key is empty")
    size = (n.bit_length() + 7) // 8
    data = _su_text_bytes(text)
    if len(data) > size:
        raise WebError(STAGE_LOGIN, "text too long for the adapter's RSA key")
    m = int.from_bytes(bytes(data) + bytes(size - len(data)), "big")
    result = format(pow(m, e, n), "x")
    if len(result) % 2:
        result = "0" + result
    return result.rjust(len(n_hex) or 256, "0")


def _su_random() -> str:
    return "".join(secrets.choice(_DIGITS) for _ in range(16))


def _aes():
    try:
        from cryptography.hazmat.primitives import padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError as err:  # Home Assistant always ships cryptography
        raise WebError(STAGE_TOKEN, "Python package cryptography is missing") from err
    return padding, Cipher, algorithms, modes


def su_aes_encrypt(plain: str, key: str, iv: str) -> str:
    """CryptoJS AES-128-CBC with PKCS#7 padding, base64 like the web page."""
    padding, cipher_cls, algorithms, modes = _aes()
    padder = padding.PKCS7(128).padder()
    data = padder.update(plain.encode("utf-8")) + padder.finalize()
    enc = cipher_cls(algorithms.AES(key.encode()), modes.CBC(iv.encode())).encryptor()
    return base64.b64encode(enc.update(data) + enc.finalize()).decode("ascii")


def su_aes_decrypt(text: str, key: str, iv: str) -> str:
    padding, cipher_cls, algorithms, modes = _aes()
    raw = base64.b64decode(text)
    dec = cipher_cls(algorithms.AES(key.encode()), modes.CBC(iv.encode())).decryptor()
    data = dec.update(raw) + dec.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return (unpadder.update(data) + unpadder.finalize()).decode("utf-8")


class SuSession:
    """One login to the encrypted web interface."""

    def __init__(self, host: str, timeout: float) -> None:
        self.host = host
        self.timeout = timeout
        # The login page clears this cookie on load, so a browser sends it
        # empty; cookies the web server sets are added to it.
        self.cookies: dict[str, str] = {"Authorization": ""}
        self.key = _su_random()
        self.iv = _su_random()
        self.hash = ""
        self.seq = 0
        self.sign_key: tuple[str, str] = ("", "")

    # transport

    def post(self, path: str, fields: dict[str, str], step: str) -> dict:
        """POST form fields, return the JSON answer (still encrypted or not)."""
        name, _, port = self.host.partition(":")
        conn = http.client.HTTPConnection(
            name, int(port) if port else 80, timeout=self.timeout
        )
        body = urlencode(fields).encode("ascii")
        headers = {
            "Referer": f"http://{self.host}/",
            "User-Agent": USER_AGENT,
            **_SU_HEADERS,
            "Content-Length": str(len(body)),
            "Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items()),
        }
        try:
            conn.request("POST", path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read(64 * 1024)
            for key, value in resp.getheaders():
                if key.lower() == "set-cookie":
                    cookie = value.split(";", 1)[0]
                    c_name, sep, c_value = cookie.partition("=")
                    if sep and c_name.strip():
                        self.cookies[c_name.strip()] = c_value.strip()
        except (OSError, http.client.HTTPException) as err:
            plain = _transport_error(err)
            raise WebError(plain.stage, f"{step}: {plain.detail}") from err
        finally:
            conn.close()
        if resp.status != 200:
            raise WebError(
                STAGE_HTTP, f"{step}: HTTP {resp.status} {resp.reason}".strip(),
                status=resp.status,
            )
        try:
            answer = json.loads(data.decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):
            raise WebError(
                STAGE_TOKEN, f"{step}: answer is not JSON ({len(data)} bytes)"
            ) from None
        if not isinstance(answer, dict):
            raise WebError(STAGE_TOKEN, f"{step}: unexpected JSON answer")
        return answer

    def read_plain(self, path: str, step: str) -> dict:
        """An unencrypted ``operation=read``; returns its ``data`` part."""
        answer = self.post(path, {"operation": "read"}, step)
        if answer.get("success") is not True or not isinstance(answer.get("data"), dict):
            raise WebError(STAGE_TOKEN, f"{step}: {_su_failure(answer)}")
        return answer["data"]

    def signature(self, data_len: int, is_login: bool) -> str:
        text = f"h={self.hash}&s={self.seq + data_len}"
        if is_login:
            text = f"k={self.key}&i={self.iv}&" + text
        n_hex, e_hex = self.sign_key
        return "".join(
            su_rsa(text[pos:pos + 64], n_hex, e_hex) for pos in range(0, len(text), 64)
        )

    def call(self, path: str, fields: dict[str, str], step: str,
             is_login: bool = False) -> dict:
        """An encrypted, signed request; returns the decrypted answer."""
        data = su_aes_encrypt(urlencode(fields), self.key, self.iv)
        answer = self.post(
            path, {"sign": self.signature(len(data), is_login), "data": data}, step
        )
        if isinstance(answer.get("data"), str) and "success" not in answer:
            try:
                answer = json.loads(su_aes_decrypt(answer["data"], self.key, self.iv))
            except (ValueError, UnicodeDecodeError, RecursionError):
                raise WebError(STAGE_TOKEN, f"{step}: answer could not be decrypted") from None
            if not isinstance(answer, dict):
                raise WebError(STAGE_TOKEN, f"{step}: unexpected JSON answer")
        return answer

    # actions

    def reboot(self) -> None:
        try:
            answer = self.call("/admin/reboot.json", {"operation": "write"}, STEP_SU_REBOOT)
        except WebError as err:
            if err.stage in (STAGE_HTTP, STAGE_TOKEN):
                raise
            raise WebError(
                STAGE_REBOOT,
                f"no reply, the adapter may already be restarting ({err.detail})",
            ) from err
        if answer.get("success") is not True:
            raise WebError(
                STAGE_REBOOT, f"{STEP_SU_REBOOT}: reboot refused ({_su_failure(answer)})"
            )

    def logout(self) -> None:
        """End the session so a browser can log in at once (best effort)."""
        try:
            self.call("/admin/logout.htm", {"operation": "write"}, STEP_SU_LOGOUT)
        except WebError:
            pass


# Login answers that mean "someone else is logged in", not "wrong password".
SU_BUSY_CODES = ("timeout", "user conflict")


def _su_failure(answer: dict) -> str:
    """Describe a refused answer without any session values."""
    code = answer.get("errorcode")
    parts = [f"errorcode {str(code)[:40]!r}" if code is not None else "no success flag"]
    data = answer.get("data")
    if isinstance(data, dict):
        numbers = [
            f"{k}={v}" for k, v in data.items()
            if isinstance(v, int) and not isinstance(v, bool)
        ]
        if numbers:
            parts.append(", ".join(numbers[:4]))
    return "; ".join(parts)


def _su_key(value: object, step: str) -> tuple[str, str]:
    if (
        isinstance(value, list) and len(value) == 2
        and all(isinstance(x, str) and x for x in value)
    ):
        return value[0], value[1]
    raise WebError(STAGE_TOKEN, f"{step}: no RSA key in the answer")


def su_login(host: str, password: str, timeout: float = DEFAULT_TIMEOUT) -> SuSession:
    """Log in to the encrypted web interface. Raises ``WebError`` on failure."""
    session = SuSession(normalize_host(host), timeout)
    pw_key = _su_key(session.read_plain("/login?form=keys", STEP_SU_KEYS).get("password"),
                     STEP_SU_KEYS)
    default = session.read_plain("/login?form=check_factory_default", STEP_SU_DEFAULT)
    if default.get("is_default") in (True, 1, "1", "true"):
        # The page would now *set* the password (initial_login) -- never here.
        raise WebError(
            STAGE_LOGIN,
            f"{STEP_SU_DEFAULT}: the adapter has no web password yet; set one "
            "on its web page first",
        )
    auth = session.read_plain("/login?form=auth", STEP_SU_AUTH)
    session.sign_key = _su_key(auth.get("key"), STEP_SU_AUTH)
    try:
        session.seq = int(str(auth.get("seq")))
    except ValueError:
        raise WebError(STAGE_TOKEN, f"{STEP_SU_AUTH}: no sequence number") from None
    session.hash = hashlib.md5(password.encode("utf-8")).hexdigest()  # noqa: S324
    answer = session.call(
        "/login?form=login",
        {"operation": "login", "password": su_rsa(password, *pw_key)},
        STEP_SU_LOGIN,
        is_login=True,
    )
    if answer.get("success") is not True:
        if answer.get("errorcode") in SU_BUSY_CODES:
            # The web interface allows one session at a time; an open browser
            # session makes the adapter refuse us with "timeout" (#125).
            raise WebError(
                STAGE_LOGIN,
                f"{STEP_SU_LOGIN}: the adapter allows only one web session and "
                "another one is active; log out of its web page in the browser "
                f"(or wait until that session expires) and try again "
                f"({_su_failure(answer)})",
            )
        raise WebError(
            STAGE_LOGIN, f"{STEP_SU_LOGIN}: password rejected ({_su_failure(answer)})"
        )
    return session


# -- web diagnostics (developer beta, #123) -------------------------------------
#
# When the login check fails although a web server answered, nobody can see
# from the outside *why*. ``probe`` collects what the adapter itself says --
# without a password and without changing anything on the unit -- so a user
# can paste one report instead of us guessing over several betas:
#
# 1. ``GET /``: status, headers, which scripts the login page loads and which
#    login API markers appear in the page and those scripts.
# 2. The token request in a few variants (as the login sends it, without
#    Referer, Referer without slash, as GET) with status, headers and the
#    shape of the reply.
#
# Session values (nonce, dictionary) never appear in the report, the address
# is replaced by ``<host>``, cookies are reduced to their names.

PROBE_PAGE_LIMIT = 256 * 1024
PROBE_MAX_SCRIPTS = 10

# Strings that tell which login API a firmware's web interface uses.
PROBE_MARKERS = (
    "code=7",
    "asyn",
    "securityEncode",
    "orgAuthPwd",
    "login?form=auth",
    "form=login",
    "stok",
    "RSAKey",
    "encrypt",
    "httpRefererAuth",
    "Authorization",
    "tplinkplc",
)

_PROBE_HEADERS = (
    "Server", "WWW-Authenticate", "Location", "Content-Type", "Content-Length",
    "Connection", "Cache-Control",
)

_SCRIPT_SRC = re.compile(r"""<script[^>]+src\s*=\s*["']([^"'>]+)["']""", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")


def _raw_request(
    host: str, method: str, path: str, headers: dict[str, str], timeout: float,
    limit: int = PROBE_PAGE_LIMIT, body: bytes = b"",
) -> tuple[int, str, list[tuple[str, str]], bytes]:
    """One plain HTTP request; transport errors are raised as ``WebError``."""
    name, _, port = host.partition(":")
    conn = http.client.HTTPConnection(name, int(port) if port else 80, timeout=timeout)
    try:
        conn.request(method, path, body=body if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.reason, resp.getheaders(), resp.read(limit)
    except (OSError, http.client.HTTPException) as err:
        raise _transport_error(err) from err
    finally:
        conn.close()


def _mask(text: str, host: str) -> str:
    text = text.replace(host, "<host>")
    name = host.partition(":")[0]
    return text.replace(name, "<host>") if name else text


def _header_lines(headers: list[tuple[str, str]], host: str) -> list[str]:
    lines = []
    cookies = []
    for key, value in headers:
        if key.lower() == "set-cookie":
            cookies.append(value.split("=", 1)[0].strip())
        elif key.lower() in {h.lower() for h in _PROBE_HEADERS}:
            lines.append(f"    {key}: {_mask(value, host)[:120]}")
    if cookies:
        lines.append(f"    Set-Cookie (names only): {', '.join(cookies)}")
    return lines


def _reply_shape(body: bytes, status: int) -> str:
    text = body.decode("utf-8", errors="replace")
    lines = _lines(text)
    codes = _leading_codes(lines)
    if codes:
        # Show the status codes only -- never nonce, dictionary or other values;
        # of the rest only the lengths.
        rest = [str(len(x)) for x in lines[len(codes):]]
        tail = f", then {len(rest)} value(s) of length {' '.join(rest)}" if rest else ""
        return f"{len(lines)} line(s), codes {' '.join(codes)}{tail}"
    plain = " ".join(_TAG.sub(" ", text).split())
    return f"{len(body)} bytes, text: {plain[:160]!r}"


def _markers(text: str) -> list[str]:
    return [m for m in PROBE_MARKERS if m in text]


def probe(host: str, timeout: float = DEFAULT_TIMEOUT) -> str:
    """Collect a password-free diagnostic report of the adapter's web interface."""
    try:
        host = normalize_host(host)
    except WebError as err:
        return f"web probe: invalid address ({err.detail})"
    referer = f"http://{host}/"
    base = {"User-Agent": USER_AGENT}
    out = [f"Powerline web probe (tplink_web), target <host>, timeout {timeout:g}s"]
    su_page = False

    # 1. the login page and its scripts
    out.append("GET /")
    try:
        status, reason, headers, body = _raw_request(host, "GET", "/", base, timeout)
    except WebError as err:
        out.append(f"  failed: {err.stage} {err.detail}")
    else:
        page = body.decode("utf-8", errors="replace")
        su_page = SU_LOGIN_MARKER in page
        title = _TITLE.search(page)
        out.append(f"  HTTP {status} {reason}, {len(body)} bytes")
        out.extend(_header_lines(headers, host))
        if title:
            out.append(f"  title: {' '.join(title.group(1).split())[:80]!r}")
        out.append(f"  markers in page: {', '.join(_markers(page)) or '-'}")
        scripts = []
        for src in _SCRIPT_SRC.findall(page):
            if "://" in src or src.startswith("//"):
                continue  # only the adapter's own files
            if src not in scripts:
                scripts.append(src)
        out.append(f"  scripts: {', '.join(scripts[:PROBE_MAX_SCRIPTS]) or '-'}")
        for src in scripts[:PROBE_MAX_SCRIPTS]:
            path = src if src.startswith("/") else "/" + src
            try:
                s_status, _, _, s_body = _raw_request(
                    host, "GET", path, {**base, "Referer": referer}, timeout
                )
            except WebError as err:
                out.append(f"    {src}: failed {err.stage}")
                continue
            found = _markers(s_body.decode("utf-8", errors="replace"))
            out.append(
                f"    {src}: HTTP {s_status}, {len(s_body)} bytes, "
                f"markers: {', '.join(found) or '-'}"
            )

    # 2. the token request in variants -- no password is involved here
    page_headers = _request_headers(host)
    no_referer = {k: v for k, v in page_headers.items() if k != "Referer"}
    variants = (
        ("POST as the login sends it", "POST", page_headers),
        ("POST with Referer and User-Agent only", "POST",
         {**base, "Referer": referer, "Content-Length": "0"}),
        ("POST without Referer", "POST", no_referer),
        ("POST, Referer without slash", "POST",
         {**page_headers, "Referer": referer.rstrip("/")}),
        ("GET with Referer", "GET", {**base, "Referer": referer}),
    )
    no_legacy = False
    for label, method, headers in variants:
        out.append(f"{method} /?code=7&asyn=1 ({label})")
        try:
            status, reason, r_headers, body = _raw_request(
                host, method, "/?code=7&asyn=1", headers, timeout, limit=4096
            )
        except WebError as err:
            out.append(f"  failed: {err.stage} {err.detail}")
            continue
        no_legacy = no_legacy or (method == "POST" and status in _SU_FALLBACK_STATUS)
        out.append(f"  HTTP {status} {reason}, {_reply_shape(body, status)}")
        out.extend(_header_lines(r_headers, host))

    # 3. the encrypted web interface (#125): its unencrypted read requests
    if su_page or no_legacy:
        for form in ("keys", "check_factory_default", "auth"):
            out.append(f"POST /login?form={form} (operation=read)")
            try:
                status, reason, r_headers, body = _raw_request(
                    host, "POST", f"/login?form={form}",
                    {"Referer": referer, "User-Agent": USER_AGENT, **_SU_HEADERS,
                     "Content-Length": "14"},
                    timeout, limit=4096, body=b"operation=read",
                )
            except WebError as err:
                out.append(f"  failed: {err.stage} {err.detail}")
                continue
            out.append(f"  HTTP {status} {reason}, {_su_shape(body)}")
            out.extend(_header_lines(r_headers, host))
    return _mask("\n".join(out), host)


def _su_shape(body: bytes) -> str:
    """Structure of a JSON answer: keys, flags and value lengths, no values."""
    try:
        answer = json.loads(body.decode("utf-8", errors="replace"))
    except RecursionError:
        return f"{len(body)} bytes, JSON nested too deeply"
    except ValueError:
        plain = " ".join(_TAG.sub(" ", body.decode("utf-8", errors="replace")).split())
        return f"{len(body)} bytes, not JSON: {plain[:120]!r}"
    if not isinstance(answer, dict):
        return f"JSON {type(answer).__name__}"

    def describe(value: object) -> str:
        if isinstance(value, bool) or value is None:
            return str(value)
        if isinstance(value, (int, float)):
            return "number"
        if isinstance(value, str):
            return f"text({len(value)})"
        if isinstance(value, list):
            return "[" + ", ".join(describe(v) for v in value[:4]) + "]"
        if isinstance(value, dict):
            return "{" + ", ".join(f"{k}: {describe(v)}" for k, v in list(value.items())[:8]) + "}"
        return type(value).__name__

    try:
        return "JSON " + describe(answer)
    except RecursionError:
        return f"{len(body)} bytes, JSON nested too deeply"
