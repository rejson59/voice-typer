import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


class GitHubPagesSiteTests(unittest.TestCase):
    def test_required_static_site_assets_exist(self):
        for rel in ("index.html", "styles.css", "app.js", "favicon.svg", "og-image.png", ".nojekyll"):
            path = DOCS / rel
            self.assertTrue(path.is_file(), f"Missing GitHub Pages asset: {rel}")
            if rel != ".nojekyll":
                self.assertGreater(path.stat().st_size, 0, f"Empty GitHub Pages asset: {rel}")

    def test_index_html_links_to_latest_windows_installer_and_local_assets_exist(self):
        html = (DOCS / "index.html").read_text(encoding="utf-8")
        latest_installer = "https://github.com/rejson59/voice-typer/releases/latest/download/VoiceTyper-Setup.exe"
        latest_sha = "https://github.com/rejson59/voice-typer/releases/latest/download/SHA256SUMS.txt"

        self.assertGreaterEqual(html.count(latest_installer), 3)
        self.assertIn(latest_sha, html)
        self.assertIn("https://rejson59.github.io/voice-typer/og-image.png", html)

        # Ensure every local relative href/src referenced in index.html exists in docs/.
        for attr_val in re.findall(r'(?:href|src)="([^"]+)"', html):
            if attr_val.startswith(("http://", "https://", "#", "mailto:")):
                continue
            self.assertTrue((DOCS / attr_val).is_file(), f"Broken local asset reference in docs/index.html: {attr_val}")

    def test_app_js_hydrates_latest_release_from_github_api_with_fallback(self):
        js = (DOCS / "app.js").read_text(encoding="utf-8")
        html = (DOCS / "index.html").read_text(encoding="utf-8")
        self.assertIn("https://api.github.com/repos/", js)
        self.assertIn("/releases/latest", js)
        self.assertIn("VoiceTyper-Setup.exe", js)
        self.assertIn("SHA256SUMS.txt", js)
        self.assertIn("lang-toggle", html)
        self.assertIn('id="nowosci"', html)
        self.assertIn("changelog-list", html)
        self.assertIn("applyLanguage", js)
        self.assertIn("loadRecentReleases", js)

    def test_deploy_pages_workflow_targets_docs_directory(self):
        workflow = (ROOT / ".github" / "workflows" / "deploy-pages.yml").read_text(encoding="utf-8")
        self.assertIn("actions/configure-pages@v5", workflow)
        self.assertIn("actions/upload-pages-artifact@v3", workflow)
        self.assertIn("actions/deploy-pages@v4", workflow)
        self.assertIn("path: docs", workflow)
        self.assertIn("pages: write", workflow)


if __name__ == "__main__":
    unittest.main()
