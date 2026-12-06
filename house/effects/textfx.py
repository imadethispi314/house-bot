import random
import re

from house.config import EMOJIS


def scramble_text(text: str) -> str:
    """Split words into 3-character chunks, shuffle them, and sprinkle in emojis."""
    cleaned = "".join(ch for ch in text if ch.isalnum() or ch.isspace())

    tokens = []
    for match in re.finditer(r"\s+|\S+", cleaned):
        token = match.group()
        if token.isspace():
            tokens.append(token)
        else:
            for start in range(0, len(token), 3):
                tokens.append(token[start : start + 3])

    word_slots = [idx for idx, tok in enumerate(tokens) if not tok.isspace()]
    shuffled_chunks = [tokens[idx] for idx in word_slots]
    random.shuffle(shuffled_chunks)

    for idx, chunk in zip(word_slots, shuffled_chunks):
        tokens[idx] = chunk

    output = []
    for tok in tokens:
        output.append(tok)
        if not tok.isspace() and random.random() < 0.3:
            output.append(random.choice(EMOJIS))
    return "".join(output)


_ROMAN_NUMERALS = [
    (1000, "M"),
    (900, "CM"),
    (500, "D"),
    (400, "CD"),
    (100, "C"),
    (90, "XC"),
    (50, "L"),
    (40, "XL"),
    (10, "X"),
    (9, "IX"),
    (5, "V"),
    (4, "IV"),
    (1, "I"),
]


def _to_roman(value: int) -> str:
    parts = []
    for numeral_val, symbol in _ROMAN_NUMERALS:
        while value >= numeral_val:
            parts.append(symbol)
            value -= numeral_val
    return "".join(parts)


_NUMBER_FORMATS = [
    ("number", lambda: str(random.randint(0, 10 ** random.randint(1, 12)))),
    ("negative", lambda: str(-random.randint(1, 10 ** random.randint(1, 9)))),
    ("decimal", lambda: f"{random.uniform(-1000, 1000):.{random.randint(1, 8)}f}"),
    ("hex", lambda: f"0x{random.getrandbits(random.choice((8, 16, 32, 48))):X}"),
    ("binary", lambda: bin(random.getrandbits(random.randint(6, 20)))),
    ("octal", lambda: oct(random.getrandbits(random.randint(6, 30)))),
    ("scientific", lambda: f"{random.uniform(1, 10):.3f}e{random.randint(-30, 30):+d}"),
    ("fraction", lambda: f"{random.randint(1, 99)}/{random.randint(2, 100)}"),
    ("percent", lambda: f"{random.uniform(0, 9999):.1f}%"),
    ("roman", lambda: _to_roman(random.randint(1, 3999))),
    ("dice", lambda: f"{random.randint(1, 20)} (d20)"),
]

_HEADERS = [
    "numbers. you asked for it.",
    "fresh random numbers, no refunds",
    "here, have some numbers",
    "a small avalanche of digits",
    "numbers (certified meaningless)",
]

_FOOTERS = [
    "that's all of them. probably.",
    "none of these mean anything.",
    "numbers: delivered. regret: pending.",
    "your lucky number is one of those. or not.",
    "ok that's enough numbers",
]


def random_numbers(count: int = 12) -> str:
    """Return a formatted Discord message filled with random numbers in mixed formats."""
    lines = []
    for _ in range(count):
        label, generator = random.choice(_NUMBER_FORMATS)
        lines.append(f"{label:<11}{generator()}")

    header = random.choice(_HEADERS)
    footer = random.choice(_FOOTERS)
    body = "\n".join(lines)
    return f"{header}\n```\n{body}\n```\n-# {footer}"
