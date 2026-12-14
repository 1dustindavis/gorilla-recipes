"""Run against the real AutoPkg Processor API and an optional released admin binary."""

import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from autopkglib import ProcessorError

from SharedProcessors.GorillaImport import GorillaImport

ROOT = Path(__file__).resolve().parents[1]


class ImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.info = self.root / "packages-info"
        self.info.mkdir()
        self.load_recipe("Firefox", "exe")

    def load_recipe(self, folder, extension):
        recipe = next((ROOT / folder).glob("*.recipe.yaml"))
        self.env = yaml.safe_load(recipe.read_bytes())["Input"]
        self.source = self.root / f"download.{extension}"
        self.source.write_bytes(b"fixture")
        self.env.update(
            GORILLA_REPO=str(self.root),
            pathname=str(self.source),
            gorilla_version="1.10",
            GORILLA_APPROVED_SHA256=hashlib.sha256(b"fixture").hexdigest(),
        )

    def stage(self):
        GorillaImport(self.env).main()
        return self.env["gorilla_repo_changed"]

    def test_repeat_and_add_catalog(self):
        self.assertTrue(self.stage())
        record = next(self.info.rglob("*.yaml"))
        moved = self.info / "local.yml"
        record.rename(moved)
        moved.write_text(moved.read_text().replace("Mozilla Firefox", "Custom Firefox"))
        before = moved.stat().st_mtime_ns
        self.env["gorilla_version"] = "1.010.0"
        self.assertFalse(self.stage())
        self.assertNotIn("gorilla_import_summary_result", self.env)
        self.assertEqual(moved.stat().st_mtime_ns, before)
        self.env["GORILLA_CATALOGS"].append("qa")
        self.assertTrue(self.stage())
        self.assertIn("Custom Firefox", moved.read_text())
        self.assertEqual(len(list((self.root / "packages").rglob("*.exe"))), 1)

    def test_conflict_and_damage(self):
        self.stage()
        original = next((self.root / "packages").rglob("*.exe"))
        self.source.write_bytes(b"replacement")
        self.env["GORILLA_APPROVED_SHA256"] = hashlib.sha256(b"replacement").hexdigest()
        with self.assertRaises(ProcessorError):
            self.stage()
        self.assertEqual(original.read_bytes(), b"fixture")
        self.source.write_bytes(b"fixture")
        self.env["GORILLA_APPROVED_SHA256"] = hashlib.sha256(b"fixture").hexdigest()
        original.unlink()
        with self.assertRaises(ProcessorError):
            self.stage()

    def test_preflight(self):
        for key, value in [
            ("GORILLA_APPROVED_SHA256", ""),
            ("GORILLA_APPROVED_SHA256", "0" * 64),
            ("gorilla_version", "latest"),
            ("GORILLA_CATALOGS", ["pilot", "../bad"]),
            ("GORILLA_CATALOGS", ["pilot", "Pilot"]),
        ]:
            with self.subTest(key=key):
                old = self.env[key]
                self.env[key] = value
                with self.assertRaises(ProcessorError):
                    self.stage()
                self.env[key] = old
        self.assertFalse((self.root / "packages").exists())

    def test_ambiguous_metadata(self):
        (self.info / "bad.yml").write_text("item_name: A\nitem_name: B\n")
        with self.assertRaisesRegex(ProcessorError, "Duplicate key"):
            self.stage()
        self.assertFalse((self.root / "packages").exists())

    def test_busy_and_symlink(self):
        lock = self.root / ".gorilla-admin.lock"
        lock.mkdir()
        with self.assertRaises(ProcessorError):
            self.stage()
        lock.rmdir()
        (self.root / "packages").symlink_to(self.info)
        with self.assertRaises(ProcessorError):
            self.stage()

    def test_retry_after_asset_only(self):
        self.stage()
        next(self.info.rglob("*.yaml")).unlink()
        self.assertTrue(self.stage())
        self.assertFalse(self.stage())

    @unittest.skipUnless(
        os.getenv("GORILLA_ADMIN"), "Set GORILLA_ADMIN to test a release"
    )
    def test_released_build(self):
        self.stage()
        self.env["gorilla_version"] = "2.0"
        self.stage()
        self.load_recipe("Chrome", "msi")
        self.stage()
        subprocess.run(
            [os.environ["GORILLA_ADMIN"], "admin", "build", "--repo", self.root],
            check=True,
        )
        catalog = yaml.safe_load((self.root / "catalogs/pilot.yaml").read_bytes())
        self.assertEqual(catalog["FirefoxWin64"]["version"], "2.0")
        chrome = catalog["GoogleChromeWin64"]
        self.assertEqual(
            chrome["installer"]["location"], chrome["uninstaller"]["location"]
        )
        self.assertEqual(chrome["check"]["registry"]["version"], "1.10")


if __name__ == "__main__":
    unittest.main()
