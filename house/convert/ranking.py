import json
from pathlib import Path

from house.convert.formats import FORMATS

_POPULARITY_PATH = Path(__file__).resolve().parent / "popularity.json"
_DATA = json.loads(_POPULARITY_PATH.read_text(encoding="utf-8"))
_CATEGORIES: dict = _DATA.get("categories", {})
_FORMAT_STATS: dict = _DATA.get("formats", {})

_WEIGHT_PAIR = 1.0
_WEIGHT_VOLUME = 0.001
_WEIGHT_WEB = 1000.0
_WEIGHT_SAME_CATEGORY = 1000.0
_WEIGHT_PREDICTION = 500.0


def _rank_score(fmt_id: str, src_id: str | None = None) -> float:
    if src_id and fmt_id == src_id:
        return float("-inf")
    fdef = FORMATS.get(fmt_id)
    if fdef is None:
        return -1000.0
    stats = _FORMAT_STATS.get(fdef.format, {})
    cats = fdef.categories

    pair = 0.0
    prediction = 0.0
    same_category = 0.0
    if src_id and src_id in FORMATS:
        src_def = FORMATS[src_id]
        src_stats = _FORMAT_STATS.get(src_def.format, {})
        pair = float(src_stats.get("pairs", {}).get(fdef.format, 0))
        src_cats = src_def.categories
        same_category = 1.0 if any(c in src_cats for c in cats) else 0.0
        src_to = src_stats.get("to")
        if src_to:
            prediction = max((float(src_to.get(c, 0)) for c in cats), default=0.0)
        else:
            prediction = max(
                (float(_CATEGORIES.get(sc, {}).get("to", {}).get(c, 0)) for sc in src_cats for c in cats),
                default=0.0,
            )

    web_cat = stats.get("webCategory")
    popularity = float(_CATEGORIES.get(web_cat, {}).get("out", 0)) * float(stats.get("web", 0)) if web_cat else 0.0

    return (
        _WEIGHT_PAIR * pair
        + _WEIGHT_VOLUME * float(stats.get("out", 0))
        + _WEIGHT_WEB * popularity
        + _WEIGHT_SAME_CATEGORY * same_category
        + _WEIGHT_PREDICTION * prediction
    )


def rank_targets(candidates: list[str], query: str = "", src_fmt: str | None = None) -> list[str]:
    q = query.strip().lower().lstrip(".")
    if q:
        starts = [c for c in candidates if c.startswith(q)]
        contains = [c for c in candidates if q in c and not c.startswith(q)]
        pool = starts + contains
        return sorted(pool, key=lambda c: (0 if c.startswith(q) else 1, -_rank_score(c, src_fmt), c))
    return sorted(candidates, key=lambda c: (-_rank_score(c, src_fmt), c))
