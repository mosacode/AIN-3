"""Versioned prompts live in prompts/<version>/ ; prompts/VERSION names the current one."""

from dataclasses import dataclass

from . import config


@dataclass(frozen=True)
class PromptSet:
    version: str
    agent: str
    extract: str


def current_version() -> str:
    if config.PROMPT_VERSION:
        return config.PROMPT_VERSION
    return (config.PROMPTS_DIR / "VERSION").read_text(encoding="utf-8").strip()


def load(version: str | None = None) -> PromptSet:
    version = version or current_version()
    folder = config.PROMPTS_DIR / version
    if not folder.is_dir() or "/" in version or ".." in version:
        raise FileNotFoundError(f"Unknown prompt version: {version}")
    return PromptSet(
        version=version,
        agent=(folder / "agent.md").read_text(encoding="utf-8"),
        extract=(folder / "extract.md").read_text(encoding="utf-8"),
    )


def available() -> list[str]:
    return sorted(p.name for p in config.PROMPTS_DIR.iterdir() if p.is_dir() and p.name.startswith("v"))
