"""Benchmark runner with safe defaults and explicit measurement labels."""

from __future__ import annotations

import json
import ipaddress
import math
import statistics
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class BenchmarkSafetyError(ValueError):
    """Raised when a target would violate the benchmark's safe defaults."""


BENCHMARK_PROTOCOL = "synthetic-paper-v1"


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_OPENER = build_opener(ProxyHandler({}), _RejectRedirects)


def percentile(values: list[float], percent: float) -> float:
    if not values:
        raise ValueError("values must not be empty")
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    ordered = sorted(values)
    rank = max(1, math.ceil((percent / 100) * len(ordered)))
    return ordered[rank - 1]


def _assert_target_safe(target_url: str) -> None:
    parsed = urlparse(target_url)
    if parsed.scheme != "http" or not parsed.hostname:
        raise BenchmarkSafetyError("target must be an absolute loopback HTTP URL")
    if parsed.username or parsed.password:
        raise BenchmarkSafetyError("credentials in target URLs are not allowed")
    if parsed.query or parsed.fragment:
        raise BenchmarkSafetyError("query strings and fragments are not allowed in target URLs")
    if parsed.path != "/simulate" or parsed.params:
        raise BenchmarkSafetyError("target path must be exactly /simulate")
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError as exc:
        raise BenchmarkSafetyError("target hostname must be a numeric loopback address") from exc
    if not address.is_loopback:
        raise BenchmarkSafetyError("remote targets are not supported; use a numeric loopback address")


def _read_json_response(response: Any) -> dict[str, Any]:
    content_type = response.headers.get_content_type()
    if content_type != "application/json":
        raise BenchmarkSafetyError("synthetic endpoint must return application/json")
    payload = response.read(1_048_577)
    if len(payload) > 1_048_576:
        raise BenchmarkSafetyError("synthetic endpoint response exceeded 1 MiB")
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BenchmarkSafetyError("synthetic endpoint returned invalid JSON") from exc
    if not isinstance(value, dict):
        raise BenchmarkSafetyError("synthetic endpoint response must be an object")
    return value


def _preflight(target_url: str, timeout_seconds: float) -> None:
    parsed = urlparse(target_url)
    health_url = parsed._replace(path="/health", params="", query="", fragment="").geturl()
    request = Request(
        health_url,
        method="GET",
        headers={"User-Agent": "pipsync-latency-bench/0.1 synthetic-only"},
    )
    try:
        with _OPENER.open(request, timeout=timeout_seconds) as response:
            marker = response.headers.get("X-PipSync-Benchmark")
            body = _read_json_response(response)
    except HTTPError as exc:
        exc.close()
        raise BenchmarkSafetyError(f"synthetic benchmark preflight failed: {exc}") from exc
    except (URLError, TimeoutError) as exc:
        raise BenchmarkSafetyError(f"synthetic benchmark preflight failed: {exc}") from exc
    if marker != BENCHMARK_PROTOCOL:
        raise BenchmarkSafetyError("target is not the bundled synthetic benchmark server")
    if body.get("mode") != "synthetic-paper" or body.get("benchmarkProtocol") != BENCHMARK_PROTOCOL:
        raise BenchmarkSafetyError("target did not pass the synthetic benchmark preflight")


def _stage_durations_ms(stages: dict[str, int]) -> dict[str, float]:
    ordered = ("received", "parsed", "riskChecked", "routed", "simulatorAck")
    if any(
        not isinstance(stages.get(name), int) or isinstance(stages.get(name), bool)
        for name in ordered
    ):
        raise ValueError("response is missing integer synthetic stage timestamps")
    if any(stages[right] < stages[left] for left, right in zip(ordered, ordered[1:])):
        raise ValueError("synthetic stage timestamps are not monotonic")
    return {
        "parse": (stages["parsed"] - stages["received"]) / 1_000_000,
        "risk": (stages["riskChecked"] - stages["parsed"]) / 1_000_000,
        "route": (stages["routed"] - stages["riskChecked"]) / 1_000_000,
        "simulatorAck": (stages["simulatorAck"] - stages["routed"]) / 1_000_000,
        "serverSyntheticTotal": (stages["simulatorAck"] - stages["received"]) / 1_000_000,
    }


def _summarize(values: list[float]) -> dict[str, float]:
    return {
        "min": min(values),
        "median": statistics.median(values),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
        "max": max(values),
        "mean": statistics.fmean(values),
    }


def run_benchmark(
    target_url: str,
    *,
    samples: int = 100,
    warmup: int = 5,
    timeout_seconds: float = 5,
) -> dict[str, Any]:
    _assert_target_safe(target_url)
    if samples < 1 or samples > 10_000:
        raise ValueError("samples must be between 1 and 10000")
    if warmup < 0 or warmup > 1_000:
        raise ValueError("warmup must be between 0 and 1000")
    if not 0 < timeout_seconds <= 60:
        raise ValueError("timeout_seconds must be between 0 and 60")
    _preflight(target_url, timeout_seconds)

    client_values: list[float] = []
    stage_values: dict[str, list[float]] = {}
    payload = json.dumps(
        {
            "synthetic": True,
            "benchmarkProtocol": BENCHMARK_PROTOCOL,
            "sample": "latency-only",
        }
    ).encode()

    total_runs = samples + warmup
    for index in range(total_runs):
        request = Request(
            target_url,
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "User-Agent": "pipsync-latency-bench/0.1 synthetic-only",
                "X-PipSync-Benchmark": BENCHMARK_PROTOCOL,
            },
        )
        started = time.perf_counter_ns()
        try:
            with _OPENER.open(request, timeout=timeout_seconds) as response:
                if response.headers.get("X-PipSync-Benchmark") != BENCHMARK_PROTOCOL:
                    raise BenchmarkSafetyError("target lost its synthetic benchmark marker")
                body = _read_json_response(response)
        except HTTPError as exc:
            exc.close()
            raise RuntimeError(f"benchmark request failed: {exc}") from exc
        except (URLError, TimeoutError) as exc:
            raise RuntimeError(f"benchmark request failed: {exc}") from exc
        ended = time.perf_counter_ns()
        if (
            body.get("mode") != "synthetic-paper"
            or body.get("benchmarkProtocol") != BENCHMARK_PROTOCOL
        ):
            raise BenchmarkSafetyError("target did not affirm synthetic-paper mode")
        durations = _stage_durations_ms(body.get("stagesNs", {}))
        if index < warmup:
            continue
        client_values.append((ended - started) / 1_000_000)
        for name, value in durations.items():
            stage_values.setdefault(name, []).append(value)

    return {
        "schemaVersion": 1,
        "measurement": "synthetic paper pipeline; not live broker execution",
        "target": target_url,
        "samples": samples,
        "warmup": warmup,
        "clientRoundTripMs": _summarize(client_values),
        "serverStagesMs": {name: _summarize(values) for name, values in stage_values.items()},
    }
