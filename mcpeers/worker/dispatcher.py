import logging
import threading
from collections.abc import Callable

from mcpeers.worker.store import Event, EventStore

log = logging.getLogger("worker.dispatcher")

Handler = Callable[[Event], None]


def log_handler(event: Event) -> None:
    log.info("event %s type=%s data=%s", event.id, event.type, event.data)


class Dispatcher(threading.Thread):
    def __init__(self, store: EventStore, stop: threading.Event, handler: Handler = log_handler,
                 poll_interval: float = 0.5, max_attempts: int = 3):
        super().__init__(name="dispatcher", daemon=True)
        self._store = store
        self._stop_event = stop
        self._handler = handler
        self._poll_interval = poll_interval
        self._max_attempts = max_attempts

    def run(self) -> None:
        recovered = self._store.requeue_stuck()
        if recovered:
            log.info("requeued %d interrupted events", recovered)
        while not self._stop_event.is_set():
            try:
                event = self._store.claim_next()
            except Exception:
                log.exception("could not read events")
                self._stop_event.wait(self._poll_interval)
                continue
            if event is None:
                self._stop_event.wait(self._poll_interval)
                continue
            self._process(event)

    def _process(self, event: Event) -> None:
        try:
            self._handler(event)
        except Exception as exc:
            retry = event.attempts < self._max_attempts
            log.exception("handler failed for event %s (attempt %d)", event.id, event.attempts)
            self._store.mark_failed(event.id, repr(exc), retry)
        else:
            self._store.mark_done(event.id)
