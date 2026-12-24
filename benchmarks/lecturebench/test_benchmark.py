"""Offline consistency checks for the submitted scores and report."""

import unittest
from statistics import mean

from . import agentbench, imagebench, notebench
from .__main__ import tables
from .notebench import Window
from .notebench.sampling import risk, sample
from .common import LESSONS, ROOT, SUBSET, paired, read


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
        self.assertEqual(round(r["product"], 2), 84.08)

    def test_comparisons(self):
        gap, record = paired(self.rows, LESSONS, "archive", "direct", "product")
        self.assertEqual(record, (12, 0, 0))
        self.assertEqual(round(gap, 2), 14.02)
        self.assertEqual(round(paired(self.rows, SUBSET, "native", "direct")[0], 2), 1.81)

    def test_reviews(self):
        self.assertEqual(sum(agentbench.reviews().values()), 11)

    def test_image_census(self):
        self.assertEqual(dict(imagebench.tables())["ImageRows"][-1], ("合计", 54, 49, 48, 41, 11, 2))

    def test_scales(self):
        row = dict(core="4"*12, example="4444", board="4444", locations="1 " * 14, teaching="5555")
        group = [Window(1, 4, "random", j, "OK") for j in (1, 2, 3)]
        group.extend(Window(i, 4, "risk", i+3, "OK") for i in range(1, 11))
        result = notebench.score(row, group, [(1, "test", 10)], 15)
        self.assertEqual((result["text"], result["product"]), (100, 100))
        self.assertEqual(notebench.score(row, group, [], 0)["product"], 75)
        with self.assertRaises(ValueError):
            notebench.score(dict(row, board="0044"), group, [], 0)
        self.assertEqual(result["stress"], 100)

    def test_official_archive_only(self):
        main = {k: r for k, r in self.rows.items() if k[1] in ("archive", "direct", "outline")}
        self.assertEqual(len(main), 36)
        # Removing all fifteen ablations must leave every NoteBench table unchanged.
        t = dict(notebench.tables(main, self.refs))
        self.assertEqual(t, dict(notebench.tables(self.rows, self.refs)))
        name, *values = t["QualityRows"][0]
        self.assertEqual(name, "Skipper 归档正式笔记")
        for field, value in zip((*notebench.FIELDS, "text", "product"), values, strict=True):
            self.assertEqual(value, mean(main[k, "archive"][field] for k in LESSONS))
        notes = {(r["lesson"], r["method"]): r for r in read("notebench/scores.csv")}
        notes[SUBSET[0], "archive"] = notes[SUBSET[0], "no_review"]
        with self.assertRaisesRegex(ValueError, "official archive"):
            notebench.verify_archive(notes)

    def test_all_ten_required(self):
        ordinary = [Window(1, 4, "random", j, "OK") for j in (1, 2, 3)]
        group = ordinary + [Window(i, 4, "risk", i+3, "m") for i in range(1, 11)]
        self.assertEqual(notebench.reliability(group), 25)
        with self.assertRaises(ValueError):
            notebench.reliability(group[:-1])
        group[-1] = group[-1]._replace(severity="M")
        self.assertEqual(notebench.reliability(group), 20)
        group[-2] = group[-2]._replace(severity="C")
        for weight in (0, 2.5, 5):
            self.assertEqual(notebench.reliability(group, weight=weight), 25-weight)

    def test_weighted_loss(self):
        for level, loss in [("C", 1), ("M", .50), ("m", .15), ("s", .05), ("OK", 0)]:
            items = [Window(1, 4, "random", j, level) for j in (1, 2, 3)]
            items += [Window(2, 5, "random", j, "OK") for j in (4, 5, 6)]
            self.assertAlmostEqual(notebench.ordinary_loss(items), 4*loss/9)
            self.assertEqual(notebench.stress_pass(items[0]), loss < .50)

    def test_sampling(self):
        line = "A mathematical statement holds when n = "
        text = "\n".join(["# Title", "::: extra", line+"101", ":::", line+"0"] +
                         [line+str(j) for j in range(53)])
        draws = list(sample(text, "example"))
        self.assertEqual(draws, list(sample(text, "example")))
        self.assertEqual((len(draws), sum(n for _, n, _, _ in draws)), (10, 53))
        ids = [i for _, _, normal, extra in draws for i in (*normal, extra)]
        self.assertEqual(len(set(ids)), 40)
        self.assertGreater(min(ids), 4)
        with self.assertRaises(ValueError):
            list(sample("\n".join([line+str(j) for j in range(39)]), "short"))

    def test_risk_priority(self):
        text = "\n".join(f"当且仅当 n = {i} 因此 x = {i}" if i%2 else
                         f"A simple equation x = {i}" for i in range(100))
        for _, _, _, selected in sample(text, "cue"):
            self.assertEqual(risk(text.splitlines()[selected-1]), 3)

    def test_real_draws(self):
        points = [a for r in self.rows.values() for a in r["audit"]]
        self.assertEqual((len(points), sum(a.size for a in points[::4])), (2040, 6610))
        self.assertEqual(sum(x.panel == "random" for x in points), 1530)
        for m, count in [("archive", 119), ("direct", 110), ("outline", 112)]:
            self.assertEqual(sum(self.rows[k, m]["stress"] for k in LESSONS), 10*count)

    def test_sensitivity(self):
        t = dict(notebench.tables(self.rows, self.refs))
        self.assertAlmostEqual(t["LossRows"][1][-1], t["GapRows"][2][1])
        self.assertEqual([x[-1] for x in t["ErrorCounts"]], ["11/12", "5/12", "5/12"])
        for col, gap in enumerate((2, 0, 1), start=3):
            self.assertAlmostEqual(t["PageWeights"][-1][col], t["GapRows"][gap][1])
        for _, a, b, relative in t["DeficitRows"]:
            self.assertAlmostEqual(relative, 100*(b-a)/b)

    def test_resampling(self):
        self.assertEqual(notebench.interval([3]*12), (3, 3))
        tables_by_name = dict(notebench.tables(self.rows, self.refs))
        weights = tables_by_name["VisualWeights"][0]
        for col, i in (("text", 0), ("product", 3)):
            self.assertAlmostEqual(weights[i], paired(self.rows, LESSONS, "archive", "direct", col)[0])

    def test_report_matches_data(self):
        self.assertEqual(tables(), (ROOT / "doc/results.tex").read_text(encoding="utf-8"))
