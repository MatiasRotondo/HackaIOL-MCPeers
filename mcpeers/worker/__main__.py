import logging
import signal
import threading

from mcpeers.worker.dispatcher import Dispatcher
from mcpeers.worker.listener import EventListener
from mcpeers.worker.settings import WorkerSettings
from mcpeers.worker.store import EventStore


def main() -> None:
    settings = WorkerSettings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    
    stop = threading.Event()
    
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    store = EventStore(settings.db)
    headers = None
    if settings.events_token:
        headers = {"Authorization": f"Bearer {settings.events_token.get_secret_value()}"}

    threads = [
        EventListener(str(settings.events_url), store, stop, headers, settings.backoff_max),
        Dispatcher(store, stop, poll_interval=settings.poll_interval, max_attempts=settings.max_attempts),
    ]
    for thread in threads:
        thread.start()

    stop.wait()
    for thread in threads:
        thread.join(timeout=5)


if __name__ == "__main__":
    main()
