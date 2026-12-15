"""Build Gorilla catalogs with the released admin tool."""

import subprocess
from pathlib import Path

from autopkglib import Processor, ProcessorError

__all__ = ["GorillaBuild"]


class GorillaBuild(Processor):
    """Rebuild all catalogs in a local Gorilla staging repository."""

    description = __doc__
    input_variables = {
        "GORILLA_REPO": {
            "required": True,
            "description": "Absolute staging repository path.",
        },
        "GORILLA_ADMIN": {
            "required": False,
            "default": "gorilla-admin",
            "description": "Gorilla admin executable.",
        },
    }
    output_variables = {
        "gorilla_build_summary_result": {"description": "Repository rebuilt by Gorilla."}
    }

    def main(self):
        self.env.pop("gorilla_build_summary_result", None)
        root = Path(self.env["GORILLA_REPO"])
        info = root / "packages-info"
        if (
            not root.is_absolute()
            or root.is_symlink()
            or info.is_symlink()
            or not info.is_dir()
        ):
            raise ProcessorError(
                "Set GORILLA_REPO to an absolute path containing packages-info/"
            )
        # Build replaces the whole catalogs directory. Catch an empty source tree.
        if not any(
            p.is_file() and p.suffix.lower() in (".yaml", ".yml")
            for p in info.rglob("*")
        ):
            raise ProcessorError(
                "Refusing to replace catalogs without package-info records"
            )
        command = [
            self.env.get("GORILLA_ADMIN", "gorilla-admin"),
            "admin",
            "build",
            "--repo",
            str(root),
        ]
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=True)
        except subprocess.CalledProcessError as err:
            raise ProcessorError(
                f"Gorilla build failed ({err.returncode}): {err.stderr.strip() or err.stdout.strip()}"
            ) from err
        except OSError as err:
            raise ProcessorError(f"Cannot run {command[0]}: {err}") from err
        self.output(result.stdout.strip())
        self.env["gorilla_build_summary_result"] = {
            "summary_text": "Gorilla catalogs rebuilt:",
            "data": {"repository": str(root)},
        }


if __name__ == "__main__":
    GorillaBuild().execute_shell()
