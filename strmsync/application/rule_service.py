"""Side-effect-free naming-rule diagnostics for the web editor."""

import re
from dataclasses import dataclass

from strmsync.domain.validation import MAX_FILENAME_LENGTH, validate_regex_pattern


@dataclass(frozen=True, slots=True)
class RuleTestResult:
    matched: bool
    episode: int | None = None
    error: str | None = None


class RuleService:
    def test(self, pattern: str, filename: str, *, episode_offset: int = 0) -> RuleTestResult:
        if len(filename) > MAX_FILENAME_LENGTH:
            return RuleTestResult(
                False, error=f"filename must not exceed {MAX_FILENAME_LENGTH} characters"
            )
        pattern_error = validate_regex_pattern(pattern)
        if pattern_error is not None:
            if pattern_error.startswith("invalid source_pattern: "):
                pattern_error = pattern_error.replace(
                    "invalid source_pattern: ", "invalid regular expression: ", 1
                )
            return RuleTestResult(False, error=pattern_error)
        compiled = re.compile(pattern)
        match = compiled.match(filename)
        if match is None:
            return RuleTestResult(False)
        try:
            episode = int(match.group(1)) + episode_offset
        except (TypeError, ValueError):
            return RuleTestResult(False, error="captured episode must be an integer")
        return RuleTestResult(True, episode=episode)
