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


# Microsoft Office Deployment Tool ExcludeApp IDs.
APP_IDS = (
    "Access",
    "Excel",
    "Groove",
    "Lync",
    "OneDrive",
    "OneNote",
    "Outlook",
    "OutlookForWindows",
    "PowerPoint",
    "Publisher",
    "Teams",
    "Word",
)


def configuration(xml, channel, automatic, version, exclude_apps):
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
    if not isinstance(exclude_apps, list) or any(
        app not in APP_IDS for app in exclude_apps
    ):
        raise ProcessorError(
            "OFFICE_EXCLUDE_APPS must be a list of IDs from " + ", ".join(APP_IDS)
        )
    product = products[0]
    existing = {node.get("ID", "").lower() for node in product.findall("ExcludeApp")}
    for app in APP_IDS:
        if app in exclude_apps and app.lower() not in existing:
            ET.SubElement(product, "ExcludeApp", ID=app)

    add = root.find("Add")
    if (
        add.get("OfficeClientEdition") != "64"
        or add.get("MigrateArch", "FALSE").upper() != "FALSE"
        or not any(
            lang.get("ID", "").lower() == "en-us"
            for lang in product.findall("Language")
        )
    ):
        raise ProcessorError(
            "Expected 64-bit en-us Office without architecture migration"
        )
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
        "GORILLA_PKGINFO": {
            "required": True,
            "description": "Office installation metadata.",
        },
        "pathname": {"required": True, "description": "Downloaded ODT wrapper."},
        "odt_sha256": {"required": True, "description": "WinGet wrapper SHA-256."},
        "version": {"required": True, "description": "Office channel build."},
        "OFFICE_CHANNEL": {"required": True, "description": "Office update channel."},
        "OFFICE_AUTO_UPDATE": {"required": True, "description": "TRUE or FALSE."},
        "OFFICE_EXCLUDE_APPS": {
            "required": False,
            "description": "Office app IDs to exclude from installation.",
        },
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
        info = env["GORILLA_PKGINFO"]
        if info.get("installer", {}).get("arguments") != [
            "/configure",
            "install.xml",
        ] or not info.get("preinstall_script"):
            raise ProcessorError(
                "Keep the Office preinstall check and /configure install.xml arguments"
            )
        install = configuration(
            env["OFFICE_CONFIGURATION_XML"],
            env["OFFICE_CHANNEL"],
            env["OFFICE_AUTO_UPDATE"],
            env["version"],
            env.get("OFFICE_EXCLUDE_APPS", []),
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
