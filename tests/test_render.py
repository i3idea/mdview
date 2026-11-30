import subprocess
import sys
import unittest

from mdview.render import render, slugify, window_title


class RenderTest(unittest.TestCase):
    def body(self, text):
        return render(text).body

    def test_table_and_alignment(self):
        html = self.body("| a | b |\n|:--|--:|\n| 1 | 2 |\n")
        self.assertIn("<table>", html)
        self.assertIn("text-align:right", html)

    def test_code_is_highlighted(self):
        html = self.body("```python\ndef f():\n    return 1\n```\n")
        self.assertIn('class="highlight"', html)
        self.assertIn('<span class="k">def</span>', html)

    def test_unknown_language_is_escaped(self):
        html = self.body("```nope\n<script>\n```\n")
        self.assertIn("&lt;script&gt;", html)

    def test_unknown_language_does_not_load_plugins(self):
        code = (
            "import sys; from mdview.render import render; "
            "render('```nope\\nx\\n```'); print('IPython' in sys.modules)"
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "False", out.stderr)

    def test_accented_text_survives(self):
        self.assertIn("perché così è più", self.body("perché così è più"))

    def test_heading_ids_are_github_style_and_unique(self):
        html = self.body("## Perché sì?\n\n## Perché sì?\n")
        self.assertIn('id="perché-sì"', html)
        self.assertIn('id="perché-sì-1"', html)

    def test_slugify(self):
        self.assertEqual(slugify("A `code` & more"), "a-code--more")

    def test_first_heading(self):
        self.assertEqual(render("intro\n\n## Il *Report*\n# Altro\n").heading, "Il Report")
        self.assertIsNone(render("solo testo").heading)

    def test_task_list(self):
        html = self.body("- [ ] da fare\n- [x] fatto\n")
        self.assertEqual(html.count('type="checkbox"'), 2)
        self.assertEqual(html.count("checked"), 1)
        self.assertNotIn("[x]", html)

    def test_brackets_outside_lists_are_kept(self):
        self.assertIn("[x] no", self.body("[x] no"))

    def test_bare_url_becomes_link(self):
        html = self.body("vedi https://example.org/a_b?c=1. fine")
        self.assertIn('<a href="https://example.org/a_b?c=1">https://example.org/a_b?c=1</a>.', html)

    def test_url_in_parentheses(self):
        html = self.body("(https://example.org/a_(b))")
        self.assertIn('href="https://example.org/a_(b)"', html)

    def test_url_inside_link_or_code_is_left_alone(self):
        html = self.body("[https://example.org](https://example.org) `https://example.org`")
        self.assertEqual(html.count("<a "), 1)

    def test_front_matter_is_shown_as_code(self):
        result = render("---\nname: x\n---\n# Titolo\n")
        self.assertEqual(result.heading, "Titolo")
        self.assertIn("front-matter", result.body)

    def test_strikethrough(self):
        self.assertIn("<s>no</s>", self.body("~~no~~"))


class TitleTest(unittest.TestCase):
    def test_with_heading(self):
        self.assertEqual(window_title("a.md", "Report"), "Report — a.md")

    def test_without_heading(self):
        self.assertEqual(window_title("a.md", None), "a.md")


if __name__ == "__main__":
    unittest.main()
