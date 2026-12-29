import shutil
import tempfile
import unittest
from pathlib import Path

from check_pages import PUBLIC_FILES, check_site


ROOT = Path(__file__).resolve().parents[1]


class PagesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in PUBLIC_FILES:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)

    def test_source_and_public_payload(self):
        self.assertEqual(check_site(ROOT), [])
        self.assertEqual(check_site(self.root, public=True), [])

    def test_missing_asset(self):
        (self.root / "assets/site.css").unlink()
        self.assertTrue(any("assets/site.css" in error for error in check_site(self.root, public=True)))

    def test_broken_locale_and_anchor(self):
        page = self.root / "es/index.html"
        html = page.read_text(encoding="utf-8")
        html = html.replace('hreflang="ja" href="https://orthic-labs.github.io/ja/"',
                            'hreflang="ja" href="https://orthic-labs.github.io/missing/"')
        html = html.replace("</body>", '<a href="/#missing-anchor">broken</a></body>')
        page.write_text(html, encoding="utf-8")
        errors = check_site(self.root, public=True)
        self.assertTrue(any("hreflang" in error for error in errors))
        self.assertTrue(any("missing-anchor" in error for error in errors))

    def test_private_files_are_not_public(self):
        private = self.root / ".git/config"
        private.parent.mkdir()
        private.write_text("private", encoding="utf-8")
        self.assertTrue(any(".git/config" in error for error in check_site(self.root, public=True)))


if __name__ == "__main__":
    unittest.main()
