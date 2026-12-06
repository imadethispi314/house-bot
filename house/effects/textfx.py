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


import json
import urllib.parse
import urllib.request

_PIVOT_LANGS = [
    "la", "zu", "mn", "haw", "gd", "yi", "xh", "my",
    "km", "lo", "am", "hy", "ka", "eu", "cy", "eo",
    "mg", "sm", "ja", "ar", "ru", "fi", "hu", "tr",
]


def _raw_translate(text: str, src: str, dst: str) -> str:
    if not text.strip():
        return text
    params = urllib.parse.urlencode({
        "client": "gtx",
        "sl": src,
        "tl": dst,
        "dt": "t",
        "q": text,
    })
    url = f"https://translate.googleapis.com/translate_a/single?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return "".join(part[0] for part in data[0] if part and part[0])


def bad_translate(
    text: str,
    mode: str = "word_by_word",
    hops: int = 6,
    target: str = "en",
) -> tuple[str, str]:
    """Translate text badly by simulating early MT models or multi-hop round-trips."""
    target = target.strip().lower() or "en"
    hops = max(2, min(15, int(hops)))
    pool = [lang for lang in _PIVOT_LANGS if lang != target]
    chain = random.sample(pool, k=min(hops, len(pool)))

    if mode == "word_by_word":
        # 1960s Georgetown-IBM style: translate every word in isolation with zero context
        words = re.findall(r"\S+", text)
        pivot = random.choice(["ja", "la", "ar", "ru", "fi"])
        out_words = []
        for w in words[:80]:
            m = re.match(r"^([^\w]*)(.*?)([^\w]*)$", w)
            pre, core, post = m.groups() if m else ("", w, "")
            if not core:
                out_words.append(w)
                continue
            mid = _raw_translate(core, "auto", pivot)
            back = _raw_translate(mid, pivot, target)
            out_words.append(f"{pre}{back.strip()}{post}")
        # Naive early-MT word-order swap (occasional adjacent inversion)
        for i in range(0, len(out_words) - 1, 3):
            if random.random() < 0.35:
                out_words[i], out_words[i + 1] = out_words[i + 1], out_words[i]
        return " ".join(out_words), f"word-by-word via {pivot} -> {target}"

    if mode == "phrase_smt":
        # 1990s phrase-based SMT: 2-word chunks translated independently through 2 hops
        words = re.findall(r"\S+", text)
        p1, p2 = random.sample(pool, 2)
        chunks = [" ".join(words[i : i + 2]) for i in range(0, min(len(words), 80), 2)]
        out_chunks = []
        for ch in chunks:
            t1 = _raw_translate(ch, "auto", p1)
            t2 = _raw_translate(t1, p1, p2)
            t3 = _raw_translate(t2, p2, target)
            out_chunks.append(t3.strip())
        return " ".join(out_chunks), f"2-word SMT chunks: auto -> {p1} -> {p2} -> {target}"

    # Default: multi-hop telephone chain
    cur = text
    prev = "auto"
    route = ["auto"]
    for lang in chain:
        cur = _raw_translate(cur, prev, lang)
        prev = lang
        route.append(lang)
    cur = _raw_translate(cur, prev, target)
    route.append(target)
    return cur, " -> ".join(route)
