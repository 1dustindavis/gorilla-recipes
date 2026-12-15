"""Run against the real AutoPkg Processor API and an optional released admin binary."""

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from autopkglib import ProcessorError, URLTextSearcher

from SharedProcessors import GorillaImport as importer
from SharedProcessors.AuthenticodeVerify import AuthenticodeVerify
from SharedProcessors.GorillaBuild import GorillaBuild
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
        recipe = next((ROOT / folder).glob("*.gorilla.recipe.yaml"))
        data = yaml.safe_load(recipe.read_bytes())
        self.env = data["Input"]
        self.env.update(data["Process"][-1]["Arguments"])
        self.env.update(data["Process"][0]["Arguments"])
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

    def test_published_digests(self):
        digest = "a" * 64
        asset = ROOT / "7-Zip/7-Zip-Win64.gorilla.recipe.yaml"
        args = yaml.safe_load(asset.read_bytes())["Process"][0]["Arguments"]
        search = URLTextSearcher(args)
        _, fields = search.re_search('{"digest": "sha256:' + digest + '"}')
        self.assertEqual(fields["asset_sha256"], digest)
        with self.assertRaises(ProcessorError):
            search.re_search('{"digest": null}')

        parent = ROOT / "VisualStudioCode/VSCode-Win64.download.recipe.yaml"
        args = yaml.safe_load(parent.read_bytes())["Process"][0]["Arguments"]
        search = URLTextSearcher(args)
        url = "https://vscode.download.prss.microsoft.com/path/VSCodeSetup-x64-1.150.0.exe"
        release = {"url": url, "name": "1.150.0", "sha256hash": digest}
        for response in (release, dict(reversed(release.items()))):
            _, fields = search.re_search(json.dumps(response, indent=2))
            self.assertEqual(fields["version"], "1.150.0")
            self.assertEqual(fields["installer_url"], url)
            self.assertEqual(fields["installer_sha256"], digest)
        for invalid in (
            dict(release, url=url.replace("VSCodeSetup", "VSCodeUserSetup")),
            dict(release, sha256hash="bad"),
            {"url": url},
        ):
            with self.assertRaises(ProcessorError):
                search.re_search(json.dumps(invalid))

    @unittest.skipUnless(os.name == "nt", "Requires Windows PowerShell")
    def test_installed_msi_removal(self):
        # Run the recipe scripts against older registrations without installing software.
        for folder, name, publisher, code in (
            (
                "7-Zip",
                "7-Zip 26.05 (x64 edition)",
                "Igor Pavlov",
                "{23170F69-40C1-2702-2605-000001000000}",
            ),
            (
                "Chrome",
                "Google Chrome",
                "Google LLC",
                "{B3DB5E18-7FDA-3432-9931-2E60D41BD242}",
            ),
        ):
            self.load_recipe(folder, "msi")
            script = self.root / "remove.ps1"
            stub = r"""
$entry = [pscustomobject]@{
    WindowsInstaller=1; DisplayName=$env:APP_NAME
    Publisher=$env:VENDOR; PSChildName=$env:PRODUCT_CODE
}
function Get-ItemProperty($Path) {
    if ($Path -ne 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*') { throw 'Wrong registry path' }
    $entry
    if ($env:DUPLICATE -eq 'yes') { $entry }
}
function Start-Process($FilePath, $ArgumentList, [switch]$Wait, [switch]$PassThru) {
    if ($FilePath -ne "$env:SystemRoot\System32\msiexec.exe" -or
        $ArgumentList -ne "/x $env:PRODUCT_CODE /qn /norestart" -or
        !$Wait -or !$PassThru) { throw 'Wrong uninstall command' }
    [pscustomobject]@{ExitCode=42}
}
"""
            script.write_text(stub + self.env["gorilla_uninstall_script"])
            env = dict(
                os.environ,
                APP_NAME=name,
                VENDOR=publisher,
                PRODUCT_CODE=code,
                DUPLICATE="no",
            )
            for override in (
                {},
                {"DUPLICATE": "yes"},
                {"APP_NAME": name + " Beta"},
                {"PRODUCT_CODE": "invalid"},
            ):
                with self.subTest(folder=folder, override=override):
                    result = subprocess.run(
                        [
                            "powershell.exe",
                            "-NoProfile",
                            "-NonInteractive",
                            "-ExecutionPolicy",
                            "Bypass",
                            "-File",
                            str(script),
                        ],
                        env=dict(env, **override),
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertEqual(
                        result.returncode, 1 if override else 42, result.stderr
                    )

    def test_verified_snapshot(self):
        def verify(args, **kwargs):
            self.assertIn("sha256:" + self.env["signer_sha256"], args)
            self.source.write_bytes(b"changed")
            self.assertEqual(Path(args[-1]).read_bytes(), b"fixture")

        with patch("subprocess.run", side_effect=verify):
            AuthenticodeVerify(self.env).main()
        self.assertEqual(
            self.env["verified_sha256"], self.env["GORILLA_APPROVED_SHA256"]
        )
        with self.assertRaises(ProcessorError):
            self.stage()

    def test_verifier_fails_closed(self):
        for error in (
            FileNotFoundError(),
            subprocess.TimeoutExpired("verify", 120),
            subprocess.CalledProcessError(
                1, "verify", output="Bad signature", stderr=""
            ),
        ):
            self.env["verified_sha256"] = "stale"
            with patch("subprocess.run", side_effect=error), self.assertRaises(
                ProcessorError
            ):
                AuthenticodeVerify(self.env).main()
            self.assertNotIn("verified_sha256", self.env)

    def test_firefox_removal(self):
        self.stage()
        record = yaml.safe_load(next(self.info.rglob("*.yaml")).read_bytes())
        remover = record["uninstaller"]
        script = self.root / remover["location"]
        self.assertEqual(remover["type"], "ps1")
        self.assertIn("helper.exe", script.read_text())
        self.assertEqual(
            hashlib.sha256(script.read_bytes()).hexdigest(), remover["hash"]
        )
        next(self.info.rglob("*.yaml")).unlink()
        script.write_text("local edits")
        with self.assertRaises(ProcessorError):
            self.stage()
        self.assertEqual(script.read_text(), "local edits")

    def test_repeat_checks_referenced_uninstaller(self):
        self.stage()
        script = next(self.root.rglob("*.ps1"))
        script.write_bytes(b"changed")
        with self.assertRaisesRegex(ProcessorError, "uninstaller"):
            self.stage()
        self.assertEqual(script.read_bytes(), b"changed")
        script.unlink()
        with self.assertRaisesRegex(ProcessorError, "uninstaller"):
            self.stage()
        self.assertFalse(script.exists())

    def test_bad_overrides_leave_no_assets_or_records(self):
        info = self.env["GORILLA_PKGINFO"]
        for override in (
            {"dependencies": "Runtime"},
            {"blocking_apps": [42]},
            {"description": ["invalid"]},
            {"check": {"registry": {"name": ["Firefox"]}}},
            {"check": {"file": [{"path": "app.exe", "version": "latest"}]}},
            {"uninstaller": {"type": "exe", "arguments": "/S"}},
        ):
            with self.subTest(override=override), patch.dict(info, override):
                with self.assertRaises(ProcessorError):
                    self.stage()
                self.assertFalse((self.root / "packages").exists())
                self.assertFalse(list(self.info.iterdir()))
        info["dependencies"] = ["Runtime"]
        self.assertTrue(self.stage())

    @unittest.skipUnless(os.getenv("GORILLA_ADMIN"), "Requires Gorilla admin")
    def test_build_cannot_publish_partial_import(self):
        self.env["GORILLA_ADMIN"] = os.environ["GORILLA_ADMIN"]
        self.env["GORILLA_CATALOGS"] = ["alpha", "qa"]
        publish = importer.publish

        def during_import(path, **kwargs):
            publish(path, **kwargs)
            if path.suffix == ".yaml" and "alpha" in path.parts:
                with self.assertRaisesRegex(ProcessorError, "lock"):
                    GorillaBuild(self.env).main()
                self.assertFalse((self.root / "catalogs").exists())

        with patch.object(importer, "publish", during_import):
            self.stage()
        GorillaBuild(self.env).main()
        for catalog in ("alpha", "qa"):
            self.assertTrue((self.root / "catalogs" / f"{catalog}.yaml").is_file())

    def test_interrupted_and_failed_import(self):
        lock = self.root / ".gorilla-admin.lock"
        for name in (".gorilla-cleanup-old", ".catalogs-build-old"):
            marker = self.root / name
            marker.mkdir()
            with self.assertRaisesRegex(ProcessorError, "interrupted"):
                self.stage()
            self.assertFalse(lock.exists())
            marker.rmdir()
        with patch.object(importer, "publish", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(ProcessorError, "disk full"):
                self.stage()
        self.assertFalse(lock.exists())
        self.assertTrue(self.stage())

    def test_empty_build(self):
        with self.assertRaisesRegex(ProcessorError, "without package-info"):
            GorillaBuild(self.env).main()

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
            ("GORILLA_CATALOGS", ["alpha", "../bad"]),
            ("GORILLA_CATALOGS", ["alpha", "Alpha"]),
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
        for folder, extension in (
            ("Chrome", "msi"),
            ("7-Zip", "msi"),
            ("VLC", "exe"),
            ("VisualStudioCode", "exe"),
        ):
            self.load_recipe(folder, extension)
            self.assertTrue(self.stage())
            self.assertFalse(self.stage())
        self.env["GORILLA_ADMIN"] = os.environ["GORILLA_ADMIN"]
        GorillaBuild(self.env).main()
        (self.root / ".gorilla-admin.lock").mkdir()
        with self.assertRaisesRegex(ProcessorError, "lock"):
            GorillaBuild(self.env).main()
        catalog = yaml.safe_load((self.root / "catalogs/alpha.yaml").read_bytes())
        self.assertEqual(catalog["FirefoxWin64"]["version"], "2.0")
        self.assertIn(
            "/NOCLOSEAPPLICATIONS", catalog["VSCodeWin64"]["installer"]["arguments"]
        )
        self.assertEqual(
            catalog["GoogleChromeWin64"]["check"]["registry"]["version"], "1.10"
        )
        for name in ("7ZipWin64", "VLCWin64", "VSCodeWin64"):
            self.assertEqual(catalog[name]["check"]["file"][0]["version"], "1.10")
        for item in catalog.values():
            remover = item["uninstaller"]
            self.assertEqual(remover["type"], "ps1")
            script = self.root / remover["location"]
            self.assertEqual(
                hashlib.sha256(script.read_bytes()).hexdigest(), remover["hash"]
            )


if __name__ == "__main__":
    unittest.main()
