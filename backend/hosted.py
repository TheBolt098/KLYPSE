"""Run the API and job worker together on a Linux host with one persistent volume."""
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import suppress


def launch(*args):
    return subprocess.Popen([sys.executable, "-m", *args], start_new_session=True)


def shutdown(services):
    for process in services.values():
        process.terminate()
    deadline = time.monotonic() + 25
    for process in services.values():
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=max(0, deadline - time.monotonic()))
        # Stop any remaining encoders even if their supervising process already died.
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def run():
    port = int(os.getenv("PORT", "8000"))
    if not 1 <= port <= 65535:
        raise ValueError("PORT must be between 1 and 65535")
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    services = {}
    try:
        services["API"] = launch(
            "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", str(port), "--no-access-log"
        )
        while not stopping:
            for name, process in services.items():
                status = process.poll()
                if status is not None:
                    logging.error("%s exited unexpectedly with status %s", name, status)
                    return 1
            if "worker" not in services:
                # Uvicorn starts listening once it has initialized the database.
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                        pass
                except OSError:
                    pass
                else:
                    services["worker"] = launch("backend.worker")
            time.sleep(0.2)
    finally:
        shutdown(services)
    return 0


if __name__ == "__main__":
    sys.exit(run())
