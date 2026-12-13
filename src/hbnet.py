#!/usr/bin/env python3
"""
HB Sentinel - network trust boundary

Every outbound request the application makes goes through this module. Keeping the checks in
one place means the answer to "what can this program reach, and who decided that" is a small
file instead of a scatter of `urlopen` calls.

The model is a *purpose*, not a global allow/deny switch. A feed URL was typed or imported by
the user, so reaching a LAN address is legitimate. A link lifted out of feed content was chosen
by a stranger, so it may only reach the public internet. A local model server is expected on
loopback. Link-local space and cloud metadata endpoints are never acceptable: nothing this
application does needs them, and they are the classic SSRF pivot.

What this module does *not* do is claim to sandbox the process. A user-configured fetch command
(`WATCHDOG_FETCH_CMD`) and a user-configured HTTP proxy are trust decisions the operator makes;
they are documented as such rather than silently honoured.

Checks applied to every request:

  * scheme is http or https, nothing else
  * no embedded credentials (`https://user:pass@host/`)
  * no whitespace, control characters or absurd length
  * hostname is not a known metadata name
  * every address the host resolves to is permitted for the purpose, so one bad A record
    cannot be hidden behind a good one
  * the connection is pinned to the address that was validated, which closes the
    time-of-check/time-of-use gap a second resolution would reopen (when no proxy is in use)
  * redirects are followed by hand, so each hop is validated under the original purpose
  * responses are read through a byte cap

Callers see `NetworkError`, which carries a short explanation suitable for a log line.
"""
from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import threading
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit

__all__ = [
    "NetworkError",
    "Cancelled",
    "CancelToken",
    "ensure_cancel",
    "PURPOSES",
    "PURPOSE_FEED",
    "PURPOSE_ARTICLE",
    "PURPOSE_AGGREGATOR",
    "PURPOSE_AI",
    "PURPOSE_WEBHOOK",
    "MAX_REDIRECTS",
    "classify_host",
    "refers_to_local",
    "validate_url",
    "shape_ok",
    "open_url",
    "read_capped",
    "close_quietly",
]

MAX_URL_LENGTH = 4096
MAX_REDIRECTS = 5
REDIRECT_CODES = (301, 302, 303, 307, 308)

# Headers that authenticate or carry a session and must never follow a cross-origin redirect.
_SENSITIVE_HEADERS = ("authorization", "cookie", "proxy-authorization")


def _has_sensitive_headers(headers):
    """True when any header that authenticates a request is present and non-empty."""
    for name, value in (headers or {}).items():
        if name.lower() in _SENSITIVE_HEADERS and value:
            return True
    return False


def _without_sensitive_headers(headers):
    """A copy of `headers` with credentials and cookies removed."""
    return {name: value for name, value in (headers or {}).items()
            if name.lower() not in _SENSITIVE_HEADERS}


def _origin(url):
    """The (scheme, lowercased host, effective port) origin of `url`."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is None:
        port = 443 if parts.scheme.lower() == "https" else 80
    return parts.scheme.lower(), host, port

PURPOSE_FEED = "feed"
PURPOSE_ARTICLE = "article"
PURPOSE_AGGREGATOR = "aggregator"
PURPOSE_AI = "ai"
PURPOSE_WEBHOOK = "webhook"

# Address kinds a purpose may reach. Everything else is refused.
#
#   feed        the user named this endpoint, so LAN and loopback feeds keep working
#   article     feed content chose this link; public internet only
#   aggregator  a fixed, published redirector; public internet only
#   ai          a local inference server is the preferred configuration
#   webhook     self-hosted ntfy/gotify commonly lives on loopback or the LAN
#
# "link_local" and "metadata" are absent everywhere on purpose, and so are the reserved,
# multicast and unspecified ranges.
PURPOSES = {
    PURPOSE_FEED: frozenset({"global", "private", "loopback"}),
    PURPOSE_ARTICLE: frozenset({"global"}),
    PURPOSE_AGGREGATOR: frozenset({"global"}),
    PURPOSE_AI: frozenset({"global", "private", "loopback"}),
    PURPOSE_WEBHOOK: frozenset({"global", "private", "loopback"}),
}

# Names that resolve to instance credentials in various clouds. Refused before DNS, because
# these hosts may resolve differently depending on where the request is made.
METADATA_HOSTS = frozenset({
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
    "instance-data.ec2.internal",
})

# Addresses that hand out credentials or administrative access. They are refused even for
# purposes that may otherwise reach a private network.
METADATA_IPS = frozenset({
    "169.254.169.254",      # AWS, GCP, Azure, OpenStack
    "169.254.170.2",        # AWS ECS task metadata
    "100.100.100.200",      # Alibaba Cloud
    "fd00:ec2::254",        # AWS IMDS over IPv6
})

_LOOPBACK = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))
_LINK_LOCAL = (ipaddress.ip_network("169.254.0.0/16"), ipaddress.ip_network("fe80::/10"))
_PRIVATE = tuple(
    ipaddress.ip_network(net) for net in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",        # carrier-grade NAT, also used by some container networks
        "fc00::/7",             # unique local IPv6
    )
)
_RESERVED = tuple(
    ipaddress.ip_network(net) for net in (
        "0.0.0.0/8",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "240.0.0.0/4",
        "255.255.255.255/32",
        "2001:db8::/32",
        "::/128",
        "64:ff9b::/96",
        # Deprecated transition ranges that can tunnel to internal IPv4. They are not
        # ordinary public addresses, so a "public only" check must not accept them.
        "2001::/32",   # Teredo
        "2002::/16",   # 6to4
    )
)
_MULTICAST = (ipaddress.ip_network("224.0.0.0/4"), ipaddress.ip_network("ff00::/8"))

_CONTROL_OR_SPACE = re.compile(r"[\x00-\x20\x7f]")


class NetworkError(Exception):
    """A request was refused or failed a policy check, with a reason fit for a log line."""


class Cancelled(Exception):
    """An operation stopped because its CancelToken was cancelled."""

    def __init__(self, reason="cancelled"):
        super().__init__(reason)
        self.reason = reason


class CancelToken:
    """A cooperative cancellation flag shared by every layer of one scan.

    A blocking socket read cannot poll a flag. Cancellation therefore shuts down the
    registered sockets from this thread, which makes the blocked read return at once, and
    runs registered callbacks (a fetch-command child process, for example) so the work
    underneath stops too. Registration is explicit so cancelling one operation can never
    close a connection belonging to another.
    """

    def __init__(self, reason="", event=None):
        self._event = event if event is not None else threading.Event()
        self._lock = threading.Lock()
        self._sockets = set()
        self._callbacks = []
        self.reason = reason

    @property
    def cancelled(self):
        return self._event.is_set()

    # threading.Event compatibility: the GUI used to pass one of these directly.
    def is_set(self):
        return self._event.is_set()

    def set(self):
        return self.cancel()

    def cancel(self, reason=""):
        """Mark cancelled, then unblock watchers. Safe to call more than once."""
        with self._lock:
            already = self._event.is_set()
            self._event.set()
            if reason:
                self.reason = reason
            sockets = list(self._sockets)
            callbacks = list(self._callbacks)
            self._callbacks.clear()
        if already:
            return False
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass
        for sock in sockets:
            _shutdown(sock)
        return True

    def check(self, reason="cancelled"):
        if self._event.is_set():
            raise Cancelled(self.reason or reason)

    def sleep(self, seconds):
        """Wait, returning True when cancelled. Interrupts retry backoff promptly."""
        if seconds is None or seconds <= 0:
            return self._event.is_set()
        return self._event.wait(seconds)

    def wait(self, seconds):
        return self.sleep(seconds)

    def register_socket(self, sock):
        if sock is None:
            return
        with self._lock:
            if self._event.is_set():
                _shutdown(sock)
                raise Cancelled(self.reason or "cancelled")
            self._sockets.add(sock)

    def discard_socket(self, sock):
        if sock is None:
            return
        with self._lock:
            self._sockets.discard(sock)

    def add_callback(self, callback):
        """Run `callback` on cancel. Returns an unregister function."""
        with self._lock:
            if self._event.is_set():
                invoke = True
            else:
                self._callbacks.append(callback)
                invoke = False
        if invoke:
            callback()
            return lambda: None

        def unregister():
            with self._lock:
                try:
                    self._callbacks.remove(callback)
                except ValueError:
                    pass

        return unregister


def ensure_cancel(value):
    """Return a CancelToken for `value`: None, a token, or a threading.Event."""
    if value is None:
        return CancelToken()
    if isinstance(value, CancelToken):
        return value
    if hasattr(value, "is_set") and hasattr(value, "set"):
        return CancelToken(event=value)
    raise TypeError(f"{type(value).__name__} is not a cancellation token")


def close_quietly(response):
    """Close an HTTP response body without letting a broken/mock stream raise.

    Python 3.8's `HTTPError.close()` can raise from the temp-file wrapper even when the
    caller only wants the status and headers; a close must never change the outcome.
    """
    try:
        response.close()
    except Exception:                                          # noqa: BLE001
        pass


def _shutdown(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _response_socket(response):
    """The socket underneath an http.client response, when it can be reached."""
    try:
        raw = response.fp.raw
    except AttributeError:
        return None
    return getattr(raw, "_sock", None)


def _address_kind(ip):
    """Classify one resolved address by what reaching it would mean."""
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if str(ip) in METADATA_IPS:
        return "metadata"
    if any(ip in net for net in _LOOPBACK):
        return "loopback"
    if any(ip in net for net in _LINK_LOCAL):
        return "link_local"
    if any(ip in net for net in _PRIVATE):
        return "private"
    if any(ip in net for net in _MULTICAST):
        return "multicast"
    if any(ip in net for net in _RESERVED):
        return "reserved"
    if ip.is_unspecified or ip.is_reserved or ip.is_multicast:
        return "reserved"
    return "global"


def classify_host(host):
    """Kind of address a host literal refers to, or 'name' when it needs DNS."""
    try:
        return _address_kind(ipaddress.ip_address(host))
    except ValueError:
        return "name"


def refers_to_local(host):
    """True when a hostname obviously names this machine or its LAN.

    Purely lexical: naming `localhost` in a configuration file is the user saying "my own
    machine", and answering that question must not require a DNS lookup.
    """
    name = (host or "").strip().rstrip(".").lower()
    if not name:
        return False
    if name in ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"):
        return True
    if name.endswith(".local") or name.endswith(".internal") or name.endswith(".home.arpa"):
        return True
    return classify_host(name) in ("loopback", "private")


def _purpose_set(purpose):
    try:
        return PURPOSES[purpose]
    except KeyError:
        raise NetworkError(f"internal error: unknown request purpose {purpose!r}") from None


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def shape_ok(url):
    """Return the URL when it is structurally fetchable, else raise NetworkError.

    No DNS, no policy: this is the cheap check for links that are only stored or displayed,
    such as feed item links, where resolving every one would be wasteful and would leak the
    user's reading list to a resolver. Embedded spaces are kept, because publishers ship
    them and the renderers percent-encode on the way out.
    """
    text = (url or "").strip()
    if not text:
        raise NetworkError("empty URL")
    if len(text) > MAX_URL_LENGTH:
        raise NetworkError("URL is implausibly long")
    if _CONTROL.search(text):
        raise NetworkError("URL contains control characters")
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise NetworkError("not an http(s) link")
    if parts.username or parts.password or "@" in parts.netloc:
        raise NetworkError("URL carries embedded credentials")
    return parts.geturl()


def _split(url, purpose):
    """Parse and apply the checks that need no network access."""
    text = (url or "").strip()
    if not text:
        raise NetworkError("empty URL")
    if len(text) > MAX_URL_LENGTH:
        raise NetworkError("URL is implausibly long")
    if _CONTROL_OR_SPACE.search(text):
        raise NetworkError("URL contains whitespace or control characters")
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise NetworkError(f"scheme {scheme or '(none)'!r} is not allowed; use http or https")
    if not parts.hostname:
        raise NetworkError("URL has no host")
    if parts.username or parts.password or "@" in parts.netloc:
        raise NetworkError("URL carries embedded credentials")
    try:
        port = parts.port
    except ValueError:
        raise NetworkError("URL has an invalid port") from None
    host = parts.hostname.strip().rstrip(".").lower()
    if not host:
        raise NetworkError("URL has no host")
    if host in METADATA_HOSTS:
        raise NetworkError(f"{host} is a cloud metadata endpoint and is never fetched")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    return urlsplit(text), scheme, host, port


def _resolve(host, port):
    """Every address `host` currently resolves to. Raises NetworkError on failure."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise NetworkError(f"could not resolve {host}: {exc.strerror or exc}") from None
    addresses = []
    for info in infos:
        attempt = info[4][0]
        if attempt not in addresses:
            addresses.append(attempt)
    if not addresses:
        raise NetworkError(f"could not resolve {host}")
    return addresses


class Target(object):
    """A URL that passed policy, plus the exact address to connect to."""

    __slots__ = ("url", "scheme", "host", "port", "address", "kind")

    def __init__(self, url, scheme, host, port, address, kind):
        self.url = url
        self.scheme = scheme
        self.host = host
        self.port = port
        self.address = address
        self.kind = kind

    def __repr__(self):
        return f"Target({self.url!r}, {self.kind}, {self.address})"


def validate_url(url, purpose):
    """Check `url` against the policy for `purpose` and pin it to one resolved address.

    All addresses are checked, not just the one that will be used, so a round-robin DNS
    answer cannot smuggle a private address past the check.
    """
    allowed = _purpose_set(purpose)
    parts, scheme, host, port = _split(url, purpose)
    literal = classify_host(host)

    if literal != "name":
        kind = literal
        if kind not in allowed:
            raise NetworkError(f"{host} is a {kind.replace('_', '-')} address; "
                               f"{purpose} requests may not reach it")
        return Target(parts.geturl(), scheme, host, port, host, kind)

    addresses = _resolve(host, port)
    chosen, chosen_kind = None, None
    for address in addresses:
        kind = _address_kind(ipaddress.ip_address(address))
        if kind not in allowed:
            raise NetworkError(f"{host} points at a {kind.replace('_', '-')} address; "
                               f"{purpose} requests may not reach it")
        if chosen is None:
            chosen, chosen_kind = address, kind
    return Target(parts.geturl(), scheme, host, port, chosen, chosen_kind)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection that dials the validated address instead of resolving again.

    The connected socket is registered with the caller's token so cancelling closes it and
    interrupts a blocked connect, send or receive.
    """

    pinned_address = None
    cancel_token = None

    def connect(self):
        self.sock = socket.create_connection(
            (self.pinned_address, self.port), self.timeout, self.source_address)
        if self.cancel_token is not None:
            self.cancel_token.register_socket(self.sock)

    def close(self):
        sock = self.sock
        try:
            super().close()
        finally:
            if self.cancel_token is not None and sock is not None:
                self.cancel_token.discard_socket(sock)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """TLS connection to the validated address, still verifying the certificate for the name.

    SNI and hostname verification both use the original host, so pinning the socket does not
    weaken certificate checks.
    """

    pinned_address = None
    cancel_token = None

    def connect(self):
        sock = socket.create_connection(
            (self.pinned_address, self.port), self.timeout, self.source_address)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        if self.cancel_token is not None:
            self.cancel_token.register_socket(self.sock)

    def close(self):
        sock = self.sock
        try:
            super().close()
        finally:
            if self.cancel_token is not None and sock is not None:
                self.cancel_token.discard_socket(sock)


def _handler_classes(target, token=None):
    http_conn = type("PinnedHTTP", (_PinnedHTTPConnection,),
                     {"pinned_address": target.address, "cancel_token": token})
    https_conn = type("PinnedHTTPS", (_PinnedHTTPSConnection,),
                      {"pinned_address": target.address, "cancel_token": token})
    return http_conn, https_conn


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, connection_class):
        urllib.request.HTTPHandler.__init__(self)
        self._connection_class = connection_class

    def http_open(self, req):
        return self.do_open(self._connection_class, req)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, connection_class):
        urllib.request.HTTPSHandler.__init__(self)
        self._connection_class = connection_class

    def https_open(self, req):
        # Passing the context keeps certificate verification on; do_open hands it to the
        # connection class as a keyword argument.
        return self.do_open(self._connection_class, req, context=self._context)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse to follow redirects inside urllib.

    `open_url` follows them itself so every hop is validated. If urllib followed one here, the
    destination would never be checked — and a redirect could reach `file:` or an internal
    address that the policy exists to refuse.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _proxies_for(scheme):
    """Proxy wall for `scheme`, if the environment configures one.

    A proxy is an explicit operator decision, and pinning cannot pass through it, so a proxied
    request relies on address validation alone. That limitation is documented rather than
    papered over.
    """
    proxies = urllib.request.getproxies()
    return proxies.get(scheme) or proxies.get("all")


_lock = threading.Lock()


def _build_opener(target, use_proxy, token=None):
    """An opener with an explicit handler list.

    `build_opener` would quietly add `HTTPRedirectHandler`, `FTPHandler`, `FileHandler` and
    `DataHandler`. The redirect handler would bypass per-hop validation; the file and data
    handlers would turn a hostile redirect into a local-file read. Both are unacceptable, so
    the handlers are assembled here instead of inherited.
    """
    http_conn, https_conn = _handler_classes(target, token)
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.ProxyHandler()
                       if use_proxy else urllib.request.ProxyHandler({}))
    if use_proxy:
        # Through a proxy the connection belongs to the proxy, so pinning is not possible.
        opener.add_handler(urllib.request.HTTPHandler())
        opener.add_handler(urllib.request.HTTPSHandler())
    else:
        opener.add_handler(_PinnedHTTPHandler(http_conn))
        opener.add_handler(_PinnedHTTPSHandler(https_conn))
    opener.add_handler(_NoRedirect())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    opener.add_handler(urllib.request.UnknownHandler())
    return opener


class _TrackedResponse:
    """Delegates to the real response and detaches its socket from the token on close."""

    def __init__(self, response, token, sock):
        self._response = response
        self._token = token
        self._sock = sock

    def __getattr__(self, name):
        return getattr(self._response, name)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
        return False

    def close(self):
        try:
            self._response.close()
        finally:
            self._token.discard_socket(self._sock)


def open_url(url, purpose, timeout=15, headers=None, method=None, data=None,
             max_redirects=MAX_REDIRECTS, cancel=None):
    """Open `url` under `purpose`'s policy, returning the live response object.

    Redirects are followed here, one validated hop at a time. A non-2xx final response raises
    `urllib.error.HTTPError`, exactly as `urlopen` would, so existing callers keep working.
    When `cancel` is given, cancelling it shuts down the connection and raises `Cancelled`.
    """
    token = ensure_cancel(cancel) if cancel is not None else None
    current = url
    request_headers = dict(headers or {})
    request_data = data
    visited = []
    for _hop in range(max_redirects + 1):
        if token is not None:
            token.check()
        target = validate_url(current, purpose)
        use_proxy = bool(_proxies_for(target.scheme))
        opener = _build_opener(target, use_proxy, token)
        request = urllib.request.Request(target.url, data=request_data,
                                         headers=dict(request_headers), method=method)
        try:
            response = opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            location = exc.headers.get("Location") if exc.headers else None
            if exc.code not in REDIRECT_CODES or not location:
                raise
            close_quietly(exc)
            visited.append(target.url)
            # A relative Location is resolved against the hop that produced it, and the next
            # loop iteration validates the result under the same purpose.
            next_url = urljoin(target.url, location)
            if next_url in visited:
                raise NetworkError("redirect loop") from None
            if _origin(target.url) != _origin(next_url):
                # Credentials and session state must not cross an origin boundary, and an
                # authenticated request must not be downgraded to plain HTTP on the way.
                if (target.scheme.lower() == "https"
                        and urlsplit(next_url).scheme.lower() == "http"
                        and _has_sensitive_headers(request_headers)):
                    raise NetworkError(
                        "refusing an HTTPS to HTTP redirect for an authenticated request")
                request_headers = _without_sensitive_headers(request_headers)
                request_data = None
            if exc.code == 303:
                # 303 is See Other: the next hop is a retrieval, never a replay of the
                # request body, so a POST (or any non-GET/HEAD method) becomes GET.
                effective = (method or ("POST" if request_data is not None else "GET")).upper()
                if effective not in ("GET", "HEAD"):
                    method = "GET"
                    request_data = None
            current = next_url
            continue
        except (OSError, http.client.HTTPException):
            if token is not None and token.cancelled:
                raise Cancelled(token.reason or "cancelled") from None
            raise
        if token is None:
            return response
        sock = _response_socket(response)
        if sock is not None:
            try:
                token.register_socket(sock)
            except Cancelled:
                try:
                    response.close()
                except Exception:
                    pass
                raise
        return _TrackedResponse(response, token, sock)
    raise NetworkError(f"more than {max_redirects} redirects")


def read_capped(response, limit, cancel=None):
    """Read at most `limit` bytes, failing before the payload is fully drained.

    Content-Length is checked first so an oversized body is refused without reading it, and
    the read itself is bounded so a lying or chunked response cannot grow without limit.
    With `cancel`, a blocked read is interrupted by the cancellation's socket shutdown.
    """
    token = ensure_cancel(cancel) if cancel is not None else None
    if token is not None:
        token.check()
    headers = getattr(response, "headers", None)
    declared = headers.get("Content-Length") if headers else None
    if declared:
        try:
            if int(declared) > limit:
                raise NetworkError(f"response declares {declared} bytes; limit is {limit}")
        except ValueError:
            pass
    if token is None:
        raw = response.read(limit + 1)
    else:
        chunks = []
        remaining = limit + 1
        while remaining > 0:
            token.check()
            try:
                chunk = response.read(min(65536, remaining))
            except (OSError, ValueError, http.client.HTTPException):
                if token.cancelled:
                    raise Cancelled(token.reason or "cancelled") from None
                raise
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        # A closed socket can also surface as a short EOF rather than an exception.
        token.check()
        raw = b"".join(chunks)
    if len(raw) > limit:
        raise NetworkError(f"response exceeds the {limit // 1024} KiB limit")
    return raw
