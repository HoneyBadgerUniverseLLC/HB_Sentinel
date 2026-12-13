"""The network trust boundary: what each kind of request is allowed to reach."""
import email.message
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.error
from unittest import mock

import hbnet


def addrinfo(*addresses):
    infos = []
    for address in addresses:
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        infos.append((family, socket.SOCK_STREAM, 6, "", (address, 80)))
    return infos


class SchemeAndShapeTest(unittest.TestCase):
    def assert_refused(self, url, purpose=hbnet.PURPOSE_ARTICLE, needle=""):
        with self.assertRaises(hbnet.NetworkError) as caught:
            hbnet.validate_url(url, purpose)
        if needle:
            self.assertIn(needle, str(caught.exception))
        return caught.exception

    def test_only_http_and_https_are_accepted(self):
        for url in ("file:///etc/passwd", "ftp://e.test/a", "javascript:alert(1)",
                    "gopher://e.test/1", "//e.test/a"):
            self.assert_refused(url, needle="not allowed")

    def test_embedded_credentials_are_refused(self):
        self.assert_refused("https://user:secret@e.test/a", needle="credentials")
        self.assert_refused("https://token@e.test/a", needle="credentials")

    def test_control_characters_and_absurd_length_are_refused(self):
        self.assert_refused("https://e.test/a b")
        self.assert_refused("https://e.test/\nHost: evil")
        self.assert_refused("https://e.test/" + "a" * hbnet.MAX_URL_LENGTH, needle="long")

    def test_empty_url_is_refused(self):
        self.assert_refused("")


class AddressPolicyTest(unittest.TestCase):
    def test_feed_endpoints_may_reach_a_local_publisher(self):
        target = hbnet.validate_url("http://192.168.1.20:1200/rss", hbnet.PURPOSE_FEED)
        self.assertEqual(target.kind, "private")

    def test_article_links_may_not_reach_the_local_network(self):
        for url, kind in (("http://127.0.0.1:8080/admin", "loopback"),
                          ("http://192.168.1.1/", "private"),
                          ("http://10.0.0.5/", "private"),
                          ("http://[::1]/", "loopback")):
            with self.assertRaises(hbnet.NetworkError) as caught:
                hbnet.validate_url(url, hbnet.PURPOSE_ARTICLE)
            self.assertIn(kind.replace("_", "-"), str(caught.exception))

    def test_cloud_metadata_is_refused_for_every_purpose(self):
        for purpose in hbnet.PURPOSES:
            for url in ("http://169.254.169.254/latest/meta-data/",
                        "http://[fd00:ec2::254]/",
                        "http://100.100.100.200/"):
                with self.assertRaises(hbnet.NetworkError):
                    hbnet.validate_url(url, purpose)

    def test_metadata_hostnames_are_refused_before_dns(self):
        with mock.patch.object(hbnet.socket, "getaddrinfo") as resolver:
            with self.assertRaises(hbnet.NetworkError) as caught:
                hbnet.validate_url("http://metadata.google.internal/computeMetadata/v1/",
                                   hbnet.PURPOSE_FEED)
        resolver.assert_not_called()
        self.assertIn("metadata", str(caught.exception))

    def test_link_local_is_never_acceptable(self):
        for purpose in hbnet.PURPOSES:
            with self.assertRaises(hbnet.NetworkError):
                hbnet.validate_url("http://169.254.10.10/", purpose)

    def test_a_local_model_server_is_allowed_but_not_from_feed_content(self):
        hbnet.validate_url("http://localhost:11434/v1/chat/completions", hbnet.PURPOSE_AI)
        hbnet.validate_url("http://127.0.0.1:1234/v1/chat/completions", hbnet.PURPOSE_AI)
        with self.assertRaises(hbnet.NetworkError):
            hbnet.validate_url("http://127.0.0.1:1234/v1", hbnet.PURPOSE_ARTICLE)

    def test_a_self_hosted_push_endpoint_may_live_on_the_lan(self):
        hbnet.validate_url("http://192.168.1.9:8080/mytopic", hbnet.PURPOSE_WEBHOOK)

    def test_public_addresses_pass_every_purpose(self):
        with mock.patch.object(hbnet.socket, "getaddrinfo",
                               return_value=addrinfo("93.184.216.34")):
            for purpose in hbnet.PURPOSES:
                target = hbnet.validate_url("https://example.com/x", purpose)
                self.assertEqual(target.kind, "global")
                self.assertEqual(target.address, "93.184.216.34")

    def test_deprecated_transition_addresses_are_reserved_not_public(self):
        # 6to4 and Teredo can tunnel to internal IPv4, so a "public only" check must not
        # accept them as global.
        self.assertEqual(hbnet.classify_host("2002:0a00:0001::1"), "reserved")
        self.assertEqual(hbnet.classify_host("2001:0000:4136:e378:8000:63bf:3fff:fdd2"),
                         "reserved")


class DnsRebindingTest(unittest.TestCase):
    def test_any_private_answer_refuses_the_whole_name(self):
        # Round-robin between a public and a local address must not be a way in.
        with mock.patch.object(hbnet.socket, "getaddrinfo",
                               return_value=addrinfo("93.184.216.34", "127.0.0.1")):
            with self.assertRaises(hbnet.NetworkError):
                hbnet.validate_url("https://rebind.test/x", hbnet.PURPOSE_ARTICLE)

    def test_the_connection_is_pinned_to_the_validated_address(self):
        with mock.patch.object(hbnet.socket, "getaddrinfo",
                               return_value=addrinfo("93.184.216.34")):
            target = hbnet.validate_url("https://example.com/x", hbnet.PURPOSE_ARTICLE)
        self.assertEqual(target.address, "93.184.216.34")
        self.assertEqual(target.host, "example.com")

    def test_unresolvable_hosts_report_a_clear_error(self):
        with mock.patch.object(hbnet.socket, "getaddrinfo",
                               side_effect=socket.gaierror(-2, "Name or service not known")):
            with self.assertRaises(hbnet.NetworkError) as caught:
                hbnet.validate_url("https://nope.invalid/x", hbnet.PURPOSE_FEED)
        self.assertIn("could not resolve", str(caught.exception))


class RedirectTest(unittest.TestCase):
    def http_error(self, code, location):
        headers = email.message.Message()
        if location:
            headers["Location"] = location
        return urllib.error.HTTPError("https://e.test/a", code, "redirect", headers, None)

    def test_a_redirect_into_private_space_is_refused(self):
        with mock.patch.object(hbnet.socket, "getaddrinfo",
                               return_value=addrinfo("93.184.216.34")), \
             mock.patch.object(hbnet, "_build_opener") as builder:
            builder.return_value.open = mock.Mock(
                side_effect=self.http_error(302, "http://169.254.169.254/latest/meta-data/"))
            with self.assertRaises(hbnet.NetworkError):
                hbnet.open_url("https://example.com/x", hbnet.PURPOSE_ARTICLE)

    def test_a_redirect_to_a_public_hop_is_followed_and_validated(self):
        response = object()
        first = self.http_error(301, "/moved")
        with mock.patch.object(hbnet.socket, "getaddrinfo",
                               return_value=addrinfo("93.184.216.34")), \
             mock.patch.object(hbnet, "_build_opener") as builder:
            builder.return_value.open = mock.Mock(side_effect=[first, response])
            self.assertIs(hbnet.open_url("https://example.com/story", hbnet.PURPOSE_ARTICLE),
                          response)
            opened = [call.args[0] for call in builder.return_value.open.call_args_list]
        self.assertEqual(opened[-1].full_url, "https://example.com/moved")

    def test_a_redirect_loop_terminates(self):
        with mock.patch.object(hbnet.socket, "getaddrinfo",
                               return_value=addrinfo("93.184.216.34")), \
             mock.patch.object(hbnet, "_build_opener") as builder:
            builder.return_value.open = mock.Mock(
                side_effect=self.http_error(302, "https://example.com/x"))
            with self.assertRaises(hbnet.NetworkError):
                hbnet.open_url("https://example.com/x", hbnet.PURPOSE_ARTICLE)

    def test_an_authenticated_request_is_not_downgraded_to_plain_http(self):
        secure = hbnet.Target("https://example.com/x", "https", "example.com", 443,
                              "93.184.216.34", "global")
        plain = hbnet.Target("http://example.com/x", "http", "example.com", 80,
                             "93.184.216.34", "global")
        with mock.patch.object(hbnet, "validate_url", side_effect=[secure, plain]), \
             mock.patch.object(hbnet, "_proxies_for", return_value=None), \
             mock.patch.object(hbnet, "_build_opener") as builder:
            builder.return_value.open = mock.Mock(
                side_effect=self.http_error(302, "http://example.com/x"))
            with self.assertRaises(hbnet.NetworkError) as caught:
                hbnet.open_url("https://example.com/x", hbnet.PURPOSE_FEED,
                               headers={"Authorization": "Bearer secret"})
        self.assertIn("HTTPS to HTTP", str(caught.exception))


class ResponseCapTest(unittest.TestCase):
    class Fake:
        def __init__(self, body, content_length=None):
            self._body = body
            self.headers = email.message.Message()
            if content_length is not None:
                self.headers["Content-Length"] = str(content_length)

        def read(self, size=-1):
            return self._body if size < 0 else self._body[:size]

    def test_a_declared_oversized_body_is_refused_without_reading_it(self):
        fake = self.Fake(b"x" * 10, content_length=10 * 1024 * 1024)
        with self.assertRaises(hbnet.NetworkError):
            hbnet.read_capped(fake, 1024)

    def test_an_undeclared_oversized_body_is_refused_after_the_cap(self):
        with self.assertRaises(hbnet.NetworkError):
            hbnet.read_capped(self.Fake(b"x" * 2048), 1024)

    def test_a_body_at_the_cap_is_accepted(self):
        self.assertEqual(len(hbnet.read_capped(self.Fake(b"x" * 1024), 1024)), 1024)

    def test_a_garbage_content_length_is_ignored(self):
        self.assertEqual(hbnet.read_capped(self.Fake(b"abc", content_length="nonsense"), 16),
                         b"abc")


if __name__ == "__main__":
    unittest.main()


class _Handler(BaseHTTPRequestHandler):
    """A tiny origin server, so the pinned-connection path is exercised over a real socket."""

    BODY = b"x" * 100

    def log_message(self, *args):
        return

    def do_GET(self):                                        # noqa: N802
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/final")
            self.end_headers()
            return
        if self.path == "/to-metadata":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()
            return
        if self.path == "/to-file":
            self.send_response(302)
            self.send_header("Location", "file:///etc/passwd")
            self.end_headers()
            return
        payload = b"y" * 4096 if self.path == "/big" else self.BODY
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class LiveConnectionTest(unittest.TestCase):
    """The real socket path: pinning, redirects and the byte cap, no mocks."""

    def setUp(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def test_a_user_configured_feed_endpoint_is_fetched_over_a_real_socket(self):
        with hbnet.open_url(self.url("/feed"), hbnet.PURPOSE_FEED, timeout=5) as response:
            self.assertEqual(hbnet.read_capped(response, 1024), _Handler.BODY)

    def test_the_same_endpoint_is_refused_for_feed_content(self):
        with self.assertRaises(hbnet.NetworkError):
            hbnet.open_url(self.url("/feed"), hbnet.PURPOSE_ARTICLE, timeout=5)

    def test_a_redirect_is_followed_on_a_real_connection(self):
        with hbnet.open_url(self.url("/redirect"), hbnet.PURPOSE_FEED, timeout=5) as response:
            self.assertEqual(response.geturl(), self.url("/final"))

    def test_a_redirect_to_a_metadata_endpoint_is_refused_over_a_real_connection(self):
        # This is the case a default urllib redirect handler would have followed silently.
        with self.assertRaises(hbnet.NetworkError):
            hbnet.open_url(self.url("/to-metadata"), hbnet.PURPOSE_FEED, timeout=5)

    def test_a_redirect_into_the_filesystem_is_refused_over_a_real_connection(self):
        with self.assertRaises(hbnet.NetworkError):
            hbnet.open_url(self.url("/to-file"), hbnet.PURPOSE_FEED, timeout=5)

    def test_an_oversized_body_is_refused_over_a_real_connection(self):
        with hbnet.open_url(self.url("/big"), hbnet.PURPOSE_FEED, timeout=5) as response:
            with self.assertRaises(hbnet.NetworkError):
                hbnet.read_capped(response, 1024)


class _RedirectRecorder(BaseHTTPRequestHandler):
    """Two endpoints: redirect to the same origin, or to a different one, while recording."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _record(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.server.requests.append({
            "path": self.path,
            "method": self.command,
            "headers": {name.lower(): value for name, value in self.headers.items()},
            "body": body,
        })

    def _redirect(self, location, code=302):
        self.send_response(code)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send(self, body):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):                                        # noqa: N802
        self._record()
        if self.path == "/redir-self":
            return self._redirect("/land")
        if self.path == "/redir-away":
            return self._redirect(self.server.redirect_to)
        self._send(b"ok")

    def do_POST(self):                                       # noqa: N802
        self._record()
        if self.path == "/redir-self":
            return self._redirect("/land")
        if self.path == "/redir-303":
            return self._redirect("/land", code=303)
        if self.path == "/redir-away":
            return self._redirect(self.server.redirect_to)
        self._send(b"ok")


class RedirectHeaderPolicyTest(unittest.TestCase):
    """Credentials, cookies and bodies must not follow a cross-origin redirect."""

    HEADERS = {
        "Authorization": "Bearer secret",
        "Cookie": "session=abc",
        "Proxy-Authorization": "Basic cDpw",
        "X-Custom": "keep",
    }

    def setUp(self):
        self.first = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectRecorder)
        self.second = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectRecorder)
        self.first.daemon_threads = True
        self.second.daemon_threads = True
        self.first.requests = []
        self.second.requests = []
        self.first.redirect_to = f"http://127.0.0.1:{self.second.server_address[1]}/land"
        threading.Thread(target=self.first.serve_forever, daemon=True).start()
        threading.Thread(target=self.second.serve_forever, daemon=True).start()
        self.addCleanup(self.first.server_close)
        self.addCleanup(self.second.server_close)
        self.addCleanup(self.first.shutdown)
        self.addCleanup(self.second.shutdown)

    def test_cross_origin_redirect_drops_credentials_cookies_and_body(self):
        url = f"http://127.0.0.1:{self.first.server_address[1]}/redir-away"
        with hbnet.open_url(url, hbnet.PURPOSE_FEED, timeout=5, method="POST",
                            data=b"payload", headers=dict(self.HEADERS)):
            pass
        landed = self.second.requests[-1]
        self.assertEqual(landed["path"], "/land")
        self.assertEqual(landed["body"], b"")
        for name in ("authorization", "cookie", "proxy-authorization"):
            self.assertNotIn(name, landed["headers"], name)
        self.assertEqual(landed["headers"].get("x-custom"), "keep")

    def test_same_origin_redirect_keeps_headers_and_body(self):
        url = f"http://127.0.0.1:{self.first.server_address[1]}/redir-self"
        with hbnet.open_url(url, hbnet.PURPOSE_FEED, timeout=5, method="POST",
                            data=b"payload", headers=dict(self.HEADERS)):
            pass
        landed = self.first.requests[-1]
        self.assertEqual(landed["path"], "/land")
        self.assertEqual(landed["body"], b"payload")
        self.assertEqual(landed["headers"].get("authorization"), "Bearer secret")
        self.assertEqual(landed["headers"].get("cookie"), "session=abc")

    def test_303_redirect_retries_as_get_without_body(self):
        url = f"http://127.0.0.1:{self.first.server_address[1]}/redir-303"
        with hbnet.open_url(url, hbnet.PURPOSE_FEED, timeout=5, method="POST",
                            data=b"payload", headers=dict(self.HEADERS)):
            pass
        landed = self.first.requests[-1]
        self.assertEqual(landed["path"], "/land")
        self.assertEqual(landed["method"], "GET")
        self.assertEqual(landed["body"], b"")
