"""Local-only user profile facts (`profile.toml` or `[profile]` in `config.toml`).

Allows self-referential requests ("email myself", "send to my email", "use my name",
"envíame un correo") to resolve accurately without speech-to-text garbling email
addresses.

Privacy guarantees:
  - Stored strictly in the user's local config directory (never committed or uploaded).
  - Injected into planner context ONLY when the current goal actually mentions a
    self-reference ("myself", "my email", "mi correo", "my name", etc.).
  - Never persisted into shipped or personal workflow/app-map stores (workflows.py
    independently blocks any email/PII).
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

_SELF_REF_RE = re.compile(
    r"\b(?:myself|my\s+self|to\s+me|for\s+me|my\s+e-?mail(?:\s+address)?|my\s+address|"
    r"my\s+work\s+e-?mail|my\s+name|my\s+full\s+name|my\s+phone|"
    r"a\s+m[ií]\s+mismo|a\s+mi\s+correo|mi\s+correo|mi\s+e-?mail|env[ií]ame|m[aá]ndame|mi\s+nombre)\b",
    re.I,
)


@dataclass(frozen=True)
class ProfileFacts:
    name: str = ""
    email: str = ""
    work_email: str = ""
    extra: tuple[tuple[str, str], ...] = ()

    def is_empty(self) -> bool:
        return not (self.name or self.email or self.work_email or self.extra)

    def hint(self) -> str:
        parts: list[str] = []
        if self.name:
            parts.append(f'name="{self.name}"')
        if self.email:
            parts.append(f'email="{self.email}"')
        if self.work_email:
            parts.append(f'work_email="{self.work_email}"')
        for k, v in self.extra[:4]:
            parts.append(f'{k}="{v}"')
        if not parts:
            return ""
        return "Local user profile (use when the user says 'myself' / 'my email' / 'my name'): " + ", ".join(parts)


class UserProfile:
    """Reads optional local-only profile facts from `<config_dir>/profile.toml`
    or the `[profile]` section of `<config_dir>/config.toml`."""

    def __init__(self, cfg=None, *, config_dir: Path | None = None):
        if config_dir is not None:
            self.config_dir = Path(config_dir)
        else:
            env_dir = os.environ.get("ECHO_CONFIG_DIR") or os.environ.get("FREEFALL_CONFIG_DIR")
            if env_dir:
                self.config_dir = Path(env_dir)
            else:
                cfg_path = getattr(cfg, "config_path", None)
                if isinstance(cfg_path, (str, Path)) and str(cfg_path).strip():
                    self.config_dir = Path(cfg_path).parent
                else:
                    self.config_dir = Path.home() / ".config" / "echo-eve"

    def load(self) -> ProfileFacts:
        data: dict = {}
        # 1. [profile] table in config.toml (lower priority)
        cfg_toml = self.config_dir / "config.toml"
        if cfg_toml.is_file():
            try:
                parsed = tomllib.loads(cfg_toml.read_text(encoding="utf-8-sig"))
                if isinstance(parsed.get("profile"), dict):
                    data.update(parsed["profile"])
            except Exception:
                pass
        # 2. Dedicated profile.toml (higher priority)
        prof_toml = self.config_dir / "profile.toml"
        if prof_toml.is_file():
            try:
                parsed = tomllib.loads(prof_toml.read_text(encoding="utf-8-sig"))
                if isinstance(parsed.get("profile"), dict):
                    data.update(parsed["profile"])
                else:
                    data.update(parsed)
            except Exception:
                pass

        def _clean(val) -> str:
            if not isinstance(val, str):
                return ""
            s = val.strip().replace("\n", " ").replace("\r", " ")
            return s[:120]

        name = _clean(data.get("name", ""))
        email = _clean(data.get("email", ""))
        work_email = _clean(data.get("work_email", ""))
        extra: list[tuple[str, str]] = []
        for k, v in data.items():
            if k in ("name", "email", "work_email") or not isinstance(k, str):
                continue
            cv = _clean(v)
            if cv and re.fullmatch(r"[a-zA-Z0-9_]{1,24}", k):
                extra.append((k, cv))
        return ProfileFacts(name=name, email=email, work_email=work_email, extra=tuple(extra))

    def hint_for(self, goal: str) -> str:
        """Return a profile context line ONLY when `goal` references self/my email/my name."""
        if not isinstance(goal, str) or not _SELF_REF_RE.search(goal):
            return ""
        facts = self.load()
        return facts.hint() if not facts.is_empty() else ""
