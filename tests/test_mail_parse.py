import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mail.parse import html_to_text


class HtmlToTextTest(unittest.TestCase):
    def test_skips_script_style_and_head(self):
        html = (
            "<html><head><title>Subject</title><style>p{color:red}</style></head>"
            "<body><script>alert(1)</script><p>Hello</p></body></html>"
        )
        self.assertEqual(html_to_text(html), "Hello")

    def test_entities_are_decoded(self):
        self.assertEqual(html_to_text("<p>Smith &amp; Sons</p>"), "Smith & Sons")

    def test_block_tags_create_paragraphs(self):
        self.assertEqual(html_to_text("<p>First</p><p>Second</p>"), "First\n\nSecond")

    def test_line_breaks(self):
        self.assertEqual(html_to_text("a<br>b<br/>c"), "a\nb\nc")

    def test_ignores_empty_markup(self):
        self.assertEqual(html_to_text("  <div> </div>  <div>Done</div>  "), "Done")

    def test_non_breaking_spaces_become_spaces(self):
        self.assertEqual(html_to_text("<p>Software&nbsp;Engineer</p>"), "Software Engineer")

    def test_inline_tags_do_not_split_words(self):
        self.assertEqual(html_to_text("<p>Soft<b>ware</b> Engineer</p>"), "Software Engineer")

    def test_extracts_content_from_layout_tables(self):
        html = """
        <table><tbody>
          <tr><td><img src="banner.png" alt="welcome email banner"></td></tr>
          <tr><td>
            <p>Dear Avery,</p>
            <p>Thank you for your interest in working at Contoso Analytics.<br><br>
            Unfortunately, we have decided not to proceed with your application for the vacancy
            of Software Engineer- Backend.</p>
            <p><em>Please note</em> we will keep your details on our recruitment system.</p>
          </td></tr>
        </tbody></table>
        <!-- marketing comment, not content -->
        <div style="display:none">&nbsp;</div>
        """
        text = html_to_text(html)

        self.assertIn("Dear Avery,", text)
        self.assertIn("Software Engineer- Backend", text)
        self.assertIn("Please note we will keep your details on our recruitment system.", text)
        self.assertNotIn("welcome email banner", text)
        self.assertNotIn("marketing comment", text)
        self.assertNotIn("<", text)

    def test_empty_input(self):
        self.assertEqual(html_to_text(""), "")


if __name__ == "__main__":
    unittest.main()
