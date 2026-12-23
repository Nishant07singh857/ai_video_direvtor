"""In-process metrics collector & Prometheus text exporter.

Labels use the matched *route template* (e.g. ``/api/v1/projects/{project_id}``)
never the raw path, so per-id URLs cannot explode label cardinality.  When no
route matched (404s), id-like path segments are collapsed to ``{id}``.

Exported series (see :meth:`MetricsCollector.prometheus_text`):
``http_requests_total{method,route,status}`` counter,
``http_errors_total{method,route,status}`` counter (5xx only),
``http_request_duration_seconds{method,route}`` histogram,
``job_queue_depth{status}`` gauge + ``job_queue_depth_available`` gauge,
plus the legacy ``api_*`` aggregate series kept for existing dashboards.
"""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

# Histogram bucket upper bounds in seconds (Prometheus convention, +Inf implicit).
HISTOGRAM_BUCKETS: Tuple[float, ...] = (
    0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0,
)

_ID_SEGMENT_RE = re.compile(
    r"^(?:[0-9]+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}|[0-9a-fA-F]{16,})$"
)


def normalize_route(path: str) -> str:
    """Collapse id-like segments so unmatched paths stay low-cardinality."""
    parts = ["{id}" if _ID_SEGMENT_RE.match(seg) else seg for seg in path.split("/")]
    return "/".join(parts) or "/"


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class MetricsCollector:
    """Thread-safe request counters, error counters and latency histograms."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._init_state()

    def _init_state(self) -> None:
        self.started_at = time.time()
        self.request_total = 0
        self.error_total = 0
        self.render_jobs = 0
        self.upload_times: List[float] = []
        self.by_status: Dict[int, int] = defaultdict(int)
        self.by_route: Dict[str, int] = defaultdict(int)
        self.latencies_ms: List[float] = []
        # (method, route, status) -> count ; (method, route) -> histogram state
        self._requests: Dict[Tuple[str, str, int], int] = defaultdict(int)
        self._errors: Dict[Tuple[str, str, int], int] = defaultdict(int)
        self._hist_buckets: Dict[Tuple[str, str], List[int]] = {}
        self._hist_sum_s: Dict[Tuple[str, str], float] = defaultdict(float)
        self._hist_count: Dict[Tuple[str, str], int] = defaultdict(int)
        # Job queue depth gauge; None = unknown (DB unreachable), never faked as 0.
        self._queue_depth: Optional[Dict[str, int]] = None
        # Backpressure signals: saturation + rate-limit shedding.
        self._in_flight = 0
        self.rate_limited_total = 0

    def reset(self) -> None:
        """Clear all series (tests / process re-init)."""
        with self._lock:
            self._init_state()

    def record_request(
        self, method: str, path: str, status_code: int, duration_ms: float,
        route: Optional[str] = None,
    ) -> None:
        method = method.upper()
        route_label = route or normalize_route(path)
        duration_s = max(float(duration_ms), 0.0) / 1000.0
        with self._lock:
            self.request_total += 1
            if status_code >= 500:
                self.error_total += 1
                self._errors[(method, route_label, status_code)] += 1
            self.by_status[status_code] += 1
            self.by_route[f"{method} {route_label}"] += 1
            self._requests[(method, route_label, status_code)] += 1
            key = (method, route_label)
            buckets = self._hist_buckets.setdefault(
                key, [0] * (len(HISTOGRAM_BUCKETS) + 1))
            for i, bound in enumerate(HISTOGRAM_BUCKETS):
                if duration_s <= bound:
                    buckets[i] += 1
            buckets[-1] += 1  # +Inf
            self._hist_sum_s[key] += duration_s
            self._hist_count[key] += 1
            self.latencies_ms.append(float(duration_ms))
            if len(self.latencies_ms) > 2000:
                self.latencies_ms = self.latencies_ms[-1000:]

    def inc_in_flight(self) -> None:
        with self._lock:
            self._in_flight += 1

    def dec_in_flight(self) -> None:
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)

    def record_rate_limited(self) -> None:
        with self._lock:
            self.rate_limited_total += 1

    def set_queue_depth(self, depth: Optional[Dict[str, int]]) -> None:
        """Publish job-queue depth by status; ``None`` marks it unavailable."""
        with self._lock:
            self._queue_depth = dict(depth) if depth is not None else None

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
                "queue_depth": dict(self._queue_depth) if self._queue_depth is not None else None,
                "in_flight": self._in_flight,
                "rate_limited_total": self.rate_limited_total,
            }

    def prometheus_text(self) -> str:
        with self._lock:
            requests = dict(self._requests)
            errors = dict(self._errors)
            hist_buckets = {k: list(v) for k, v in self._hist_buckets.items()}
            hist_sum = dict(self._hist_sum_s)
            hist_count = dict(self._hist_count)
            queue_depth = dict(self._queue_depth) if self._queue_depth is not None else None
            in_flight, rate_limited = self._in_flight, self.rate_limited_total
            total, err_total = self.request_total, self.error_total
            by_status = dict(self.by_status)
            uptime = time.time() - self.started_at
        snap = self.snapshot()

        lines = [
            "# HELP http_requests_total HTTP requests by method, route template and status",
            "# TYPE http_requests_total counter",
        ]
        for (method, route, status), cnt in sorted(requests.items()):
            lines.append(
                f'http_requests_total{{method="{method}",'
                f'route="{_escape_label(route)}",status="{status}"}} {cnt}'
            )
        lines += [
            "# HELP http_errors_total HTTP 5xx responses by method, route template and status",
            "# TYPE http_errors_total counter",
        ]
        for (method, route, status), cnt in sorted(errors.items()):
            lines.append(
                f'http_errors_total{{method="{method}",'
                f'route="{_escape_label(route)}",status="{status}"}} {cnt}'
            )
        lines += [
            "# HELP http_request_duration_seconds HTTP request latency histogram",
            "# TYPE http_request_duration_seconds histogram",
        ]
        for (method, route), buckets in sorted(hist_buckets.items()):
            labels = f'method="{method}",route="{_escape_label(route)}"'
            for bound, cnt in zip(HISTOGRAM_BUCKETS, buckets):
                lines.append(
                    f'http_request_duration_seconds_bucket{{{labels},le="{bound}"}} {cnt}')
            lines.append(
                f'http_request_duration_seconds_bucket{{{labels},le="+Inf"}} {buckets[-1]}')
            lines.append(
                f"http_request_duration_seconds_sum{{{labels}}} {hist_sum[(method, route)]:.6f}")
            lines.append(
                f"http_request_duration_seconds_count{{{labels}}} {hist_count[(method, route)]}")
        lines += [
            "# HELP job_queue_depth Render jobs by status (queued/running)",
            "# TYPE job_queue_depth gauge",
        ]
        if queue_depth is not None:
            for job_status, cnt in sorted(queue_depth.items()):
                lines.append(f'job_queue_depth{{status="{_escape_label(job_status)}"}} {cnt}')
        lines += [
            "# HELP job_queue_depth_available 1 if queue depth was read from the DB, else 0",
            "# TYPE job_queue_depth_available gauge",
            f"job_queue_depth_available {1 if queue_depth is not None else 0}",
            "# HELP http_requests_in_flight Requests currently being handled",
            "# TYPE http_requests_in_flight gauge",
            f"http_requests_in_flight {in_flight}",
            "# HELP http_rate_limited_total Requests shed by the rate limiter (429)",
            "# TYPE http_rate_limited_total counter",
            f"http_rate_limited_total {rate_limited}",
            "# HELP process_uptime_seconds Seconds since the metrics collector started",
            "# TYPE process_uptime_seconds gauge",
            f"process_uptime_seconds {uptime:.1f}",
            # Legacy aggregate series (existing dashboards/alerts).
            "# HELP api_requests_total Total HTTP requests processed",
            "# TYPE api_requests_total counter",
            f"api_requests_total {total}",
            "# HELP api_errors_5xx_total Total 5xx server errors",
            "# TYPE api_errors_5xx_total counter",
            f"api_errors_5xx_total {err_total}",
            "# HELP api_request_latency_avg_ms Average HTTP latency in milliseconds",
            "# TYPE api_request_latency_avg_ms gauge",
            f"api_request_latency_avg_ms {snap['latency_ms']['avg']}",
            "# HELP api_request_latency_p95_ms 95th percentile HTTP latency in milliseconds",
            "# TYPE api_request_latency_p95_ms gauge",
            f"api_request_latency_p95_ms {snap['latency_ms']['p95']}",
            "# HELP api_requests_by_status_total HTTP requests by status code",
            "# TYPE api_requests_by_status_total counter",
        ]
        for code, cnt in sorted(by_status.items()):
            lines.append(f'api_requests_by_status_total{{status="{code}"}} {cnt}')
        return "\n".join(lines) + "\n"


metrics = MetricsCollector()


def track_upload_time(duration: float) -> None:
    metrics.track_upload_time(duration)
