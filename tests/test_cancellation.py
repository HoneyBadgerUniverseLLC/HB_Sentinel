"""Cancellation, lifecycle and bounded-inference regression tests.

Every fixture here is a loopback HTTP server, so the tests are deterministic and never
touch a real publisher, model provider or the user's data directory.
"""
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import hbnscan
import hbnet

FEED_XML = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>t</title>
<item><title>Acme fined</title><link>https://e.test/1</link>
<description>Regulator issued a penalty.</description></item>
</channel></rss>"""


class _Handler(BaseHTTPRequestHandler):
    """Paths: /feed, /article, /chat; /stall-* never answer; /fail-503 retries."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _send(self, body, status=200, content_type="application/json", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def do_GET(self):
        self.server.paths.append(self.path)
        if self.path.startswith("/stall"):
            time.sleep(30)
            return
        if self.path == "/feed":
            self._send(FEED_XML, content_type="application/rss+xml")
            return
        if self.path == "/api/tags":
            self._send(json.dumps({"models": [{"name": "qwen3.5:9b"},
                                              {"model": "qwen3.5:9b"},
                                              {"name": "hb-coder:7b"}]}).encode())
            return
        if self.path == "/article":
            self._send(b"<html><body><p>" + b"story text " * 40 + b"</p></body></html>",
                       content_type="text/html; charset=utf-8")
            return
        if self.path == "/slowbody":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "1000")
            self.end_headers()
            for _ in range(20):
                try:
                    self.wfile.write(b"x" * 10)
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.5)
            return
        self._send(b"not found", status=404, content_type="text/plain")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        self.server.paths.append(self.path)
        self.server.bodies.append(body)
        if self.path == "/stall-chat":
            time.sleep(30)
            return
        if self.path == "/fail-503":
            self._send(b"busy", status=503, content_type="text/plain",
                       headers={"Retry-After": "10"})
            return
        if self.path == "/empty":
            self._send(json.dumps({
                "choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}).encode())
            return
        if self.path == "/malformed":
            self._send(b"not json at all", content_type="text/plain")
            return
        if self.path == "/missing-model":
            self._send(b'{"error": "model not found"}', status=404)
            return
        if self.path == "/native-chat":
            self._send(json.dumps({
                "message": {"role": "assistant", "content": '{"flagged": 1}'},
                "done_reason": "stop",
                "prompt_eval_count": 11,
                "eval_count": 5,
            }).encode())
            return
        self._send(json.dumps({
            "choices": [{"message": {"content": '{"flagged": 1}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        }).encode())


class LoopbackCase(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.server.paths = []
        self.server.bodies = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def run_and_cancel(self, call, delay=0.3, timeout=5.0):
        """Run `call(token)` on a thread, cancel after `delay`, report latency."""
        token = hbnet.CancelToken()
        result = {}

        def worker():
            try:
                result["value"] = call(token)
            except BaseException as exc:                     # noqa: BLE001 - asserted below
                result["error"] = exc

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        time.sleep(delay)
        started = time.monotonic()
        token.cancel("test stop")
        thread.join(timeout)
        return token, result, thread, time.monotonic() - started


class CancelTokenTest(unittest.TestCase):
    def test_sleep_is_interrupted_and_callbacks_run_once(self):
        token = hbnet.CancelToken()
        called = []
        token.add_callback(lambda: called.append(1))
        started = time.monotonic()
        threading.Timer(0.1, token.cancel).start()
        self.assertTrue(token.sleep(10))
        self.assertLess(time.monotonic() - started, 1.0)
        token.cancel("again")
        self.assertEqual(called, [1])
        with self.assertRaises(hbnet.Cancelled):
            token.check()

    def test_an_event_can_drive_the_token(self):
        event = threading.Event()
        token = hbnet.ensure_cancel(event)
        event.set()
        self.assertTrue(token.is_set())
        self.assertTrue(token.cancelled)


class HttpCancellationTest(LoopbackCase):
    def test_a_stalled_header_read_is_cancelled_quickly(self):
        def call(token):
            with hbnet.open_url(self.base + "/stall", hbnet.PURPOSE_FEED,
                                timeout=60, cancel=token) as response:
                return hbnet.read_capped(response, 1000, cancel=token)

        _token, result, thread, latency = self.run_and_cancel(call)
        self.assertFalse(thread.is_alive(), "the worker outlived cancellation")
        self.assertIsInstance(result.get("error"), hbnet.Cancelled)
        self.assertLess(latency, 2.0)

    def test_a_stalled_body_read_is_cancelled_quickly(self):
        def call(token):
            with hbnet.open_url(self.base + "/slowbody", hbnet.PURPOSE_FEED,
                                timeout=60, cancel=token) as response:
                return hbnet.read_capped(response, 10000, cancel=token)

        _token, result, thread, latency = self.run_and_cancel(call, delay=0.6)
        self.assertFalse(thread.is_alive())
        self.assertIsInstance(result.get("error"), hbnet.Cancelled)
        self.assertLess(latency, 2.0)

    def test_fetch_feed_and_fetch_article_cancel_through_the_engine(self):
        # A linked article is untrusted, so the engine refuses loopback article URLs by
        # policy. The fixture is loopback only because it is a test server; widening the
        # purpose here keeps the cancellation path under test without weakening hbnet.
        original_open = hbnet.open_url

        def article_open(url, purpose, **kwargs):
            return original_open(url, hbnet.PURPOSE_FEED, **kwargs)

        calls = [
            ("feed", lambda token: hbnscan.fetch_feed(self.base + "/stall", cancel=token)),
            ("article", lambda token: hbnscan.fetch_article(self.base + "/stall", cancel=token)),
        ]
        for name, call in calls:
            with self.subTest(name=name):
                patches = []
                if name == "article":
                    patches.append(mock.patch.object(hbnscan.hbnet, "open_url",
                                                     side_effect=article_open))
                for patch in patches:
                    patch.start()
                try:
                    _token, result, thread, latency = self.run_and_cancel(call)
                finally:
                    for patch in patches:
                        patch.stop()
                self.assertFalse(thread.is_alive())
                self.assertIsInstance(result.get("error"), hbnet.Cancelled)
                self.assertLess(latency, 2.0)


class InferenceCancellationTest(LoopbackCase):
    def test_cancel_during_inference_returns_at_once(self):
        def call(token):
            return hbnscan._call_deepseek("system", "user", 16,
                                          endpoint=self.base + "/stall-chat", cancel=token)

        _token, result, thread, latency = self.run_and_cancel(call)
        self.assertFalse(thread.is_alive())
        self.assertIsInstance(result.get("error"), hbnet.Cancelled)
        self.assertLess(latency, 2.0)

    def test_cancel_during_backoff_between_retries(self):
        def call(token):
            return hbnscan._call_deepseek("system", "user", 16,
                                          endpoint=self.base + "/fail-503", cancel=token)

        _token, result, thread, latency = self.run_and_cancel(call)
        self.assertFalse(thread.is_alive())
        self.assertIsInstance(result.get("error"), hbnet.Cancelled)
        self.assertLess(latency, 2.0)
        self.assertLess(len(self.server.paths), 3, "a retry started after cancellation")

    def test_a_connection_test_is_cancellable_and_releases_the_gate(self):
        lines = []
        token = hbnet.CancelToken()
        threading.Timer(0.5, lambda: token.cancel("test stop")).start()
        started = time.monotonic()
        code = hbnscan.check_api(lines.append, api_key="",
                                 base_url=self.base + "/stall-chat", model="test-model",
                                 cancel=token)
        self.assertEqual(code, 1)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertTrue(any("[CANCELLED]" in line for line in lines), lines)
        self.assertEqual(hbnscan.ai_owner(), "", "the inference gate leaked")

    def test_total_deadline_bounds_retries(self):
        with mock.patch.object(hbnscan, "AI_TOTAL_TIMEOUT_LOCAL", 1.0), \
             mock.patch.object(hbnscan, "AI_MAX_ATTEMPTS", 5), \
             mock.patch.object(hbnscan, "_retry_delay", return_value=0.4):
            started = time.monotonic()
            with self.assertRaises(TimeoutError):
                hbnscan._call_deepseek("system", "user", 16,
                                       endpoint=self.base + "/fail-503")
            self.assertLess(time.monotonic() - started, 2.5)


class LocalPayloadTest(LoopbackCase):
    def test_ollama_native_endpoint_is_derived_only_for_loopback_11434(self):
        self.assertEqual(
            hbnscan._ollama_native_endpoint("http://127.0.0.1:11434/v1/chat/completions"),
            "http://127.0.0.1:11434/api/chat")
        self.assertEqual(
            hbnscan._ollama_native_endpoint("http://localhost:11434/api/chat"),
            "http://localhost:11434/api/chat")
        self.assertEqual(hbnscan._ollama_native_endpoint(
            "https://api.openai.com/v1/chat/completions"), "")

    def test_native_payload_disables_reasoning_and_uses_json_format(self):
        payload = json.loads(hbnscan._chat_payload(
            "system", "user", 64, 0.2, True, model="qwen3.5:9b", native=True))
        self.assertFalse(payload["think"])
        self.assertEqual(payload["format"], "json")
        self.assertEqual(payload["options"]["num_predict"], 64)
        self.assertFalse(payload["stream"])

    def test_local_model_discovery_dedupes_and_never_fails_the_dialog(self):
        with mock.patch.object(hbnscan, "_ollama_root", return_value=self.base):
            self.assertEqual(hbnscan.list_local_models(),
                             ["qwen3.5:9b", "hb-coder:7b"])
        with mock.patch.object(hbnscan, "_ollama_root", return_value=""), \
             mock.patch.object(hbnscan, "_ollama_native_endpoint", return_value=""):
            self.assertEqual(hbnscan.list_local_models(), [])

    def test_native_response_and_usage_are_read(self):
        with mock.patch.object(hbnscan, "_ollama_native_endpoint",
                               return_value=self.base + "/native-chat"):
            hbnscan.reset_usage()
            verdict = hbnscan._call_deepseek(
                "system", "user", 16,
                endpoint="http://localhost:11434/v1/chat/completions")
        self.assertEqual(verdict["flagged"], 1)
        self.assertEqual(hbnscan.USAGE["prompt_tokens"], 11)
        self.assertEqual(hbnscan.USAGE["completion_tokens"], 5)


class FailureModeTest(LoopbackCase):
    def test_a_missing_model_fails_once_without_retrying(self):
        started = time.monotonic()
        with self.assertRaises(urllib.error.HTTPError) as caught:
            hbnscan._call_deepseek("system", "user", 16,
                                   endpoint=self.base + "/missing-model")
        self.assertEqual(caught.exception.code, 404)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(len(self.server.paths), 1)

    def test_an_unavailable_server_is_retried_then_fails(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        with mock.patch.object(hbnscan, "AI_MAX_ATTEMPTS", 2), \
             mock.patch.object(hbnscan, "_retry_delay", return_value=0.01):
            started = time.monotonic()
            with self.assertRaises((urllib.error.URLError, ConnectionError, TimeoutError)):
                hbnscan._call_deepseek("system", "user", 16,
                                       endpoint=f"http://127.0.0.1:{port}/v1/chat")
        self.assertLess(time.monotonic() - started, 2.0)

    def test_an_empty_answer_is_a_failure_not_an_empty_verdict(self):
        with self.assertRaises(ValueError):
            hbnscan._call_deepseek("system", "user", 16,
                                   endpoint=self.base + "/empty")

    def test_malformed_output_falls_back_to_the_heuristic(self):
        lines = []
        item = {"title": "FTC sues ISP over unreturned equipment fees",
                "link": "https://e.test/a",
                "description": "Regulator alleges the carrier billed customers."}
        with mock.patch.object(hbnscan, "LLM_BASE_URL", self.base + "/malformed"), \
             mock.patch.object(hbnscan, "LLM_API_KEY", ""):
            verdict = hbnscan.analyze_item(item, "test", lines.append)
        self.assertTrue(verdict.get("_ai_failed"))
        self.assertTrue(any("AI triage failed" in line for line in lines), lines)
        self.assertIn("flagged", verdict)


class BudgetTest(unittest.TestCase):
    def test_deep_reads_are_counted_when_attempted_not_when_successful(self):
        budget = hbnscan._ScanBudget(0, 2, ai_enabled=False)
        calls = []

        def deep(item, verdict, log_callback, **_kwargs):
            calls.append(item["title"])
            return verdict

        item = {"title": "Acme fined", "link": "https://e.test/a", "description": "d"}
        with mock.patch.object(hbnscan, "deepseek_configured", return_value=False), \
             mock.patch.object(hbnscan, "heuristic_verdict",
                               return_value=hbnscan._empty_verdict(flagged=1)), \
             mock.patch.object(hbnscan, "deep_read_item", side_effect=deep), \
             mock.patch.object(hbnscan, "_apply_watchlist", side_effect=lambda v, _i: v):
            for index in range(5):
                budget.assess(dict(item, title=f"Acme fined {index}"), "feed",
                              lambda _line: None)
        self.assertEqual(len(calls), 2)
        self.assertEqual(budget.deep_attempts, 2)
        self.assertEqual(budget.deep_used, 0)

    def test_consecutive_failures_open_the_circuit(self):
        budget = hbnscan._ScanBudget(10, 3, ai_enabled=True)
        attempts = []

        def failing(item, feed_url, log_callback, **_kwargs):
            attempts.append(item["title"])
            verdict = hbnscan._empty_verdict(flagged=0)
            verdict["_ai_failed"] = True
            return verdict

        item = {"title": "Acme fined", "link": "https://e.test/a", "description": "d"}
        with mock.patch.object(hbnscan, "deepseek_configured", return_value=True), \
             mock.patch.object(hbnscan, "analyze_item", side_effect=failing):
            for index in range(6):
                budget.assess(dict(item, title=f"Acme fined {index}"), "feed",
                              lambda _line: None)
        self.assertEqual(len(attempts), hbnscan.AI_FAILURE_LIMIT)
        self.assertTrue(budget.circuit_open)


class PerformanceProfileTest(unittest.TestCase):
    def test_named_profiles_rewrite_the_same_env_keys_without_a_restart(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env_path = Path(directory.name) / ".env"
        env_path.write_text("WATCHDOG_MAX_TRIAGE=10\nWATCHDOG_MAX_DEEP_READS=3\n",
                            encoding="utf-8")
        with mock.patch.object(hbnscan, "ENV_PATH", env_path):
            self.addCleanup(hbnscan.reload_env_limits)
            hbnscan.apply_performance_profile("Thorough (40/8)")
            self.assertEqual(hbnscan.TRIAGE_BUDGET, 40)
            self.assertEqual(hbnscan.DEEP_READ_BUDGET, 8)
            self.assertEqual(hbnscan.performance_profile(), "Thorough (40/8)")
            hbnscan.apply_performance_profile("Offline (0/0)")
            self.assertEqual(hbnscan.TRIAGE_BUDGET, 0)
            self.assertEqual(hbnscan.DEEP_READ_BUDGET, 0)
            self.assertFalse(hbnscan.BRIEFING_ENABLED)
            written = env_path.read_text(encoding="utf-8")
        self.assertIn("WATCHDOG_MAX_TRIAGE=0", written)
        self.assertIn("WATCHDOG_BRIEFING=0", written)


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db_path = Path(self.directory.name) / "state.db"
        patch = mock.patch.object(hbnscan, "DB_PATH", self.db_path)
        patch.start()
        self.addCleanup(patch.stop)

    def settings(self):
        return dict(hbnscan.DEFAULT_SETTINGS, retention_days=90, max_new_per_feed=25)

    def test_cancelled_scan_keeps_committed_items_and_records_the_state(self):
        token = hbnet.CancelToken()
        items = [
            {"title": "First signal", "link": "https://e.test/1",
             "description": "Regulator acted.", "published": ""},
            {"title": "Second signal", "link": "https://e.test/2",
             "description": "Regulator acted again.", "published": ""},
            {"title": "Third signal", "link": "https://e.test/3",
             "description": "Regulator acted a third time.", "published": ""},
        ]

        def analyze(item, *_args, **_kwargs):
            if item["title"] == "Second signal":
                token.cancel("stopped by test")
                raise hbnet.Cancelled("stopped by test")
            return hbnscan._empty_verdict(flagged=1)

        lines = []
        with mock.patch.object(hbnscan, "_prepare_scan",
                               return_value=(["https://feed.test/rss"], self.settings(),
                                             None, None)), \
             mock.patch.object(hbnscan, "fetch_feed",
                               return_value=(items, "e", "l")), \
             mock.patch.object(hbnscan, "analyze_item", side_effect=analyze), \
             mock.patch.object(hbnscan, "deep_read_item",
                               side_effect=lambda _i, v, *_a, **_k: v), \
             mock.patch.object(hbnscan, "deepseek_configured", return_value=True), \
             mock.patch.object(hbnscan, "TRIAGE_BUDGET", 10), \
             mock.patch.object(hbnscan, "DEEP_READ_BUDGET", 3), \
             mock.patch.object(hbnscan, "DEEP_READ_ENABLED", True), \
             mock.patch.object(hbnscan, "send_notifications", lambda *_a, **_k: None):
            progress = hbnscan.ScanProgress()
            hbnscan._run_scan(lines.append, token, progress)

        conn = hbnscan.connect()
        self.addCleanup(conn.close)
        titles = [row[0] for row in conn.execute("SELECT title FROM seen_items ORDER BY title")]
        self.assertEqual(titles, ["First signal"],
                         "an item finished before the stop must stay, the interrupted one not")
        run = conn.execute("SELECT cancelled, new_items FROM scan_runs").fetchone()
        self.assertEqual(tuple(run), (1, 1))
        states = [line.split("|")[0].split()[1] for line in lines if line.startswith("[STATE]")]
        self.assertIn(hbnscan.SCAN_CANCELLING, states)
        self.assertEqual(states[-1], hbnscan.SCAN_CANCELLED)
        self.assertEqual(progress.snapshot()["state"], hbnscan.SCAN_CANCELLED)

    def test_completed_scan_reports_every_stage(self):
        settings = self.settings()
        lines = []
        with mock.patch.object(hbnscan, "_prepare_scan",
                               return_value=([], settings, None, None)), \
             mock.patch.object(hbnscan, "build_briefing", return_value=None), \
             mock.patch.object(hbnscan, "write_report", lambda *_a, **_k: None), \
             mock.patch.object(hbnscan, "send_notifications", lambda *_a, **_k: None):
            progress = hbnscan.ScanProgress()
            hbnscan._run_scan(lines.append, None, progress)
        states = [line.split("|")[0].split()[1] for line in lines if line.startswith("[STATE]")]
        self.assertEqual(states[0], hbnscan.SCAN_STARTING)
        self.assertIn(hbnscan.SCAN_GENERATING_BRIEFING, states)
        self.assertEqual(states[-1], hbnscan.SCAN_COMPLETED)
        self.assertEqual(progress.snapshot()["state"], hbnscan.SCAN_COMPLETED)


class ExclusivityTest(unittest.TestCase):
    def test_a_connection_test_is_refused_while_a_scan_owns_inference(self):
        lines = []
        with hbnscan.ai_exclusive("scan"):
            self.assertEqual(hbnscan.ai_owner(), "scan")
            self.assertEqual(hbnscan.check_api(lines.append), 1)
        self.assertTrue(any("[BUSY]" in line for line in lines), lines)
        self.assertEqual(hbnscan.ai_owner(), "")

    def test_a_scan_is_refused_while_a_connection_test_owns_inference(self):
        lines = []
        with hbnscan.ai_exclusive("connection test"), \
             mock.patch.object(hbnscan, "ensure_data_files", lambda *_a, **_k: None):
            self.assertEqual(hbnscan.run_scan(lines.append), (0, 0))
        self.assertTrue(any("[BUSY]" in line for line in lines), lines)


class SocketHygieneTest(unittest.TestCase):
    def test_the_token_drops_sockets_when_the_response_closes(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        token = hbnet.CancelToken()

        client = socket.create_connection(server.getsockname())
        token.register_socket(client)
        self.assertEqual(len(token._sockets), 1)
        token.discard_socket(client)
        self.assertEqual(len(token._sockets), 0)
        client.close()


if __name__ == "__main__":
    unittest.main()
