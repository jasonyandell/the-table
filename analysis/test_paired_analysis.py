"""Tests for paired_analysis.py using synthetic per_hand.csv fixtures."""
import csv
import math
import os
import subprocess
import sys
import tempfile
import unittest

import paired_analysis


FIELDNAMES = ["game_idx", "hand_idx", "a_team", "seed", "decl_id", "bidder_is_a", "made"]


def write_per_hand(directory, rows):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "per_hand.csv"), "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDNAMES + [f for f in ("bidder", "dealer", "team_a_pts", "team_b_pts") if rows and f in rows[0]])
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def make_pair(game_idx, hand_idx, seed, decl_id, rob_made, eq_made, flip_a_team=False):
    """Create two mirrored rows (a_team 0 and 1) for the same deal."""
    rob_team = 1 if flip_a_team else 0
    eq_team = 0 if flip_a_team else 1
    return [
        {
            "game_idx": game_idx,
            "hand_idx": hand_idx,
            "a_team": rob_team,
            "seed": seed,
            "decl_id": decl_id,
            "bidder_is_a": 1,
            "made": int(rob_made),
        },
        {
            "game_idx": game_idx,
            "hand_idx": hand_idx,
            "a_team": eq_team,
            "seed": seed,
            "decl_id": decl_id,
            "bidder_is_a": 0,
            "made": int(eq_made),
        },
    ]


class PairedAnalysisTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_margin_includes_unpaired_and_follows_player_across_swap(self):
        rows = make_pair(0, 0, 42, 1, True, True)
        rows.append(make_pair(0, 1, 43, 1, True, False)[0])
        for row, points in zip(rows, (40, 12, 38)):
            row.update(team_a_pts=points, team_b_pts=42 - points)
        write_per_hand(self.root, rows)
        stats = paired_analysis.analyze([self.root])
        self.assertEqual(stats["mean_margin"], (38 - 18 + 34) / 3)
        self.assertEqual(stats["a_marks"], 2)
        self.assertIn("+18.000 (points on 3/3 hands, all hands include 1 unpaired)",
                      paired_analysis.format_report(stats))

    def test_bidder_points_at_contract_boundary(self):
        for points in (29, 30):
            made = int(points >= 30)
            rows = make_pair(3, 7, 42, 1, made, made)
            for row in rows:
                a = points if row["bidder_is_a"] else 42 - points
                row.update(team_a_pts=a, team_b_pts=42 - a)
            write_per_hand(self.root, rows)
            self.assertEqual(paired_analysis.analyze([self.root])["mean_margin"], 0)
            for i, row in enumerate(rows):
                bad = dict(row, made=1 - made)
                for sample in ([bad], [bad, rows[1 - i]]):
                    with self.subTest(points=points, bidder_is_a=i == 0, size=len(sample)):
                        self.check_invalid_deal(sample, "contradict made")

    def test_invalid_point_totals(self):
        rows = make_pair(3, 7, 42, 1, True, False)
        rows[1].update(team_a_pts=30, team_b_pts=12)
        for a, b in ((-1, 43), (43, -1), (30, 13), (30, 11), ("x", 12)):
            bad = dict(rows[0], team_a_pts=a, team_b_pts=b)
            for sample in ([bad], [bad, rows[1]]):
                with self.subTest(a=a, b=b, size=len(sample)):
                    self.check_invalid_deal(sample, "invalid points")

    def test_incomplete_points_suppress_mean(self):
        rows = make_pair(0, 0, 42, 1, True, True)
        for row in rows:
            row.update(team_a_pts=30, team_b_pts=12)
        del rows[1]["team_b_pts"]
        for sample, count in [(rows, 1), (make_pair(0, 0, 42, 1, True, True), 0), ([], 0)]:
            write_per_hand(self.root, sample)
            stats = paired_analysis.analyze([self.root])
            self.assertIsNone(stats["mean_margin"])
            self.assertIn(f"n/a (points on {count}/{len(sample)} hands", paired_analysis.format_report(stats))
            self.assertEqual(stats["n_pairs"], len(sample) // 2)

    def test_partner_cannot_replace_forced_bidder(self):
        rows = make_pair(2, 7, 42, 1, True, False, flip_a_team=True)
        rows[0].update(bidder=1, dealer=0)
        rows[1].update(bidder=3, dealer=2)
        write_per_hand(self.root, rows)
        with self.assertRaisesRegex(ValueError, r"per_hand.csv: game_idx=2, hand_idx=7: mismatched bidder"):
            paired_analysis.analyze([self.root])

    def test_rotating_dealer_and_legacy_totals(self):
        rows = []
        for hand, dealer in enumerate((3, 0, 1, 2)):
            pair = make_pair(0, hand, hand, 1, True, False, flip_a_team=hand % 2 == 1)
            for row in pair:
                row.update(dealer=dealer, bidder=hand)
            rows.extend(pair)
        rows.pop()
        write_per_hand(self.root, rows)
        stats = paired_analysis.analyze([self.root])
        self.assertEqual((stats["n_pairs"], stats["hands"]), (3, 7))
        for row in rows:
            del row["dealer"], row["bidder"]
        write_per_hand(self.root, rows)
        self.assertEqual(paired_analysis.analyze([self.root]), stats)

    def test_invalid_seat_evidence(self):
        for evidence, error in [
            (dict(bidder=4), "invalid bidder"),
            (dict(dealer=""), "invalid dealer"),
            (dict(dealer=1, bidder=0), "dealer"),
            (dict(bidder=1), "bidder_is_a"),
            (dict(dealer=0), "bidder_is_a"),
        ]:
            with self.subTest(evidence=evidence):
                rows = make_pair(0, 0, 42, 1, True, False)
                for row in rows:
                    row.update(evidence)
                write_per_hand(self.root, rows)
                with self.assertRaisesRegex(ValueError, error):
                    paired_analysis.analyze([self.root])

    def test_repeated_input_file(self):
        run = os.path.join(self.root, "run")
        write_per_hand(run, make_pair(0, 0, 42, 1, True, False))
        link = os.path.join(self.root, "link")
        os.symlink(run, link)
        hard = os.path.join(self.root, "hard")
        os.mkdir(hard)
        original = os.path.join(run, "per_hand.csv")
        os.link(original, os.path.join(hard, "per_hand.csv"))
        for alias in (run, os.path.join(run, "."), link, hard):
            with self.subTest(alias=alias), self.assertRaises(ValueError) as error:
                paired_analysis.analyze([run, alias])
            message = str(error.exception)
            self.assertIn(original, message)
            self.assertIn(os.path.join(alias, "per_hand.csv"), message)
            self.assertEqual(message.count("per_hand.csv"), 2)

    def test_distinct_files_with_identical_deals_pool(self):
        runs = [os.path.join(self.root, name) for name in ("first", "second")]
        for run in runs:
            write_per_hand(run, make_pair(0, 0, 42, 1, True, False))
        stats = paired_analysis.analyze(runs)
        self.assertEqual(stats["n_pairs"], 2)
        self.assertEqual(stats["discordant"], 2)

    def test_mirrored_pairing_discordants_mcnemar_ci_and_by_decl(self):
        # 10 mirrored pairs across two directories:
        # decl 4 (6 pairs): 1 rob-only, 3 eq-only, 1 both, 1 neither
        # decl 6 (4 pairs): 0 rob-only, 2 eq-only, 1 both, 1 neither
        # Totals: n_pairs=10, rob_made=3, eq_made=7, rob_only=1, eq_only=5,
        #         both=2, neither=2, discordant=6
        dir1 = os.path.join(self.root, "run1")
        dir2 = os.path.join(self.root, "run2")

        rows1 = []
        rows1 += make_pair(0, 0, "s1", "4", rob_made=True, eq_made=False)
        rows1 += make_pair(0, 1, "s2", "4", rob_made=False, eq_made=True, flip_a_team=True)
        rows1 += make_pair(0, 2, "s3", "4", rob_made=False, eq_made=True)
        rows1 += make_pair(0, 3, "s4", "4", rob_made=False, eq_made=True)
        rows1 += make_pair(0, 4, "s5", "4", rob_made=True, eq_made=True)
        rows1 += make_pair(0, 5, "s6", "4", rob_made=False, eq_made=False)
        write_per_hand(dir1, rows1)

        # Reuse game_idx=0, hand_idx=0..3 in dir2 to confirm paths stay distinct.
        rows2 = []
        rows2 += make_pair(0, 0, "t1", "6", rob_made=False, eq_made=True)
        rows2 += make_pair(0, 1, "t2", "6", rob_made=False, eq_made=True)
        rows2 += make_pair(0, 2, "t3", "6", rob_made=True, eq_made=True)
        rows2 += make_pair(0, 3, "t4", "6", rob_made=False, eq_made=False)
        write_per_hand(dir2, rows2)

        stats = paired_analysis.analyze([dir1, dir2])

        self.assertEqual(stats["instances"], 2)
        self.assertEqual(stats["hands"], 20)
        self.assertEqual(stats["n_pairs"], 10)
        self.assertEqual(stats["rob_made"], 3)
        self.assertEqual(stats["eq_made"], 7)
        self.assertEqual(stats["rob_only"], 1)
        self.assertEqual(stats["eq_only"], 5)
        self.assertEqual(stats["both"], 2)
        self.assertEqual(stats["neither"], 2)
        self.assertEqual(stats["discordant"], 6)

        # Unpaired-inclusive marks:
        # rob wins a mark when bidder_is_a==1 & made==1 (rob_made=3)
        # or bidder_is_a==0 & made==0 (n_pairs - eq_made = 3) -> 6 marks total.
        self.assertEqual(stats["a_marks"], 6)
        self.assertEqual(stats["b_marks"], 14)

        # McNemar z = (1 - 5) / sqrt(6)
        expected_z = (1 - 5) / math.sqrt(6)
        self.assertAlmostEqual(stats["mcnemar_z"], expected_z, places=12)

        # Discordant share & 95% CI
        p = 1 / 6
        self.assertAlmostEqual(stats["discordant_share"], p, places=12)
        self.assertAlmostEqual(stats["discordant_ci"][0], 0.03005, delta=0.00001)
        self.assertAlmostEqual(stats["discordant_ci"][1], 0.56351, delta=0.00001)

        # Make-rate diff & discordant-only 95% CI
        diff = (3 - 7) / 10
        sed = math.sqrt(6) / 10
        self.assertAlmostEqual(stats["make_rate_diff"], diff, places=12)
        self.assertAlmostEqual(stats["make_rate_ci"][0], diff - 1.96 * sed, places=12)
        self.assertAlmostEqual(stats["make_rate_ci"][1], diff + 1.96 * sed, places=12)

        # By-declaration breakdown
        self.assertEqual(stats["by_decl"], {"4": (1, 3, 6), "6": (0, 2, 4)})

        # Report formatting sanity check
        report = paired_analysis.format_report(stats)
        self.assertIn("instances: 2", report)
        self.assertIn("hands total 20: rob marks 6 (30.0%), eq 14", report)
        self.assertIn("mirrored pairs: 10", report)
        self.assertIn("McNemar z = -1.63", report)
        self.assertIn("make-rate edge rob-eq: -40.00%", report)
        self.assertIn("decl 4: rob   1  eq   3  pairs 6", report)
        self.assertIn("decl 6: rob   0  eq   2  pairs 4", report)

    def test_unpaired_stragglers_counted_in_totals_only(self):
        d = os.path.join(self.root, "stragglers")
        rows = make_pair(0, 0, "s1", "3", rob_made=True, eq_made=False)
        # Add two unpaired straggler hands:
        # 1) rob bids and makes -> a_marks += 1
        # 2) eq bids and is set (made=0) -> a_marks += 1
        rows.append({
            "game_idx": 0, "hand_idx": 1, "a_team": 0,
            "seed": "s2", "decl_id": "3", "bidder_is_a": 1, "made": 1,
        })
        rows.append({
            "game_idx": 0, "hand_idx": 2, "a_team": 1,
            "seed": "s3", "decl_id": "5", "bidder_is_a": 0, "made": 0,
        })
        write_per_hand(d, rows)

        stats = paired_analysis.analyze([d])
        self.assertEqual(stats["n_pairs"], 1)
        self.assertEqual(stats["hands"], 4)
        # From pair: rob made (a_mark), eq set (a_mark) -> 2; plus 2 straggler a_marks = 4
        self.assertEqual(stats["a_marks"], 4)
        self.assertEqual(stats["b_marks"], 0)
        self.assertEqual(stats["by_decl"], {"3": (1, 0, 1)})

    def test_single_discordant_wilson_interval(self):
        for rob_made, expected, printed in (
            (True, (0.20654, 1.0), "100.0%  95% Wilson [20.7%, 100.0%]"),
            (False, (0.0, 0.79346), "0.0%  95% Wilson [0.0%, 79.3%]"),
        ):
            with self.subTest(rob_made=rob_made):
                d = os.path.join(self.root, str(rob_made))
                write_per_hand(d, make_pair(0, 0, "s1", "2", rob_made, not rob_made))
                stats = paired_analysis.analyze([d])
                for actual, bound in zip(stats["discordant_ci"], expected):
                    self.assertAlmostEqual(actual, bound, places=5)
                self.assertIn("discordant share rob " + printed, paired_analysis.format_report(stats))

    def test_all_concordant_pairs_skips_mcnemar(self):
        d = os.path.join(self.root, "concordant")
        rows = (
            make_pair(0, 0, "s1", "2", rob_made=True, eq_made=True)
            + make_pair(0, 1, "s2", "2", rob_made=False, eq_made=False)
        )
        rows.append(make_pair(0, 2, "s3", "2", True, False)[0])
        write_per_hand(d, rows)

        stats = paired_analysis.analyze([d])
        self.assertEqual(stats["n_pairs"], 2)
        self.assertEqual(stats["discordant"], 0)
        self.assertEqual(stats["make_rate_diff"], 0.0)
        self.assertIsNone(stats["discordant_share"])
        self.assertIsNone(stats["discordant_ci"])
        self.assertIsNone(stats["mcnemar_z"])
        self.assertIsNone(stats["make_rate_ci"])
        report = paired_analysis.format_report(stats)
        self.assertNotIn("McNemar z", report)
        self.assertNotIn("discordant share", report)
        self.assertIn("  make-rate edge rob-eq: +0.00% per contract", report.splitlines())

    def test_empty_and_unpaired_only_do_not_divide_by_zero(self):
        empty_dir = os.path.join(self.root, "empty")
        write_per_hand(empty_dir, [])
        stats_empty = paired_analysis.analyze([empty_dir])
        self.assertEqual(stats_empty["hands"], 0)
        self.assertEqual(stats_empty["n_pairs"], 0)
        report_empty = paired_analysis.format_report(stats_empty)
        self.assertIn("hands total 0", report_empty)
        self.assertIn("mirrored pairs: 0", report_empty)

        unpaired_dir = os.path.join(self.root, "unpaired_only")
        write_per_hand(unpaired_dir, [{
            "game_idx": 0, "hand_idx": 0, "a_team": 0,
            "seed": "s1", "decl_id": "0", "bidder_is_a": 1, "made": 0,
        }])
        stats_unpaired = paired_analysis.analyze([unpaired_dir])
        self.assertEqual(stats_unpaired["hands"], 1)
        self.assertEqual(stats_unpaired["n_pairs"], 0)
        self.assertEqual(stats_unpaired["b_marks"], 1)
        self.assertIsNone(stats_unpaired["make_rate_diff"])
        self.assertIsNone(stats_unpaired["make_rate_ci"])
        report_unpaired = paired_analysis.format_report(stats_unpaired)
        self.assertNotIn("make-rate edge", report_unpaired)
        self.assertIn("hands total 1: rob marks 0 (0.0%), eq 1", report_unpaired)

    def check_invalid_deal(self, rows, reason):
        directory = os.path.join(self.root, "bad_deal")
        write_per_hand(directory, rows)
        with self.assertRaises(ValueError) as caught:
            paired_analysis.analyze([directory])
        message = str(caught.exception)
        self.assertIn(os.path.join(directory, "per_hand.csv"), message)
        self.assertIn("game_idx=3, hand_idx=7", message)
        self.assertIn(reason, message)

    def test_invalid_outcomes_on_paired_and_lone_rows(self):
        for count in (1, 2):
            for field in ("made", "bidder_is_a"):
                for value in ("", "2", "01", " 1", "true"):
                    with self.subTest(count=count, field=field, value=value):
                        rows = make_pair(7, 3, "s", "4", True, False)[:count]
                        rows[-1][field] = value
                        write_per_hand(self.root, rows)
                        with self.assertRaises(ValueError) as error:
                            paired_analysis.analyze([self.root])
                        context = os.path.join(self.root, "per_hand.csv")
                        self.assertIn(f"{context}: game_idx=7, hand_idx=3: {field}", str(error.exception))

    def test_duplicate_half(self):
        rows = make_pair(3, 7, "s1", "4", rob_made=True, eq_made=False)
        for made in (0, 1):
            with self.subTest(made=made):
                self.check_invalid_deal(rows + [dict(rows[0], made=made)], "duplicate a_team=0")

    def test_invalid_team_even_on_straggler(self):
        row = make_pair(3, 7, "s1", "4", rob_made=True, eq_made=False)[0]
        for team in (-1, 2, "x", ""):
            with self.subTest(team=team):
                self.check_invalid_deal([dict(row, a_team=team)], "invalid a_team")

    def test_missing_deal_identity(self):
        for field in ("seed", "decl_id"):
            for value in ("", " \t "):
                with self.subTest(field=field, value=value):
                    rows = make_pair(3, 7, "s1", "4", True, False)
                    for row in rows:
                        row[field] = value
                    self.check_invalid_deal(rows, f"missing {field}")

            with self.subTest(missing_column=field):
                with open(os.path.join(self.root, "per_hand.csv"), "w", newline="") as fh:
                    writer = csv.DictWriter(fh, fieldnames=[f for f in FIELDNAMES if f != field],
                                            extrasaction="ignore")
                    writer.writeheader()
                    writer.writerows(make_pair(3, 7, "s1", "4", True, False))
                with self.assertRaisesRegex(ValueError, f"missing {field}"):
                    paired_analysis.analyze([self.root])

    def test_zero_identity_and_blank_straggler(self):
        rows = make_pair(0, 0, 0, 0, True, False)
        rows.append(make_pair(0, 1, "", "", True, False)[0])
        write_per_hand(self.root, rows)
        stats = paired_analysis.analyze([self.root])
        self.assertEqual(stats["by_decl"], {"0": (1, 0, 1)})
        self.assertEqual(stats["hands"], 3)
        self.assertEqual(stats["a_marks"], 3)

    def test_cli_rejects_blank_identity(self):
        write_per_hand(self.root, make_pair(3, 7, "s1", "", True, False))
        proc = subprocess.run(
            [sys.executable, paired_analysis.__file__, self.root], capture_output=True, text=True
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertIn("per_hand.csv: game_idx=3, hand_idx=7: missing decl_id", proc.stderr)

    def test_mismatched_halves(self):
        for field, value in (("seed", "DIFFERENT"), ("decl_id", "5"), ("bidder_is_a", 1)):
            with self.subTest(field=field):
                rows = make_pair(3, 7, "s1", "4", rob_made=True, eq_made=True)
                rows[1][field] = value
                self.check_invalid_deal(rows, field)

    def test_cli_invocation(self):
        d = os.path.join(self.root, "cli_run")
        rows = (
            make_pair(0, 0, "s1", "4", rob_made=True, eq_made=False)
            + make_pair(0, 1, "s2", "4", rob_made=False, eq_made=True)
        )
        write_per_hand(d, rows)
        script = os.path.join(os.path.dirname(__file__), "paired_analysis.py")
        proc = subprocess.run(
            [sys.executable, script, d],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("mirrored pairs: 2", proc.stdout)
        self.assertIn("McNemar z = +0.00", proc.stdout)


if __name__ == "__main__":
    unittest.main()
