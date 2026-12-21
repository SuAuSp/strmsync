"""Side-effect-free naming-rule diagnostics for the web editor."""

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RuleTestResult:
    matched: bool
    episode: int | None = None
    error: str | None = None


class RuleService:
    def test(self, pattern: str, filename: str, *, episode_offset: int = 0) -> RuleTestResult:
        try:
            compiled = re.compile(pattern)
        except re.error as error:
            return RuleTestResult(False, error=f"invalid regular expression: {error}")
        if compiled.groups != 1:
            return RuleTestResult(
                False, error="source_pattern must contain exactly one capture group"
            )
        match = compiled.match(filename)
        if match is None:
            return RuleTestResult(False)
        try:
            episode = int(match.group(1)) + episode_offset
        except (TypeError, ValueError):
            return RuleTestResult(False, error="captured episode must be an integer")
        return RuleTestResult(True, episode=episode)
