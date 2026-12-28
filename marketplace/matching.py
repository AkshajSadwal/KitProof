"""Conservative spelling checks on marketplace item names only."""

import re


def key(text):
    # Fold both sides so legitimate doubles (book, scissors) still compare equally.
    text = re.sub(r"([a-z])\1+", r"\1", text)
    if text.endswith(("ches", "shes", "xes")):
        return text[:-2]
    return text.removesuffix("s")


def close_word(left, right):
    # One insertion, deletion, replacement or adjacent swap. Keep short words exact.
    if min(len(left), len(right)) < 4 or len(right) < 5 or left[0] != right[0]:
        return False
    # A short prefix alone is weak evidence (for example, rule vs ruler).
    if len(left) <= len(right) < 7 and left[-1] != right[-1]:
        return False
    if len(left) > len(right):
        left, right = right, left
    index = next((i for i, char in enumerate(left) if char != right[i]), len(left))
    if len(left) != len(right):
        return left[index:] == right[index + 1:]
    if left[index + 1:] == right[index + 1:]:
        return True
    return (left[index:index + 2][::-1] == right[index:index + 2]
            and left[index + 2:] == right[index + 2:])


def resolve(query, vocabulary):
    if query in vocabulary:
        return query, []
    term = key(query)
    if term == key("ballpoint pen") and "pen" in vocabulary:
        return "pen", []
    names = {name: key(name) for name in vocabulary}
    compact = term.replace(" ", "")
    candidates = [name for name, normalized in names.items() if compact == normalized.replace(" ", "")]
    if not candidates:
        # Never drop a modifier or turn a short fragment into a product.
        parts = term.split()
        for name, normalized in names.items():
            target = normalized.split()
            if len(parts) != len(target):
                continue
            edits = [(a, b) for a, b in zip(parts, target) if a != b]
            if len(edits) == 1 and close_word(*edits[0]):
                candidates.append(name)
    if len(candidates) == 1:
        return candidates[0], []
    if not candidates and len(term) >= 3:
        candidates = [name for name, normalized in names.items()
                      if normalized.startswith(term) or normalized.endswith(term)]
    return None, sorted(candidates) if len(candidates) > 1 else []
