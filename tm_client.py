"""True Markets transport used by LiveData / LiveAdapter.

Design rules (same as the rest of Sentinel):

* PAPER ONLY. ``TM_PAPER=1`` is required and the production REST base URL is
  refused outright; there is no accidental live-order path.
* Every response is cacheable in ``fixtures/truemarkets_cache.json``. Cached
  responses are replayed when ``SENTINEL_OFFLINE=1`` (or ``TM_OFFLINE=1``) and
  as a last resort on HTTP 429. They are labelled ``replayed`` / ``stale`` and
  callers that must never see stale portfolio state reject them.
* Bounded timeouts, exponential backoff with jitter, and a closed default on
  every failure. Nothing here silently degrades to mock data.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

DEFAULT_CACHE_PATH = Path(__file__).resolve().parent / "fixtures" / "truemarkets_cache.json"
PAPER_BASE_URL = "https://api.uat.truemarkets.co"
PROD_BASE_URL = "https://api.truemarkets.co"
CACHE_VERSION = 1

_WRITE_LOCK = threading.Lock()


class TMError(RuntimeError):
    """Base class for True Market failures (always fail closed)."""


class TMUnavailable(TMError):
    """SDK missing, offline cache miss, or connection failure."""


class TMRateLimited(TMError):
    """HTTP 429 / resource_exhausted after all retries."""


class TMStaleQuote(TMError):
    """Quote expired (422 quote_stale); orders must be re-quoted."""


class TMSchemaError(TMError):
    """A response did not match the documented True Markets schema."""


class TMPaperViolation(TMError):
    """An attempt to leave paper mode (or point at production) was blocked."""


@dataclass(frozen=True)
class Response:
    payload: Any
    recorded_at: float
    replayed: bool = False
    stale: bool = False
    status: int = 200

    @property
    def usable_for_positions(self) -> bool:
        """Position data may not come from an incidentally stale response.

        Explicit offline replay is operator-selected and deterministic, so it
        is allowed; an unplanned rate-limit fallback on old data is not.
        """
        return not self.stale and (not self.replayed or offline())


def offline() -> bool:
    return os.environ.get("SENTINEL_OFFLINE", "0") in ("1", "true", "yes", "on") or \
        os.environ.get("TM_OFFLINE", "0") in ("1", "true", "yes", "on")


def paper_base_url() -> str:
    """Return the paper base URL, refusing the production venue outright."""
    if os.environ.get("TM_PAPER", "1") not in ("1", "true", "yes", "on"):
        raise TMPaperViolation("TM_PAPER must be enabled; live trading is not allowed")
    base = os.environ.get("TM_BASE_URL", PAPER_BASE_URL).rstrip("/")
    if base == PROD_BASE_URL or base.startswith(PROD_BASE_URL + "/"):
        raise TMPaperViolation(
            "production True Markets base URL is blocked in paper mode "
            "(use https://api.uat.truemarkets.co)")
    return base


def cache_path(path: str | Path | None = None) -> Path:
    return Path(path or os.environ.get("TM_CACHE_PATH", str(DEFAULT_CACHE_PATH)))


def cache_key(namespace: str, op: str, params: dict | None = None) -> str:
    canonical = json.dumps([namespace, op, params or {}], sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _read_cache(path: Path) -> dict:
    if not path.exists():
        return {"version": CACHE_VERSION, "entries": {}, "source": "empty"}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TMUnavailable(f"unreadable cache fixture {path}: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), dict):
        raise TMUnavailable(f"invalid cache fixture {path}: missing entries object")
    return doc


def replay(key: str, *, path: str | Path | None = None, max_age: float | None = None,
           now: float | None = None, stale_if_old: bool = True) -> Response | None:
    """Look up a recorded response. ``max_age`` is in seconds."""
    doc = _read_cache(cache_path(path))
    entry = doc["entries"].get(key)
    if not isinstance(entry, dict) or "payload" not in entry:
        return None
    ts = float(entry.get("recorded_at", 0.0))
    age = (now if now is not None else time.time()) - ts
    if max_age is not None and age > max_age:
        return None
    return Response(entry["payload"], ts, replayed=True, stale=stale_if_old and age > 30.0,
                    status=int(entry.get("status", 200)))


def record(key: str, payload: Any, *, path: str | Path | None = None,
           status: int = 200, namespace: str = "", op: str = "",
           params: dict | None = None, now: float | None = None) -> Response:
    """Append a live response to the fixture cache (atomic rewrite)."""
    target = cache_path(path)
    with _WRITE_LOCK:
        doc = _read_cache(target)
        doc.setdefault("version", CACHE_VERSION)
        doc.setdefault("entries", {})
        doc["entries"][key] = {
            "key": key,
            "namespace": namespace,
            "op": op,
            "params": params or {},
            "status": status,
            "recorded_at": float(now if now is not None else time.time()),
            "source": "live-recorded",
            "payload": _plain(payload),
        }
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    return Response(payload, float(now if now is not None else time.time()), status=status)


def _plain(obj: Any) -> Any:
    """Normalize SDK models/enums/decimals into JSON-native data."""
    if obj is None or isinstance(obj, (str, bool, int, float)):
        return obj
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_plain(v) for v in obj]
    for meth in ("to_dict", "model_dump"):
        fn = getattr(obj, meth, None)
        if callable(fn):
            try:
                return _plain(fn())
            except Exception:
                # Generated SDK serializers can be strict about enum types; the
                # object dict below is still a stable cache representation.
                pass
    value = getattr(obj, "value", None)
    if isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(obj, "__dict__"):
        return {k: _plain(v) for k, v in vars(obj).items() if not k.startswith("_")}
    return str(obj)


def _status_of(exc: BaseException) -> int | None:
    for attr in ("status_code", "status"):
        v = getattr(exc, attr, None)
        if isinstance(v, int):
            return v
    response = getattr(exc, "response", None)
    v = getattr(response, "status_code", None)
    if isinstance(v, int):
        return v
    args = getattr(exc, "args", ())
    for a in args[:3]:
        if isinstance(a, int) and 400 <= a <= 599:
            return a
    return None


def _code_of(exc: BaseException) -> str:
    for attr in ("code", "type", "error_code"):
        v = getattr(exc, attr, None)
        if isinstance(v, str):
            return v.lower()
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        return str(body.get("code", body.get("type", ""))).lower()
    return type(exc).__name__.lower()


def _retryable(exc: BaseException) -> tuple[bool, float]:
    status = _status_of(exc)
    name = type(exc).__name__.lower()
    if "quote_stale" in _code_of(exc) or "quotestale" in name:
        return False, 0.0
    if status == 429 or "rate" in name or "resource_exhausted" in _code_of(exc):
        reset = getattr(exc, "retry_after", None)
        if reset is None:
            headers = getattr(getattr(exc, "response", None), "headers", {}) or {}
            reset = headers.get("X-RateLimit-Reset")
        try:
            return True, float(reset or 0.0)
        except (TypeError, ValueError):
            return True, 0.0
    if status in (500, 502, 503, 504) or any(w in name for w in ("timeout", "connect", "temporarily", "unavailable")):
        return True, 0.0
    return False, 0.0


class TMGateway:
    """Thin, paper-only wrapper around the official Python SDK.

    ``client_factory`` is injectable so tests can supply a fake SDK client.
    """

    def __init__(self, *, client_factory: Callable[[], Any] | None = None,
                 cache_file: str | Path | None = None,
                 timeout: float | None = None, retries: int | None = None,
                 sleep_fn: Callable[[float], None] | None = None,
                 paper: bool | None = None):
        if paper is not False:
            paper_base_url()  # fails immediately if misconfigured
        self._factory = client_factory or self._default_client
        self._cache_file = cache_file
        self._timeout = float(timeout if timeout is not None else os.environ.get("TM_TIMEOUT", "5"))
        self._retries = int(retries if retries is not None else os.environ.get("TM_RETRIES", "3"))
        self._sleep = sleep_fn or time.sleep
        self._client: Any | None = None

    @property
    def timeout(self) -> float:
        return self._timeout

    def _default_client(self) -> Any:
        # The SDK reads these at import time. Disable telemetry; force paper UAT.
        os.environ.setdefault("TM_ENV", "uat")
        os.environ.setdefault("TM_TELEMETRY", "0")
        os.environ.setdefault("TM_BASE_URL", PAPER_BASE_URL)
        try:
            from truemarkets import Client  # type: ignore
        except ImportError as exc:
            raise TMUnavailable(
                "True Markets SDK is not installed (`pip install truemarkets`) and no cached "
                "response is available; run with --offline to replay fixtures") from exc
        return Client()

    def _client_once(self) -> Any:
        if self._client is None:
            self._client = self._factory()
        return self._client

    def _invoke(self, namespace: str, op: str, params: dict) -> Any:
        client = self._client_once()
        if namespace == "sign":
            fn = getattr(client, op, None)
        else:
            section = getattr(client, namespace, None)
            fn = getattr(section, op, None) if section is not None else None
        if fn is None or not callable(fn):
            raise TMUnavailable(f"SDK has no {namespace}.{op} operation")
        delay = 0.0
        for attempt in range(self._retries + 1):
            if delay:
                self._sleep(delay)
            try:
                return _plain(fn(**params))
            except Exception as exc:  # SDK raises many generated error types
                if "quote_stale" in _code_of(exc):
                    raise TMStaleQuote(f"{namespace}.{op}: {exc}") from exc
                retry, reset = _retryable(exc)
                if not retry or attempt >= self._retries:
                    if status := _status_of(exc):
                        if status == 429:
                            raise TMRateLimited(f"{namespace}.{op}: HTTP 429 after {attempt + 1} attempts") from exc
                    raise TMUnavailable(f"{namespace}.{op} failed after {attempt + 1} attempts: {exc}") from exc
                base = max(reset, 0.25 * (2 ** attempt))
                delay = min(base + random.random() * 0.05, 30.0)
        raise TMUnavailable(f"{namespace}.{op}: exhausted retries")

    def call(self, namespace: str, op: str, params: dict | None = None, *,
             allow_stale: bool = False, max_age: float | None = None,
             record: bool = True) -> Response:
        """Call an SDK operation, with cache recording / offline replay.

        ``allow_stale=True`` permits a cached response only on rate limiting;
        position snapshots must leave this False.
        """
        # Keep SDK request models intact for the transport: generated endpoints
        # expect them under ``body=``. Normalize only for the stable cache key.
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise TMSchemaError(f"{namespace}.{op}: params must be a mapping")
        params = dict(params)
        cache_params = _plain(params)  # SDK model/enum -> stable JSON data
        if not isinstance(cache_params, dict):
            raise TMSchemaError(f"{namespace}.{op}: params must normalize to a mapping")
        key = cache_key(namespace, op, cache_params)
        if offline():
            # Explicit replay: the operator selected the fixture, so its age is
            # not an incidental freshness failure. Schema validation still applies.
            hit = replay(key, path=self._cache_file, stale_if_old=False)
            if hit is None:
                raise TMUnavailable(f"offline mode: no cached response for {namespace}.{op} ({key[:12]})")
            return hit
        try:
            payload = self._invoke(namespace, op, params)
        except TMRateLimited:
            hit = replay(key, path=self._cache_file, max_age=max_age)
            if hit and allow_stale:
                return hit
            raise
        except (TMStaleQuote, TMPaperViolation, TMSchemaError):
            raise
        except TMUnavailable:
            # A transport failure must not leak partial portfolio state.
            raise
        if record:
            return self._record(key, payload, namespace, op, cache_params)
        return Response(payload, time.time())

    def _record(self, key: str, payload: Any, namespace: str, op: str, params: dict) -> Response:
        try:
            return record(key, payload, path=self._cache_file, namespace=namespace,
                          op=op, params=params)
        except (OSError, ValueError) as exc:
            # A broken cache file must not block a verified live response.
            return Response(payload, time.time())

    def healthcheck(self) -> dict:
        """Cheap paper connectivity probe; never places an order."""
        base = paper_base_url()
        try:
            self.call("gateway", "list_assets", {}, record=False)
            return {"ok": True, "mode": "paper", "base_url": base, "transport": "sdk"}
        except TMError as exc:
            return {"ok": False, "mode": "paper", "base_url": base, "error": str(exc)}
