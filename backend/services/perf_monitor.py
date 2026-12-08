"""
AYUSHBridge Lightweight Performance Monitor & Thread-Safe TTL Caching Service.
Tracks real API endpoint latencies, DB query durations, AI/Search response times,
and TTL cache hit/miss telemetry without external APM dependencies.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, defaultdict, deque
from typing import Any, Deque, Dict, Optional, Tuple


class TTLCache:
    """Thread-safe bounded LRU+TTL cache with explicit hit/miss counters."""

    def __init__(self, name: str, ttl_seconds: float = 15.0, max_size: int = 256):
        self.name = name
        self.ttl_seconds = ttl_seconds
        self.max_size = max_size
        self._lock = threading.Lock()
        self._data: OrderedDict[str, Tuple[float, Any]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Optional[Any]:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                self.misses += 1
                return None
            exp, value = entry
            if exp <= now:
                self._data.pop(key, None)
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return value

    def set(self, key: str, value: Any, ttl_override: Optional[float] = None) -> None:
        ttl = ttl_override if ttl_override is not None else self.ttl_seconds
        exp = time.monotonic() + ttl
        with self._lock:
            self._data[key] = (exp, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_size:
                self._data.popitem(last=False)

    def invalidate(self, prefix: Optional[str] = None) -> int:
        with self._lock:
            if not prefix:
                removed = len(self._data)
                self._data.clear()
                return removed
            keys = [k for k in self._data if k.startswith(prefix)]
            for k in keys:
                self._data.pop(k, None)
            return len(keys)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            total = self.hits + self.misses
            return {
                "name": self.name,
                "entries": len(self._data),
                "max_size": self.max_size,
                "ttl_seconds": self.ttl_seconds,
                "hits": self.hits,
                "misses": self.misses,
                "hit_rate_pct": round((self.hits / total) * 100.0, 2) if total else 0.0,
            }


class PerformanceMonitor:
    """In-process telemetry aggregator for API latency, DB/Search/AI timing, and caches."""

    def __init__(self):
        self._lock = threading.Lock()
        self.started_at = time.time()
        self._route_samples: Dict[str, Deque[float]] = defaultdict(lambda: deque(maxlen=200))
        self._route_counts: Dict[str, int] = defaultdict(int)
        self._route_errors: Dict[str, int] = defaultdict(int)
        self._recent_requests: Deque[Dict[str, Any]] = deque(maxlen=40)
        self._db_samples: Deque[float] = deque(maxlen=300)
        self._search_samples: Deque[float] = deque(maxlen=300)
        self._ai_samples: Deque[float] = deque(maxlen=200)

        self.caches: Dict[str, TTLCache] = {
            "search": TTLCache("search", ttl_seconds=30.0, max_size=256),
            "admin_dashboard": TTLCache("admin_dashboard", ttl_seconds=10.0, max_size=32),
            "user_dashboard": TTLCache("user_dashboard", ttl_seconds=10.0, max_size=128),
            "terminology_stats": TTLCache("terminology_stats", ttl_seconds=30.0, max_size=8),
        }

    def record_http_request(self, method: str, path: str, status_code: int, duration_ms: float) -> None:
        key = f"{method.upper()} {path}"
        val = round(float(duration_ms), 2)
        with self._lock:
            self._route_samples[key].append(val)
            self._route_counts[key] += 1
            if status_code >= 500:
                self._route_errors[key] += 1
            self._recent_requests.appendleft({
                "method": method.upper(),
                "path": path,
                "status_code": int(status_code),
                "duration_ms": val,
                "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            })

    def record_db_query(self, duration_ms: float) -> None:
        with self._lock:
            self._db_samples.append(round(float(duration_ms), 3))

    def record_search(self, duration_ms: float) -> None:
        with self._lock:
            self._search_samples.append(round(float(duration_ms), 2))

    def record_ai(self, duration_ms: float) -> None:
        with self._lock:
            self._ai_samples.append(round(float(duration_ms), 2))

    def invalidate_cache(self, *names: str) -> None:
        targets = names or tuple(self.caches.keys())
        for name in targets:
            cache = self.caches.get(name)
            if cache:
                cache.invalidate()

    @staticmethod
    def _summary(samples: list[float]) -> Dict[str, Any]:
        if not samples:
            return {"count": 0, "avg_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
        ordered = sorted(samples)
        n = len(ordered)
        p95_idx = min(n - 1, max(0, int(0.95 * n) - 1))
        return {
            "count": n,
            "avg_ms": round(sum(ordered) / n, 2),
            "p95_ms": round(ordered[p95_idx], 2),
            "max_ms": round(ordered[-1], 2),
        }

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            endpoints = []
            for key, count in self._route_counts.items():
                samples = list(self._route_samples[key])
                stats = self._summary(samples)
                stats["endpoint"] = key
                stats["total_requests"] = count
                stats["errors_5xx"] = self._route_errors[key]
                endpoints.append(stats)
            endpoints.sort(key=lambda x: x["avg_ms"], reverse=True)

            total_requests = sum(self._route_counts.values())
            total_errors = sum(self._route_errors.values())
            db_stats = self._summary(list(self._db_samples))
            search_stats = self._summary(list(self._search_samples))
            ai_stats = self._summary(list(self._ai_samples))
            recent = list(self._recent_requests)[:15]

        cache_stats = [c.stats() for c in self.caches.values()]
        return {
            "uptime_seconds": round(time.time() - self.started_at, 1),
            "total_requests": total_requests,
            "total_5xx_errors": total_errors,
            "error_rate_pct": round((total_errors / total_requests) * 100.0, 2) if total_requests else 0.0,
            "timings": {
                "sqlite_query": db_stats,
                "terminology_search": search_stats,
                "ai_assistant": ai_stats,
            },
            "caches": cache_stats,
            "slowest_endpoints": endpoints[:15],
            "recent_requests": recent,
        }


perf_monitor = PerformanceMonitor()
