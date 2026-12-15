"""Exercise the AutoPkg CLI with isolated Linux preferences and no downloads."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import autopkglib
import yaml

ROOT = Path(__file__).resolve().parents[1]
AUTOPKG = Path(autopkglib.__file__).resolve().parents[1] / "autopkg"


@unittest.skipUnless(
    sys.platform == "linux" and os.getenv("GORILLA_ADMIN"),
    "Requires Linux XDG preferences and Gorilla admin",
)
class RunlistTests(unittest.TestCase):
    def test_trusted_import_and_build(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        repo = root / "repo"
        (repo / "packages-info").mkdir(parents=True)
        recipes = root / "recipes"
        for folder in ("Firefox", "Catalogs", "SharedProcessors"):
            shutil.copytree(ROOT / folder, recipes / folder)
        overrides = root / "overrides"
        overrides.mkdir()
        config = root / "Autopkg"
        config.mkdir()
        (config / "config.json").write_text(
            json.dumps(
                {
                    "CACHE_DIR": str(root / "cache"),
                    "RECIPE_SEARCH_DIRS": [str(recipes)],
                    "RECIPE_OVERRIDE_DIRS": [str(overrides)],
                    "RECIPE_MAP_PATH": str(root / "map.json"),
                    "FAIL_RECIPES_WITHOUT_TRUST_INFO": True,
                }
            )
        )

        # Substitute only the network parent and external signature tool.
        installer = root / "fixture.exe"
        installer.write_bytes(b"fixture")
        (recipes / "Fixture.download.recipe.yaml").write_text(
            yaml.safe_dump(
                {
                    "Identifier": "com.github.jgstew.download.Firefox-Win64",
                    "Input": {"pathname": str(installer), "version": "1.10"},
                    "Process": [{"Processor": "EndOfCheckPhase"}],
                }
            )
        )
        verifier = root / "osslsigncode"
        verifier.write_text('#!/bin/sh\ntest "$1" = verify && test -f "$5"\n')
        verifier.chmod(0o755)

        def autopkg(*args, expected=0):
            result = subprocess.run(
                [sys.executable, AUTOPKG, *args],
                cwd=root,
                env=dict(os.environ, XDG_CONFIG_HOME=str(root), HOME=str(root)),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
            return result.stdout + result.stderr

        names = ["Firefox-Win64.gorilla", "MakeCatalogs.gorilla"]
        for name in names:
            autopkg("make-override", name)
        runlist = root / "recipes.txt"
        runlist.write_text("\n".join(names) + "\n")
        autopkg("verify-trust-info", "--recipe-list", runlist)
        args = (
            "run",
            "--recipe-list",
            runlist,
            "-k",
            f"GORILLA_REPO={repo}",
            "-k",
            f"GORILLA_ADMIN={os.environ['GORILLA_ADMIN']}",
            "-k",
            f"OSSLSIGNCODE={verifier}",
        )
        autopkg(*args)
        catalog = yaml.safe_load((repo / "catalogs/alpha.yaml").read_bytes())
        self.assertEqual(catalog["FirefoxWin64"]["version"], "1.10")
        record = next((repo / "packages-info").rglob("*.yaml"))
        before = record.stat().st_mtime_ns
        autopkg(*args)
        self.assertEqual(record.stat().st_mtime_ns, before)

        processor = recipes / "SharedProcessors/GorillaImport.py"
        with processor.open("a") as stream:
            stream.write("\n# Unreviewed change\n")
        self.assertIn("trust", autopkg(*args, expected=70).lower())
