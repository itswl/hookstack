"""What the door teaches: one guide and a few procedures, read from this package.

Served over MCP as a resource and as prompts, and listed by the CLI. Kept as
plain files beside the code because they ARE part of the code's contract: a
skill that says `approve` takes four arguments is a bug, and it lives where the
test that reads the catalogue can also read it.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent / "content"
GUIDE_URI = "hookstack://guide"
SKILL_URI = "hookstack://skills/"
# What each procedure is for, as an MCP client lists it.
SKILLS: dict[str, str] = {
    "work-the-queue": "One pass as the stack's agent: settle what is yours, hand the rest to people with the reason.",
    "investigate-an-alert": "Look into one alert end to end from its key or trace, and decide what happens next.",
    "shift-review": "Write the handover brief: what people and agents did, what is waiting, what is broken.",
    "tune-the-loop": "A periodic pass to interrupt people less: labels, standing verdicts, runbooks — with evidence.",
}
# The arguments each procedure is started with, beside whatever the caller says.
SKILL_ARGS: dict[str, tuple[tuple[str, str], ...]] = {
    "work-the-queue": (("hours", "how far back to look; default is whatever the queue holds"),),
    "investigate-an-alert": (("key", "the item's key from list_work, or any handle the pipe left"),),
    "shift-review": (("hours", "how far back; 24 by default"),),
    "tune-the-loop": (("node", "which investigator node's runbooks to tend; the only one if unnamed"),),
}


@lru_cache(maxsize=1)
def _skill_files() -> dict[str, Path]:
    """Each procedure's file, found on disk at first use.

    A name that comes from a caller — an MCP resource URI, a prompt's name — is
    only ever a KEY into this, never a piece of a path. So a caller can name a
    procedure that exists or nothing, and no file outside `content/skills` is
    reachable through one, whatever it sends.
    """
    return {path.stem: path for path in sorted((HERE / "skills").glob("*.md"), key=lambda path: path.stem)}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def guide() -> str:
    return _read(HERE / "guide.md")


def skill(name: str) -> str | None:
    """One procedure's text, or None when there is no such procedure."""
    path = _skill_files().get(name)
    return None if path is None else _read(path)


def skill_names() -> tuple[str, ...]:
    return tuple(_skill_files())


def resources() -> list[dict[str, Any]]:
    """The guide and each procedure, as MCP lists resources."""
    out = [
        {
            "uri": GUIDE_URI,
            "name": "hookstack: the guide",
            "title": "Working hookstack as an agent",
            "description": "The words, the rungs, how to work the queue and what is never an agent's to do.",
            "mimeType": "text/markdown",
        }
    ]
    for name in skill_names():
        out.append(
            {
                "uri": SKILL_URI + name,
                "name": f"hookstack: {name}",
                "title": _title(name),
                "description": SKILLS.get(name, ""),
                "mimeType": "text/markdown",
            }
        )
    return out


def read_resource(uri: str) -> tuple[str, str] | None:
    """(mimeType, text) for a resource URI, or None when there is no such one."""
    if uri == GUIDE_URI:
        return "text/markdown", guide()
    if uri.startswith(SKILL_URI):
        text = skill(uri[len(SKILL_URI) :])
        return ("text/markdown", text) if text is not None else None
    return None


def prompts() -> list[dict[str, Any]]:
    """Each procedure as an MCP prompt."""
    return [
        {
            "name": name,
            "title": _title(name),
            "description": SKILLS.get(name, ""),
            "arguments": [
                {"name": arg, "description": help, "required": False} for arg, help in SKILL_ARGS.get(name, ())
            ],
        }
        for name in skill_names()
    ]


def prompt(name: str, arguments: dict[str, str] | None = None) -> dict[str, Any] | None:
    """One procedure as its first message, or None when there is no such one."""
    text = skill(name)
    if text is None:
        return None
    given = [f"{arg}: {value}" for arg, value in (arguments or {}).items() if str(value or "").strip()]
    body = text if not given else f"{text.rstrip()}\n\n## Given\n\n" + "\n".join(given)
    return {
        "description": SKILLS.get(name, _title(name)),
        "messages": [{"role": "user", "content": {"type": "text", "text": body}}],
    }


def _title(name: str) -> str:
    first = skill(name)
    return (first or name).splitlines()[0].lstrip("# ").strip() if first else name
