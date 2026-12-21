#!/usr/bin/env python3
"""Reproducible synthetic benchmark for ``skill-lens matrix`` (#14).

Builds a throwaway home with 83 shared-library skills linked through four agent
roots and 600 Codex plugin skills. It times a full matrix pass and counts actual
file opens for every skill document, proving each canonical document is opened
once even through symlink aliases.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from skill_lens.core import paths
from skill_lens.core.matrix import run_matrix
from skill_lens.registry.loader import load_registry

LIBRARY_COUNT = 83
PLUGIN_COUNT = 600
SHARED_LINK_ROOTS = (
    ".claude/skills",
    ".pi/agent/skills",
    ".qoder/skills",
    ".agents/skills",
)


def _write_skill(directory: Path, name: str, description: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    document = f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n"
    (directory / "SKILL.md").write_text(document, encoding="utf-8", newline="")


def build_fixture(home: Path) -> list[str]:
    documents: list[str] = []
    for index in range(LIBRARY_COUNT):
        name = f"library-skill-{index:03d}"
        target = home / ".agents" / "skills" / name
        _write_skill(target, name, f"Library benchmark skill {index:03d}.")
        documents.append(os.path.realpath(str(target / "SKILL.md")))
        for root in SHARED_LINK_ROOTS[:-1]:
            link = home / root / name
            link.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, link, target_is_directory=True)
    for index in range(PLUGIN_COUNT):
        name = f"plugin-skill-{index:03d}"
        directory = home / ".codex" / ".tmp" / "plugins" / "bench" / "skills" / name
        _write_skill(directory, name, f"Plugin benchmark skill {index:03d}.")
        documents.append(os.path.realpath(str(directory / "SKILL.md")))
    return documents


def run_benchmark(*, runs: int, warmup: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="skill-lens-matrix-bench-") as temp:
        home = (Path(temp) / "home").resolve()
        home.mkdir()
        paths.set_sandbox(home)
        os.environ["HOME"] = str(home)
        os.environ.pop("XDG_CONFIG_HOME", None)
        try:
            documents = build_fixture(home)
            registry = load_registry()
            assert len(documents) == LIBRARY_COUNT + PLUGIN_COUNT
            durations: list[float] = []
            for _ in range(max(warmup, 0)):
                run_matrix(home, registry=registry)
            original_open = Path.open
            opens: Counter[str] = Counter()
            report = None

            def tracking_open(self: Path, *args: Any, **kwargs: Any) -> Any:
                opens[os.path.realpath(str(self))] += 1
                return original_open(self, *args, **kwargs)

            try:
                for _ in range(max(runs, 1)):
                    gc.collect()
                    opens.clear()
                    Path.open = tracking_open  # type: ignore[method-assign]
                    started = time.perf_counter()
                    report = run_matrix(home, registry=registry)
                    durations.append((time.perf_counter() - started) * 1000.0)
                    Path.open = original_open  # type: ignore[method-assign]
            finally:
                Path.open = original_open  # type: ignore[method-assign]
            assert report is not None
            skill_opens = {doc: opens.get(doc, 0) for doc in documents}
            return {
                "fixture": {
                    "library": LIBRARY_COUNT,
                    "plugin": PLUGIN_COUNT,
                    "total": LIBRARY_COUNT + PLUGIN_COUNT,
                    "matrix_rows": len(report.rows),
                    "columns": list(report.agents),
                },
                "runs": max(runs, 1),
                "warmup": max(warmup, 0),
                "min_ms": min(durations),
                "median_ms": statistics.median(durations),
                "runs_ms": durations,
                "skill_document_opens": {
                    "total": sum(skill_opens.values()),
                    "max_per_document": max(skill_opens.values(), default=0),
                    "documents_opened_once": sum(1 for count in skill_opens.values() if count == 1),
                    "documents_opened_more": {
                        doc: count for doc, count in skill_opens.items() if count != 1
                    },
                },
                "all_other_opens": sum(
                    count for path, count in opens.items() if path not in skill_opens
                ),
            }
        finally:
            paths.set_sandbox(None)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=1)
    args = parser.parse_args()
    result = run_benchmark(runs=args.runs, warmup=args.warmup)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
