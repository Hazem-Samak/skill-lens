"""Pinned source references for the installer record checks (issue #15)."""

from __future__ import annotations

COMMIT = "fbf1a44bbc4ba991ba6efdba08580f82dbbb8c75"
_BASE = f"https://github.com/vercel-labs/skills/blob/{COMMIT}"

INSTALLER_LOCK_SOURCE = f"{_BASE}/src/lock/global.ts#L8-L64"
INSTALLER_PIPELINE_SOURCE = f"{_BASE}/src/commands/add/pipeline.ts#L1344-L1446"
INSTALLER_SANITIZE_SOURCE = f"{_BASE}/src/skills/sanitize.ts"
INSTALLER_PLACEMENT_SOURCE = f"{_BASE}/src/agents/installer.ts"
INSTALLER_HASH_SOURCE = f"{_BASE}/src/skills/hash.ts#L6-L65"

__all__ = [
    "COMMIT",
    "INSTALLER_HASH_SOURCE",
    "INSTALLER_LOCK_SOURCE",
    "INSTALLER_PIPELINE_SOURCE",
    "INSTALLER_PLACEMENT_SOURCE",
    "INSTALLER_SANITIZE_SOURCE",
]
