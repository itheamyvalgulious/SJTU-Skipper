"""Offline consistency checks for the submitted scores and report."""

import unittest

from . import agentbench, imagebench, notebench
from .__main__ import tables
from .common import LESSONS, ROOT, SUBSET, paired


class BenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.refs = notebench.evaluate()

    def test_coverage(self):
        self.assertEqual(len(self.rows), 51)
        self.assertEqual(sum(map(len, self.refs.values())), 240)
        self.assertEqual(sum(r["blocks"] for r in self.rows.values()), 145)
        self.assertEqual(sum(not r["blocks"] for r in self.rows.values()), 3)

    def test_algorithm_example(self):
        r = self.rows["algorithms_01", "archive"]
        self.assertEqual((r["body"], r["value"], r["aid"], r["product"]), (76, 4.875, 8, 88.875))

    def test_comparisons(self):
        gap, record = paired(self.rows, LESSONS, "archive", "direct", "product")
        self.assertEqual(record, (8, 0, 4))
        self.assertAlmostEqual(gap, 1.991666667)
        self.assertAlmostEqual(paired(self.rows, SUBSET, "native", "direct")[0], 0.080555556)

    def test_reviews(self):
        self.assertEqual(sum(agentbench.reviews().values()), 11)

    def test_image_census(self):
        self.assertEqual(dict(imagebench.tables())["ImageRows"][-1], ("合计", 54, 49, 48, 41, 11, 2))

    def test_scales(self):
        row = dict(core="2"*12, example="2222", board="2222", locations="1 " * 14,
                   audit="222222", flags="", teaching="555", visual="2222")
        self.assertEqual(notebench.score(row, [(1, 12)])["product"], 100)
        self.assertEqual(notebench.score(row, [])["product"], 88)
        with self.assertRaises(ValueError):
            notebench.score(dict(row, audit="222220"), [])
        with self.assertRaises(ValueError):
            notebench.score(dict(row, board="0022"), [])

    def test_report_matches_data(self):
        self.assertEqual(tables(), (ROOT / "doc/results.tex").read_text(encoding="utf-8"))
