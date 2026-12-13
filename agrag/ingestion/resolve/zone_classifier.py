"""The name gate and thresholds of entity resolution."""

import re


DISCARD_THRESHOLD = 0.80
LONG_NAME_CHARS = 80
DIGIT_TOKEN_PATTERN = re.compile(r"\d+(?:\.\d+)*")


def name_pair_gate(first: str, second: str) -> str | None:
    """Return the reason non-exact names cannot merge, or None if allowed."""
    first_digits = set(DIGIT_TOKEN_PATTERN.findall(first))
    second_digits = set(DIGIT_TOKEN_PATTERN.findall(second))
    if first_digits and second_digits and first_digits != second_digits:
        return "digit_mismatch"
    if max(len(first), len(second)) > LONG_NAME_CHARS:
        return "long_name"
    return None
