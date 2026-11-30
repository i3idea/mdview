import os
import shutil
import subprocess
import unittest
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "data" / "fonts.conf"


@unittest.skipUnless(shutil.which("fc-match"), "fontconfig tools not installed")
class FontConfigTest(unittest.TestCase):
    def test_generic_families_resolve_to_a_named_font(self):
        env = dict(os.environ, FONTCONFIG_FILE=str(CONFIG))
        for family in ("sans", "serif", "monospace"):
            out = subprocess.run(
                ["fc-match", "-f", "%{file}", family], env=env, capture_output=True, text=True
            )
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertNotIn(".woff", out.stdout.lower(), family)


if __name__ == "__main__":
    unittest.main()
