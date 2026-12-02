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
_RE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_RE_RUT = re.compile(r"\b\d{1,2}\.\d{3}\.\d{3}-[\dkK]\b")
_RE_RUT_SIN_PUNTOS = re.compile(r"(?<![0-9a-fA-F\-])\d{7,8}-[\dkK](?![0-9a-fA-F\-])")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b")
_RE_PHONE_PLUS = re.compile(r"(?<!\w)\+[1-9](?:[\s\-]?\d){7,14}\b")
_RE_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*")
_RE_BASIC = re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/]+=*")
_RE_URI_CREDS = re.compile(r"(://[^:\s/@]*:)[^@\s/]+(@)")
_SECRET_KEY_STEMS = (
    r"password|passwd|secret|refresh_token|access_token|"
    r"auth_token|auth-token|api_key|api-key|whatsapp_token|whatsapp_app_secret|"
    r"verify_token|x-api-key|authorization|cookie"
)
_SECRET_KEYS = rf"[A-Za-z0-9_.-]*(?:{_SECRET_KEY_STEMS})(?:[_-][A-Za-z0-9.-]+)?"
_RE_SECRET_KEY_NAME = re.compile(rf"(?i)(?:{_SECRET_KEY_STEMS})")
_RE_SECRET_JSON_DQ = re.compile(rf'(?i)("({_SECRET_KEYS})"\s*:\s*)"[^"]*"')
_RE_SECRET_JSON_SQ = re.compile(rf"(?i)('({_SECRET_KEYS})'\s*:\s*)'[^']*'")
_RE_SECRET_KV = re.compile(
    rf'(?i)\b({_SECRET_KEYS})\s*[:=]\s*(?:"[^"]*"|\'[^\']*\'|[^\s,;\"\'}}\]&]+)'
)
_RE_SIGNED_QS = re.compile(
    r"(?i)([?&](?:X-Amz-[A-Za-z0-9-]+|X-Goog-[A-Za-z0-9-]+|Signature|sig|token|key)=)[^&\s\"'<>]+"
)


def redactar_pii(texto: str) -> str:
    """Enmascara RUTs, emails, teléfonos, tokens Bearer/Basic, credenciales URI, secretos JSON/KV y URLs firmadas."""
    if not texto:
        return ""
    out = _RE_BEARER.sub("Bearer [REDACTED]", texto)
    out = _RE_BASIC.sub("Basic [REDACTED]", out)
    out = _RE_URI_CREDS.sub(r"\1[REDACTED]\2", out)
    out = _RE_SIGNED_QS.sub(r"\1[REDACTED]", out)
    out = _RE_SECRET_JSON_DQ.sub(r'\1"[REDACTED]"', out)
    out = _RE_SECRET_JSON_SQ.sub(r"\1'[REDACTED]'", out)
    out = _RE_SECRET_KV.sub(r"\1=[REDACTED]", out)
    out = _RE_RUT.sub("[RUT_REDACTED]", out)
    out = _RE_RUT_SIN_PUNTOS.sub("[RUT_REDACTED]", out)
    out = _RE_EMAIL.sub("[EMAIL_REDACTED]", out)
    out = _RE_PHONE_PLUS.sub("[PHONE_REDACTED]", out)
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
    rid_cand = (request_id or "").strip()
    rid = rid_cand if _RE_REQUEST_ID.fullmatch(rid_cand) else secrets.token_hex(8)
    _TRACE_ID.set(tid)
    _SPAN_ID.set(sid)
    _REQUEST_ID.set(rid)
    return tid, sid, tp, rid


def reset_trace_context() -> None:
    _TRACE_ID.set("")
    _SPAN_ID.set("")
    _REQUEST_ID.set("")


class PiiRedactingFilter(logging.Filter):
    """Inyecta contexto de traza y enmascara PII/secretos en mensajes y tracebacks."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            # uvicorn.logging.AccessFormatter desempaqueta una tupla de 5 args.
            if (
                record.name == "uvicorn.access"
                and isinstance(record.args, tuple)
                and len(record.args) == 5
            ):
                record.args = tuple(
                    redactar_pii(a) if isinstance(a, str) else a
                    for a in record.args
                )
            else:
                msg = record.getMessage()
                record.msg = redactar_pii(msg)
                record.args = ()
        except Exception:
            pass
        try:
            if record.exc_info:
                record.exc_text = redactar_pii(
                    record.exc_text or logging.Formatter().formatException(record.exc_info)
                )
                record.exc_info = None
            elif record.exc_text:
                record.exc_text = redactar_pii(record.exc_text)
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
        if record.exc_text:
            payload["exception"] = redactar_pii(record.exc_text)
        elif record.exc_info:
            payload["exception"] = redactar_pii(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


# ----------------------------------------------------------------- Métricas RED/IA/Externas
_METRICS_LOCK = threading.Lock()
_HTTP_STATS: dict[tuple[str, str, int], dict[str, float]] = {}
_IA_STATS: dict[tuple[str, bool], dict[str, float]] = {}
_EXTERNAL_BUCKETS_SEC: tuple[float, ...] = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
_EXTERNAL_STATS: dict[tuple[str, str, str], dict[str, Any]] = {}
_LABEL_SAFE_RE = re.compile(r"^[a-z0-9_.-]{1,40}$")


def _norm_label(valor: str, default: str = "other") -> str:
    limpio = (valor or "").strip().lower()
    if _LABEL_SAFE_RE.fullmatch(limpio):
        return limpio
    return default


def reset_metrics() -> None:
    with _METRICS_LOCK:
        _HTTP_STATS.clear()
        _IA_STATS.clear()
        _EXTERNAL_STATS.clear()


_HTTP_MAX_KEYS = 500


def _prom_escape(val: Any) -> str:
    return str(val).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def record_http_request(method: str, route_tpl: str, status: int, duration_ms: float) -> None:
    key = (method.upper(), route_tpl, int(status))
    with _METRICS_LOCK:
        if key not in _HTTP_STATS and len(_HTTP_STATS) >= _HTTP_MAX_KEYS:
            key = (method.upper(), "__overflow__", int(status))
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


def record_external_call(
    provider: str,
    operation: str,
    status_class: str,
    duration_ms: float,
) -> None:
    """Registra contador e histograma de llamadas externas con etiquetas de baja cardinalidad."""
    key = (
        _norm_label(provider, "unknown"),
        _norm_label(operation, "unknown"),
        _norm_label(status_class, "error"),
    )
    dur_ms = max(0.0, float(duration_ms))
    dur_sec = dur_ms / 1000.0
    with _METRICS_LOCK:
        st = _EXTERNAL_STATS.get(key)
        if st is None:
            st = {
                "count": 0,
                "duration_sec_sum": 0.0,
                "duration_ms_max": 0.0,
                "buckets": {b: 0 for b in _EXTERNAL_BUCKETS_SEC},
            }
            _EXTERNAL_STATS[key] = st
        st["count"] += 1
        st["duration_sec_sum"] += dur_sec
        if dur_ms > st["duration_ms_max"]:
            st["duration_ms_max"] = dur_ms
        for upper in _EXTERNAL_BUCKETS_SEC:
            if dur_sec <= upper:
                st["buckets"][upper] += 1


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
        external_rows = [
            {
                "provider": p,
                "operation": op,
                "status_class": sc,
                "count": vals["count"],
                "duration_sec_sum": round(vals["duration_sec_sum"], 6),
                "duration_ms_max": vals["duration_ms_max"],
                "buckets": dict(vals["buckets"]),
            }
            for (p, op, sc), vals in sorted(_EXTERNAL_STATS.items())
        ]
    return {"http": http_rows, "ia": ia_rows, "external": external_rows}


def prometheus_metrics() -> str:
    snap = snapshot_metrics()
    lines = [
        "# TYPE acredittia_http_requests_total counter",
    ]
    for h in snap["http"]:
        lines.append(
            f'acredittia_http_requests_total{{method="{_prom_escape(h["method"])}",route="{_prom_escape(h["route"])}",status="{int(h["status"])}"}} {int(h["count"])}'
        )
    lines.append("# TYPE acredittia_ia_calls_total counter")
    for ia in snap["ia"]:
        lines.append(
            f'acredittia_ia_calls_total{{operation="{_prom_escape(ia["operation"])}",ok="{str(ia["ok"]).lower()}"}} {int(ia["count"])}'
        )
    lines.append("# TYPE acredittia_external_calls_total counter")
    for ext in snap["external"]:
        lbl = f'provider="{ext["provider"]}",operation="{ext["operation"]}",status_class="{ext["status_class"]}"'
        lines.append(f"acredittia_external_calls_total{{{lbl}}} {int(ext['count'])}")
    lines.append("# TYPE acredittia_external_call_duration_seconds histogram")
    for ext in snap["external"]:
        lbl = f'provider="{ext["provider"]}",operation="{ext["operation"]}",status_class="{ext["status_class"]}"'
        for upper in _EXTERNAL_BUCKETS_SEC:
            lines.append(
                f'acredittia_external_call_duration_seconds_bucket{{{lbl},le="{upper}"}} {int(ext["buckets"][upper])}'
            )
        lines.append(
            f'acredittia_external_call_duration_seconds_bucket{{{lbl},le="+Inf"}} {int(ext["count"])}'
        )
        lines.append(
            f"acredittia_external_call_duration_seconds_sum{{{lbl}}} {ext['duration_sec_sum']}"
        )
        lines.append(
            f"acredittia_external_call_duration_seconds_count{{{lbl}}} {int(ext['count'])}"
        )
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------- Exportador OTLP/HTTP JSON
_SPAN_QUEUE: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1000)
_EXPORTER_STARTED = False
_EXPORTER_LOCK = threading.Lock()


def _send_otlp_batch(spans: list[dict[str, Any]], *, timeout: float = 2.0) -> None:
    endpoint = (settings.otel_exporter_otlp_endpoint or "").strip()
    if not endpoint or not spans:
        return
    if not (endpoint.startswith("http://") or endpoint.startswith("https://")):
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
        with urllib.request.urlopen(req, timeout=timeout):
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
        {
            "key": str(k),
            "value": {
                "stringValue": "[REDACTED]"
                if _RE_SECRET_KEY_NAME.search(str(k))
                else redactar_pii(str(v))
            },
        }
        for k, v in (attributes or {}).items()
        if v is not None
    ]
    span = {
        "traceId": ctx["trace_id"],
        "spanId": ctx["span_id"],
        "name": redactar_pii(name),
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
        _send_otlp_batch(batch, timeout=timeout)
        for _ in batch:
            _SPAN_QUEUE.task_done()
    return batch


def instalar_filtro_pii_en_logger(target_logger: logging.Logger | None = None) -> None:
    """Adjunta `PiiRedactingFilter` (y JSON opcional) de forma idempotente."""
    log_obj = target_logger if target_logger is not None else logging.getLogger()
    filtro = PiiRedactingFilter()
    if not any(isinstance(f, PiiRedactingFilter) for f in log_obj.filters):
        log_obj.addFilter(filtro)
    for h in log_obj.handlers:
        if not any(isinstance(f, PiiRedactingFilter) for f in h.filters):
            h.addFilter(filtro)
        if settings.log_json:
            h.setFormatter(JsonLogFormatter())


def configurar_logging_observabilidad() -> None:
    """Aplica filtro redactor de PII al logger raíz, `acredittia` y uvicorn; silencia httpx/httpcore."""
    root_log = logging.getLogger()
    if not root_log.handlers:
        h = logging.StreamHandler()
        if settings.log_json:
            h.setFormatter(JsonLogFormatter())
        root_log.addHandler(h)
        if root_log.level == logging.NOTSET:
            root_log.setLevel(logging.INFO)
    instalar_filtro_pii_en_logger(root_log)

    for nombre in ("acredittia", "uvicorn", "uvicorn.error", "uvicorn.access"):
        instalar_filtro_pii_en_logger(logging.getLogger(nombre))

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
