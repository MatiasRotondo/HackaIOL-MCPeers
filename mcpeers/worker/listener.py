import logging
import threading
from collections.abc import Iterator

import httpx
from pydantic import BaseModel
from tenacity import RetryCallState, retry, retry_if_exception_type, retry_if_result

from mcpeers.worker.store import EventStore

log = logging.getLogger("worker.listener")


class SSEMessage(BaseModel):
    id: str | None = None
    type: str = "message"
    data: str


def parse_sse(lines: Iterator[str]) -> Iterator[SSEMessage]:
    event_id: str | None = None
    event_type = "message"
    data: list[str] = []
    for line in lines:
        if line == "":
            if data:
                yield SSEMessage(id=event_id, type=event_type, data="\n".join(data))
            event_type = "message"
            data = []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "id":
            event_id = value
        elif field == "event":
            event_type = value
        elif field == "data":
            data.append(value)


def _stop_requested(state: RetryCallState) -> bool:
    return state.args[0]._stop_event.is_set()


def _wait_backoff(state: RetryCallState) -> float:
    return state.args[0]._next_delay()


def _log_retry(state: RetryCallState) -> None:
    exc = state.outcome.exception() if state.outcome else None
    reason = repr(exc) if exc else "stream closed"
    log.warning("connection lost: %s (attempt %d)", reason, state.attempt_number)


class EventListener(threading.Thread):
    def __init__(self, url: str, store: EventStore, stop: threading.Event, headers: dict[str, str] | None = None,
                 backoff_max: float = 30.0):
        super().__init__(name="listener", daemon=True) 
        # deamon = True de manera que el hilo se cerrará automáticamente cuando el programa principal termine
        self._url = url
        self._store = store
        self._stop_event = stop
        self._headers = headers or {}
        self._backoff_max = backoff_max
        self._failures = 0

    def run(self) -> None:
        consume = type(self)._consume.retry_with(sleep=self._stop_event.wait)
        try:
            consume(self)
        except Exception as exc:
            if not self._stop_event.is_set():
                log.error("listener stopped: %s", exc)

    def _next_delay(self) -> float:
        delay = min(2.0**self._failures, self._backoff_max)
        self._failures += 1
        return delay

    @retry(
        retry=retry_if_result(lambda _: True) | retry_if_exception_type(),
        stop=_stop_requested,
        wait=_wait_backoff,
        before_sleep=_log_retry,
        reraise=True,
    )
    def _consume(self) -> None:
        headers = {"Accept": "text/event-stream", "Cache-Control": "no-cache", **self._headers}
        last_id = self._store.last_source_id()
        
        if last_id:
            headers["Last-Event-ID"] = last_id
        timeout = httpx.Timeout(10.0, read=None)

        with httpx.Client(timeout=timeout) as client:
            with client.stream("GET", self._url, headers=headers) as response:
                
                response.raise_for_status()
                log.info("connected to %s", self._url)

                self._failures = 0
                for event in parse_sse(response.iter_lines()):
                    if self._stop_event.is_set():
                        return
                    self._store.add(event.type, event.data, event.id)
