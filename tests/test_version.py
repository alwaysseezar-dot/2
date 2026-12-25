"""Version metadata regression for the Alpha 6.0.1 candidate."""
import unittest
from pathlib import Path

from wifiyar import __version__


class VersionMetadata(unittest.TestCase):
    def test_project_version_is_alpha_6_0_1(self):
        self.assertEqual(__version__, "alpha-6.0.1")

    def test_readmes_name_the_current_version(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("README.md", "README_FA.md"):
            self.assertIn(__version__, (root / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
