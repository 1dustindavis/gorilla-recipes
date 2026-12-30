"""Run against the real AutoPkg Processor API and an optional released admin binary."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import patch

import yaml
from autopkglib import ProcessorError, URLTextSearcher
from autopkglib.FindAndReplace import FindAndReplace

from SharedProcessors import GorillaImport as importer
from SharedProcessors.AuthenticodeVerify import AuthenticodeVerify
from SharedProcessors.GorillaBuild import GorillaBuild
from SharedProcessors.GorillaImport import GorillaImport
from SharedProcessors.PrepareOffice import PrepareOffice

ROOT = Path(__file__).resolve().parents[1]

FILE_CHECKS = {
    "GoogleChromeWin64": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "PowerShellWin64": r"C:\Program Files\PowerShell\7\pwsh.exe",
    "TailscaleWin64": r"C:\Program Files\Tailscale\tailscaled.exe",
    "ZoomWin64": r"C:\Program Files\Zoom\bin\Zoom.exe",
}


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
        self.load_fixture(yaml.safe_load(recipe.read_bytes()), extension)

    def load_fixture(self, data, extension):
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

        if extension == "msix":
            self.write_msix()

    def write_msix(
        self, name="com.tinyspeck.slackdesktop", arch="x64", version="1.10.0.0"
    ):
        with zipfile.ZipFile(self.source, "w") as package:
            package.writestr(
                "AppxManifest.xml",
                '<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10">'
                f'<Identity Name="{name}" ProcessorArchitecture="{arch}" Version="{version}"/>'
                "</Package>",
            )
        self.env["gorilla_version"] = "1.10.0.0"
        self.env["GORILLA_APPROVED_SHA256"] = hashlib.sha256(
            self.source.read_bytes()
        ).hexdigest()

    def stage(self):
        GorillaImport(self.env).main()
        return self.env["gorilla_repo_changed"]

    def prepare_office(self, automatic="TRUE"):
        self.env.update(
            OFFICE_AUTO_UPDATE=automatic,
            RECIPE_CACHE_DIR=str(self.root),
            odt_sha256=self.env["GORILLA_APPROVED_SHA256"],
            version="16.0.20625.20262",
        )
        with patch("SharedProcessors.PrepareOffice.subprocess.run") as run:
            run.return_value.stdout = b"MZsetup"
            PrepareOffice(self.env).main()
        self.env["GORILLA_APPROVED_SHA256"] = self.env["setup_sha256"]
        self.env["gorilla_version"] = self.env["version"]

    def test_office_channel(self):
        data = yaml.safe_load(
            next((ROOT / "Microsoft365").glob("*.gorilla.recipe.yaml")).read_bytes()
        )
        pattern = data["Process"][0]["Arguments"]["re_pattern"]
        feed = json.dumps(
            [
                {"channelId": "CurrentPreview", "latestVersion": "16.0.9.1"},
                {"channelId": "MonthlyEnterprise", "latestVersion": "16.0.3.2"},
                {"channelId": "Current", "latestVersion": "16.0.4.3"},
            ]
        )
        for channel, want in (
            ("Current", "16.0.4.3"),
            ("MonthlyEnterprise", "16.0.3.2"),
        ):
            self.assertEqual(
                re.search(pattern.replace("%OFFICE_CHANNEL%", channel), feed)[
                    "version"
                ],
                want,
            )
        self.assertIsNone(
            re.search(
                pattern.replace("%OFFICE_CHANNEL%", "Current"),
                feed.replace('"Current"', '"Other"'),
            )
        )

    def test_office_verification(self):
        self.load_recipe("Microsoft365", "exe")
        self.source.write_bytes(b"wrong tool")
        with self.assertRaisesRegex(ProcessorError, "checksum mismatch"):
            self.prepare_office()
        self.assertNotIn("setup_sha256", self.env)
        self.assertFalse((self.root / "setup.exe").exists())

    def test_office_managed_build(self):
        self.load_recipe("Microsoft365", "exe")
        self.env["OFFICE_CHANNEL"] = "MonthlyEnterprise"
        self.prepare_office("FALSE")
        files = self.env["gorilla_installer_files"]
        xml = ET.fromstring(files["install.xml"])
        self.assertEqual(xml.find("Add").get("Version"), self.env["version"])
        self.assertEqual(xml.find("Add").get("Channel"), "MonthlyEnterprise")
        self.assertEqual(xml.find("Updates").get("Enabled"), "FALSE")
        self.assertTrue(self.stage())
        self.assertFalse(self.stage())
        self.env["GORILLA_CATALOGS"].append("qa")
        self.assertTrue(self.stage())
        path = next(self.root.rglob("install.xml"))
        path.write_text("changed")
        with self.assertRaisesRegex(ProcessorError, "damaged"):
            self.stage()
        self.assertEqual(path.read_text(), "changed")
        path.unlink()
        with self.assertRaisesRegex(ProcessorError, "missing"):
            self.stage()

    def test_office_exclusions(self):
        self.load_recipe("Microsoft365", "exe")
        self.env["OFFICE_EXCLUDE_APPS"] = ["Teams", "Access", "Teams"]
        self.env["OFFICE_CONFIGURATION_XML"] = self.env[
            "OFFICE_CONFIGURATION_XML"
        ].replace(
            "</Product>",
            '<ExcludeApp ID="OneNote"/><ExcludeApp ID="Access"/></Product>',
        )
        self.prepare_office("FALSE")
        files = self.env["gorilla_installer_files"]
        install = ET.fromstring(files["install.xml"])
        self.assertCountEqual(
            [app.get("ID") for app in install.findall("Add/Product/ExcludeApp")],
            ["OneNote", "Access", "Teams"],
        )
        self.assertNotIn("ExcludeApp", files["remove.xml"])

    def test_office_invalid_exclusions(self):
        for invalid in ("Teams", ["Teems"], [None]):
            with self.subTest(invalid=invalid):
                self.load_recipe("Microsoft365", "exe")
                self.env["OFFICE_EXCLUDE_APPS"] = invalid
                with self.assertRaisesRegex(ProcessorError, "OFFICE_EXCLUDE_APPS"):
                    self.prepare_office()

    def test_office_detection_requires_matching_setup(self):
        self.load_recipe("Microsoft365", "exe")
        xml = self.env["OFFICE_CONFIGURATION_XML"]
        for invalid in (
            xml.replace("64", "32"),
            xml.replace('OfficeClientEdition="64"', ""),
            xml.replace("<Add ", '<Add MigrateArch="TRUE" '),
            xml.replace("en-us", "de-de"),
            xml.replace('<Language ID="en-us" />', ""),
        ):
            self.env["OFFICE_CONFIGURATION_XML"] = invalid
            with self.assertRaisesRegex(ProcessorError, "64-bit en-us"):
                self.prepare_office()
        self.env["OFFICE_CONFIGURATION_XML"] = xml.replace(
            "</Product>", '<Language ID="fr-fr" /></Product>'
        )
        self.prepare_office()

    def test_office_arguments(self):
        self.load_recipe("Microsoft365", "exe")
        installer = self.env["GORILLA_PKGINFO"]["installer"]
        with patch.dict(installer, arguments=["/configure", "remove.xml"]):
            with self.assertRaisesRegex(ProcessorError, "install.xml"):
                self.prepare_office()
        self.prepare_office()
        self.assertTrue(self.stage())
        path = next(self.info.rglob("*.yaml"))
        record = yaml.safe_load(path.read_bytes())
        record["installer"]["arguments"] = ["/configure", "remove.xml"]
        path.write_text(yaml.safe_dump(record))
        before = path.read_bytes()
        for catalogs in (["alpha"], ["alpha", "qa"]):
            self.env["GORILLA_CATALOGS"] = catalogs
            with self.assertRaisesRegex(ProcessorError, "Conflicting"):
                self.stage()
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse((self.info / "qa").exists())

    def test_architecture_change_requires_review(self):
        info = self.env["GORILLA_PKGINFO"]
        del info["supported_architectures"]
        self.assertTrue(self.stage())
        path = next(self.info.rglob("*.yaml"))
        before = path.read_bytes()
        info["supported_architectures"] = ["amd64"]
        with self.assertRaisesRegex(ProcessorError, "supported_architectures"):
            self.stage()
        self.assertEqual(path.read_bytes(), before)

    def test_office_invalid_inputs(self):
        self.load_recipe("Microsoft365", "exe")
        with self.assertRaisesRegex(ProcessorError, "OFFICE_AUTO_UPDATE"):
            self.prepare_office("typo")
        self.prepare_office()
        for key in ("../outside.xml", "Setup.exe", "INSTALL.XML"):
            with self.subTest(key=key), patch.dict(
                self.env["gorilla_installer_files"], {key: "bad"}
            ):
                with self.assertRaises(ProcessorError):
                    self.stage()
        self.assertFalse((self.root / "packages").exists())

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

    def test_release_selection(self):
        def search(folder, text):
            recipe = next((ROOT / folder).glob("*.download.recipe.yaml"))
            args = yaml.safe_load(recipe.read_bytes())["Process"][0]["Arguments"]
            return URLTextSearcher(args).re_search(text)[1]["version"]

        firefox = {"FIREFOX_ESR": "153.9.0esr", "LATEST_FIREFOX_VERSION": "162.0.1"}
        self.assertEqual(search("Firefox", json.dumps(firefox)), "162.0.1")
        with self.assertRaises(ProcessorError):
            search("Firefox", '{"LATEST_FIREFOX_VERSION": "163.0b4"}')

        releases = [
            {"version": "v27.0.0", "files": ["win-x64-msi"], "lts": False},
            {"version": "v26.16.0", "files": ["win-arm64-msi"], "lts": "Lithium"},
            {"version": "v26.15.0", "files": ["win-x64-msi"], "lts": "Lithium"},
        ]
        self.assertEqual(search("NodeJS", json.dumps(releases)), "26.15.0")
        with self.assertRaises(ProcessorError):
            search("NodeJS", json.dumps(releases[:2]))

        feed = "https://downloads.slack-edge.com/desktop-releases/windows/"
        self.assertEqual(
            search("Slack", feed + "x64/4.53.304/SlackSetup.exe"), "4.53.304"
        )
        with self.assertRaises(ProcessorError):
            search("Slack", feed + "arm64/4.53.304/Slack.msix")

        parent = next((ROOT / "PowerShell").glob("*.download.recipe.yaml"))
        pattern = yaml.safe_load(parent.read_bytes())["Process"][0]["Arguments"][
            "asset_regex"
        ]
        self.assertRegex("PowerShell-7.6.11-win-x64.msi", pattern)
        self.assertNotRegex("PowerShell-7.6.11-win-arm64.msi", pattern)
        self.assertNotRegex("PowerShell-7.7.0-win-x64.msi", pattern)

    def test_windows_installers(self):
        def matcher(folder, step=0):
            path = next((ROOT / folder).glob("*.download.recipe.yaml"))
            return URLTextSearcher(
                yaml.safe_load(path.read_bytes())["Process"][step]["Arguments"]
            )

        digest = "a" * 64
        putty = matcher("PuTTY")
        _, fields = putty.re_search(
            f"{'b' * 64}  wa64/putty-arm64-0.85-installer.msi\n"
            f"{digest}  w64/putty-64bit-0.85-installer.msi\n"
        )
        self.assertEqual(fields, {"version": "0.85", "asset_sha256": digest})
        for app, version, target, other in (
            (
                "Tailscale",
                "1.106.6",
                "tailscale-setup-1.106.6-amd64.msi",
                "tailscale-setup-1.106.6-arm64.msi",
            ),
            (
                "WinSCP",
                "6.7.2",
                "/download/WinSCP-6.7.2.msi/download",
                "/download/WinSCP-6.7.2-Setup.exe/download",
            ),
            (
                "SumatraPDF",
                "3.6.1",
                "/dl/rel/3.6.1/SumatraPDF-3.6.1-64-install.exe",
                "/dl/rel/3.6.1/SumatraPDF-3.6.1-arm64-install.exe",
            ),
        ):
            with self.subTest(app=app):
                search = matcher(app)
                _, fields = search.re_search(f'href="{target}"')
                self.assertEqual(fields["version"], version)
                with self.assertRaises(ProcessorError):
                    search.re_search(f'href="{other}"')

        search = matcher("1Password", 2)
        url = "https://c.1password.com/dist/1P/win8/1PasswordSetup-8.12.48.msi"
        msi = (
            "- Architecture: x64\n  InstallerType: msi\n  Scope: machine\n"
            f"  InstallerUrl: {url}\n  InstallerSha256: {digest}\n"
        )
        _, fields = search.re_search(msi)
        self.assertEqual(fields["version"], "8.12.48")
        self.assertEqual(fields["installer_url"], url)
        self.assertEqual(fields["asset_sha256"], digest)
        for invalid in (
            msi.replace("x64", "arm64"),
            msi.replace(".msi", ".msixbundle"),
            msi.replace(digest, "bad"),
        ):
            with self.assertRaises(ProcessorError):
                search.re_search(invalid)

    @unittest.skipUnless(
        shutil.which("powershell") or shutil.which("pwsh"), "Requires PowerShell"
    )
    def test_windows_recipe_scripts(self):
        def run(script, stubs, expected):
            path = self.root / "test.ps1"
            path.write_text(stubs + "\n" + script)
            result = subprocess.run(
                [
                    shutil.which("powershell") or shutil.which("pwsh"),
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    path,
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, expected, result.stderr)
            return result.stderr

        self.load_recipe("Microsoft365", "exe")
        pre = self.env["GORILLA_PKGINFO"]["preinstall_script"]
        remove = self.env["gorilla_uninstall_script"]
        run(pre, "function Test-Path { return $false }", 0)
        stubs = """
function Test-Path { return $true }
function Get-ItemProperty { @{ Platform = 'x64'; ProductReleaseIds = 'VisioProRetail,O365ProPlusRetail' } }
function Start-Process { if ($args -notcontains '/configure remove.xml') { exit 2 }; @{ ExitCode = 5 } }
"""
        run(pre, stubs, 0)
        run(remove, stubs, 5)
        for platform in ("x86", ""):
            run(pre, stubs.replace("x64", platform), 1)
            run(remove, stubs.replace("x64", platform), 1)
        run(remove, stubs.replace("O365ProPlusRetail", "Other"), 1)

        self.load_recipe("WinSCP", "msi")
        info = self.env["GORILLA_PKGINFO"]
        path = info["check"]["file"][0]["path"]
        self.assertEqual(path, r"C:\Program Files (x86)\WinSCP MSI\WinSCP.exe")
        self.assertEqual(
            info["installer"]["arguments"], ["INSTALLDIR=" + path.rsplit("\\", 1)[0]]
        )
        script = info["preinstall_script"]
        run(script, "function Test-Path { $false }", 0)
        for root in (r"HKLM:\SOFTWARE", r"HKLM:\SOFTWARE\WOW6432Node"):
            key = root + r"\Microsoft\Windows\CurrentVersion\Uninstall\winscp3_is1"
            stub = (
                "function Test-Path { param($LiteralPath) $LiteralPath -eq '"
                + key
                + "' }"
            )
            self.assertIn("standalone", run(script, stub, 1))

        self.load_recipe("SumatraPDF", "exe")
        script = self.env["gorilla_uninstall_script"]
        stubs = """
$env:ProgramW6432 = $PSScriptRoot
function Start-Process { [pscustomobject]@{ ExitCode = 0 } }
function Start-Sleep { $script:waited++ }
"""
        run(script, stubs + "function Test-Path { $script:waited -lt 2 }", 0)
        self.assertIn(
            "still installed", run(script, stubs + "function Test-Path { $true }", 1)
        )
        run(
            script,
            stubs + "function Start-Process { [pscustomobject]@{ ExitCode = 7 } }",
            7,
        )

    def test_git_versions(self):
        steps = yaml.safe_load(
            (ROOT / "Git/Git-Win64.gorilla.recipe.yaml").read_bytes()
        )["Process"]
        args = next(
            s["Arguments"] for s in steps if s["Processor"].endswith("/TextSearcher")
        )
        for version in ("2.56.1", "2.56.1.2"):
            fields = re.search(
                args["re_pattern"], f"Git-{version}-64-bit.exe"
            ).groupdict()
            self.assertEqual(fields["git_version"], version)

    def test_zoom_same_size_update(self):
        steps = yaml.safe_load(
            (ROOT / "Zoom/Zoom-Win64.download.recipe.yaml").read_bytes()
        )["Process"]
        search = URLTextSearcher(steps[0]["Arguments"])
        download = steps[1]["Arguments"]
        self.assertEqual(download["url"], "%zoom_url%")
        self.assertFalse(download.get("CHECK_FILESIZE_ONLY"))
        names = set()
        for version in ("7.2.5.51704", "7.2.6.58000"):
            url = f"https://cdn.zoom.us/prod/{version}/x64/ZoomInstallerFull.msi"
            _, fields = search.re_search(
                f"Location: {url}\r\nContent-Length: 221017600\r\n"
            )
            self.assertEqual(fields["zoom_url"], url)
            self.assertEqual(fields["zoom_series"], "7.2")
            self.assertEqual(fields["zoom_build"], version.split(".")[-1])
            names.add(download["filename"].replace("%version%", fields["version"]))
        self.assertEqual(len(names), 2)

    def resolve_zoom_release(self):
        download = yaml.safe_load(
            (ROOT / "Zoom/Zoom-Win64.download.recipe.yaml").read_bytes()
        )
        search = URLTextSearcher(download["Process"][0]["Arguments"])
        _, fields = search.re_search(
            "Location: https://cdn.zoom.us/prod/7.2.5.51704/x64/ZoomInstallerFull.msi\r\n"
        )
        self.env.update(fields, verified_sha256=self.env["GORILLA_APPROVED_SHA256"])
        args = yaml.safe_load(
            (ROOT / "Zoom/Zoom-Win64.gorilla.recipe.yaml").read_bytes()
        )["Process"][-1]["Arguments"]
        GorillaImport(self.env).inject(args)

    def test_zoom_file_and_package_versions(self):
        self.load_recipe("Zoom", "msi")
        self.resolve_zoom_release()
        self.assertTrue(self.stage())
        self.assertFalse(self.stage())
        record = yaml.safe_load(next(self.info.rglob("*.yaml")).read_bytes())
        self.assertEqual(record["version"], "7.2.51704")
        self.assertEqual(
            record["check"],
            {"file": [{"path": FILE_CHECKS["ZoomWin64"], "version": "7.2.5.51704"}]},
        )

    def test_file_version_overrides(self):
        self.load_recipe("Zoom", "msi")
        info = self.env["GORILLA_PKGINFO"]
        self.env.update(gorilla_version="7.2.51704", gorilla_file_version="invalid")
        with self.assertRaisesRegex(ProcessorError, "dotted numeric"):
            self.stage()
        self.env["gorilla_file_version"] = "7.2.5.51704"
        info["check"]["file"][0]["version"] = "7.2.4.0"
        self.assertTrue(self.stage())
        record = yaml.safe_load(next(self.info.rglob("*.yaml")).read_bytes())
        self.assertEqual(record["check"]["file"][0]["version"], "7.2.4.0")

        # Older overrides with a registry check still use MSI ProductVersion.
        info["check"] = {"registry": {"name": "Zoom Workplace (64-bit)"}}
        self.env["GORILLA_CATALOGS"] = ["beta"]
        self.assertTrue(self.stage())
        record = yaml.safe_load(next((self.info / "beta").rglob("*.yaml")).read_bytes())
        self.assertEqual(record["check"]["registry"]["version"], "7.2.51704")

    def test_node_checksum_filename(self):
        steps = yaml.safe_load(
            (ROOT / "NodeJS/NodeJS-Win64.gorilla.recipe.yaml").read_bytes()
        )["Process"]
        args = steps[0]["Arguments"]
        args["input_string"] = args["input_string"].replace("%version%", "26.15.0")
        FindAndReplace(args).main()
        search = steps[1]["Arguments"]
        search["re_pattern"] = search["re_pattern"].replace(
            "%version_pattern%", args["version_pattern"]
        )
        matcher = URLTextSearcher(search)
        checksum = "a" * 64
        _, fields = matcher.re_search(f"{checksum}  node-v26.15.0-x64.msi\n")
        self.assertEqual(fields["asset_sha256"], checksum)
        with self.assertRaises(ProcessorError):
            matcher.re_search(f"{checksum}  node-v26x15y0-x64.msi\n")

    def test_msix_manifest_mismatch(self):
        self.load_recipe("Slack", "msix")
        for change in (
            {"name": "another.app"},
            {"arch": "arm64"},
            {"version": "1.9.0.0"},
        ):
            with self.subTest(change=change):
                self.write_msix(**change)
                with self.assertRaisesRegex(ProcessorError, "MSIX .* mismatch"):
                    self.stage()
        self.source.write_bytes(b"invalid zip")
        self.env["GORILLA_APPROVED_SHA256"] = hashlib.sha256(
            self.source.read_bytes()
        ).hexdigest()
        with self.assertRaisesRegex(ProcessorError, "MSIX manifest"):
            self.stage()
        self.assertFalse((self.root / "packages").exists())
        self.assertFalse(list(self.info.iterdir()))

    def test_msix(self):
        self.load_recipe("Slack", "msix")
        with patch("subprocess.run") as verify:
            AuthenticodeVerify(self.env).main()
        self.assertTrue(verify.call_args.args[0][-1].endswith(".msix"))
        self.assertEqual(
            self.env["verified_sha256"], self.env["GORILLA_APPROVED_SHA256"]
        )
        self.assertTrue(self.stage())
        self.assertFalse(self.stage())
        record = yaml.safe_load(next(self.info.rglob("*.yaml")).read_bytes())
        self.assertEqual(record["uninstaller"], {"type": "msix"})
        self.assertFalse(list(self.root.rglob("*.ps1")))

    def test_invalid_msix(self):
        for change in (
            {"check": {"registry": {"name": "Slack"}}},
            {"check": {"appx": {"name": "Slack*"}}},
            {"installer": {"type": "msix", "arguments": ["-Force"]}},
            {"uninstaller": {"type": "msix", "location": "app.msix"}},
        ):
            with self.subTest(change=change):
                self.load_recipe("Slack", "msix")
                self.env["GORILLA_PKGINFO"].update(change)
                with self.assertRaises(ProcessorError):
                    self.stage()
        self.assertFalse(list(self.info.rglob("*.yaml")))

    def test_msi_product_code_override(self):
        self.load_recipe("Chrome", "msi")
        remover = {
            "type": "msi",
            "product_code": "{7FC31B21-4F4E-39CB-ACE0-1E4E75460E5E}",
        }
        self.env["GORILLA_PKGINFO"]["uninstaller"] = remover
        self.assertTrue(self.stage())
        self.assertFalse(self.stage())
        record = yaml.safe_load(next(self.info.rglob("*.yaml")).read_bytes())
        self.assertEqual(record["uninstaller"], remover)
        self.assertFalse(list(self.root.rglob("*.ps1")))

    def test_invalid_msi_codes(self):
        self.load_recipe("7-Zip", "msi")
        info = self.env["GORILLA_PKGINFO"]
        remover = info["uninstaller"]
        for change in (
            {"type": "exe"},
            {"upgrade_code": "bad"},
            {"product_code": remover["upgrade_code"]},
            {"location": "remove.msi"},
            {"arguments": ["/qn"]},
        ):
            with self.subTest(change=change):
                info["uninstaller"] = {**remover, **change}
                with self.assertRaisesRegex(ProcessorError, "Invalid MSI uninstaller"):
                    self.stage()
        self.assertFalse(list(self.info.rglob("*.yaml")))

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
            {"supported_architectures": None},
            {"supported_architectures": []},
            {"supported_architectures": ["amd64", "amd64"]},
            {"supported_architectures": ["x64"]},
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
        msi_arguments = {}
        for recipe in sorted(ROOT.glob("*/*.gorilla.recipe.yaml")):
            data = yaml.safe_load(recipe.read_bytes())
            info = data["Input"].get("GORILLA_PKGINFO")
            if info is None:
                continue
            installer = info["installer"]
            with self.subTest(recipe=recipe.name):
                self.assertEqual(info["supported_architectures"], ["amd64"])
                self.load_fixture(data, installer["type"])
                if info["item_name"] == "Microsoft365AppsWin64":
                    self.prepare_office()
                if info["item_name"] == "ZoomWin64":
                    self.resolve_zoom_release()
                if installer["type"] == "msi":
                    msi_arguments[info["item_name"]] = list(
                        installer.get("arguments", [])
                    )
                self.assertTrue(self.stage())
                self.assertFalse(self.stage())
                path = next((self.info / "alpha" / info["item_name"]).glob("*.yaml"))
                self.assertEqual(
                    yaml.safe_load(path.read_bytes())["supported_architectures"],
                    ["amd64"],
                )
                if info["item_name"] == "FirefoxWin64":
                    self.env["gorilla_version"] = "2.0"
                    self.assertTrue(self.stage())
        self.env["GORILLA_ADMIN"] = os.environ["GORILLA_ADMIN"]
        GorillaBuild(self.env).main()
        (self.root / ".gorilla-admin.lock").mkdir()
        with self.assertRaisesRegex(ProcessorError, "lock"):
            GorillaBuild(self.env).main()
        catalog = yaml.safe_load((self.root / "catalogs/alpha.yaml").read_bytes())
        office = catalog["Microsoft365AppsWin64"]
        self.assertEqual(office["version"], "16.0.20625.20262")
        self.assertEqual(office["check"]["registry"]["version"], office["version"])
        setup = office["installer"]
        remover = office["uninstaller"]
        self.assertEqual(setup["arguments"], ["/configure", "install.xml"])
        self.assertEqual(remover["type"], "ps1")
        folder = (self.root / setup["location"]).parent
        self.assertEqual((self.root / remover["location"]).parent, folder)
        self.assertIn(
            {"location": setup["location"], "hash": setup["hash"]},
            remover["additional_files"],
        )
        for action, filename in ((setup, "install.xml"), (remover, "remove.xml")):
            for asset in [action] + action["additional_files"]:
                body = (self.root / asset["location"]).read_bytes()
                self.assertEqual(hashlib.sha256(body).hexdigest(), asset["hash"])
            self.assertIn(
                (folder / filename).relative_to(self.root).as_posix(),
                [ref["location"] for ref in action["additional_files"]],
            )
        install = ET.parse(folder / "install.xml")
        self.assertIsNone(install.find(".//ExcludeApp"))
        self.assertIsNone(install.find("Add").get("Version"))
        self.assertEqual(install.find("Updates").get("Enabled"), "TRUE")
        remove = ET.parse(folder / "remove.xml").find("Remove")
        self.assertIsNone(remove.get("All"))
        self.assertEqual([p.get("ID") for p in remove], ["O365ProPlusRetail"])
        for name, args in msi_arguments.items():
            with self.subTest(item=name):
                self.assertEqual(
                    catalog[name]["installer"].get("arguments") or [], args
                )
                # Gorilla quotes MSI values when it starts msiexec.
                for arg in args:
                    if "=" in arg and not arg.startswith(("/", "-")):
                        key, value = arg.split("=", 1)
                        self.assertRegex(key, r"^[A-Za-z_][A-Za-z0-9_.]*$")
                        self.assertFalse(
                            value.startswith('"') and value.endswith('"'),
                            f"Pass the raw property value in {arg}",
                        )
        self.assertEqual(catalog["FirefoxWin64"]["version"], "2.0")
        self.assertIn(
            "/NOCLOSEAPPLICATIONS", catalog["VSCodeWin64"]["installer"]["arguments"]
        )
        for name, path in FILE_CHECKS.items():
            with self.subTest(item=name):
                check = catalog[name]["check"]
                self.assertFalse(check.get("registry", {}).get("name"))
                self.assertEqual(len(check["file"]), 1)
                self.assertEqual(check["file"][0]["path"], path)
                version = "7.2.5.51704" if name == "ZoomWin64" else "1.10"
                self.assertEqual(check["file"][0]["version"], version)
        self.assertEqual(catalog["ZoomWin64"]["version"], "7.2.51704")
        # A registry substring check would also match 1Password CLI.
        desktop = catalog["1PasswordWin64"]["check"]
        self.assertFalse(desktop.get("registry", {}).get("name"))
        self.assertEqual(
            desktop["file"][0]["path"],
            r"C:\Program Files\1Password\app\8\1Password.exe",
        )
        self.assertEqual(desktop["file"][0]["version"], "1.10")
        for name in ("7ZipWin64", "VLCWin64", "VSCodeWin64"):
            self.assertEqual(catalog[name]["check"]["file"][0]["version"], "1.10")
        for name, code in (
            ("1PasswordWin64", "{04B64D44-52BF-41A6-85BA-CDBA63AEB44D}"),
            ("PuTTYWin64", "{C9EAA861-2B72-4FAF-9FEE-EEB1AD5FD15E}"),
            ("TailscaleWin64", "{C8F0A9CE-39DE-47FE-93B4-F33AC23790B5}"),
            ("WinSCPWin64", "{029F9450-CFEF-4408-A2BB-B69ECE29EB18}"),
            ("GoogleChromeWin64", "{C1DFDF69-5945-32F2-A35E-EE94C99C7CF4}"),
            ("7ZipWin64", "{23170F69-40C1-2702-0000-000004000000}"),
            ("NodeJSWin64", "{47C07A3A-42EF-4213-A85D-8F5A59077C28}"),
            ("PowerShellWin64", "{31AB5147-9A97-4452-8443-D9709F0516E1}"),
            ("ZoomWin64", "{C819B794-A45C-4F27-9860-0C86492A52CC}"),
        ):
            remover = catalog[name]["uninstaller"]
            self.assertEqual(remover["type"], "msi")
            self.assertEqual(remover["upgrade_code"], code)
            self.assertFalse(remover.get("location"))
            self.assertFalse(remover.get("hash"))
        slack = catalog["SlackWin64"]
        self.assertEqual(slack["check"]["appx"]["name"], "com.tinyspeck.slackdesktop")
        self.assertEqual(slack["check"]["appx"]["version"], "1.10.0.0")
        self.assertEqual(slack["uninstaller"]["type"], "msix")
        for name in (
            "FirefoxWin64",
            "SumatraPDFWin64",
            "VLCWin64",
            "VSCodeWin64",
            "GitWin64",
            "NotepadPlusPlusWin64",
        ):
            remover = catalog[name]["uninstaller"]
            self.assertEqual(remover["type"], "ps1")
            script = self.root / remover["location"]
            self.assertEqual(
                hashlib.sha256(script.read_bytes()).hexdigest(), remover["hash"]
            )

    def test_independent_architecture_builds(self):
        info = self.env["GORILLA_PKGINFO"]
        info["item_name"] = "Browser"
        self.assertTrue(self.stage())
        original = next(self.info.rglob("*.yaml"))
        before = original.read_bytes()
        self.env["gorilla_version"] = "2"
        self.assertTrue(self.stage())

        # The Arm release lags x64 and uses different installer and removal files.
        info["supported_architectures"] = ["arm64"]
        self.env["gorilla_version"] = "1.10"
        self.source.write_bytes(b"arm")
        self.env["GORILLA_APPROVED_SHA256"] = hashlib.sha256(b"arm").hexdigest()
        self.env["gorilla_uninstall_script"] = "exit 0"
        self.assertTrue(self.stage())
        self.assertFalse(self.stage())
        self.assertEqual(original.read_bytes(), before)
        records = [yaml.safe_load(p.read_bytes()) for p in self.info.rglob("*.yaml")]
        self.assertEqual(len(records), 3)
        for action in ("installer", "uninstaller"):
            self.assertEqual(len({r[action]["location"] for r in records}), 3)
            for record in records:
                ref = record[action]
                self.assertEqual(
                    hashlib.sha256(
                        (self.root / ref["location"]).read_bytes()
                    ).hexdigest(),
                    ref["hash"],
                )
        self.env["GORILLA_CATALOGS"].append("qa")
        self.assertTrue(self.stage())
        self.assertFalse(self.stage())
        self.env["gorilla_version"] = "1.9"
        with self.assertRaisesRegex(ProcessorError, "Newer version"):
            self.stage()

    def test_legacy_arm_record_does_not_block_x64(self):
        info = self.env["GORILLA_PKGINFO"]
        del info["supported_architectures"]
        self.assertTrue(self.stage())
        path = next(self.info.rglob("*.yaml"))
        record = yaml.safe_load(path.read_bytes())
        record["supported_architectures"] = ["arm64"]
        path.write_text(yaml.safe_dump(record))
        before = path.read_bytes()
        info["supported_architectures"] = ["arm64"]
        self.assertFalse(self.stage())

        info["supported_architectures"] = ["amd64"]
        self.source.write_bytes(b"x64")
        self.env["GORILLA_APPROVED_SHA256"] = hashlib.sha256(b"x64").hexdigest()
        self.assertTrue(self.stage())
        self.assertFalse(self.stage())
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(
            (self.root / record["installer"]["location"]).read_bytes(), b"fixture"
        )
        self.assertEqual(len(list(self.info.rglob("*.yaml"))), 2)

    def test_architecture_overlap(self):
        info = self.env["GORILLA_PKGINFO"]
        info["supported_architectures"] = ["amd64", "arm64"]
        self.assertTrue(self.stage())
        info["supported_architectures"].reverse()
        self.assertFalse(self.stage())
        self.env["gorilla_version"] = "1.10.0"
        for targets in (["arm64"], ["x86", "amd64"]):
            info["supported_architectures"] = targets
            with self.assertRaisesRegex(ProcessorError, "supported_architectures"):
                self.stage()
        self.assertEqual(len(list(self.info.rglob("*.yaml"))), 1)


if __name__ == "__main__":
    unittest.main()
