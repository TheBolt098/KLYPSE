"""One durable job supervisor per volume. Start alongside the API."""
import fcntl
import logging
import signal
import threading

from . import analysis, live, projects, render, social
from .core import data_dir
from .main import initialize


def run():
    initialize()
    stopped = threading.Event()
    def stop(*_args):
        stopped.set()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with (data_dir() / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        def loop(task, interval):
            while not stopped.is_set():
                try:
                    busy = task()
                except Exception:
                    logging.exception("Worker operation failed: %s", task.__module__)
                    busy = False
                stopped.wait(0.15 if busy and task not in (live.process_one, projects.reap_files) else interval)
        tasks = [(analysis.process_one, 1), (render.process_one, 1), (social.process_one, 2),
                 (live.process_one, 1), (projects.reap_files, 10)]
        threads = [threading.Thread(target=loop, args=(task, delay), name=task.__module__) for task, delay in tasks]
        for thread in threads:
            thread.start()
        heartbeat = data_dir() / "worker.heartbeat"
        try:
            while not stopped.is_set():
                if not all(thread.is_alive() for thread in threads):
                    raise RuntimeError("A background processing thread has exited")
                heartbeat.touch(mode=0o600)
                stopped.wait(5)
        finally:
            stopped.set()
            heartbeat.unlink(missing_ok=True)
            for thread in threads:
                thread.join()
            live.shutdown()


if __name__ == "__main__":
    run()
