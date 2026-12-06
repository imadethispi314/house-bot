from dataclasses import dataclass, field
import heapq
from typing import Callable

from house.config import DEFAULT_UPLOAD_LIMIT, UserError
from house.convert.formats import FORMATS, Category

DEPTH_COST = 1.0
DEFAULT_CATEGORY_CHANGE_COST = 0.6
LOSSY_COST_MULTIPLIER = 1.4
HANDLER_PRIORITY_COST = 0.02
FORMAT_PRIORITY_COST = 0.05

CATEGORY_CHANGE_COSTS: dict[tuple[str, str, str | None], float] = {
    (Category.IMAGE, Category.VIDEO, None): 0.2,
    (Category.VIDEO, Category.IMAGE, None): 0.4,
    (Category.IMAGE, Category.AUDIO, None): 1.4,
    (Category.AUDIO, Category.IMAGE, None): 1.0,
    (Category.VIDEO, Category.AUDIO, None): 1.4,
    (Category.AUDIO, Category.VIDEO, None): 1.0,
    (Category.TEXT, Category.IMAGE, None): 0.5,
    (Category.IMAGE, Category.TEXT, None): 0.5,
    (Category.TEXT, Category.AUDIO, None): 0.6,
    (Category.DOCUMENT, Category.TEXT, None): 1.0,
}

CATEGORY_ADAPTIVE_COSTS: list[tuple[tuple[str, ...], float]] = [
    ((Category.TEXT, Category.IMAGE, Category.AUDIO), 15.0),
    ((Category.IMAGE, Category.VIDEO, Category.AUDIO), 10000.0),
    ((Category.AUDIO, Category.VIDEO, Category.IMAGE), 10000.0),
]


@dataclass(frozen=True)
class ConvertEdge:
    src: str
    dst: str
    handler: str
    fn: Callable[[bytes, str, str, "ConvertContext"], bytes]
    lossless: bool = False
    extra_cost: float = 0.0
    handler_priority: int = 0
    format_priority: int = 0


@dataclass
class ConvertContext:
    filename: str
    size_limit: int = DEFAULT_UPLOAD_LIMIT
    stem: str = "converted"


def _category_change_cost(src_fmt: str, dst_fmt: str, handler_name: str) -> float:
    src_def = FORMATS.get(src_fmt)
    dst_def = FORMATS.get(dst_fmt)
    if not src_def or not dst_def:
        return 0.0
    src_cats = src_def.categories
    dst_cats = dst_def.categories
    if any(c in dst_cats for c in src_cats):
        return 0.0

    best = float("inf")
    for sc in src_cats:
        for dc in dst_cats:
            cost = CATEGORY_CHANGE_COSTS.get(
                (sc, dc, handler_name.lower()),
                CATEGORY_CHANGE_COSTS.get((sc, dc, None), DEFAULT_CATEGORY_CHANGE_COST),
            )
            if cost < best:
                best = cost
    return 0.0 if best == float("inf") else best


def _adaptive_cost(prev_cats: tuple[str, ...], next_fmt: str) -> float:
    dst_def = FORMATS.get(next_fmt)
    if not dst_def or not prev_cats:
        return 0.0
    total = 0.0
    for seq, cost in CATEGORY_ADAPTIVE_COSTS:
        if len(seq) == 3 and prev_cats[-1] == seq[1]:
            if seq[0] in prev_cats[:-1] and seq[2] in dst_def.categories:
                total += cost
    return total


def _edge_cost(edge: ConvertEdge) -> float:
    base = DEPTH_COST + _category_change_cost(edge.src, edge.dst, edge.handler) + edge.extra_cost
    if not edge.lossless:
        base *= LOSSY_COST_MULTIPLIER
    base += edge.handler_priority * HANDLER_PRIORITY_COST
    base += edge.format_priority * FORMAT_PRIORITY_COST
    return base


class TraversionGraph:
    def __init__(self) -> None:
        self._adj: dict[str, list[ConvertEdge]] = {}
        self._all_targets: set[str] = set()
        self._all_sources: set[str] = set()

    def add_edge(self, edge: ConvertEdge) -> None:
        self._adj.setdefault(edge.src, []).append(edge)
        self._all_sources.add(edge.src)
        self._all_targets.add(edge.dst)

    def add_pair(
        self,
        src: str,
        dst: str,
        handler: str,
        fn: Callable[[bytes, str, str, ConvertContext], bytes],
        lossless: bool = False,
        extra_cost: float = 0.0,
        handler_priority: int = 0,
    ) -> None:
        self.add_edge(ConvertEdge(src, dst, handler, fn, lossless, extra_cost, handler_priority))

    @property
    def target_formats(self) -> list[str]:
        return sorted(self._all_targets)

    @property
    def source_formats(self) -> list[str]:
        return sorted(self._all_sources)

    def find_path(
        self,
        src_fmt: str,
        dst_fmt: str,
        dead_ends: set[tuple[str, str, str]] | None = None,
    ) -> list[ConvertEdge]:
        if src_fmt == dst_fmt:
            return []

        blocked = dead_ends or set()
        best_cost: dict[str, float] = {src_fmt: 0.0}
        # Heap items: (cost, tie_breaker, current_fmt, path_edges, cat_history)
        counter = 0
        src_cat = FORMATS[src_fmt].categories[0] if src_fmt in FORMATS else Category.DATA
        heap: list[tuple[float, int, str, list[ConvertEdge], tuple[str, ...]]] = [
            (0.0, counter, src_fmt, [], (src_cat,))
        ]

        while heap:
            cost, _, current, path, cat_hist = heapq.heappop(heap)
            if current == dst_fmt:
                return path
            if cost > best_cost.get(current, float("inf")):
                continue
            for edge in self._adj.get(current, ()):
                if (edge.src, edge.dst, edge.handler) in blocked:
                    continue
                if any(e.src == edge.dst for e in path):
                    continue
                step_cost = _edge_cost(edge) + _adaptive_cost(cat_hist, edge.dst)
                nxt_cost = cost + step_cost
                if nxt_cost < best_cost.get(edge.dst, float("inf")):
                    best_cost[edge.dst] = nxt_cost
                    nxt_cat = FORMATS[edge.dst].categories[0] if edge.dst in FORMATS else Category.DATA
                    nxt_hist = cat_hist if nxt_cat == cat_hist[-1] else (*cat_hist, nxt_cat)
                    counter += 1
                    heapq.heappush(heap, (nxt_cost, counter, edge.dst, [*path, edge], nxt_hist))

        raise UserError(f"I don't have a conversion path from `.{src_fmt}` to `.{dst_fmt}`.")
