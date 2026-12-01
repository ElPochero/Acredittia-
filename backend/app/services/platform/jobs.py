"""Cola de trabajos asíncronos.

Backends (QUEUE_BACKEND):
  celery  Celery sobre Azure Cache for Redis. Un Container App aparte ejecuta
          el worker y otro el beat (cron de vencimientos, snapshots y
          expiración de credenciales).
  inproc  Ejecución en el propio proceso vía BackgroundTasks. Solo desarrollo y
          tests: los jobs no sobreviven un reinicio ni escalan con réplicas.

Los routers nunca importan Celery: encolan con `enqueue(nombre, **kwargs)` y el
registro `TAREAS` resuelve la función. Así el mismo código corre con y sin
Redis, y añadir una tarea no obliga a tocar la configuración de la cola.
"""
from __future__ import annotations

import logging
import traceback
from abc import ABC, abstractmethod
from typing import Callable

from ...config import settings
from ...observabilidad import get_trace_context, reset_trace_context, set_trace_context

log = logging.getLogger("acredittia.jobs")

# nombre lógico -> función. La registran los módulos de tareas al importarse.
TAREAS: dict[str, Callable] = {}
TAREAS_OPCIONES: dict[str, dict[str, object]] = {}


def _ejecutar_con_traza(fn: Callable, kwargs: dict) -> None:
    tp = kwargs.pop("_traceparent", None)
    rid = kwargs.pop("_request_id", None)
    if not tp and not rid:
        fn(**kwargs)
        return
    prev = get_trace_context()
    set_trace_context(tp, rid)
    try:
        fn(**kwargs)
    finally:
        if prev["traceparent"] or prev["request_id"]:
            set_trace_context(prev["traceparent"] or None, prev["request_id"] or None)
        else:
            reset_trace_context()


def tarea(nombre: str, *, ignore_result: bool = False):
    """Decorador de registro. La función debe ser serializable por kwargs."""
    def wrap(fn: Callable) -> Callable:
        TAREAS[nombre] = fn
        TAREAS_OPCIONES[nombre] = {"ignore_result": bool(ignore_result)}
        return fn
    return wrap


class JobQueue(ABC):
    @abstractmethod
    def enqueue(self, nombre: str, **kwargs) -> None: ...


class InProcessQueue(JobQueue):
    """Ejecuta de inmediato y en el mismo hilo, capturando la excepción.

    Se ejecuta síncronamente a propósito: en tests el resultado debe estar
    disponible en la aserción siguiente sin esperas.
    """

    def enqueue(self, nombre: str, **kwargs) -> None:
        fn = TAREAS.get(nombre)
        if fn is None:
            log.error("Tarea desconocida: %s", nombre)
            return
        try:
            _ejecutar_con_traza(fn, dict(kwargs))
        except Exception:
            log.error("Tarea %s falló: %s", nombre, traceback.format_exc())


class CeleryQueue(JobQueue):
    """Productor liviano: envía tareas al broker sin importar `worker.celery_app` en la API."""

    def __init__(self):
        from celery import Celery

        self._celery = Celery("acredittia", broker=settings.redis_url)
        self._celery.conf.update(task_serializer="json", accept_content=["json"])

    def enqueue(self, nombre: str, **kwargs) -> None:
        ignore = bool(TAREAS_OPCIONES.get(nombre, {}).get("ignore_result"))
        self._celery.send_task(
            "acredittia.ejecutar_tarea",
            args=(nombre, kwargs),
            ignore_result=ignore,
        )


_queue: JobQueue | None = None


def get_queue() -> JobQueue:
    global _queue
    if _queue is None:
        _queue = CeleryQueue() if settings.queue_backend == "celery" else InProcessQueue()
    return _queue


def reset_queue() -> None:
    global _queue
    _queue = None


def enqueue(nombre: str, **kwargs) -> None:
    """Encola una tarea por nombre lógico propagando contexto de traza W3C."""
    ctx = get_trace_context()
    if ctx["traceparent"] and "_traceparent" not in kwargs:
        kwargs["_traceparent"] = ctx["traceparent"]
    if ctx["request_id"] and "_request_id" not in kwargs:
        kwargs["_request_id"] = ctx["request_id"]
    get_queue().enqueue(nombre, **kwargs)
