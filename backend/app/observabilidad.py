"""Observabilidad estructurada, W3C Trace Context, métricas RED/IA y exportador OTLP/HTTP JSON."""
from __future__ import annotations

import json
import logging
import queue
import re
import secrets
import threading
import time
import urllib.request
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from .config import settings

_TRACE_ID: ContextVar[str] = ContextVar("acredittia_trace_id", default="")
_SPAN_ID: ContextVar[str] = ContextVar("acredittia_span_id", default="")
_REQUEST_ID: ContextVar[str] = ContextVar("acredittia_request_id", default="")

_RE_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
_RE_RUT = re.compile(r"\b\d{1,2}\.\d{3}\.\d{3}-[\dkK]\b")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*")
_RE_SECRET_KV = re.compile(r"(?i)\b(password|passwd|secret|refresh_token|access_token)\s*[:=]\s*\S+")


def redactar_pii(texto: str) -> str:
    """Enmascara RUTs, emails, tokens Bearer y secretos en cadenas de log."""
    if not texto:
        return ""
    out = _RE_BEARER.sub("Bearer [REDACTED]", texto)
    out = _RE_SECRET_KV.sub(r"\1=[REDACTED]", out)
    out = _RE_RUT.sub("[RUT_REDACTED]", out)
    out = _RE_EMAIL.sub("[EMAIL_REDACTED]", out)
    return out


def parse_or_create_traceparent(raw: str | None) -> tuple[str, str, str]:
    """Valida W3C traceparent o genera uno nuevo; devuelve (trace_id, span_id, traceparent)."""
    trace_id = ""
    if raw:
        m = _RE_TRACEPARENT.match(raw.strip().lower())
        if m:
            cand_trace, cand_parent, _flags = m.groups()
            if cand_trace != "0" * 32 and cand_parent != "0" * 16:
                trace_id = cand_trace
    if not trace_id:
        trace_id = secrets.token_hex(16)
    span_id = secrets.token_hex(8)
    return trace_id, span_id, f"00-{trace_id}-{span_id}-01"


def get_trace_context() -> dict[str, str]:
    tid = _TRACE_ID.get()
    sid = _SPAN_ID.get()
    rid = _REQUEST_ID.get()
    return {
        "trace_id": tid,
        "span_id": sid,
        "request_id": rid,
        "traceparent": f"00-{tid}-{sid}-01" if tid and sid else "",
    }


def set_trace_context(
    traceparent: str | None = None,
    request_id: str | None = None,
) -> tuple[str, str, str, str]:
    tid, sid, tp = parse_or_create_traceparent(traceparent)
    rid = (request_id or "").strip()[:64] or secrets.token_hex(8)
    _TRACE_ID.set(tid)
    _SPAN_ID.set(sid)
    _REQUEST_ID.set(rid)
    return tid, sid, tp, rid


def reset_trace_context() -> None:
    _TRACE_ID.set("")
    _SPAN_ID.set("")
    _REQUEST_ID.set("")


class PiiRedactingFilter(logging.Filter):
    """Inyecta contexto de traza y enmascara PII antes de emitir logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            record.msg = redactar_pii(msg)
            record.args = ()
        except Exception:
            pass
        record.trace_id = _TRACE_ID.get() or "-"
        record.span_id = _SPAN_ID.get() or "-"
        record.request_id = _REQUEST_ID.get() or "-"
        return True


class JsonLogFormatter(logging.Formatter):
    """Formateador JSON estructurado compatible con recolección centralizada."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redactar_pii(record.getMessage()),
            "trace_id": getattr(record, "trace_id", _TRACE_ID.get() or "-"),
            "span_id": getattr(record, "span_id", _SPAN_ID.get() or "-"),
            "request_id": getattr(record, "request_id", _REQUEST_ID.get() or "-"),
        }
        if record.exc_info:
            payload["exception"] = redactar_pii(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


# ----------------------------------------------------------------- Métricas RED/IA
_METRICS_LOCK = threading.Lock()
_HTTP_STATS: dict[tuple[str, str, int], dict[str, float]] = {}
_IA_STATS: dict[tuple[str, bool], dict[str, float]] = {}


def reset_metrics() -> None:
    with _METRICS_LOCK:
        _HTTP_STATS.clear()
        _IA_STATS.clear()


def record_http_request(method: str, route_tpl: str, status: int, duration_ms: float) -> None:
    key = (method.upper(), route_tpl, int(status))
    with _METRICS_LOCK:
        bucket = _HTTP_STATS.setdefault(key, {"count": 0.0, "duration_ms_sum": 0.0, "duration_ms_max": 0.0})
        bucket["count"] += 1.0
        bucket["duration_ms_sum"] += float(duration_ms)
        if duration_ms > bucket["duration_ms_max"]:
            bucket["duration_ms_max"] = float(duration_ms)


def record_ia_call(operation: str, ok: bool, duration_ms: float) -> None:
    key = (operation, bool(ok))
    with _METRICS_LOCK:
        bucket = _IA_STATS.setdefault(key, {"count": 0.0, "duration_ms_sum": 0.0, "duration_ms_max": 0.0})
        bucket["count"] += 1.0
        bucket["duration_ms_sum"] += float(duration_ms)
        if duration_ms > bucket["duration_ms_max"]:
            bucket["duration_ms_max"] = float(duration_ms)


def snapshot_metrics() -> dict[str, Any]:
    with _METRICS_LOCK:
        http_rows = [
            {"method": m, "route": r, "status": s, **vals}
            for (m, r, s), vals in sorted(_HTTP_STATS.items())
        ]
        ia_rows = [
            {"operation": op, "ok": ok, **vals}
            for (op, ok), vals in sorted(_IA_STATS.items())
        ]
    return {"http": http_rows, "ia": ia_rows}


def prometheus_metrics() -> str:
    snap = snapshot_metrics()
    lines = [
        "# TYPE acredittia_http_requests_total counter",
    ]
    for h in snap["http"]:
        lines.append(
            f'acredittia_http_requests_total{{method="{h["method"]}",route="{h["route"]}",status="{h["status"]}"}} {int(h["count"])}'
        )
    lines.append("# TYPE acredittia_ia_calls_total counter")
    for ia in snap["ia"]:
        lines.append(
            f'acredittia_ia_calls_total{{operation="{ia["operation"]}",ok="{str(ia["ok"]).lower()}"}} {int(ia["count"])}'
        )
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------- Exportador OTLP/HTTP JSON
_SPAN_QUEUE: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1000)
_EXPORTER_STARTED = False
_EXPORTER_LOCK = threading.Lock()


def _send_otlp_batch(spans: list[dict[str, Any]]) -> None:
    endpoint = (settings.otel_exporter_otlp_endpoint or "").strip()
    if not endpoint or not spans:
        return
    url = endpoint if endpoint.endswith("/v1/traces") else f"{endpoint.rstrip('/')}/v1/traces"
    body = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": settings.otel_service_name}},
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "acredittia.observabilidad", "version": "1.0.0"},
                        "spans": spans,
                    }
                ],
            }
        ]
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0):
            pass
    except Exception:
        pass


def _otlp_worker() -> None:
    while True:
        first = _SPAN_QUEUE.get()
        batch = [first]
        while len(batch) < 50:
            try:
                batch.append(_SPAN_QUEUE.get_nowait())
            except queue.Empty:
                break
        _send_otlp_batch(batch)
        for _ in batch:
            _SPAN_QUEUE.task_done()


def _ensure_otlp_worker() -> None:
    global _EXPORTER_STARTED
    if _EXPORTER_STARTED:
        return
    with _EXPORTER_LOCK:
        if not _EXPORTER_STARTED:
            t = threading.Thread(target=_otlp_worker, name="acredittia-otlp-exporter", daemon=True)
            t.start()
            _EXPORTER_STARTED = True


def emit_otlp_span(
    name: str,
    start_ns: int,
    end_ns: int,
    *,
    attributes: dict[str, Any] | None = None,
    status_code: int = 1,
) -> None:
    if not (settings.otel_exporter_otlp_endpoint or "").strip():
        return
    ctx = get_trace_context()
    if not ctx["trace_id"] or not ctx["span_id"]:
        return
    _ensure_otlp_worker()
    attrs = [
        {"key": str(k), "value": {"stringValue": str(v)}}
        for k, v in (attributes or {}).items()
        if v is not None
    ]
    span = {
        "traceId": ctx["trace_id"],
        "spanId": ctx["span_id"],
        "name": name,
        "kind": 2,  # SERVER
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": attrs,
        "status": {"code": status_code},
    }
    try:
        _SPAN_QUEUE.put_nowait(span)
    except queue.Full:
        pass


def flush_otlp_spans(timeout: float = 2.0) -> list[dict[str, Any]]:
    """Drena spans pendientes de forma síncrona (útil en pruebas y shutdown)."""
    batch: list[dict[str, Any]] = []
    while True:
        try:
            batch.append(_SPAN_QUEUE.get_nowait())
        except queue.Empty:
            break
    if batch:
        _send_otlp_batch(batch)
        for _ in batch:
            _SPAN_QUEUE.task_done()
    return batch


def configurar_logging_observabilidad() -> None:
    """Aplica filtro redactor de PII (y formato JSON opcional) al logger `acredittia`."""
    root_log = logging.getLogger("acredittia")
    filtro = PiiRedactingFilter()
    if not any(isinstance(f, PiiRedactingFilter) for f in root_log.filters):
        root_log.addFilter(filtro)
    for h in root_log.handlers:
        if not any(isinstance(f, PiiRedactingFilter) for f in h.filters):
            h.addFilter(filtro)
        if settings.log_json:
            h.setFormatter(JsonLogFormatter())
    if settings.log_json and not root_log.handlers:
        h = logging.StreamHandler()
        h.addFilter(filtro)
        h.setFormatter(JsonLogFormatter())
        root_log.addHandler(h)
        if root_log.level == logging.NOTSET:
            root_log.setLevel(logging.INFO)
