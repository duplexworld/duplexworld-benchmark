# small readers, number and time formats, the dash guard and exact statistics for the demo pages
"""Helpers every demo builder shares: tolerant JSON readers, number and time formats, HTML escaping, the dash guard
(no page shows an em dash, an en dash or a run of hyphens) and exact small-n statistics (Clopper-Pearson, Fisher)."""

from __future__ import annotations

import html
import json
import math
import os
import re
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "jload",
    "jlines",
    "fnum",
    "r3",
    "fmt_t",
    "fmt_t_tenths",
    "esc",
    "short",
    "expand_env",
    "nodash",
    "clean",
    "visible_dashes",
    "write_checked",
    "cp_interval",
    "fisher_two_sided",
    "fmt_ci",
    "fmt_p",
]


# ------------------------------------------------------------------ readers
def jload(p: Path, default: Any = None) -> Any:
    """The JSON content of ``p``, or ``default`` when the file is missing or not JSON."""
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return default


def jlines(p: Path) -> list[dict]:
    """Every JSON line of ``p`` that parses; a missing file gives an empty list."""
    out: list[dict] = []
    try:
        with open(p) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def expand_env(s: str) -> str:
    """``${NAME}`` and ``${NAME:-default}`` expanded from the environment, then ``~``."""
    s = re.sub(
        r"\$\{([A-Za-z_][A-Za-z0-9_]*):-([^}]*)\}",
        lambda m: os.environ.get(m.group(1)) or m.group(2),
        s,
    )
    s = re.sub(
        r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: os.environ.get(m.group(1), ""), s
    )
    return os.path.expanduser(s)


# ------------------------------------------------------------------ numbers, times, text
def fnum(x: Any) -> Optional[float]:
    """``x`` as a finite float, else None."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def r3(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(float(x), 3)


def fmt_t(t: Optional[float]) -> str:
    """Episode time as ``m:ss`` (``?`` when unknown)."""
    if t is None:
        return "?"
    t = max(0.0, float(t))
    return "%d:%02d" % (int(t // 60), int(t % 60))


def fmt_t_tenths(t: Optional[float]) -> str:
    """Episode time as ``m:ss.s`` (``n/a`` when unknown), for tables that need tenths."""
    if t is None:
        return "n/a"
    t = max(0.0, float(t))
    return "%d:%04.1f" % (int(t // 60), t - 60 * int(t // 60))


def esc(s: Any) -> str:
    return html.escape("" if s is None else str(s))


def short(s: Any, n: int = 48) -> str:
    """One line of at most ``n`` characters, ending in an ellipsis when cut."""
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


# ------------------------------------------------------------------ the dash guard
def nodash(s: str) -> str:
    """Recorded text without em or en dashes (a comma, or an ellipsis at a line end); a run of hyphens stays visible
 as a marker such as ``[2 hyphens]``."""
    s = re.sub(r"\s*[\u2014\u2013]\s*$", "\u2026", s, flags=re.M)
    s = re.sub(r"\s*[\u2014\u2013]\s*", ", ", s)
    return re.sub(r"-{2,}(?![A-Za-z])", lambda m: "[%d hyphens]" % len(m.group(0)), s)


KEEP_RAW = frozenset(
    {
        "img",
        "src",
        "file",
        "poster",
        "record_dir",
        "agent_img",
        "user_img",
        "path",
        "slug",
        "files",
        "href",
    }
)


def clean(x: Any, key: str = "", keep: frozenset = KEEP_RAW) -> Any:
    """``nodash`` on every string inside ``x`` except values under the keys in ``keep`` (paths and file names)."""
    if isinstance(x, str):
        return x if key in keep else nodash(x)
    if isinstance(x, list):
        return [clean(v, key, keep) for v in x]
    if isinstance(x, dict):
        return {k: clean(v, k, keep) for k, v in x.items()}
    return x


def visible_dashes(page_html: str) -> list[str]:
    """Snippets of the visible text (no style, script, comment or tag) holding an em dash, an en dash or ``--`` that
 is not a command-line flag."""
    t = re.sub(r"<(script|style)\b.*?</\1>", " ", page_html, flags=re.S | re.I)
    t = re.sub(r"<!--.*?-->", " ", t, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return [
        t[max(0, m.start() - 40) : m.end() + 40].replace("\n", " ")
        for m in re.finditer(r"\u2014|\u2013|--(?![A-Za-z])", t)
    ]


def write_checked(path: Path, page_html: str) -> None:
    """Write a page, refusing one whose visible text holds a dash (house rule)."""
    bad = visible_dashes(page_html)
    if bad:
        raise ValueError("%s would show a dash: %s" % (path, bad[:3]))
    Path(path).write_text(page_html)


# ------------------------------------------------------------------ exact statistics for small n
def _cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(0, k + 1))


def cp_interval(
    k: int, n: int, alpha: float = 0.05
) -> tuple[Optional[float], Optional[float]]:
    """Clopper-Pearson exact interval for ``k`` of ``n``, by bisection on the binomial tail."""
    if n <= 0:
        return None, None

    def solve(f, target):
        lo, hi = 0.0, 1.0
        for _ in range(80):
            mid = (lo + hi) / 2
            if f(mid) < target:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2

    lower = 0.0 if k == 0 else solve(lambda p: 1 - _cdf(k - 1, n, p), alpha / 2)
    upper = 1.0 if k == n else solve(lambda p: -_cdf(k, n, p), -alpha / 2)
    return lower, upper


def fisher_two_sided(a: int, b: int, c: int, d: int) -> float:
    """Fisher's exact test on ``[[a, b], [c, d]]``, two-sided: the tables no more likely than the observed one."""
    r1, r2, c1 = a + b, c + d, a + c
    n = r1 + r2

    def pr(x):
        return math.comb(r1, x) * math.comb(r2, c1 - x) / math.comb(n, c1)

    p0 = pr(a)
    lo, hi = max(0, c1 - r2), min(r1, c1)
    return min(1.0, sum(pr(x) for x in range(lo, hi + 1) if pr(x) <= p0 * (1 + 1e-9)))


def fmt_ci(k: int, n: int) -> str:
    """``"0.12 to 0.88"``, the 95 percent exact interval, or empty for n = 0."""
    lo, hi = cp_interval(k, n)
    if lo is None:
        return ""
    return "%.2f to %.2f" % (lo, hi)


def fmt_p(p: float) -> str:
    return "p = %.2g" % p if p >= 0.001 else "p < 0.001"
