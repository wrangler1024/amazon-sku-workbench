"""Bounded worker lanes over the durable PostgreSQL job queue."""

import json
from concurrent.futures import ThreadPoolExecutor


def serve(run_once, concurrency, stop, poll_seconds=1, *, alongside=None):
    if not 1 <= concurrency <= 8:
        raise ValueError("Worker concurrency must be between 1 and 8")

    def lane(callback):
        while not stop.is_set():
            try:
                worked = callback()
            except Exception as exc:  # noqa: BLE001 -- keep other lanes alive, without exposing credentials
                print(json.dumps({"worker_error": type(exc).__name__}), flush=True)
                worked = False
            if not worked:
                stop.wait(poll_seconds)

    # Stop taking new work on SIGTERM; finish the bounded in-flight requests.
    callbacks = [run_once] * concurrency
    if alongside is not None:
        callbacks.append(alongside)
    with ThreadPoolExecutor(max_workers=len(callbacks), thread_name_prefix="aigc-job") as pool:
        futures = [pool.submit(lane, callback) for callback in callbacks]
        for future in futures:
            future.result()
