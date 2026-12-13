"""The name gate and pair selection for entity-resolution LLM review."""

import re


DISCARD_THRESHOLD = 0.80
MAX_LLM_PAIRS = 500
DEFAULT_LLM_CONCURRENCY = 2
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


def select_llm_pairs(
    candidates: list[tuple[int, int, float]], *, max_pairs: int = MAX_LLM_PAIRS
) -> list[tuple[int, int]]:
    """Rank ambiguous candidates for LLM review and keep the first ``max_pairs``.

    The order is similarity, highest first. Pairs with equal similarity keep the
    lower ``(left_index, right_index)`` first, so the same input always yields
    the same pairs. The pairs this drops are the least similar, and the caller
    must report them as undecided.

    Args:
        candidates: ``(left_index, right_index, similarity)`` triples.
        max_pairs: Maximum pairs to return.

    Returns:
        Index pairs in the order above, at most ``max_pairs`` of them.
    """
    if max_pairs <= 0:
        return []
    ranked = sorted(
        candidates, key=lambda candidate: (-candidate[2], candidate[0], candidate[1])
    )
    return [(left, right) for left, right, _ in ranked[:max_pairs]]
