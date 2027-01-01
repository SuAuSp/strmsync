"""Validation for the planner's typed input contract."""

import re
from pathlib import PurePosixPath, PureWindowsPath

from strmsync.domain.exceptions import ConfigurationError
from strmsync.domain.models import CurrentSnapshot, PreviousState, TaskConfig

MAX_PATTERN_LENGTH = 512
MAX_FILENAME_LENGTH = 512
MAX_TEMPLATE_LENGTH = 256
MAX_RENDERED_TARGET_LENGTH = 512
_MAX_FORMAT_WIDTH = 10
_PERCENT_TOKEN_RE = re.compile(r"%(%|([-+#0 ]*)(\d*)(?:\.(\d*))?([a-zA-Z*]))")


def _has_nested_quantifier(pattern: str) -> bool:
    """Detect groups containing unbounded quantifiers that are themselves repeated."""
    stack: list[bool] = []
    in_char_class = False
    escaped = False
    index = 0
    length = len(pattern)
    while index < length:
        char = pattern[index]
        if escaped:
            escaped = False
            index += 1
            continue
        if char == "\\":
            escaped = True
            index += 1
            continue
        if in_char_class:
            if char == "]":
                in_char_class = False
            index += 1
            continue
        if char == "[":
            in_char_class = True
            index += 1
            continue
        if char == "(":
            stack.append(False)
            index += 1
            continue
        if char == ")":
            group_had_quantifier = stack.pop() if stack else False
            next_index = index + 1
            repeated_outer = False
            if next_index < length:
                nxt = pattern[next_index]
                if nxt in {"+", "*"}:
                    repeated_outer = True
                elif nxt == "{":
                    end_brace = pattern.find("}", next_index + 1)
                    if end_brace != -1:
                        body = pattern[next_index + 1 : end_brace]
                        if "," in body or (body.isdigit() and int(body) > 1):
                            repeated_outer = True
            if group_had_quantifier and repeated_outer:
                return True
            if stack and (group_had_quantifier or repeated_outer):
                stack[-1] = True
            index += 1
            continue
        if char in {"+", "*"}:
            if stack:
                stack[-1] = True
            index += 1
            continue
        if char == "{":
            end_brace = pattern.find("}", index + 1)
            if end_brace != -1:
                body = pattern[index + 1 : end_brace]
                if "," in body and stack:
                    stack[-1] = True
                index = end_brace + 1
                continue
        index += 1
    return False


def validate_regex_pattern(pattern: str) -> str | None:
    """Validate pattern length, safety against nested quantifiers, and single capture group."""
    if len(pattern) > MAX_PATTERN_LENGTH:
        return f"source_pattern must not exceed {MAX_PATTERN_LENGTH} characters"
    if "\x00" in pattern:
        return "source_pattern must not contain null bytes"
    if _has_nested_quantifier(pattern):
        return "source_pattern contains unsafe nested quantifiers"
    try:
        compiled = re.compile(pattern)
    except re.error as error:
        return f"invalid source_pattern: {error}"
    if compiled.groups != 1:
        return "source_pattern must contain exactly one capture group"
    return None


def validate_destination_template(template: str) -> str | None:
    """Ensure destination_template uses only safe, bounded integer '%' formatting."""
    if len(template) > MAX_TEMPLATE_LENGTH:
        return f"destination_template must not exceed {MAX_TEMPLATE_LENGTH} characters"
    if any(ch in template for ch in ("\x00", "\r", "\n")):
        return "destination_template contains forbidden control characters"
    placeholder_count = 0
    cursor = 0
    while cursor < len(template):
        pct = template.find("%", cursor)
        if pct == -1:
            break
        match = _PERCENT_TOKEN_RE.match(template, pct)
        if match is None:
            return "invalid destination_template format specifier"
        if match.group(1) == "%":
            cursor = match.end()
            continue
        width_str = match.group(3)
        prec_str = match.group(4) or ""
        conv = match.group(5)
        if conv not in {"d", "i", "u", "x", "X", "o"}:
            return f"unsupported destination_template specifier '%{conv}'"
        if width_str and int(width_str) > _MAX_FORMAT_WIDTH:
            return f"destination_template width exceeds maximum ({_MAX_FORMAT_WIDTH})"
        if prec_str and int(prec_str) > _MAX_FORMAT_WIDTH:
            return f"destination_template precision exceeds maximum ({_MAX_FORMAT_WIDTH})"
        placeholder_count += 1
        cursor = match.end()
    if placeholder_count != 1:
        return "destination_template must contain exactly one integer placeholder"
    return None


def _has_parent_reference(value: str) -> bool:
    return ".." in PurePosixPath(value).parts or ".." in PureWindowsPath(value).parts


def _is_absolute_path(value: str) -> bool:
    """Accept POSIX and native Windows absolute spellings.

    POSIX spellings are always valid because they are the canonical form used
    by path mappings and media servers; Windows drive and UNC spellings are
    valid so the same configuration works on a Windows host.
    """
    if not value or any(ch in value for ch in ("\x00", "\r", "\n")) or _has_parent_reference(value):
        return False
    return PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute()


def is_safe_relative_path(value: str) -> bool:
    """Return whether a path is non-empty, relative, and cannot escape its root."""
    if (
        not value
        or value == "."
        or any(ch in value for ch in ("\x00", "\r", "\n"))
        or _has_parent_reference(value)
    ):
        return False
    windows = PureWindowsPath(value)
    if windows.drive:
        return False
    return not PurePosixPath(value).is_absolute() and not windows.is_absolute()


def validate_task(task: TaskConfig) -> None:
    """Validate task configuration or raise one aggregated error."""
    errors: list[str] = []

    if not task.task_key.strip():
        errors.append("task_key must not be empty")
    if not _is_absolute_path(task.source_root):
        errors.append("source_root must be an absolute path")
    if not _is_absolute_path(task.destination_root):
        errors.append("destination_root must be an absolute path")
    if task.first_episode < 0:
        errors.append("first_episode must be zero or greater")
    if task.last_episode is not None and task.last_episode < task.first_episode:
        errors.append("last_episode must not be lower than first_episode")
    if not task.rules:
        errors.append("at least one naming rule is required")

    rule_keys = [rule.rule_key for rule in task.rules]
    if len(rule_keys) != len(set(rule_keys)):
        errors.append("rule_key values must be unique")

    version_shared: dict[str, tuple[str, int]] = {}

    for rule in task.rules:
        label = f"rule {rule.rule_key!r}"
        if not rule.rule_key.strip():
            errors.append("rule_key must not be empty")
        if rule.version_key and not rule.version_key.strip():
            errors.append(f"{label} version_key must not be whitespace")
        effective_version = rule.version_key or f"legacy:{rule.rule_key}"
        shared = (rule.destination_template, rule.priority)
        previous_shared = version_shared.setdefault(effective_version, shared)
        if previous_shared != shared:
            errors.append(
                f"version {effective_version!r} rules must share destination_template "
                "and priority"
            )
        pattern_error = validate_regex_pattern(rule.source_pattern)
        if pattern_error is not None:
            errors.append(f"{label} {pattern_error}")

        if (
            not rule.target_suffix.startswith(".")
            or "/" in rule.target_suffix
            or "\\" in rule.target_suffix
            or ".." in rule.target_suffix
            or any(ch in rule.target_suffix for ch in ("\x00", "\r", "\n"))
        ):
            errors.append(f"{label} target_suffix must start with '.' and contain no '/' or '\\'")

        template_error = validate_destination_template(rule.destination_template)
        if template_error is not None:
            errors.append(f"{label} has an invalid destination_template: {template_error}")
        else:
            try:
                rendered = rule.destination_template % task.first_episode
            except (TypeError, ValueError) as error:
                errors.append(f"{label} has an invalid destination_template: {error}")
            else:
                target = rendered + rule.target_suffix
                if len(target) > MAX_RENDERED_TARGET_LENGTH or not is_safe_relative_path(target):
                    errors.append(
                        f"{label} destination_template must produce a safe relative path"
                    )

    mapping_prefixes = [
        mapping.source_prefix.rstrip("/") or "/" for mapping in task.path_mappings
    ]
    if len(mapping_prefixes) != len(set(mapping_prefixes)):
        errors.append("path mapping source_prefix values must be unique")
    for mapping in task.path_mappings:
        if not _is_absolute_path(mapping.source_prefix):
            errors.append("path mapping source_prefix must be absolute")
        if not _is_absolute_path(mapping.media_prefix):
            errors.append("path mapping media_prefix must be absolute")

    if errors:
        raise ConfigurationError(tuple(errors))


def validate_snapshot(snapshot: CurrentSnapshot) -> None:
    """Validate source snapshot paths and uniqueness."""
    errors: list[str] = []
    paths = [source.relative_path for source in snapshot.files]
    if len(paths) != len(set(paths)):
        errors.append("current snapshot source paths must be unique")
    for path in paths:
        if not is_safe_relative_path(path):
            errors.append(f"unsafe source relative path: {path!r}")
    if errors:
        raise ConfigurationError(tuple(errors))


def validate_previous_state(state: PreviousState) -> None:
    """Validate persisted state before it participates in planning."""
    errors: list[str] = []
    targets = [target.target_relative_path for target in state.targets]
    if len(targets) != len(set(targets)):
        errors.append("previous state target paths must be unique")

    for target in state.targets:
        label = f"target {target.target_relative_path!r}"
        if not is_safe_relative_path(target.target_relative_path):
            errors.append(f"unsafe target relative path: {target.target_relative_path!r}")
        version_paths = [version.source_relative_path for version in target.versions]
        if len(version_paths) != len(set(version_paths)):
            errors.append(f"{label} source version paths must be unique")
        if target.active_source not in version_paths:
            errors.append(f"{label} active_source must be present in versions")
        elif target.active_source != version_paths[-1]:
            errors.append(f"{label} active_source must be the last version")
        for path in version_paths:
            if not is_safe_relative_path(path):
                errors.append(f"{label} has unsafe source version path: {path!r}")

    if errors:
        raise ConfigurationError(tuple(errors))


def validate_planner_input(
    task: TaskConfig, previous: PreviousState, current: CurrentSnapshot
) -> None:
    """Validate every part of a planner invocation."""
    errors: list[str] = []
    try:
        validate_task(task)
    except ConfigurationError as error:
        errors.extend(error.errors)
    try:
        validate_previous_state(previous)
    except ConfigurationError as error:
        errors.extend(error.errors)
    try:
        validate_snapshot(current)
    except ConfigurationError as error:
        errors.extend(error.errors)
    if errors:
        raise ConfigurationError(tuple(errors))
