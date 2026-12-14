"""Parsing of zapret ``test zapret.ps1`` result files."""

import tempfile
import unittest
from pathlib import Path

from core import results

SAMPLE = """\
=== ANALYTICS ===
general (ALT1).bat : OK: 12, FAIL: 3, UNSUP: 1, BLOCKED: 2
general (ALT2).bat : OK: 4, FAIL: 9, UNSUP: 0, BLOCKED: 1
general (HTTP).bat : HTTP OK: 7, ERR: 1, UNSUP: 0, Ping OK: 5, Fail: 2
Best strategy: general (ALT1).bat
"""


class ResultFileTests(unittest.TestCase):
    def _parse(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test_results_2026-12-08_21-21-40.txt"
            path.write_text(text, encoding="utf-8")
            return results.parse_result_file(path)

    def test_parses_counts_and_ignores_unsupported_in_total(self):
        parsed = self._parse(SAMPLE)
        alt1 = parsed.score_for("general (ALT1)")
        self.assertEqual((alt1.ok, alt1.fail, alt1.unsup, alt1.blocked), (12, 3, 1, 2))
        self.assertEqual(alt1.total, 17)

    def test_http_ok_and_ping_are_kept_apart(self):
        parsed = self._parse(SAMPLE)
        http = parsed.score_for("general (HTTP)")
        self.assertEqual(http.ok, 7)
        self.assertEqual(http.fail, 2)
        self.assertEqual(http.extra["ping_ok"], 5)

    def test_best_strategy_is_taken_from_the_best_line(self):
        parsed = self._parse(SAMPLE)
        self.assertEqual(parsed.best, "general (ALT1)")
        self.assertEqual(parsed.best_score.ok, 12)

    def test_file_without_analytics_has_no_scores(self):
        parsed = self._parse("Best strategy: general.bat\n")
        self.assertEqual(parsed.best, "general")
        self.assertEqual(parsed.scores, {})


if __name__ == "__main__":
    unittest.main()
