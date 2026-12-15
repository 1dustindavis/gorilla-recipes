"""Check an Authenticode signature and the expected signing certificate."""

import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from autopkglib import Processor, ProcessorError

__all__ = ["AuthenticodeVerify"]


class AuthenticodeVerify(Processor):
    """Verify the installer with osslsigncode and return its SHA-256."""

    description = __doc__
    input_variables = {
        "pathname": {"required": True, "description": "Downloaded MSI, MSIX or EXE."},
        "signer_sha256": {
            "required": True,
            "description": "SHA-256 of the expected signing certificate.",
        },
        "OSSLSIGNCODE": {
            "required": False,
            "default": "osslsigncode",
            "description": "osslsigncode executable.",
        },
    }
    output_variables = {
        "verified_sha256": {"description": "SHA-256 of the verified installer."},
    }

    def main(self):
        self.env.pop("verified_sha256", None)
        source = Path(self.env["pathname"])
        pin = self.env["signer_sha256"]
        if not isinstance(pin, str) or not re.fullmatch("[0-9a-fA-F]{64}", pin):
            raise ProcessorError("Expected a SHA-256 signing certificate fingerprint")
        if (
            source.is_symlink()
            or not source.is_file()
            or source.suffix.lower() not in (".exe", ".msi", ".msix")
        ):
            raise ProcessorError("Expected a regular MSI, MSIX or EXE file")
        try:
            # Hash the same bytes the verifier saw, even if the cache changes.
            with tempfile.TemporaryDirectory() as folder:
                snapshot = Path(folder) / ("installer" + source.suffix)
                shutil.copyfile(source, snapshot)
                subprocess.run(
                    [
                        self.env.get("OSSLSIGNCODE", "osslsigncode"),
                        "verify",
                        "-require-leaf-hash",
                        f"sha256:{pin}",
                        "-in",
                        str(snapshot),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                with snapshot.open("rb") as stream:
                    self.env["verified_sha256"] = hashlib.file_digest(
                        stream, "sha256"
                    ).hexdigest()
        except subprocess.CalledProcessError as err:
            raise ProcessorError(
                f"Check signature, signing certificate and CA trust for {source.name}: {(err.stderr or err.stdout)[-500:]}"
            ) from err
        except (OSError, subprocess.TimeoutExpired) as err:
            raise ProcessorError(f"Could not verify {source.name}: {err}") from err


if __name__ == "__main__":
    AuthenticodeVerify().execute_shell()
