"""Human-like pacing. Shopee flags accounts that behave like scripts: instant actions, no
read time, perfectly regular intervals, many accounts hit back-to-back. Everything here adds
the irregularity a real person has."""

from __future__ import annotations

import random
import time


def _sleep(lo: float, hi: float) -> float:
    secs = random.uniform(lo, hi)
    time.sleep(secs)
    return secs


def read_pause() -> float:
    """Time a person spends looking at a freshly loaded page before doing anything."""
    return _sleep(3.0, 7.5)


def between_pages() -> float:
    """Pause before paging to the next screen of results."""
    return _sleep(2.0, 5.0)


def between_accounts() -> float:
    """Gap between finishing one account and starting the next. The single most important
    signal: a human does NOT switch through 20 accounts in 20 seconds. Spread them out."""
    return _sleep(25.0, 75.0)


def tiny() -> float:
    """Small hesitation between micro-actions (a click, a focus)."""
    return _sleep(0.4, 1.4)


def wiggle(page) -> None:
    """A few idle mouse moves and a scroll, like someone glancing over the page.

    Best-effort: never let cosmetic humanising break the actual job.
    """
    try:
        w = random.randint(600, 1400)
        for _ in range(random.randint(2, 4)):
            page.mouse.move(random.randint(60, w), random.randint(80, 700), steps=random.randint(4, 12))
            time.sleep(random.uniform(0.2, 0.7))
        if random.random() < 0.7:
            page.mouse.wheel(0, random.randint(200, 900))
            time.sleep(random.uniform(0.3, 0.9))
    except Exception:
        pass


def shuffled(items: list) -> list:
    """Randomise account order so the sequence isn't identical every run."""
    out = list(items)
    random.shuffle(out)
    return out
