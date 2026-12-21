import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cli.progress import Progress


class ProgressTest(unittest.TestCase):
    def test_counts_up_to_total(self):
        stream = io.StringIO()
        with Progress(3, stream=stream) as bar:
            for _ in range(3):
                bar.advance()
        self.assertIn("3/3", stream.getvalue())

    def test_elapsed_is_measured(self):
        with Progress(1, stream=io.StringIO()) as bar:
            self.assertGreaterEqual(bar.elapsed, 0.0)

    def test_disabled_writes_nothing(self):
        stream = io.StringIO()
        with Progress(5, stream=stream, disable=True) as bar:
            bar.advance("x")
        self.assertEqual(stream.getvalue(), "")

    def test_advance_accepts_a_detail_label(self):
        stream = io.StringIO()
        with Progress(1, stream=stream) as bar:
            bar.advance("Re: Application")
        self.assertIn("Re: Application", stream.getvalue())

    def test_close_is_idempotent(self):
        bar = Progress(1, stream=io.StringIO())
        bar.close()
        bar.close()


if __name__ == "__main__":
    unittest.main()
