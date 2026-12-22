"""Documented context/list budgets and the audit matrix behind Doctor (#19).

This module holds only static, dated, sourced facts. Skill Lens never fetches
documentation at runtime, and an agent with no actionable documented threshold
is listed in :data:`BUDGET_EXCLUSIONS` instead of being guessed at.
"""

from __future__ import annotations

from dataclasses import dataclass

CODEX_BUDGET_SOURCE = "https://developers.openai.com/codex/skills"
CLAUDE_BUDGET_SOURCE = "https://code.claude.com/docs/en/skills"
ANTIGRAVITY_BUDGET_SOURCE = "https://antigravity.google/docs/skills/"
GEMINI_BUDGET_SOURCE = "https://geminicli.com/docs/cli/skills/"
KIRO_BUDGET_SOURCE = "https://kiro.dev/docs/skills/"
QODER_BUDGET_SOURCE = "https://docs.qoder.com/cli/Skills"
SOURCE_CHECKED = "2026-12-22"

#: Claude Code's documented fallback per-entry description cap.
CLAUDE_LISTING_DESC_CAP_DEFAULT = 1536


@dataclass(frozen=True, slots=True)
class DocumentedBudget:
    """One vendor-documented budget that Doctor can check without guessing."""

    agent_id: str
    code: str
    rule_id: str
    unit: str
    limit_chars: int | None
    overflow: str
    approximation: str
    source: str
    checked: str = SOURCE_CHECKED


@dataclass(frozen=True, slots=True)
class BudgetExclusion:
    """One registry agent deliberately excluded from numeric budget warnings."""

    agent_id: str
    reason: str
    source: str
    checked: str = SOURCE_CHECKED


DOCUMENTED_BUDGETS: tuple[DocumentedBudget, ...] = (
    DocumentedBudget(
        agent_id="codex",
        code="codex_context_budget",
        rule_id="doctor_codex_context_budget",
        unit="characters",
        limit_chars=8_000,
        overflow=(
            "Codex shortens descriptions first, then may omit skills when the model "
            "context size is unknown; the 8,000-character figure is the documented fallback."
        ),
        approximation=(
            "Skill Lens compares reachable descriptions with the 8,000-character fallback; "
            "the real limit can scale with the model context window."
        ),
        source=CODEX_BUDGET_SOURCE,
    ),
    DocumentedBudget(
        agent_id="claude",
        code="claude_context_budget",
        rule_id="doctor_claude_context_budget",
        unit="characters",
        limit_chars=None,
        overflow=(
            "Claude Code keeps every skill name and may drop descriptions from the listing "
            "when its character budget is exceeded; the default budget scales with context."
        ),
        approximation=(
            "Checked only when the positive fixed-character SLASH_COMMAND_TOOL_CHAR_BUDGET "
            "override is configured; eligible listed descriptions are counted up to the "
            "documented per-entry cap."
        ),
        source=CLAUDE_BUDGET_SOURCE,
    ),
)

BUDGET_EXCLUSIONS: tuple[BudgetExclusion, ...] = (
    BudgetExclusion(
        agent_id="antigravity",
        reason=(
            "Shares a 20,000-token customization pool with other customizations and may "
            "strip descriptions; tokenization and other consumers are unknown, so there is "
            "no fixed character threshold."
        ),
        source=ANTIGRAVITY_BUDGET_SOURCE,
    ),
    BudgetExclusion(
        agent_id="qoder",
        reason="Mentions a prompt budget without a usable fixed character threshold.",
        source=QODER_BUDGET_SOURCE,
    ),
    BudgetExclusion(
        agent_id="gemini",
        reason="No actionable aggregate character threshold identified in checked vendor material.",
        source=GEMINI_BUDGET_SOURCE,
    ),
    BudgetExclusion(
        agent_id="kiro",
        reason="No actionable aggregate character threshold identified in checked vendor material.",
        source=KIRO_BUDGET_SOURCE,
    ),
    BudgetExclusion(
        agent_id="dsh",
        reason="No actionable aggregate character threshold identified in checked vendor material.",
        source="https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md",
    ),
    BudgetExclusion(
        agent_id="grok",
        reason="No actionable aggregate character threshold identified in checked vendor material.",
        source=(
            "https://raw.githubusercontent.com/xai-org/grok-build/main/crates/codegen/"
            "xai-grok-pager/docs/user-guide/08-skills.md"
        ),
    ),
    BudgetExclusion(
        agent_id="omp",
        reason="No actionable aggregate character threshold identified in checked vendor material.",
        source="https://raw.githubusercontent.com/can1357/oh-my-pi/main/docs/skills.md",
    ),
    BudgetExclusion(
        agent_id="opencode",
        reason="No actionable aggregate character threshold identified in checked vendor material.",
        source="https://opencode.ai/docs/skills",
    ),
    BudgetExclusion(
        agent_id="pi",
        reason="No actionable aggregate character threshold identified in checked vendor material.",
        source=(
            "https://github.com/earendil-works/pi/blob/main/packages/coding-agent/"
            "src/core/skills.ts"
        ),
    ),
    BudgetExclusion(
        agent_id="windsurf",
        reason="No actionable aggregate character threshold identified in checked vendor material.",
        source="https://docs.windsurf.com/windsurf/cascade/skills",
    ),
)

BUDGETS_BY_AGENT: dict[str, DocumentedBudget] = {
    entry.agent_id: entry for entry in DOCUMENTED_BUDGETS
}
EXCLUSIONS_BY_AGENT: dict[str, BudgetExclusion] = {
    entry.agent_id: entry for entry in BUDGET_EXCLUSIONS
}


__all__ = [
    "ANTIGRAVITY_BUDGET_SOURCE",
    "BUDGETS_BY_AGENT",
    "BUDGET_EXCLUSIONS",
    "CLAUDE_BUDGET_SOURCE",
    "CLAUDE_LISTING_DESC_CAP_DEFAULT",
    "CODEX_BUDGET_SOURCE",
    "DOCUMENTED_BUDGETS",
    "EXCLUSIONS_BY_AGENT",
    "GEMINI_BUDGET_SOURCE",
    "KIRO_BUDGET_SOURCE",
    "QODER_BUDGET_SOURCE",
    "SOURCE_CHECKED",
    "BudgetExclusion",
    "DocumentedBudget",
]
