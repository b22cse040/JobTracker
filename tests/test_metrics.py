"""Tests for expt/metrics.py: the scoring math and the prediction join.

The scoring is pure, so it is tested directly against hand-computed values rather
than against a model run.
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "expt"))

import metrics


def label(is_relevant, status):
    return metrics.Label(is_relevant=is_relevant, status=status)


class AccuracyTest(unittest.TestCase):
    def test_all_correct_is_one(self):
        self.assertEqual(metrics.accuracy([(True, True), (False, False)]), 1.0)

    def test_half_right_is_a_half(self):
        self.assertEqual(metrics.accuracy([(True, True), (True, False)]), 0.5)

    def test_empty_is_zero_not_a_division_error(self):
        self.assertEqual(metrics.accuracy([]), 0.0)


class MacroF1Test(unittest.TestCase):
    def test_perfect_predictions_score_one(self):
        pairs = [("Applied", "Applied"), ("Rejection", "Rejection"), ("Applied", "Applied")]
        self.assertEqual(metrics.macro_f1(pairs), 1.0)

    def test_every_class_missed_scores_zero(self):
        pairs = [("Applied", "Rejection"), ("Rejection", "Applied")]
        self.assertEqual(metrics.macro_f1(pairs), 0.0)

    def test_macro_penalises_a_missed_rare_class(self):
        # 8 Applied correct and 1 Rejection mislabelled as Applied. Applied's F1
        # is 16/17 (one false positive), Rejection's is 0 (one false negative), so
        # the macro average halves even though plain accuracy is 8/9.
        pairs = [("Applied", "Applied")] * 8 + [("Rejection", "Applied")]
        applied_f1 = 2 * 8 / (2 * 8 + 1 + 0)
        self.assertAlmostEqual(metrics.macro_f1(pairs), (applied_f1 + 0.0) / 2)

    def test_only_labels_present_are_averaged(self):
        pairs = [("Applied", "Applied")]
        self.assertEqual(metrics.macro_f1(pairs), 1.0)


class PredictedStatusTest(unittest.TestCase):
    def test_irrelevant_maps_to_not_relevant(self):
        # An irrelevant verdict carries no status; the ground truth records those
        # mails as Not-Relevant, so they must line up for the status metric.
        self.assertEqual(metrics.predicted_status({"is_relevant": False, "status": None}), "Not-Relevant")

    def test_relevant_without_status_falls_back_to_not_relevant(self):
        self.assertEqual(metrics.predicted_status({"is_relevant": True, "status": None}), "Not-Relevant")

    def test_relevant_status_passes_through(self):
        self.assertEqual(metrics.predicted_status({"is_relevant": True, "status": "Offer"}), "Offer")


class ScoreTargetTest(unittest.TestCase):
    def test_joins_on_mail_id_and_counts_missing(self):
        truth = {"1": label(True, "Applied"), "2": label(False, "Not-Relevant")}
        target = {
            "label": "T",
            "method": "decision",
            "predictions": [
                {"mail_id": "1", "is_relevant": True, "status": "Applied"},
                {"mail_id": "2", "is_relevant": False, "status": None},
                {"mail_id": "3", "is_relevant": True, "status": "Offer"},
            ],
        }

        score = metrics.score_target(target, truth)
        self.assertEqual(score.scored, 2)
        self.assertEqual(score.missing, 1)
        self.assertEqual(score.accuracy, 1.0)
        self.assertEqual(score.macro_f1, 1.0)

    def test_target_without_predictions_is_skipped(self):
        score = metrics.score_target({"label": "T", "predictions": []}, {"1": label(True, "Applied")})
        self.assertIsNone(score)

    def test_no_overlap_is_skipped(self):
        score = metrics.score_target(
            {"label": "T", "predictions": [{"mail_id": "9", "is_relevant": True, "status": "Applied"}]},
            {"1": label(True, "Applied")},
        )
        self.assertIsNone(score)


class LoadGroundTruthTest(unittest.TestCase):
    def test_reads_true_false_flags(self):
        rows = "mail_id,subject,is_relevant,status\n1,a,true,Applied\n2,b,false,Not-Relevant\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gt.csv"
            path.write_text(rows, encoding="utf-8")
            truth = metrics.load_ground_truth(path)

        self.assertTrue(truth["1"].is_relevant)
        self.assertEqual(truth["1"].status, "Applied")
        self.assertFalse(truth["2"].is_relevant)

    def test_rejects_a_non_boolean_flag(self):
        rows = "mail_id,subject,is_relevant,status\n1,a,maybe,Applied\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gt.csv"
            path.write_text(rows, encoding="utf-8")
            with self.assertRaises(SystemExit):
                metrics.load_ground_truth(path)

    def test_missing_file_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                metrics.load_ground_truth(Path(tmp) / "nope.csv")


@unittest.skipUnless(
    metrics.GROUND_TRUTH_PATH.exists(),
    "local ground truth not present (data/ is gitignored)",
)
class CommittedGroundTruthTest(unittest.TestCase):
    """The local label file, when present, must line up with what compare.py scored."""

    def test_labels_cover_every_labelled_mail(self):
        truth = metrics.load_ground_truth(metrics.GROUND_TRUTH_PATH)
        self.assertEqual(len(truth), 40)
        for entry in truth.values():
            # Irrelevant mail must be labelled Not-Relevant, or the status metric
            # would score an irrelevant verdict against a real status.
            if not entry.is_relevant:
                self.assertEqual(entry.status, "Not-Relevant")
            else:
                self.assertNotEqual(entry.status, "Not-Relevant")


if __name__ == "__main__":
    unittest.main()
