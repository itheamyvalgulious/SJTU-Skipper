"""Offline consistency checks for the submitted scores and report."""

import unittest

from . import agentbench, imagebench, notebench
from .__main__ import tables
from .notebench.sampling import sample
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
        self.assertEqual((r["coverage"], r["value"], r["visual"]), (29.25, 4, 10))
        self.assertEqual(round(r["product"], 2), 83.79)

    def test_comparisons(self):
        gap, record = paired(self.rows, LESSONS, "archive", "direct", "product")
        self.assertEqual(record, (11, 0, 1))
        self.assertEqual(round(gap, 2), 11.23)
        self.assertEqual(round(paired(self.rows, SUBSET, "native", "direct")[0], 2), -0.26)

    def test_reviews(self):
        self.assertEqual(sum(agentbench.reviews().values()), 11)

    def test_image_census(self):
        self.assertEqual(dict(imagebench.tables())["ImageRows"][-1], ("合计", 54, 49, 48, 41, 11, 2))

    def test_scales(self):
        row = dict(core="4"*12, example="4444", board="4444", locations="1 " * 14, teaching="5555")
        group = [(j, 1, 0, [2]*4, 0) for j in range(1, 11)]
        result = notebench.score(row, group, [(1, "test", 10)], 15)
        self.assertEqual((result["text"], result["product"]), (100, 100))
        self.assertEqual(notebench.score(row, group, [], 0)["product"], 75)
        with self.assertRaises(ValueError):
            notebench.score(dict(row, board="0044"), group, [], 0)
        group[0] = (1, 3, 0, [0, 2, 2, 2], 1)
        self.assertEqual(notebench.reliability(group), 22)

    def test_sampling(self):
        line = "A mathematical statement holds when n = "
        text = "\n".join(["# Title", "::: extra", line+"101", ":::", line+"0"] +
                         [line+str(j) for j in range(23)])
        draws = list(sample(text, "example"))
        self.assertEqual(draws, list(sample(text, "example")))
        self.assertEqual((len(draws), sum(n for _, n in draws)), (10, 23))
        self.assertTrue(all(i > 4 for i, _ in draws))
        self.assertNotEqual(draws[0], next(sample(text, "example", (1,)+(0,)*9)))
        with self.assertRaises(ValueError):
            list(sample(text, "example", (9,)*10))

    def test_real_draws(self):
        points = [a for r in self.rows.values() for a in r["audit"]]
        self.assertEqual((len(points), sum(a[1] for a in points)), (510, 6610))
        self.assertEqual(sum(a[4] for a in points), 7)

    def test_resampling(self):
        self.assertEqual(notebench.interval([3]*12), (3, 3))
        tables_by_name = dict(notebench.tables(self.rows, self.refs))
        weights = tables_by_name["VisualWeights"][0]
        for col, i in (("text", 0), ("product", 3)):
            self.assertAlmostEqual(weights[i], paired(self.rows, LESSONS, "archive", "direct", col)[0])

    def test_report_matches_data(self):
        self.assertEqual(tables(), (ROOT / "doc/results.tex").read_text(encoding="utf-8"))
