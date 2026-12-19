"""Focused tests for one-read content collection in ``diff`` (#36)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

import skill_lens.core.diff as diff_module
from skill_lens.core.hasher import HASH_PREFIX, IncompleteTreeError, hash_bytes


def test_collect_reads_each_file_once_and_matches_hasher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text_path = tmp_path / "skill.md"
    text_data = b"---\r\nname: shared\r\n---\r\nBody\r\n"
    text_path.write_bytes(text_data)
    binary_path = tmp_path / "asset.bin"
    binary_data = b"\xff\xfe\x00\r\nraw"
    binary_path.write_bytes(binary_data)

    reads: list[Path] = []
    orig_read_bytes = Path.read_bytes

    def tracking_read_bytes(self: Path) -> bytes:
        if self in (text_path, binary_path):
            reads.append(self)
        return orig_read_bytes(self)

    def forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("single-read collector called a second reader")

    monkeypatch.setattr(Path, "read_bytes", tracking_read_bytes)
    monkeypatch.setattr(diff_module, "hash_file", forbid)
    monkeypatch.setattr(diff_module, "_read_normalized", forbid)

    text_collected = diff_module._collect(text_path)
    assert reads == [text_path]
    assert text_collected.text == "---\nname: shared\n---\nBody\n"
    assert text_collected.fingerprint == hash_bytes(text_data)
    assert text_collected.is_binary is False

    binary_collected = diff_module._collect(binary_path)
    assert reads == [text_path, binary_path]
    assert binary_collected.text is None
    assert binary_collected.is_binary is True
    assert binary_collected.fingerprint == HASH_PREFIX + hashlib.sha256(binary_data).hexdigest()


def test_collect_maps_read_errors_with_existing_reasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "missing.md"
    with pytest.raises(IncompleteTreeError) as missing_error:
        diff_module._collect(missing)
    assert missing_error.value.reason == "disappeared"

    target = tmp_path / "denied.md"
    target.write_text("data", encoding="utf-8")
    orig_read_bytes = Path.read_bytes

    def permission_denied(self: Path) -> bytes:
        if self == target:
            raise PermissionError("denied")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", permission_denied)
    with pytest.raises(IncompleteTreeError) as denied_error:
        diff_module._collect(target)
    assert denied_error.value.reason == "denied"

    def io_error(self: Path) -> bytes:
        if self == target:
            raise OSError("disk trouble")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", io_error)
    with pytest.raises(IncompleteTreeError) as io_failure:
        diff_module._collect(target)
    assert io_failure.value.reason == "io"
