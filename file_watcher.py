import hashlib
import os
import time


def file_signature(path):
    stat = os.stat(path)
    return stat.st_mtime_ns, stat.st_size


def sha256_file(path, chunk_size=8192):
    hash_obj = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            hash_obj.update(chunk)
    return hash_obj.hexdigest()


def wait_for_stable(
    path,
    debounce_seconds=1.5,
    poll_interval=0.1,
    max_wait=30.0,
    sleep=None,
):
    sleep = sleep or time.sleep
    signature = file_signature(path)
    stable_since = time.monotonic()
    deadline = time.monotonic() + max_wait

    while True:
        sleep(poll_interval)
        current = file_signature(path)
        if current != signature:
            signature = current
            stable_since = time.monotonic()
        elif time.monotonic() - stable_since >= debounce_seconds:
            return signature
        if time.monotonic() >= deadline:
            return signature
