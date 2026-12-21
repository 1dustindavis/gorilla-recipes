"""Prepare a verified Office Deployment Tool and its two configuration files."""

import hashlib
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from autopkglib import Processor, ProcessorError

__all__ = ["PrepareOffice"]


def configuration(xml, channel, automatic, version):
    if channel not in ("Current", "MonthlyEnterprise"):
        raise ProcessorError("Use Current or MonthlyEnterprise")
    if automatic not in ("TRUE", "FALSE"):
        raise ProcessorError('Set OFFICE_AUTO_UPDATE to "TRUE" or "FALSE"')
    if not re.fullmatch(r"16\.0\.\d+\.\d+", version):
        raise ProcessorError("Invalid Office build")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as err:
        raise ProcessorError(f"Invalid Office configuration: {err}") from err
    products = root.findall("Add/Product")
    if (
        root.tag != "Configuration"
        or len(root.findall("Add")) != 1
        or len(root.findall("Updates")) > 1
        or len(products) != 1
        or products[0].get("ID") != "O365ProPlusRetail"
        or root.find("Remove") is not None
        or root.find("RemoveMSI") is not None
    ):
        raise ProcessorError("Expected one O365ProPlusRetail product without removal")
    add = root.find("Add")
    add.set("Channel", channel)
    if automatic == "FALSE":
        add.set("Version", version)
    else:
        add.attrib.pop("Version", None)
    updates = root.find("Updates")
    if updates is None:
        updates = ET.SubElement(root, "Updates")
    updates.set("Enabled", automatic)
    updates.set("Channel", channel)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")


class PrepareOffice(Processor):
    """Verify the wrapper before extracting setup.exe and pin managed installs."""

    description = __doc__
    input_variables = {
        "pathname": {"required": True, "description": "Downloaded ODT wrapper."},
        "odt_sha256": {"required": True, "description": "WinGet wrapper SHA-256."},
        "version": {"required": True, "description": "Office channel build."},
        "OFFICE_CHANNEL": {"required": True, "description": "Office update channel."},
        "OFFICE_AUTO_UPDATE": {"required": True, "description": "TRUE or FALSE."},
        "OFFICE_CONFIGURATION_XML": {
            "required": True,
            "description": "Installation XML.",
        },
        "sevenzip_path": {"required": False, "description": "Path to 7-Zip."},
    }
    output_variables = {
        "pathname": {"description": "Extracted setup.exe."},
        "setup_sha256": {"description": "SHA-256 of setup.exe from the verified ODT."},
        "gorilla_installer_files": {"description": "Install and removal XML."},
    }

    def main(self):
        env = self.env
        env.pop("setup_sha256", None)
        env.pop("gorilla_installer_files", None)
        install = configuration(
            env["OFFICE_CONFIGURATION_XML"],
            env["OFFICE_CHANNEL"],
            env["OFFICE_AUTO_UPDATE"],
            env["version"],
        )
        sevenzip = env.get("sevenzip_path") or shutil.which("7zz") or "7z"
        # Extract only setup.exe from the exact bytes checked against WinGet.
        try:
            with tempfile.TemporaryDirectory(dir=env["RECIPE_CACHE_DIR"]) as folder:
                wrapper = Path(folder) / "odt.exe"
                shutil.copyfile(env["pathname"], wrapper)
                if (
                    hashlib.sha256(wrapper.read_bytes()).hexdigest()
                    != env["odt_sha256"].lower()
                ):
                    raise ProcessorError("Office Deployment Tool checksum mismatch")
                setup = subprocess.run(
                    [sevenzip, "e", "-so", str(wrapper), "setup.exe"],
                    check=True,
                    capture_output=True,
                    timeout=120,
                ).stdout
                if not setup.startswith(b"MZ"):
                    raise ProcessorError("Missing Office setup.exe")
                path = Path(env["RECIPE_CACHE_DIR"]) / "setup.exe"
                temp = Path(folder) / "setup.exe"
                temp.write_bytes(setup)
                temp.replace(path)
        except (OSError, subprocess.SubprocessError) as err:
            raise ProcessorError(
                f"Cannot extract Office setup.exe with 7-Zip: {err}"
            ) from err
        env["pathname"] = str(path)
        env["setup_sha256"] = hashlib.sha256(setup).hexdigest()
        env["gorilla_installer_files"] = {
            "install.xml": install,
            "remove.xml": (
                '<Configuration><Remove><Product ID="O365ProPlusRetail" /></Remove>'
                '<Display Level="None" AcceptEULA="TRUE" /></Configuration>'
            ),
        }


if __name__ == "__main__":
    PrepareOffice().execute_shell()
