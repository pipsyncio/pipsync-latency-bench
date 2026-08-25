"""Synthetic and paper-safe latency benchmarking."""

from .runner import BenchmarkSafetyError, percentile, run_benchmark

__all__ = ["BenchmarkSafetyError", "percentile", "run_benchmark"]
__version__ = "0.1.0"
