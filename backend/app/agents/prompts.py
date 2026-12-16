"""Prompt management (PRD V1.1 section 8.4).

Prompts live as versioned Markdown files under
``app/agents/prompts/<version>/`` and are loaded by name -- never
inlined as string literals in agent code -- so the prompt version
used for a run can be written into the task log and reproduced.
"""

from __future__ import annotations

from pathlib import Path

PROMPT_VERSION = "v1"

_PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


def load_prompt(name: str, version: str = PROMPT_VERSION) -> str:
    """Load ``prompts/<version>/<name>.md``; raises FileNotFoundError
    for an unknown prompt so a typo fails loudly, not silently."""
    path = _PROMPTS_DIR / version / f"{name}.md"
    return path.read_text(encoding="utf-8")
