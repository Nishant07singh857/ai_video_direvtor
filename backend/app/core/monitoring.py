"""In-process Metrics Collector & Prometheus text exporter (Phase 38)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Any, Dict, List


class MetricsCollector:
    """Thread-safe counters, status histograms, and latency tracking."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = time.time()
        self.request_total = 0
        self.error_total = 0
        self.render_jobs = 0
        self.upload_times: List[float] = []
        self.by_status: Dict[int, int] = defaultdict(int)
        self.by_route: Dict[str, int] = defaultdict(int)
        self.latencies_ms: List[float] = []

    def record_request(
        self, method: str, path: str, status_code: int, duration_ms: float
    ) -> None:
        key = f"{method.upper()} {path}"
        with self._lock:
            self.request_total += 1
            if status_code >= 500:
                self.error_total += 1
            self.by_status[status_code] += 1
            self.by_route[key] += 1
            self.latencies_ms.append(float(duration_ms))
            if len(self.latencies_ms) > 2000:
                self.latencies_ms = self.latencies_ms[-1000:]

    def track_upload_time(self, duration: float) -> None:
        with self._lock:
            self.upload_times.append(float(duration))
            if len(self.upload_times) > 1000:
                self.upload_times = self.upload_times[-500:]

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            lats = sorted(self.latencies_ms)
            count = len(lats)
            avg_ms = round(sum(lats) / count, 2) if count else 0.0
            p95_ms = round(lats[min(count - 1, int(count * 0.95))], 2) if count else 0.0
            top_routes = sorted(self.by_route.items(), key=lambda x: -x[1])[:15]
            return {
                "uptime_seconds": round(time.time() - self.started_at, 1),
                "requests_total": self.request_total,
                "errors_5xx_total": self.error_total,
                "latency_ms": {"avg": avg_ms, "p95": p95_ms, "samples": count},
                "status_counts": {str(k): v for k, v in sorted(self.by_status.items())},
                "top_routes": [{"route": r, "count": c} for r, c in top_routes],
            }

    def prometheus_text(self) -> str:
        snap = self.snapshot()
        lines = [
            "# HELP api_requests_total Total HTTP requests processed",
            "# TYPE api_requests_total counter",
            f"api_requests_total {snap['requests_total']}",
            "# HELP api_errors_5xx_total Total 5xx server errors",
            "# TYPE api_errors_5xx_total counter",
            f"api_errors_5xx_total {snap['errors_5xx_total']}",
            "# HELP api_request_latency_avg_ms Average HTTP latency in milliseconds",
            "# TYPE api_request_latency_avg_ms gauge",
            f"api_request_latency_avg_ms {snap['latency_ms']['avg']}",
            "# HELP api_request_latency_p95_ms 95th percentile HTTP latency in milliseconds",
            "# TYPE api_request_latency_p95_ms gauge",
            f"api_request_latency_p95_ms {snap['latency_ms']['p95']}",
        ]
        for code, cnt in snap["status_counts"].items():
            lines.append(f'api_requests_by_status_total{{status="{code}"}} {cnt}')
        return "\n".join(lines) + "\n"


metrics = MetricsCollector()
MetricsMock = MetricsCollector


def track_upload_time(duration: float) -> None:
    metrics.track_upload_time(duration)
