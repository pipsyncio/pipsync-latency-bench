"""Local-only synthetic pipeline used by the public benchmark."""

from __future__ import annotations

import json
import ipaddress
import socket
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .runner import BENCHMARK_PROTOCOL


def _stage() -> int:
    # A small deterministic CPU operation keeps the stage observable without
    # pretending to model a network broker or production parser.
    sum(index * index for index in range(128))
    return time.perf_counter_ns()


class SyntheticPipelineHandler(BaseHTTPRequestHandler):
    server_version = "PipSyncSyntheticLatency/0.1"

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
        if self.path != "/health":
            self.send_error(404)
            return
        self._json(
            200,
            {"mode": "synthetic-paper", "benchmarkProtocol": BENCHMARK_PROTOCOL},
        )

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
        if self.path != "/simulate":
            self.send_error(404)
            return
        if self.headers.get("X-PipSync-Benchmark") != BENCHMARK_PROTOCOL:
            self._json(412, {"error": "benchmark_marker_required"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 4_096:
                self._json(413, {"error": "synthetic_payload_size_invalid"})
                return
            payload = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError):
            self._json(400, {"error": "invalid_json"})
            return
        if (
            not isinstance(payload, dict)
            or set(payload) != {"synthetic", "benchmarkProtocol", "sample"}
            or payload.get("synthetic") is not True
            or payload.get("benchmarkProtocol") != BENCHMARK_PROTOCOL
            or payload.get("sample") != "latency-only"
        ):
            self._json(422, {"error": "synthetic_payload_required"})
            return

        received = time.perf_counter_ns()
        parsed = _stage()
        risk_checked = _stage()
        routed = _stage()
        simulator_ack = _stage()
        self._json(
            200,
            {
                "requestId": str(uuid.uuid4()),
                "mode": "synthetic-paper",
                "benchmarkProtocol": BENCHMARK_PROTOCOL,
                "ticket": f"SIM-{uuid.uuid4().hex[:12].upper()}",
                "stagesNs": {
                    "received": received,
                    "parsed": parsed,
                    "riskChecked": risk_checked,
                    "routed": routed,
                    "simulatorAck": simulator_ack,
                },
            },
        )

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _json(self, status: int, value: dict[str, Any]) -> None:
        encoded = json.dumps(value, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-PipSync-Benchmark", BENCHMARK_PROTOCOL)
        self.end_headers()
        self.wfile.write(encoded)


def create_server(host: str = "127.0.0.1", port: int = 8787) -> ThreadingHTTPServer:
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise ValueError("the bundled server requires a numeric loopback address") from exc
    if not address.is_loopback:
        raise ValueError("the bundled synthetic server only binds to loopback")
    if address.version == 6:
        class IPv6ThreadingHTTPServer(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        return IPv6ThreadingHTTPServer((host, port), SyntheticPipelineHandler)
    return ThreadingHTTPServer((host, port), SyntheticPipelineHandler)
