"""Measure AG-AUD latency percentiles against a running service.

The report uses the ``X-Audit-Latency-Ms`` response header emitted by the
invoke routes, so it reflects server-side wall-clock time.

Usage:
    python3 scripts/benchmark_latency.py --url http://127.0.0.1:8000 \
        --scenario completed --requests 30
    python3 scripts/benchmark_latency.py --url http://127.0.0.1:8000 \
        --scenario failed-json --requests 30
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from urllib import error, request

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PAYLOAD = PROJECT_ROOT / "examples" / "payload.json"
INVOKE = "/webhook/ag-aud/invoke"
MOCK = "/webhook/ag-aud-mock/invoke"
SCENARIOS = {"completed", "rejected", "needs_info", "failed", "failed-json", "mock"}


def _payload_for(scenario: str) -> tuple[str, bytes]:
    if scenario == "mock":
        return f"{MOCK}?scenario=completed", b""
    if scenario == "failed-json":
        return INVOKE, b"{not-json"
    payload = json.loads(DEFAULT_PAYLOAD.read_text(encoding="utf-8"))
    if scenario == "rejected":
        payload["input"]["copy"]["caption"] = "La nueva colección ya está aquí."
    elif scenario == "needs_info":
        payload["input"]["copy"].pop("caption", None)
    elif scenario == "failed":
        payload["input"]["copy"].pop("caption", None)
    return INVOKE, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def measure(url: str, scenario: str, requests_count: int) -> dict[str, float]:
    path, body = _payload_for(scenario)
    endpoint = url.rstrip("/") + path
    samples: list[float] = []
    for _ in range(requests_count):
        started = time.perf_counter()
        req = request.Request(
            endpoint,
            data=body or None,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=30) as response:
                header = response.headers.get("X-Audit-Latency-Ms")
                response.read()
        except error.HTTPError as exc:
            header = exc.headers.get("X-Audit-Latency-Ms")
            exc.read()
        elapsed = float(header) if header is not None else (
            (time.perf_counter() - started) * 1000
        )
        samples.append(elapsed)
    return {
        "requests": float(len(samples)),
        "p50": percentile(samples, 0.50),
        "p95": percentile(samples, 0.95),
        "p99": percentile(samples, 0.99),
        "mean": statistics.fmean(samples) if samples else 0.0,
        "max": max(samples) if samples else 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Service base URL")
    parser.add_argument(
        "--scenario", default="completed", choices=sorted(SCENARIOS)
    )
    parser.add_argument("--requests", type=int, default=30)
    args = parser.parse_args(argv)

    report = measure(args.url, args.scenario, max(1, args.requests))
    print(f"scenario={args.scenario} url={args.url}")
    print(f"requests={int(report['requests'])}")
    print(f"p50={report['p50']:.1f}ms")
    print(f"p95={report['p95']:.1f}ms")
    print(f"p99={report['p99']:.1f}ms")
    print(f"mean={report['mean']:.1f}ms")
    print(f"max={report['max']:.1f}ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
