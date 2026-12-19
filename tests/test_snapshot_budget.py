"""Capture budget refusal tests (R01).

Specification reference: FULL_SCREEN_TUI.md §9.1 and the frozen plan
``docs/plans/2026-10-16-snapshot-capture-budget.md``.

Stage H recorded R01: snapshot capture had no byte bound, so a byte-heavy home
could pull an unbounded amount of file content into memory. The fix is an
explicit refusal budget. The total skill payload is measured *before* any payload
byte is read, and an oversized home is refused rather than read.

These tests pin four things the reviewers required:

* the boundary is exact — at the limit is admitted, one byte over is refused;
* the refusal is raised before any payload byte is read;
* only skill payload counts, so captured configuration bytes do not tip it over;
* an unreadable tree still raises ``IncompleteTreeError``, never a budget refusal,
  so pre-existing behaviour is preserved.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import skill_lens.core.snapshot as snapshot_module
from skill_lens.core.discovery import (
    CanonicalResult,
    CanonicalStatus,
    DiscoveredEntry,
    DiscoveryIndex,
)
from skill_lens.core.hasher import IncompleteTreeError
from skill_lens.core.snapshot import (
    DEFAULT_MAX_SNAPSHOT_BYTES,
    SnapshotTooLarge,
    _measure_capture_payload,
    capture_session,
    format_bytes,
)
from tests.fixtures.builders import make_skill

ASSET_BYTES = 4096
SKILL_DIR_NAME = "big-skill"


def _home_with_one_skill(home: Path) -> Path:
    """Create one discoverable skill directory carrying a known-size asset."""
    skill_dir = home / ".claude" / "skills" / SKILL_DIR_NAME
    make_skill(skill_dir, SKILL_DIR_NAME, "A skill with a binary asset.")
    (skill_dir / "asset.bin").write_bytes(b"a" * ASSET_BYTES)
    return skill_dir


def _payload_bytes(skill_dir: Path) -> int:
    """Exact payload the capture loop would read for this one skill."""
    return sum(entry.stat().st_size for entry in skill_dir.iterdir() if entry.is_file())


def _entry(
    *,
    name: str,
    root: Path,
    traversal_complete: bool,
    content_hash: str | None,
    is_file: bool = False,
) -> DiscoveredEntry:
    """A minimal discoverable entry for direct sizing tests."""
    return DiscoveredEntry(
        entrypoint_path=str(root),
        name=name,
        is_file=is_file,
        is_symlink=False,
        canonical=CanonicalResult(
            status=CanonicalStatus.OK,
            entrypoint_path=str(root),
            resolved_path=str(root),
            is_symlink=False,
        ),
        parse=None,
        content_hash=content_hash,
        traversal_complete=traversal_complete,
    )


# --- Boundary behaviour ----------------------------------------------------


def test_payload_over_the_limit_is_refused(mock_home: Path) -> None:
    """One byte over the limit refuses, and the error reports both figures."""
    skill_dir = _home_with_one_skill(mock_home)
    payload = _payload_bytes(skill_dir)
    limit = payload - 1

    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=mock_home,
            cwd=mock_home,
            max_snapshot_bytes=limit,
        )

    error = exc_info.value
    assert error.total_bytes == payload
    assert error.limit_bytes == limit


def test_payload_exactly_at_the_limit_is_admitted(mock_home: Path) -> None:
    """The boundary is inclusive: equal to the limit still captures."""
    skill_dir = _home_with_one_skill(mock_home)
    payload = _payload_bytes(skill_dir)

    snapshot = capture_session(
        generation=1,
        home=mock_home,
        cwd=mock_home,
        max_snapshot_bytes=payload,
    )

    assert snapshot.generation == 1
    assert payload > 0


@pytest.mark.parametrize("budget", [None, 0])
def test_no_limit_means_unbounded(mock_home: Path, budget: int | None) -> None:
    """``None`` and ``0`` both disable the budget entirely."""
    _home_with_one_skill(mock_home)

    snapshot = capture_session(
        generation=1,
        home=mock_home,
        cwd=mock_home,
        max_snapshot_bytes=budget,
    )

    assert snapshot.generation == 1
    # A limit of 1 byte would have refused this home, so the budget is what
    # changed the outcome rather than the payload being trivially small.
    with pytest.raises(SnapshotTooLarge):
        capture_session(generation=2, home=mock_home, cwd=mock_home, max_snapshot_bytes=1)


# --- Ordering: the refusal must precede the read ---------------------------


def test_refusal_precedes_the_capture_phase_read(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pre-flight sizing walk runs, and the capture-phase read never happens.

    ``hash_bytes`` is reached only after the capture loop has read a whole file
    into memory, so making it raise proves the refusal came first. Discovery runs
    earlier and does parse each skill source document; that read is a recorded
    residual and is deliberately not what this test claims to cover.
    """
    skill_dir = _home_with_one_skill(mock_home)
    payload = _payload_bytes(skill_dir)

    sized: list[Path] = []
    real_stat_size = snapshot_module._stat_size

    def recording_stat_size(path: Path) -> int:
        sized.append(path)
        return real_stat_size(path)

    def forbid_hash(data: bytes) -> str:
        raise AssertionError("payload bytes were read before the refusal")

    monkeypatch.setattr(snapshot_module, "_stat_size", recording_stat_size)
    monkeypatch.setattr(snapshot_module, "hash_bytes", forbid_hash)

    with pytest.raises(SnapshotTooLarge):
        capture_session(
            generation=1,
            home=mock_home,
            cwd=mock_home,
            max_snapshot_bytes=payload - 1,
        )

    assert sized, "the pre-flight sizing walk must have run before refusing"


def test_budget_is_enforced_against_the_bytes_actually_read(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file that grows after measuring still cannot carry the capture over.

    The pre-flight figure is forced low here, standing in for a file that grew
    between the measurement and the read — including the case a normalised
    fingerprint cannot see, where LF becomes CRLF and the raw bytes double while
    the hash is unchanged.
    """
    skill_dir = _home_with_one_skill(mock_home)
    payload = _payload_bytes(skill_dir)

    monkeypatch.setattr(
        snapshot_module, "_measure_capture_payload", lambda index, **kwargs: (1, True)
    )

    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=mock_home,
            cwd=mock_home,
            max_snapshot_bytes=payload - 1,
        )

    assert exc_info.value.total_bytes >= payload
    assert exc_info.value.limit_bytes == payload - 1


# --- Accounting: payload only ---------------------------------------------


def test_configuration_bytes_do_not_count_toward_the_budget(mock_home: Path) -> None:
    """A settings file larger than the whole payload must not tip the budget."""
    skill_dir = _home_with_one_skill(mock_home)
    payload = _payload_bytes(skill_dir)

    settings = mock_home / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"pad": "x" * (payload * 4)}), encoding="utf-8")
    assert settings.stat().st_size > payload

    snapshot = capture_session(
        generation=1,
        home=mock_home,
        cwd=mock_home,
        max_snapshot_bytes=payload,
    )

    assert snapshot.generation == 1


def test_standalone_file_entry_is_sized_as_one_file(tmp_path: Path) -> None:
    """A standalone skill document is sized as a single file, not walked as a directory."""
    document = tmp_path / "solo.md"
    document.write_text("x" * 64, encoding="utf-8")
    index = DiscoveryIndex(
        home=str(tmp_path),
        cwd=str(tmp_path),
        entries=[
            _entry(
                name="solo",
                root=document,
                traversal_complete=True,
                content_hash="sha256:" + "0" * 64,
                is_file=True,
            ),
        ],
    )

    total, sized_all = _measure_capture_payload(index)

    assert sized_all is True
    assert total == 64


# --- Preserved behaviour: incomplete trees --------------------------------


def test_unmeasurable_entry_suppresses_the_refusal(tmp_path: Path) -> None:
    """An entry the capture loop cannot size reports ``sized_all=False``."""
    root = tmp_path / "incomplete"
    root.mkdir()
    (root / "SKILL.md").write_text("body", encoding="utf-8")
    index = DiscoveryIndex(
        home=str(tmp_path),
        cwd=str(tmp_path),
        entries=[
            _entry(name="incomplete", root=root, traversal_complete=False, content_hash=None),
        ],
    )

    total, sized_all = _measure_capture_payload(index)

    assert sized_all is False
    assert total == 0


def test_incomplete_tree_still_raises_incomplete_tree_error(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tree that cannot be read keeps its own error, even under a tiny budget."""
    skill_dir = _home_with_one_skill(mock_home)
    index = DiscoveryIndex(
        home=str(mock_home),
        cwd=str(mock_home),
        entries=[
            _entry(
                name=SKILL_DIR_NAME,
                root=skill_dir,
                traversal_complete=False,
                content_hash=None,
            ),
        ],
    )
    monkeypatch.setattr(snapshot_module, "live_discovery", lambda **kwargs: index)

    with pytest.raises(IncompleteTreeError):
        capture_session(generation=1, home=mock_home, cwd=mock_home, max_snapshot_bytes=1)


# --- The refusal message ---------------------------------------------------


def test_refusal_message_never_suggests_a_retry() -> None:
    """Retrying an unchanged oversized home cannot help, so the text must not say so."""
    error = SnapshotTooLarge(total_bytes=300 * 1024 * 1024, limit_bytes=256 * 1024 * 1024)
    message = str(error)

    assert "retry" not in message.lower()
    assert "300.0 MiB" in message
    assert "256.0 MiB" in message
    assert "--max-snapshot-bytes" in message


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, "0 B"),
        (512, "512 B"),
        (2048, "2.0 KiB"),
        (256 * 1024 * 1024, "256.0 MiB"),
    ],
)
def test_format_bytes(count: int, expected: str) -> None:
    assert format_bytes(count) == expected


def test_default_budget_is_256_mib() -> None:
    """The documented default is a stable, reviewable number."""
    assert DEFAULT_MAX_SNAPSHOT_BYTES == 256 * 1024 * 1024


def test_snapshot_module_exports_the_budget_api() -> None:
    """The public surface the CLI and TUI rely on stays exported."""
    exported: Any = snapshot_module.__all__
    for name in ("DEFAULT_MAX_SNAPSHOT_BYTES", "SnapshotTooLarge", "format_bytes"):
        assert name in exported


# --- #37: preflight before payload build -----------------------------------


def _forbid_payload_work(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("payload parse or hash ran before refusal")

    import skill_lens.core.discovery as discovery_module

    monkeypatch.setattr(discovery_module, "parse_skill", forbidden)
    monkeypatch.setattr(discovery_module, "hash_path", forbidden)
    monkeypatch.setattr(discovery_module, "hash_path_bounded", forbidden)
    monkeypatch.setattr(snapshot_module, "hash_bytes", forbidden)


def test_oversized_shared_library_refuses_before_parse_hash_or_read(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.fixtures.builders import symlink

    home = mock_home.resolve()
    shared = home / ".agents" / "skills" / "shared"
    make_skill(shared, "shared", "Shared payload.")
    (shared / "asset.bin").write_bytes(b"a" * ASSET_BYTES)
    for relative in (".claude/skills/shared", ".pi/agent/skills/shared"):
        symlink(shared, home / relative)
    payload = _payload_bytes(shared)
    _forbid_payload_work(monkeypatch)

    opened_for_read: list[Path] = []
    orig_open = Path.open

    class NoRead:
        def __init__(self, handle: Any) -> None:
            self._handle = handle

        def __enter__(self) -> Any:
            self._handle.__enter__()
            return self

        def __exit__(self, *args: Any) -> Any:
            return self._handle.__exit__(*args)

        def read(self, *args: Any) -> bytes:
            raise AssertionError(f"payload bytes were read before refusal: {self._path}")

        def __getattr__(self, name: str) -> Any:
            return getattr(self._handle, name)

    def guarded_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        handle = orig_open(self, *args, **kwargs)
        if str(self).startswith(str(shared)):
            opened_for_read.append(self)
            wrapper = NoRead(handle)
            wrapper._path = self
            return wrapper
        return handle

    monkeypatch.setattr(Path, "open", guarded_open)
    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=payload - 1,
        )
    assert exc_info.value.total_bytes == payload
    assert exc_info.value.limit_bytes == payload - 1
    assert opened_for_read, "sizing probes should inspect the canonical files"


def test_oversized_standalone_refuses_before_parse_hash_or_read(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    document = home / ".gemini" / "config" / "skills" / "solo.md"
    document.parent.mkdir(parents=True)
    document.write_text(
        "---\nname: solo\ndescription: Standalone payload.\n---\n" + ("x" * ASSET_BYTES),
        encoding="utf-8",
    )
    payload = document.stat().st_size
    _forbid_payload_work(monkeypatch)
    orig_open = Path.open

    class NoRead:
        def __init__(self, handle: Any) -> None:
            self._handle = handle

        def __enter__(self) -> Any:
            self._handle.__enter__()
            return self

        def __exit__(self, *args: Any) -> Any:
            return self._handle.__exit__(*args)

        def read(self, *args: Any) -> bytes:
            raise AssertionError("standalone payload bytes were read before refusal")

        def __getattr__(self, name: str) -> Any:
            return getattr(self._handle, name)

    def guarded_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        handle = orig_open(self, *args, **kwargs)
        return NoRead(handle) if self == document else handle

    monkeypatch.setattr(Path, "open", guarded_open)
    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=payload - 1,
        )
    assert exc_info.value.total_bytes == payload
    assert exc_info.value.limit_bytes == payload - 1


@pytest.mark.parametrize(
    ("big_name", "denied_name"),
    [("a-big", "z-denied"), ("a-denied", "z-big")],
)
def test_unreadable_file_wins_over_oversized_skill_in_both_orders(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    big_name: str,
    denied_name: str,
) -> None:
    home = mock_home.resolve()
    big = home / ".claude" / "skills" / big_name
    make_skill(big, big_name, "Big skill.")
    (big / "asset.bin").write_bytes(b"x" * ASSET_BYTES)
    denied = home / ".claude" / "skills" / denied_name
    make_skill(denied, denied_name, "Denied skill.")
    secret = denied / "secret.txt"
    secret.write_text("secret\n", encoding="utf-8")
    _forbid_payload_work(monkeypatch)
    orig_open = Path.open

    def guarded_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == secret and args and "r" in str(args[0]):
            raise PermissionError(13, "Permission denied", str(secret))
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    with pytest.raises(IncompleteTreeError) as exc_info:
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=64,
        )
    assert exc_info.value.reason == "denied"


@pytest.mark.parametrize("denied_first", [False, True])
def test_unreadable_directory_wins_over_oversized_skill_in_both_orders(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    denied_first: bool,
) -> None:
    from tests.fixtures.oshelpers import deny_read, restore_read

    home = mock_home.resolve()
    big = home / ".claude" / "skills" / ("a-big" if not denied_first else "z-big")
    make_skill(big, big.name, "Big skill.")
    (big / "asset.bin").write_bytes(b"x" * ASSET_BYTES)
    denied = home / ".claude" / "skills" / ("a-denied" if denied_first else "z-denied")
    make_skill(denied, denied.name, "Denied skill.")
    child = denied / "locked"
    child.mkdir()
    (child / "secret.txt").write_text("secret\n", encoding="utf-8")
    _forbid_payload_work(monkeypatch)
    deny_read(child)
    try:
        with pytest.raises(IncompleteTreeError) as exc_info:
            capture_session(generation=1, home=home, cwd=home, max_snapshot_bytes=64)
        assert exc_info.value.reason == "denied"
    finally:
        restore_read(child, 0o755)


def test_growth_after_sizing_with_crlf_is_refused_without_unbounded_read(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    document = home / ".gemini" / "config" / "skills" / "solo.md"
    document.parent.mkdir(parents=True)
    original_text = "---\nname: solo\ndescription: Growing.\n---\n" + ("line\n" * 400)
    document.write_text(original_text, encoding="utf-8", newline="")
    original_size = document.stat().st_size
    limit = original_size + 64
    grown = False
    real_stat_size = snapshot_module._stat_size

    def stat_then_grow(path: Path) -> int:
        nonlocal grown
        size = real_stat_size(path)
        if path == document and not grown:
            grown = True
            document.write_bytes(original_text.replace("\n", "\r\n").encode("utf-8"))
        return size

    monkeypatch.setattr(snapshot_module, "_stat_size", stat_then_grow)
    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=limit,
        )
    assert grown
    assert exc_info.value.limit_bytes == limit
    assert exc_info.value.total_bytes > limit


def test_file_added_after_measurement_is_detected_at_capture_boundary(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_lens.core.snapshot import SnapshotChanged

    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "deploy"
    make_skill(skill, "deploy", "Deploy skill.")
    original_measure = snapshot_module._measure_capture_payload

    def measure_then_add(index: Any, *, cancelled: Any = None, **kwargs: Any) -> tuple[int, bool]:
        result = original_measure(index, cancelled=cancelled, **kwargs)
        (skill / "late.txt").write_text("added during capture\n", encoding="utf-8")
        return result

    monkeypatch.setattr(snapshot_module, "_measure_capture_payload", measure_then_add)
    with pytest.raises(SnapshotChanged):
        capture_session(generation=1, home=home, cwd=home, max_snapshot_bytes=1_000_000)


def test_cancellation_during_sizing_aborts_before_publication(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_lens.core.cancellation import CaptureCancelled

    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "deploy"
    make_skill(skill, "deploy", "Deploy skill.")
    (skill / "asset.bin").write_bytes(b"x" * 64)
    real_stat_size = snapshot_module._stat_size
    calls = 0

    def counting_stat_size(path: Path) -> int:
        nonlocal calls
        calls += 1
        return real_stat_size(path)

    monkeypatch.setattr(snapshot_module, "_stat_size", counting_stat_size)
    with pytest.raises(CaptureCancelled):
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=1_000_000,
            cancelled=lambda: calls >= 1,
        )
    assert calls == 1


def test_loose_markdown_qualification_is_bounded_and_counts_valid_file(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    pi_root = home / ".pi" / "agent" / "skills"
    incidental = pi_root / "README.md"
    incidental.parent.mkdir(parents=True)
    incidental.write_text("# Notes\n" + ("padding " * 200_000), encoding="utf-8")
    qualified = pi_root / "loose.md"
    qualified.write_text(
        "---\nname: loose\ndescription: Loose skill.\n---\n" + ("body " * 4000),
        encoding="utf-8",
    )
    payload = qualified.stat().st_size
    assert incidental.stat().st_size > 1_000_000
    _forbid_payload_work(monkeypatch)
    orig_open = Path.open
    bytes_read = {"incidental": 0, "qualified": 0}

    class CountingHandle:
        def __init__(self, handle: Any, key: str) -> None:
            self._handle = handle
            self._key = key

        def __enter__(self) -> Any:
            self._handle.__enter__()
            return self

        def __exit__(self, *args: Any) -> Any:
            return self._handle.__exit__(*args)

        def read(self, *args: Any) -> bytes:
            chunk: bytes = self._handle.read(*args)
            bytes_read[self._key] += len(chunk)
            return chunk

        def __getattr__(self, name: str) -> Any:
            return getattr(self._handle, name)

    def guarded_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        handle = orig_open(self, *args, **kwargs)
        if self == incidental:
            return CountingHandle(handle, "incidental")
        if self == qualified:
            return CountingHandle(handle, "qualified")
        return handle

    monkeypatch.setattr(Path, "open", guarded_open)
    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=payload - 1,
        )
    assert exc_info.value.total_bytes == payload
    assert exc_info.value.limit_bytes == payload - 1
    assert bytes_read["incidental"] <= 4096
    # Capture scans the file once and replays the header in one bounded chunk;
    # the body itself is never read twice.
    assert bytes_read["qualified"] <= payload + 4096


def test_loose_markdown_malformed_utf8_beyond_header_is_not_admitted(mock_home: Path) -> None:
    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "broken.md"
    document.parent.mkdir(parents=True)
    document.write_bytes(
        b"---\nname: broken\ndescription: Broken bytes.\n---\n" + (b"body\n" * 20000) + b"\xff"
    )
    snapshot = capture_session(generation=1, home=home, cwd=home, max_snapshot_bytes=2_000_000)
    assert all("broken.md" not in entry.entrypoint_path for entry in snapshot.index.entries)
    assert snapshot.files == {}


def test_same_size_change_with_restored_timestamp_is_rejected(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from skill_lens.core.snapshot import SnapshotChanged

    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "deploy"
    make_skill(skill, "deploy", "Deploy skill.")
    asset = skill / "asset.bin"
    asset.write_bytes(b"aaaa")
    stat_before = asset.stat()
    mutated = False
    original_scan = snapshot_module.build_scan_report

    def mutate_after_capture(*args: Any, **kwargs: Any) -> Any:
        nonlocal mutated
        report = original_scan(*args, **kwargs)
        if not mutated:
            mutated = True
            asset.write_bytes(b"bbbb")
            os.utime(asset, ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns))
        return report

    monkeypatch.setattr(snapshot_module, "build_scan_report", mutate_after_capture)
    with pytest.raises(SnapshotChanged):
        capture_session(generation=1, home=home, cwd=home, max_snapshot_bytes=1_000_000)
    assert mutated


def test_cancellation_during_validation_aborts_before_publication(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_lens.core.cancellation import CaptureCancelled

    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "deploy"
    make_skill(skill, "deploy", "Deploy skill.")
    calls = 0
    original_equal = snapshot_module._fresh_bytes_equal

    def track_equal(*args: Any, **kwargs: Any) -> bool:
        nonlocal calls
        calls += 1
        return original_equal(*args, **kwargs)

    monkeypatch.setattr(snapshot_module, "_fresh_bytes_equal", track_equal)
    with pytest.raises(CaptureCancelled):
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=1_000_000,
            cancelled=lambda: calls >= 1,
        )
    assert calls >= 1


def test_loose_markdown_tiny_limit_still_qualifies_before_refusal(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "draft.md"
    document.parent.mkdir(parents=True)
    document.write_text(
        "---\nname: draft\ndescription: Draft skill.\n---\n# Body\n",
        encoding="utf-8",
    )
    payload = document.stat().st_size
    _forbid_payload_work(monkeypatch)
    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=2,
        )
    assert exc_info.value.total_bytes == payload
    assert exc_info.value.limit_bytes == 2


def test_loose_markdown_header_spanning_chunks_is_admitted(mock_home: Path) -> None:
    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "wide.md"
    document.parent.mkdir(parents=True)
    description = "d" * 70_000
    document.write_text(
        f"---\nname: wide\ndescription: {description}\n---\n# Body\n",
        encoding="utf-8",
    )
    payload = document.stat().st_size
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=payload,
    )
    entry = next(e for e in snapshot.index.entries if e.name == "wide")
    assert entry.parse is not None
    assert entry.parse.description == description
    assert entry.parse.status.value == "valid"


def test_loose_markdown_unclosed_long_header_is_omitted(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_lens.core.discovery import MAX_STANDALONE_QUALIFICATION_BYTES

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "cutoff.md"
    document.parent.mkdir(parents=True)
    with document.open("wb") as handle:
        handle.write(b"---\nname: cutoff\ndescription: Never closes\n")
        handle.truncate(MAX_STANDALONE_QUALIFICATION_BYTES + 4096)
    _forbid_payload_work(monkeypatch)
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=1024,
    )
    assert snapshot.index.entries == ()
    assert snapshot.files == {}


def test_loose_markdown_unfinished_trailing_fence_is_not_admitted(mock_home: Path) -> None:
    from skill_lens.core.discovery import discover

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    document.write_bytes(b"---\ndescription: ok\n#" + b"x" * 1_100_000 + b"\n---wrong\n")
    live = discover(home=home, cwd=home)
    assert all("README.md" not in entry.entrypoint_path for entry in live.entries)
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=1024,
    )
    assert snapshot.index.entries == ()
    assert snapshot.files == {}


def test_loose_markdown_unfinished_line_at_chunk_boundary_is_not_admitted(mock_home: Path) -> None:
    from skill_lens.core.discovery import discover

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    prefix = b"---\ndescription: ok\n#"
    padding = b"x" * (65540 - len(prefix) - 1 - 3)
    content = prefix + padding + b"\n---wrong\n"
    assert content[:65540].endswith(b"---")
    assert content[65540:].startswith(b"wrong")
    document.write_bytes(content)
    live = discover(home=home, cwd=home)
    assert all("README.md" not in entry.entrypoint_path for entry in live.entries)
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=1024,
    )
    assert snapshot.index.entries == ()
    assert snapshot.files == {}


def test_loose_markdown_long_invalid_header_is_omitted(mock_home: Path) -> None:
    from skill_lens.core.discovery import discover

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    document.write_bytes(b"---\nname: invalid\n#" + b"x" * 1_100_000 + b"\n---\n")
    live = discover(home=home, cwd=home)
    assert all("README.md" not in entry.entrypoint_path for entry in live.entries)
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=1024,
    )
    assert snapshot.index.entries == ()
    assert snapshot.files == {}


def test_loose_markdown_valid_header_over_qualification_bound_is_admitted(mock_home: Path) -> None:
    from skill_lens.core.discovery import MAX_STANDALONE_QUALIFICATION_BYTES, discover

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    padding = "x" * (MAX_STANDALONE_QUALIFICATION_BYTES + 4096)
    content = (
        f"---\nname: long-header\ndescription: Long but valid.\n# {padding}\n---\n# Body\n"
    ).encode()
    document.write_bytes(content)
    live = discover(home=home, cwd=home)
    assert any(entry.name == "README" for entry in live.entries)
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=len(content),
    )
    entry = next(entry for entry in snapshot.index.entries if entry.name == "README")
    assert entry.parse is not None
    assert entry.parse.description == "Long but valid."
    assert entry.parse.frontmatter_name == "long-header"


@pytest.mark.parametrize(
    "content",
    [
        "\ufeff\ufeff---\ndescription: ok\n---\n",
        "---\u2028description: ok\u2028---\u2028",
        "---\ndescription: ok\n---",
    ],
    ids=["double-bom", "unicode-linebreaks", "closing-at-eof"],
)
def test_loose_markdown_bom_and_linebreaks_match_live_qualification(
    mock_home: Path, content: str
) -> None:
    from skill_lens.core.discovery import discover

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    document.write_bytes(content.encode())
    live = discover(home=home, cwd=home)
    assert any(entry.name == "README" for entry in live.entries)
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=1_000_000,
    )
    entry = next(entry for entry in snapshot.index.entries if entry.name == "README")
    assert entry.parse is not None
    assert entry.parse.description == "ok"


@pytest.mark.parametrize(
    ("frontmatter", "expected"),
    [
        (
            "defaults: &defaults\n  description: from base\n<<: *defaults\n",
            True,
        ),
        ("description: ok\nother: *missing\n", False),
        ("description: ok\nother: !foo text\n", False),
        ("base: &b ok\ndescription: *b\n", True),
        ("base: &b description\n*b: ok\n", True),
        ("a: &x ok\nb: &x nope\ndescription: *x\n", False),
        ("description: true\n", False),
        ("description: 42\n", True),
        ("description: ok\n\t\nname: abc\n", False),
        ("description: |\n    \n  text\n", False),
    ],
    ids=[
        "merge-key",
        "invalid-alias",
        "unknown-tag",
        "alias-value",
        "alias-key",
        "duplicate-anchor",
        "boolean-description",
        "numeric-description",
        "tab-only-line",
        "indented-block-scalar-line",
    ],
)
def test_loose_markdown_yaml_semantics_match_live_qualification(
    mock_home: Path, frontmatter: str, expected: bool
) -> None:
    from skill_lens.core.discovery import discover

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    document.write_text(f"---\n{frontmatter}---\n# Body\n", encoding="utf-8")
    live = discover(home=home, cwd=home)
    live_present = any(entry.name == "README" for entry in live.entries)
    assert live_present is expected
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=1024,
    )
    captured = [entry for entry in snapshot.index.entries if entry.name == "README"]
    if expected:
        assert len(captured) == 1
        assert captured[0].parse is not None
        assert captured[0].parse.description is not None
    else:
        assert captured == []
        assert snapshot.files == {}
        tiny = capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=1,
        )
        assert tiny.index.entries == ()
        assert tiny.files == {}


def test_loose_markdown_mixed_whitespace_before_closing_fence_matches_live(
    mock_home: Path,
) -> None:
    from skill_lens.core.discovery import discover

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    document.write_bytes(b"---\ndescription: Hello\n" + b" \t" * 515 + b"---\n")
    live = discover(home=home, cwd=home)
    assert any(entry.name == "README" for entry in live.entries)
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=document.stat().st_size,
    )
    entry = next(entry for entry in snapshot.index.entries if entry.name == "README")
    assert entry.parse is not None
    assert entry.parse.description == "Hello"
    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=1,
        )
    assert exc_info.value.total_bytes == document.stat().st_size


def test_loose_markdown_merge_key_qualifies_before_tiny_limit_refusal(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    document.write_text(
        "---\ndefaults: &defaults\n  description: from base\n<<: *defaults\n---\n# Body\n",
        encoding="utf-8",
    )
    payload = document.stat().st_size
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        max_snapshot_bytes=payload,
    )
    entry = next(entry for entry in snapshot.index.entries if entry.name == "README")
    assert entry.parse is not None
    assert entry.parse.description == "from base"
    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=1,
        )
    assert exc_info.value.total_bytes == payload
    assert exc_info.value.limit_bytes == 1


def test_loose_markdown_whitespace_only_line_keeps_memory_bounded(
    mock_home: Path,
) -> None:
    import tracemalloc

    from skill_lens.core import discovery as discovery_module

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    document.write_bytes(b"---\n" + b" " * (2 * 1024 * 1024) + b"\n---\n")
    tracemalloc.start()
    try:
        qualified = discovery_module._qualified_standalone_prefix_capture(
            document, discovery_module.MAX_STANDALONE_QUALIFICATION_BYTES
        )
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert qualified is False
    assert peak < 1_000_000


def test_loose_markdown_malformed_small_header_is_omitted(mock_home: Path) -> None:
    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "unclosed.md"
    document.parent.mkdir(parents=True)
    document.write_text("---\nname: unclosed\ndescription: Missing close\n", encoding="utf-8")
    snapshot = capture_session(generation=1, home=home, cwd=home, max_snapshot_bytes=1_000_000)
    assert snapshot.index.entries == ()
    assert snapshot.files == {}


def test_loose_markdown_unclosed_header_at_eof_without_newline_is_omitted(mock_home: Path) -> None:
    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "unclosed.md"
    document.parent.mkdir(parents=True)
    document.write_text("---\ndescription: ok", encoding="utf-8")
    snapshot = capture_session(generation=1, home=home, cwd=home, max_snapshot_bytes=1024)
    assert snapshot.index.entries == ()
    assert snapshot.files == {}


def test_cancellation_during_long_loose_markdown_probe_aborts(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_lens.core.cancellation import CaptureCancelled

    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "README.md"
    document.parent.mkdir(parents=True)
    document.write_bytes(b"---\ndescription: ok\n#" + b"x" * 200_000 + b"\n---\n# Body\n")
    reads = _count_path_reads(monkeypatch, {document})
    with pytest.raises(CaptureCancelled):
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=1_000_000,
            cancelled=lambda: reads.get(document, 0) >= 4096,
        )
    assert 4096 <= reads.get(document, 0) < document.stat().st_size


def test_loose_markdown_bom_crlf_header_qualifies_in_capture(mock_home: Path) -> None:
    home = mock_home.resolve()
    document = home / ".pi" / "agent" / "skills" / "bom.md"
    document.parent.mkdir(parents=True)
    document.write_bytes(
        "\ufeff---\r\nname: bom\ndescription: BOM and CRLF.\r\n---\r\n# Body\r\n".encode()
    )
    snapshot = capture_session(generation=1, home=home, cwd=home, max_snapshot_bytes=1_000_000)
    entry = next(e for e in snapshot.index.entries if e.name == "bom")
    assert entry.parse is not None
    assert entry.parse.frontmatter_name == "bom"
    assert entry.parse.description == "BOM and CRLF."


def test_retargeted_link_during_capture_is_rejected_at_validation(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_lens.core.snapshot import SnapshotChanged
    from tests.fixtures.builders import symlink

    home = mock_home.resolve()
    target_a = home / ".agents" / "skills" / "first"
    target_b = home / ".agents" / "skills" / "second"
    make_skill(target_a, "first", "First target.")
    make_skill(target_b, "second", "Second target.")
    link = home / ".claude" / "skills" / "current"
    symlink(target_a, link)
    retargeted = False
    original_scan = snapshot_module.build_scan_report

    def retarget_after_capture(*args: Any, **kwargs: Any) -> Any:
        nonlocal retargeted
        report = original_scan(*args, **kwargs)
        if not retargeted:
            retargeted = True
            link.unlink()
            symlink(target_b, link)
        return report

    monkeypatch.setattr(snapshot_module, "build_scan_report", retarget_after_capture)
    with pytest.raises(SnapshotChanged):
        capture_session(generation=1, home=home, cwd=home, max_snapshot_bytes=1_000_000)
    assert retargeted


def test_file_removed_during_capture_is_rejected_at_validation(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_lens.core.snapshot import SnapshotChanged

    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "deploy"
    make_skill(skill, "deploy", "Deploy skill.")
    asset = skill / "asset.bin"
    asset.write_bytes(b"asset")
    removed = False
    original_scan = snapshot_module.build_scan_report

    def remove_after_capture(*args: Any, **kwargs: Any) -> Any:
        nonlocal removed
        report = original_scan(*args, **kwargs)
        if not removed:
            removed = True
            asset.unlink()
        return report

    monkeypatch.setattr(snapshot_module, "build_scan_report", remove_after_capture)
    with pytest.raises(SnapshotChanged):
        capture_session(generation=1, home=home, cwd=home, max_snapshot_bytes=1_000_000)
    assert removed


def test_growth_after_sizing_bounds_first_pass_parse_and_hash_reads(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "toggle"
    skill.mkdir(parents=True)
    document = skill / "SKILL.md"
    document.write_text("---\nname: toggle\n---\n", encoding="utf-8")
    grown = False
    real_stat_size = snapshot_module._stat_size

    def stat_then_grow(path: Path) -> int:
        nonlocal grown
        size = real_stat_size(path)
        if path == document and not grown:
            grown = True
            document.write_bytes(b"x" * 1_000_024)
        return size

    monkeypatch.setattr(snapshot_module, "_stat_size", stat_then_grow)
    reads = _count_path_reads(monkeypatch, {document})
    with pytest.raises(SnapshotTooLarge) as exc_info:
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=128,
        )
    assert grown
    assert exc_info.value.limit_bytes == 128
    assert reads.get(document, 0) <= 129


@pytest.mark.parametrize("late_size", [1_000_024, 4096])
def test_new_skill_during_doctor_is_rejected_before_payload_reads(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch, late_size: int
) -> None:
    from skill_lens.core.snapshot import SnapshotChanged

    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "toggle"
    make_skill(skill, "toggle", "Toggle skill.")
    late = home / ".claude" / "skills" / "late"
    late_document = late / "SKILL.md"
    added = False
    original_doctor = snapshot_module.run_doctor

    def add_after_doctor(*args: Any, **kwargs: Any) -> Any:
        nonlocal added
        report = original_doctor(*args, **kwargs)
        if not added:
            added = True
            late.mkdir(parents=True)
            late_document.write_bytes(b"x" * late_size)
        return report

    monkeypatch.setattr(snapshot_module, "run_doctor", add_after_doctor)
    reads = _count_path_reads(monkeypatch, {late_document})
    with pytest.raises(SnapshotChanged):
        capture_session(
            generation=1,
            home=home,
            cwd=home,
            max_snapshot_bytes=1_000_000,
        )
    assert added
    assert reads.get(late_document, 0) == 0


def test_validation_fallback_parse_and_hash_are_bounded(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_lens.core.discovery import SkillPayloadTooLarge, discover

    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "toggle"
    make_skill(skill, "toggle", "Toggle skill.")
    document = skill / "SKILL.md"
    assert document.stat().st_size > 64
    reads = _count_path_reads(monkeypatch, {document})
    with pytest.raises(SkillPayloadTooLarge) as exc_info:
        discover(
            home=home,
            cwd=home,
            capture_validate=lambda *_args: None,
            capture_limit=64,
        )
    assert exc_info.value.limit_bytes == 64
    assert reads.get(document, 0) <= 65


def _count_path_reads(
    monkeypatch: pytest.MonkeyPatch, paths_to_count: set[Path]
) -> dict[Path, int]:
    original_open = Path.open
    reads: dict[Path, int] = {}

    class CountingHandle:
        def __init__(self, handle: Any, path: Path) -> None:
            self._handle = handle
            self._path = path

        def __enter__(self) -> Any:
            self._handle.__enter__()
            return self

        def __exit__(self, *args: Any) -> Any:
            return self._handle.__exit__(*args)

        def read(self, *args: Any) -> bytes:
            chunk: bytes = self._handle.read(*args)
            reads[self._path] = reads.get(self._path, 0) + len(chunk)
            return chunk

        def __getattr__(self, name: str) -> Any:
            return getattr(self._handle, name)

    def guarded_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        handle = original_open(self, *args, **kwargs)
        if self in paths_to_count:
            return CountingHandle(handle, self)
        return handle

    monkeypatch.setattr(Path, "open", guarded_open)
    return reads
