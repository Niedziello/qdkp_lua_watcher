import hashlib
import time

import pytest

from file_watcher import file_signature, sha256_file, wait_for_stable


def test_sha256_file(tmp_path):
    path = tmp_path / "data.lua"
    path.write_bytes(b"hello world")

    expected = hashlib.sha256(b"hello world").hexdigest()
    assert sha256_file(str(path)) == expected


def test_file_signature_changes_after_write(tmp_path):
    path = tmp_path / "data.lua"
    path.write_text("a", encoding="utf-8")
    first = file_signature(str(path))

    time.sleep(0.01)
    path.write_text("bb", encoding="utf-8")
    second = file_signature(str(path))

    assert first[1] == 1
    assert second[1] == 2
    assert first != second


def test_wait_for_stable_returns_signature(tmp_path):
    path = tmp_path / "data.lua"
    path.write_text("lua", encoding="utf-8")

    signature = wait_for_stable(
        str(path), debounce_seconds=0.03, poll_interval=0.01, max_wait=2
    )

    assert signature == file_signature(str(path))


def test_wait_for_stable_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        wait_for_stable(str(tmp_path / "no.lua"))
