from __future__ import annotations

import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pipsync_latency_bench.mock_server import create_server
from pipsync_latency_bench.runner import BenchmarkSafetyError, percentile, run_benchmark


class LatencyBenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = create_server(port=0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/simulate"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def test_local_synthetic_benchmark_is_labelled_precisely(self) -> None:
        report = run_benchmark(self.url, samples=6, warmup=1)
        self.assertEqual(report["samples"], 6)
        self.assertIn("not live broker execution", report["measurement"])
        self.assertGreaterEqual(report["clientRoundTripMs"]["p95"], 0)
        self.assertIn("serverSyntheticTotal", report["serverStagesMs"])

    def test_remote_targets_are_blocked_by_default(self) -> None:
        with self.assertRaisesRegex(BenchmarkSafetyError, "remote targets are not supported"):
            run_benchmark("http://192.0.2.1/simulate", samples=1)

    def test_credentials_in_url_are_always_rejected(self) -> None:
        with self.assertRaisesRegex(BenchmarkSafetyError, "credentials"):
            run_benchmark("http://user:secret@127.0.0.1/simulate", samples=1)

    def test_query_fragment_and_non_simulate_paths_are_rejected_before_io(self) -> None:
        for target in (
            f"{self.url}?token=SENSITIVE_TEST_TOKEN",
            f"{self.url}#fragment",
            f"http://127.0.0.1:{self.server.server_port}/orders",
        ):
            with self.subTest(target=target), self.assertRaises(BenchmarkSafetyError):
                run_benchmark(target, samples=1)

    def test_hostname_aliases_are_rejected_to_avoid_dns_resolution(self) -> None:
        with self.assertRaisesRegex(BenchmarkSafetyError, "numeric loopback"):
            run_benchmark("http://localhost:8787/simulate", samples=1)

    def test_preflight_redirect_is_not_followed_and_no_post_is_sent(self) -> None:
        class RedirectHandler(BaseHTTPRequestHandler):
            post_count = 0

            def do_GET(self) -> None:  # noqa: N802
                self.send_response(302)
                self.send_header("Location", "/health-confirmed")
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                type(self).post_count += 1
                self.send_response(204)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            target = f"http://127.0.0.1:{server.server_port}/simulate"
            with self.assertRaisesRegex(BenchmarkSafetyError, "preflight failed"):
                run_benchmark(target, samples=1)
            self.assertEqual(RedirectHandler.post_count, 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_percentile_uses_nearest_rank(self) -> None:
        self.assertEqual(percentile([1, 2, 3, 4], 95), 4)
        self.assertEqual(percentile([1, 2, 3, 4], 50), 2)


if __name__ == "__main__":
    unittest.main()
