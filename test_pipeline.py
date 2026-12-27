"""Run:  python -m unittest -v"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import kpi_pipeline as kp


def frames(n=100, day="2018-01-02"):
    ids = [f"o{day}{i}" for i in range(n)]
    return {
        "orders": pd.DataFrame({"order_id": ids, "purchased_at": f"{day} 10:00:00", "state": "SP",
                                "item_value": 50.0, "freight": 5.0}),
        "deliveries": pd.DataFrame({"order_id": ids, "purchased_at": f"{day} 10:00:00",
                                    "delivered_at": ["2018-01-12 09:00:00"] * 10 + ["2018-01-10 18:00:00"] * (n - 10),
                                    "promised_at": "2018-01-10 00:00:00"}),
        "reviews": pd.DataFrame({"review_id": ids, "order_id": ids, "review_score": [1] * 20 + [5] * (n - 20),
                                 "answered_at": f"{day} 12:00:00"}),
    }


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def drop(self, data, week="2018-01-01"):
        folder = self.root / "inbox" / week
        folder.mkdir(parents=True, exist_ok=True)
        for name, df in data.items():
            df.to_csv(folder / f"{name}.csv", index=False)

    def run_it(self):
        return kp.run(self.root / "inbox", self.root / "t.db", self.root / "reports")

    def sql(self, q):
        con = sqlite3.connect(self.root / "t.db")
        try:
            return con.execute(q).fetchall()
        finally:
            con.close()

    def kpis(self):
        con = sqlite3.connect(self.root / "t.db")
        try:
            return kp.calculate(con)
        finally:
            con.close()

    def test_kpi_values_match_hand_calculation(self):
        self.drop(frames())
        self.assertEqual(self.run_it(), 0)
        k = self.kpis().set_index("kpi").value
        self.assertEqual(k["orders"], 100)
        self.assertEqual(k["revenue"], 5000)
        self.assertAlmostEqual(k["late_pct"], 10)       # arriving ON the promised day is not late
        self.assertAlmostEqual(k["avg_review"], 4.2)
        self.assertAlmostEqual(k["bad_review_pct"], 20)
        self.assertTrue((self.root / "reports" / "latest.html").exists())

    def test_running_twice_does_not_double_count(self):
        self.drop(frames())
        self.run_it(); self.run_it()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM orders"), [(100,)])

    def test_duplicates_and_a_few_bad_rows_are_removed_and_logged(self):
        f = frames()
        f["orders"].loc[0, "item_value"] = -5
        f["orders"] = pd.concat([f["orders"], f["orders"].tail(3)])
        self.drop(f)
        self.assertEqual(self.run_it(), 0)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM orders"), [(99,)])
        detail = self.sql("SELECT detail FROM load_log")[0][0]
        self.assertIn("duplicate rows removed (3)", detail)
        self.assertIn("invalid rows rejected (1)", detail)

    def test_bad_week_loads_nothing_and_signals_failure(self):
        self.drop(frames())
        bad = frames(day="2018-01-09")
        bad["reviews"].loc[:49, "review_score"] = 9
        self.drop(bad, "2018-01-08")
        self.assertEqual(self.run_it(), 1)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM orders"), [(100,)])   # good week only
        self.assertIn("failed checks", (self.root / "reports" / "latest.html").read_text(encoding="utf-8"))

    def test_missing_file_fails_then_recovers_when_fixed(self):
        f = frames()
        reviews = f.pop("reviews")
        self.drop(f)
        self.assertEqual(self.run_it(), 1)
        self.drop({"reviews": reviews})
        self.assertEqual(self.run_it(), 0)

    def test_unusual_week_is_flagged(self):
        for i, week in enumerate(pd.date_range("2018-01-01", periods=9, freq="7D").strftime("%Y-%m-%d")):
            n = 30 if i == 8 else 100 + i % 3
            f = frames(n, week)
            for c in ("delivered_at", "promised_at"):
                f["deliveries"][c] = "2018-04-01 00:00:00"
            self.drop(f, week)
        self.assertEqual(self.run_it(), 0)
        last = self.kpis().query("kpi == 'orders'").iloc[-1]
        self.assertEqual(last.status, "worse")


if __name__ == "__main__":
    unittest.main()
