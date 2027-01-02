"""The name gate and thresholds of entity resolution."""

import re


DISCARD_THRESHOLD = 0.80
LONG_NAME_CHARS = 80
DIGIT_TOKEN_PATTERN = re.compile(r"\d+(?:\.\d+)*")
_YEAR_TOKEN_PATTERN = re.compile(
    r"(?<!\S)(?:['\u2019]([0-9]{2})|([1-9][0-9]{3}))(?!\S)"
)


def numbers_compatible(names: set[str]) -> bool:
    """Return whether the names can name one thing given the numbers in them.

    Names with no numbers, or with the same number tokens, are compatible. A
    shortened year such as ``'37`` is compatible with ``1837`` when the rest of
    the name is equal, and only when the names hold one full year. The apostrophe
    can be straight or typographic. Without an apostrophe, ``37`` is a different
    number. The whole set is checked, so ``'37`` cannot join ``1837`` and ``1937``
    through two separate pairs.

    Args:
        names: The names of one group, or of one candidate pair.

    Returns:
        False when the numbers in the names cannot belong to one thing.
    """
    tokens_of = {name: DIGIT_TOKEN_PATTERN.findall(name) for name in names}
    if len({frozenset(tokens) for tokens in tokens_of.values() if tokens}) <= 1:
        return True
    full_years: set[str] = set()
    spellings: set[str] = set()
    for name, tokens in tokens_of.items():
        if not tokens:
            continue
        match = _YEAR_TOKEN_PATTERN.search(name)
        if len(tokens) != 1 or match is None:
            return False
        if match[2]:
            full_years.add(match[2])
        spelled = f"{name[: match.start()]}'{tokens[0][-2:]}{name[match.end() :]}"
        spellings.add(" ".join(spelled.casefold().split()))
    return len(full_years) == 1 and len(spellings) == 1


def name_pair_gate(first: str, second: str) -> str | None:
    """Return the reason non-exact names cannot merge, or None if allowed."""
    if not numbers_compatible({first, second}):
        return "digit_mismatch"
    if max(len(first), len(second)) > LONG_NAME_CHARS:
        return "long_name"
    return None
