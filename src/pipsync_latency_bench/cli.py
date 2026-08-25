"""Command-line interface for the synthetic latency benchmark."""

from __future__ import annotations

import argparse
import json

from .mock_server import create_server
from .runner import BenchmarkSafetyError, run_benchmark


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="run the loopback-only synthetic server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8787)

    run = commands.add_parser("run", help="measure a synthetic-paper endpoint")
    run.add_argument("--target", default="http://127.0.0.1:8787/simulate")
    run.add_argument("--samples", type=int, default=100)
    run.add_argument("--warmup", type=int, default=5)
    run.add_argument("--timeout", type=float, default=5)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "serve":
        try:
            server = create_server(args.host, args.port)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 2
        display_host = f"[{args.host}]" if ":" in args.host else args.host
        print(f"synthetic-paper server: http://{display_host}:{server.server_port}/simulate")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return 0

    try:
        report = run_benchmark(
            args.target,
            samples=args.samples,
            warmup=args.warmup,
            timeout_seconds=args.timeout,
        )
    except (BenchmarkSafetyError, RuntimeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
