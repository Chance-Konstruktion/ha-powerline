"""Reboot TP-Link Wi-Fi powerline adapters through their own web interface (#123).

Some TP-Link powerline adapters with Wi-Fi (TL-WPA4220 V5 is the confirmed
case) restart the *whole* unit -- powerline chip and Wi-Fi -- only through
their web interface. Nothing on the powerline side (layer 2) does that, so
this module speaks the adapter's small HTTP API instead. It is only used for
an adapter the user explicitly configured with its IP address and web-admin
password in the integration options.

The API (firmware family of the TL-WPA4220 V5, 1.0.12 Build 230309):

1. ``POST /?code=7&asyn=1`` returns six lines: ``00007``, ``00004``,
   ``00000``, a nonce, a per-session dictionary and one more value.
2. The session id is ``security_encode(nonce, org_auth_pwd(password),
   dictionary)``; ``POST /?code=7&asyn=0&id=<id>`` answers ``00000`` when the
   password was right.
3. ``POST /?code=6&asyn=1&id=<id>`` answers ``00000`` and the unit reboots.

``security_encode`` is TP-Link's own password obfuscation from the JavaScript
the adapter serves to every browser (``securityEncode`` / ``orgAuthPwd``). It
has been described publicly for TP-Link devices since 2019; the call sequence
for the WPA4220 V5 was first published by tarokker. This file is an
independent implementation from those descriptions -- no third-party code is
copied. Note that the encoding is obfuscation, not encryption: on the LAN the
password is only as safe as plain HTTP allows.

Standard library only, blocking -- the integration calls it from the
executor, like the raw-socket HomePlug code.
"""

from __future__ import annotations

import errno
import http.client
import socket
from urllib.parse import quote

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
TOKEN_HEAD = ["00007", "00004", "00000"]
DEFAULT_TIMEOUT = 5.0

# The request headers of the sequence that was tested on a real WPA4220 V5
# (tarokker): Referer plus a browser User-Agent. Python sends no User-Agent
# by default, so it is set explicitly to match.
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36"
)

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
    if not name or (port and (not port.isdigit() or not 0 < int(port) < 65536)):
        raise WebError(STAGE_HOST, "invalid port")
    return value


def _post(host: str, query: str, timeout: float, step: str) -> str:
    """POST an empty body to ``http://host/<query>`` and return the body text.

    Raises ``WebError`` with a precise stage for every failure; its detail
    starts with ``step``, the name of the request that failed.
    """
    name, _, port = host.partition(":")
    conn = http.client.HTTPConnection(name, int(port) if port else 80, timeout=timeout)
    try:
        return _exchange(conn, host, query)
    except WebError as err:
        raise WebError(err.stage, f"{step}: {err.detail}", status=err.status) from None
    except (OSError, http.client.HTTPException) as err:
        plain = _transport_error(err)
        raise WebError(plain.stage, f"{step}: {plain.detail}") from err
    finally:
        conn.close()


def _exchange(conn: http.client.HTTPConnection, host: str, query: str) -> str:
    conn.request(
        "POST",
        "/" + query,
        body=b"",
        headers={
            "Referer": f"http://{host}/",
            "User-Agent": USER_AGENT,
            "Content-Length": "0",
        },
    )
    resp = conn.getresponse()
    body = resp.read(4096)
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
        raise WebError(STAGE_HTTP, detail, status=resp.status)
    return body.decode("utf-8", errors="replace")


def _lines(body: str) -> list[str]:
    return [line.strip() for line in body.strip().splitlines()]


# Characters JavaScript's encodeURIComponent leaves alone.
_URI_SAFE = "!*'()-_.~"


def _session_query(code: int, asyn: int, session_id: str) -> str:
    return f"?code={code}&asyn={asyn}&id={quote(session_id, safe=_URI_SAFE)}"


def login(host: str, password: str, timeout: float = DEFAULT_TIMEOUT) -> str:
    """Log in and return the session id. Raises ``WebError`` on any failure."""
    host = normalize_host(host)
    tokens = _lines(_post(host, "?code=7&asyn=1", timeout, STEP_TOKEN))
    if len(tokens) < 5 or tokens[:3] != TOKEN_HEAD or not tokens[4]:
        raise WebError(STAGE_TOKEN, f"{STEP_TOKEN}: {_shape(tokens)}")
    nonce, dictionary = tokens[3], tokens[4]
    session_id = security_encode(nonce, org_auth_pwd(password), dictionary)
    reply = _lines(_post(host, _session_query(7, 0, session_id), timeout, STEP_LOGIN))
    if reply != [REPLY_OK]:
        raise WebError(STAGE_LOGIN, f"{STEP_LOGIN}: password rejected ({_shape(reply)})")
    return session_id


def check_login(host: str, password: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    """Prove host and password work, without changing anything on the unit."""
    login(host, password, timeout)


def reboot(host: str, password: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    """Log in and reboot the whole unit. Raises ``WebError`` on any failure."""
    session_id = login(host, password, timeout)
    host = normalize_host(host)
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
    if reply != [REPLY_OK]:
        raise WebError(STAGE_REBOOT, f"{STEP_REBOOT}: reboot refused ({_shape(reply)})")
