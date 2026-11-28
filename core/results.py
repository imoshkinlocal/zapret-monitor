"""Parsing of zapret test result files."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ANALYTICS_MARKER = "=== ANALYTICS ==="
BEST_MARKER = "Best strategy:"
_SCORE_RE = re.compile(r"([A-Za-z][A-Za-z ]*?)\s*:\s*(\d+)")


def normalize_name(name: str) -> str:
    clean = (name or "").strip()
    if clean.lower().endswith(".bat"):
        clean = clean[:-4]
    return clean


@dataclass
class StrategyScore:
    ok: int = 0
    fail: int = 0
    unsup: int = 0
    blocked: int = 0
    extra: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        # UNSUP means "this TLS mode is not supported by the target", not a failure.
        return self.ok + self.fail + self.blocked

    @property
    def health(self) -> float:
        return (self.ok / self.total) if self.total else 0.0


@dataclass
class TestResult:
    path: Path
    best: str = ""
    scores: dict[str, StrategyScore] = field(default_factory=dict)

    def score_for(self, name: str) -> StrategyScore | None:
        wanted = normalize_name(name).lower()
        for key, value in self.scores.items():
            if key.lower() == wanted:
                return value
        return None

    @property
    def best_score(self) -> StrategyScore | None:
        return self.score_for(self.best)


_PARSE_CACHE: dict[tuple[str, float], "TestResult"] = {}


def _remember(cache_key: tuple[str, float], result: "TestResult") -> None:
    if len(_PARSE_CACHE) > 200:
        _PARSE_CACHE.clear()
    _PARSE_CACHE[cache_key] = result


def parse_result_file(path: str | Path) -> TestResult:
    result_path = Path(path)
    try:
        cache_key = (str(result_path), result_path.stat().st_mtime)
    except OSError:
        cache_key = (str(result_path), 0.0)
    cached = _PARSE_CACHE.get(cache_key)
    if cached is not None:
        return cached

    text = result_path.read_text(encoding="utf-8-sig", errors="replace")
    result = TestResult(path=result_path)

    best_match = re.search(r"^Best strategy:\s*(.+?)\s*$", text, re.MULTILINE)
    if best_match:
        result.best = normalize_name(best_match.group(1))

    start = text.find(ANALYTICS_MARKER)
    if start < 0:
        _remember(cache_key, result)
        return result
    start += len(ANALYTICS_MARKER)
    end = text.find(BEST_MARKER, start)
    block = text[start : end if end >= 0 else len(text)]

    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("==="):
            continue
        if ":" not in line:
            continue
        name, body = line.split(":", 1)
        name = normalize_name(name)
        if not name:
            continue
        score = StrategyScore()
        for key, value in _SCORE_RE.findall(body):
            label = key.strip().upper()
            number = int(value)
            if label == "OK" or label == "HTTP OK":
                score.ok = number
            elif label == "FAIL":
                score.fail = number
            elif label == "UNSUP":
                score.unsup = number
            elif label == "BLOCKED":
                score.blocked = number
            elif label == "ERR":
                score.fail = max(score.fail, number)
            elif label == "PING OK":
                score.extra["ping_ok"] = number
            else:
                score.extra[label.lower().replace(" ", "_")] = number
        result.scores[name] = score

    _remember(cache_key, result)
    return result


def find_result_file(results_dir: str | Path, since_ts: float) -> Path | None:
    folder = Path(results_dir)
    if not folder.is_dir():
        return None
    candidates = [
        item
        for item in folder.glob("test_results_*.txt")
        if item.is_file() and item.stat().st_mtime >= since_ts - 2
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.stat().st_mtime)


@dataclass
class StrategySnapshot:
    """Newest known score for a single strategy across all result files."""

    score: StrategyScore
    tested_at: datetime
    source: Path


def latest_result_file(results_dir: str | Path) -> Path | None:
    folder = Path(results_dir)
    if not folder.is_dir():
        return None
    candidates = [item for item in folder.glob("test_results_*.txt") if item.is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.stat().st_mtime)


def latest_snapshots(
    results_dir: str | Path, limit: int = 80
) -> dict[str, StrategySnapshot]:
    """Merge every result file, keeping the newest score per strategy.

    Quick checks only cover one strategy, so a single result file cannot
    describe the whole catalog. Walking the files in chronological order
    merges partial runs into a full picture.
    """
    folder = Path(results_dir)
    if not folder.is_dir():
        return {}

    files = [item for item in folder.glob("test_results_*.txt") if item.is_file()]
    files.sort(key=lambda item: item.stat().st_mtime)
    if limit > 0:
        files = files[-limit:]

    snapshots: dict[str, StrategySnapshot] = {}
    for path in files:
        try:
            parsed = parse_result_file(path)
            tested_at = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            continue
        for name, score in parsed.scores.items():
            snapshots[name] = StrategySnapshot(
                score=score, tested_at=tested_at, source=path
            )
    return snapshots
