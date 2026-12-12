"""W3 property tests: answers of the region graph equal a naive per-cell graph.

Random small workbooks (two sheets) are filled with relative, absolute and mixed references,
ranges, whole columns and cross-sheet references, copied down and across so that regions,
two-dimensional blocks, holes and self-chains appear. Every formula cell of the naive graph is
parsed on its own by W1 and its references expanded to cells. Synthetic data; tests code only.
"""

from __future__ import annotations

import random

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from desk.model import formula as fm
from desk.model.graph import FormulaDependencyGraph

from graph_helpers import NaiveGraph, book, region_cells  # isort: skip

SHEETS = ["Alpha", "Beta"]  # "S1" would read as a cell reference
ROWS, COLS = 12, 6
CLIP = (ROWS + 4, COLS + 4)  # every reference stays inside this box


@st.composite
def endpoint(draw: st.DrawFn) -> tuple[bool, int, bool, int]:
    """(row relative?, row value or offset, col relative?, col value or offset)."""
    rrel = draw(st.booleans())
    rv = draw(st.integers(-3, 3)) if rrel else draw(st.integers(1, ROWS))
    crel = draw(st.booleans())
    cv = draw(st.integers(-2, 2)) if crel else draw(st.integers(1, COLS))
    return (rrel, rv, crel, cv)


@st.composite
def reference(draw: st.DrawFn) -> tuple[str | None, str, tuple, tuple | None]:
    sheet = draw(st.sampled_from([None, None, *SHEETS]))
    shape = draw(st.sampled_from(["cell", "cell", "range", "column"]))
    e1 = draw(endpoint())
    e2 = draw(endpoint()) if shape == "range" else None
    return (sheet, shape, e1, e2)


@st.composite
def template(draw: st.DrawFn) -> list:
    return draw(st.lists(reference(), min_size=1, max_size=3))


def _end_text(e: tuple, r: int, c: int, whole_col: bool = False) -> str | None:
    rrel, rv, crel, cv = e
    row = r + rv if rrel else rv
    col = c + cv if crel else cv
    if not (1 <= row <= ROWS + 3 and 1 <= col <= COLS + 3):
        return None
    ct = ("" if crel else "$") + fm.index_to_col(col)
    if whole_col:
        return ct
    return ct + ("" if rrel else "$") + str(row)


def _formula(tpl: list, r: int, c: int) -> str | None:
    parts = []
    for sheet, shape, e1, e2 in tpl:
        if shape == "column":
            a = _end_text(e1, r, c, whole_col=True)
            if a is None:
                return None
            body = f"{a}:{a}"
        else:
            a = _end_text(e1, r, c)
            if a is None:
                return None
            body = a
            if e2 is not None:
                b = _end_text(e2, r, c)
                if b is None:
                    return None
                body = f"{a}:{b}"
        parts.append(f"SUM({sheet}!{body})" if sheet else f"SUM({body})")
    return "=" + "+".join(parts)


@st.composite
def workbook(draw: st.DrawFn) -> dict:
    pool = draw(st.lists(template(), min_size=1, max_size=3))
    cells: dict = {}
    for sheet in SHEETS:
        for c in range(1, COLS + 1):
            mode = draw(st.sampled_from(["empty", "fill", "fill", "two"]))
            if mode == "empty":
                continue
            t = draw(st.integers(0, len(pool) - 1))
            a = draw(st.integers(1, ROWS))
            b = draw(st.integers(a, ROWS))
            spans = [(a, b, t)]
            if mode == "two" and b < ROWS:
                spans.append((b + 1, ROWS, draw(st.integers(0, len(pool) - 1))))
            hole = draw(st.one_of(st.none(), st.integers(1, ROWS)))
            for lo, hi, ti in spans:
                for r in range(lo, hi + 1):
                    if r == hole:
                        continue
                    f = _formula(pool[ti], r, c)
                    if f is not None:
                        cells[(sheet, r, c)] = f
    return cells


@st.composite
def rect(draw: st.DrawFn) -> tuple[str, tuple[int, int, int, int]]:
    sheet = draw(st.sampled_from(SHEETS))
    r1 = draw(st.integers(1, ROWS + 2))
    c1 = draw(st.integers(1, COLS + 2))
    r2 = draw(st.integers(r1, min(r1 + 3, CLIP[0])))
    c2 = draw(st.integers(c1, min(c1 + 2, CLIP[1])))
    return sheet, (r1, c1, r2, c2)


def _range(r: tuple[int, int, int, int]) -> str:
    return f"{fm.index_to_col(r[1])}{r[0]}:{fm.index_to_col(r[3])}{r[2]}"


@settings(
    max_examples=250, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large]
)
@given(workbook(), st.lists(rect(), min_size=1, max_size=4))
def test_region_graph_equals_naive_graph(cells: dict, queries: list) -> None:
    g = FormulaDependencyGraph.from_cells([book("fil_p", cells, SHEETS)])
    naive = NaiveGraph("fil_p", cells, SHEETS, CLIP)
    assert g.region_count <= max(1, len(cells))
    for sheet, r in queries:
        for transitive in (False, True):
            got = g.dependents("fil_p", sheet, _range(r), transitive=transitive)
            assert not any(x.unresolved for x in got)
            want = {("fil_p", s, rr, cc) for s, rr, cc in naive.dependents(sheet, r, transitive)}
            assert region_cells(got) == want, (sheet, r, transitive)
            got_p = g.precedents("fil_p", sheet, _range(r), transitive=transitive)
            want_p = {("fil_p", s, rr, cc) for s, rr, cc in naive.precedents(sheet, r, transitive)}
            assert region_cells(got_p, clip=CLIP) == want_p, (sheet, r, transitive)
    cyc = g.cycles()
    assert all(c.verified for c in cyc)
    assert bool(cyc) == naive.has_cycle()


def _rnd_endpoint(rnd: random.Random) -> tuple[bool, int, bool, int]:
    rrel, crel = rnd.random() < 0.6, rnd.random() < 0.6
    rv = rnd.randint(-3, 3) if rrel else rnd.randint(1, ROWS)
    cv = rnd.randint(-2, 2) if crel else rnd.randint(1, COLS)
    return (rrel, rv, crel, cv)


def _rnd_template(rnd: random.Random) -> list:
    out = []
    for _ in range(rnd.randint(1, 3)):
        shape = rnd.choice(["cell", "cell", "range", "column"])
        out.append(
            (
                rnd.choice([None, None, *SHEETS]),
                shape,
                _rnd_endpoint(rnd),
                _rnd_endpoint(rnd) if shape == "range" else None,
            )
        )
    return out


def _rnd_workbook(rnd: random.Random) -> dict:
    pool = [_rnd_template(rnd) for _ in range(rnd.randint(1, 4))]
    cells: dict = {}
    for sheet in SHEETS:
        for c in range(1, COLS + 1):
            if rnd.random() < 0.25:
                continue
            a = rnd.randint(1, ROWS)
            b = rnd.randint(a, ROWS)
            spans = [(a, b, rnd.randrange(len(pool)))]
            if b < ROWS and rnd.random() < 0.4:
                spans.append((b + 1, ROWS, rnd.randrange(len(pool))))
            hole = rnd.randint(1, ROWS) if rnd.random() < 0.3 else None
            for lo, hi, ti in spans:
                for r in range(lo, hi + 1):
                    f = _formula(pool[ti], r, c) if r != hole else None
                    if f is not None:
                        cells[(sheet, r, c)] = f
    return cells


def test_region_graph_equals_naive_graph_seeded() -> None:
    """The same property on 300 fixed-seed workbooks of full size (hypothesis shrinks toward small
    ones); counts are asserted so the run cannot pass vacuously."""
    total_cells = total_regions = cyclic = 0
    for seed in range(300):
        rnd = random.Random(seed)
        cells = _rnd_workbook(rnd)
        g = FormulaDependencyGraph.from_cells([book("fil_p", cells, SHEETS)])
        naive = NaiveGraph("fil_p", cells, SHEETS, CLIP)
        total_cells += len(cells)
        total_regions += g.region_count
        for _ in range(3):
            sheet = rnd.choice(SHEETS)
            r1, c1 = rnd.randint(1, ROWS + 2), rnd.randint(1, COLS + 2)
            r = (r1, c1, min(r1 + rnd.randint(0, 3), CLIP[0]), min(c1 + rnd.randint(0, 2), CLIP[1]))
            for transitive in (False, True):
                got = g.dependents("fil_p", sheet, _range(r), transitive=transitive)
                want = {("fil_p", s, rr, cc) for s, rr, cc in naive.dependents(sheet, r, transitive)}
                assert region_cells(got) == want, (seed, sheet, r, transitive)
                got_p = g.precedents("fil_p", sheet, _range(r), transitive=transitive)
                want_p = {("fil_p", s, rr, cc) for s, rr, cc in naive.precedents(sheet, r, transitive)}
                assert region_cells(got_p, clip=CLIP) == want_p, (seed, sheet, r, transitive)
        has = naive.has_cycle()
        cyclic += has
        assert bool(g.cycles()) == has, seed
    assert total_cells > 300 * 30
    assert total_regions < total_cells / 2  # regions compress
    assert 30 < cyclic < 270  # both kinds of workbook are exercised
