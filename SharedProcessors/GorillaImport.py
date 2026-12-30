"""Stage a reviewed Windows installer and Gorilla package-info records."""

import hashlib
import os
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from copy import deepcopy
from pathlib import Path

import yaml
from autopkglib import Processor, ProcessorError

__all__ = ["GorillaImport"]


class PackageInfoLoader(yaml.BaseLoader):
    """Preserve scalar text (including 1.10) and reject ambiguous mappings."""

    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep)
        if len(mapping) != len(node.value):
            raise ProcessorError("Duplicate key in existing package-info")
        return mapping


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def version_key(version):
    """Match Gorilla's numeric comparison without converting versions to floats."""
    if not isinstance(version, str) or not re.fullmatch(
        r"[0-9]+(?:\.[0-9]+)*", version
    ):
        raise ProcessorError(f"Expected a dotted numeric version, got {version!r}")
    parts = [part.lstrip("0") or "0" for part in version.split(".")]
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return tuple((len(part), part) for part in parts)


def repository_path(root, relative):
    """Require portable paths inside a private, single-writer staging tree."""
    path = root
    for part in relative.split("/"):
        if (
            not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part)
            or part.endswith(".")
            or re.fullmatch(
                r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", part.split(".")[0], re.I
            )
        ):
            raise ProcessorError(f"Unsafe repository path: {relative}")
        if path.is_dir() and any(
            p.name != part and p.name.lower() == part.lower() for p in path.iterdir()
        ):
            raise ProcessorError(f"Path differs only in case: {relative}")
        path /= part
        if path.is_symlink():
            raise ProcessorError(f"Refusing symlink: {path}")
    return path


def publish(path, record=None, source=None, script=None):
    """Link a complete temporary file into place without replacing an existing file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
        if script:
            temp.write(script)
            temp.flush()
        elif source:
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, temp)
            temp.flush()
            temp.seek(0)
            if (
                hashlib.file_digest(temp, "sha256").hexdigest()
                != record["installer"]["hash"]
            ):
                raise ProcessorError("Installer changed during import")
        else:
            temp.write(yaml.safe_dump(record, sort_keys=False).encode())
            temp.flush()
        os.link(temp.name, path)


def string_list(values, field):
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ProcessorError(f"{field} must be a list of strings")


def verify_msix(stream, info, architecture):
    """Check the package identity against the proposed Gorilla record."""
    try:
        with zipfile.ZipFile(stream) as package:
            manifest = package.getinfo("AppxManifest.xml")
            if manifest.file_size > 4 * 1024 * 1024:
                raise ProcessorError("MSIX manifest is too large")
            root = ET.fromstring(package.read(manifest))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as err:
        raise ProcessorError(f"Cannot read MSIX manifest: {err}") from err

    identity = root.find(
        "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Identity"
    )
    if identity is None:
        raise ProcessorError("Missing MSIX identity")
    expected = {
        "Name": info["check"]["appx"]["name"],
        "ProcessorArchitecture": architecture,
        "Version": info["version"],
    }
    for field, value in expected.items():
        if not value or identity.get(field) != value:
            raise ProcessorError(
                f"MSIX {field} mismatch: expected {value}, got {identity.get(field)}"
            )


def verify_uninstaller(root, remover):
    for field in ("product_code", "upgrade_code"):
        if field in remover:
            if (
                remover["type"] != "msi"
                or set(remover) != {"type", field}
                or not re.fullmatch(
                    r"\{[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}",
                    remover[field],
                )
            ):
                raise ProcessorError(f"Invalid MSI uninstaller with {field}")
            return
    asset = repository_path(root, remover["location"])
    if not asset.is_file() or digest(asset) != remover["hash"]:
        raise ProcessorError(f"Missing or damaged uninstaller: {asset}")


def architectures(info):
    if "supported_architectures" in info:
        arches = info["supported_architectures"]
        string_list(arches, "supported_architectures")
        if (
            not arches
            or len(set(arches)) != len(arches)
            or set(arches) - {"amd64", "arm64", "x86"}
        ):
            raise ProcessorError(
                "Expected distinct supported_architectures from amd64, arm64, x86"
            )
        return set(arches)
    return set()


def build_tag(info):
    """Keep unrestricted paths and distinguish all architecture-specific files."""
    return "-".join([info["version"], *sorted(info.get("supported_architectures", []))])


def package_info(info, version, sha256, file_version=None):
    info = deepcopy(info)
    name = info["item_name"]
    installer = info["installer"]
    kind = installer["type"]
    if kind not in ("msi", "msix", "exe") or set(installer) - {"type", "arguments"}:
        raise ProcessorError(
            "Specify installer.type (msi, msix or exe) and optional arguments"
        )
    string_list(installer.get("arguments", []), "installer.arguments")
    architectures(info)
    for key in ("dependencies", "blocking_apps"):
        string_list(info.get(key, []), key)
    for key in (
        "display_name",
        "description",
        "icon",
        "preinstall_script",
        "postinstall_script",
    ):
        if key in info and not isinstance(info[key], str):
            raise ProcessorError(f"{key} must be a string")
    if not info["display_name"].strip() or {"catalog", "version"} & info.keys():
        raise ProcessorError(
            "Supply display_name and omit generated catalog and version"
        )
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", name):
        raise ProcessorError(f"Invalid item_name: {name}")
    if kind == "msix":
        if installer.get("arguments") or info.get("uninstaller", {"type": "msix"}) != {
            "type": "msix"
        }:
            raise ProcessorError("MSIX uses native removal and no installer arguments")
    elif "uninstaller" in info:
        remover = info["uninstaller"]
        if remover["type"] not in ("exe", "msi", "ps1"):
            raise ProcessorError("Invalid uninstaller type")
        string_list(remover.get("arguments", []), "uninstaller.arguments")
        if "package_id" in remover and not isinstance(remover["package_id"], str):
            raise ProcessorError("uninstaller.package_id must be a string")
    check = info["check"]
    check_version = version
    if kind == "msix":
        if set(check) != {"appx"} or not re.fullmatch(
            r"[A-Za-z0-9.-]{3,50}", check["appx"]["name"]
        ):
            raise ProcessorError("Provide an MSIX package identity in check.appx.name")
        entries, required = [check["appx"]], "name"
    elif set(check) == {"registry"}:
        entries, required = [check["registry"]], "name"
    elif set(check) == {"file"} and isinstance(check["file"], list) and check["file"]:
        entries, required = check["file"], "path"
        if file_version is not None:
            check_version = file_version
    else:
        raise ProcessorError("Provide one registry or file check")
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not all(isinstance(v, str) for v in entry.values())
            or not entry[required].strip()
        ):
            raise ProcessorError(
                f"Expected a nonempty {required} and string check fields"
            )
        version_key(entry.setdefault("version", check_version))
    info["version"] = version
    location = f"packages/{name}/{name}-{build_tag(info)}.{kind}"
    installer.update(location=location, hash=sha256)
    return info


def installer_files(root, info, files):
    """Keep text files next to the installer in a version-specific directory."""
    if not isinstance(files, dict) or info["installer"]["type"] != "exe":
        raise ProcessorError("Expected text files for an EXE installer")
    directory = f"packages/{info['item_name']}/{build_tag(info)}"
    installer = info["installer"]
    installer["location"] = f"{directory}/setup.exe"
    refs = []
    assets = {}
    seen = {"setup.exe", "remove.ps1"}
    for name, text in files.items():
        if (
            not isinstance(name, str)
            or "/" in name
            or name.lower() in seen
            or not isinstance(text, str)
            or not text.strip()
        ):
            raise ProcessorError(f"Invalid installer file: {name}")
        seen.add(name.lower())
        location = f"{directory}/{name}"
        path = repository_path(root, location)
        data = text.encode("utf-8")
        if path.exists() and (not path.is_file() or path.read_bytes() != data):
            raise ProcessorError(f"Conflicting or damaged installer file: {path}")
        assets[path] = data
        refs.append({"location": location, "hash": hashlib.sha256(data).hexdigest()})
    installer["additional_files"] = refs
    return assets


def pending_catalogs(root, info, catalogs):
    """Check every source record, including those outside our naming convention."""
    name = info["item_name"]
    wanted = version_key(info["version"])
    targets = architectures(info)
    expected = info["installer"]["hash"]
    found = set()
    shared_location = None
    for path in (root / "packages-info").rglob("*"):
        if path.is_symlink():
            raise ProcessorError(f"Refusing symlink: {path}")
        if path.is_dir() or path.suffix.lower() not in (".yaml", ".yml"):
            continue
        old = yaml.load(path.read_bytes(), Loader=PackageInfoLoader)
        item = old["item_name"].strip()
        catalog = old["catalog"].strip()
        if any(c.lower() == catalog.lower() and c != catalog for c in catalogs):
            raise ProcessorError(f"Catalog case conflict in {path}")
        if item.lower() != name.lower():
            continue
        if item != name:
            raise ProcessorError(f"Item case conflict in {path}")
        existing_targets = architectures(old)
        if targets and existing_targets and targets.isdisjoint(existing_targets):
            continue
        key = version_key(old["version"].strip())
        if key > wanted and catalog in catalogs:
            raise ProcessorError(f"Newer version already exists in {path}")
        if key != wanted:
            continue
        if targets != existing_targets:
            raise ProcessorError(
                f"Review supported_architectures in {path} before reimporting"
            )
        asset = old["installer"]
        existing = repository_path(root, asset["location"])
        if (
            catalog in found
            or asset["type"] != info["installer"]["type"]
            or asset["hash"] != expected
            or not existing.is_file()
            or digest(existing) != expected
        ):
            raise ProcessorError(f"Conflicting record or damaged installer: {path}")
        if asset.get("additional_files") or info["installer"].get("additional_files"):
            if (
                asset["location"] != info["installer"]["location"]
                or asset.get("arguments") != info["installer"].get("arguments")
                or old.get("preinstall_script") != info.get("preinstall_script")
                or asset.get("additional_files")
                != info["installer"].get("additional_files")
                or old.get("uninstaller") != info.get("uninstaller")
                or any(
                    not repository_path(root, f["location"]).is_file()
                    for f in asset["additional_files"]
                )
            ):
                raise ProcessorError(f"Conflicting or missing installer files: {path}")
        remover = old.get("uninstaller")
        if (
            remover
            and (remover.get("location") or remover.get("hash"))
            and (
                remover.get("location") != asset["location"]
                or remover.get("hash") != expected
            )
        ):
            verify_uninstaller(root, remover)
        found.add(catalog)
        shared_location = shared_location or asset["location"]
    return [catalog for catalog in catalogs if catalog not in found], shared_location


class GorillaImport(Processor):
    """Add verified assets and package-info to a local Gorilla staging repository."""

    description = __doc__
    input_variables = {
        "GORILLA_REPO": {
            "required": True,
            "description": "Absolute staging repository path.",
        },
        "GORILLA_CATALOGS": {"required": True, "description": "Target catalog names."},
        "GORILLA_PKGINFO": {"required": True, "description": "Gorilla item metadata."},
        "gorilla_installer_files": {
            "required": False,
            "description": "Text files by filename to stage with an EXE.",
        },
        "gorilla_uninstall_script": {
            "required": False,
            "description": "PowerShell removal script from the recipe.",
        },
        "GORILLA_APPROVED_SHA256": {
            "required": True,
            "description": "Independently approved SHA-256.",
        },
        "pathname": {"required": True, "description": "Downloaded MSI, MSIX or EXE."},
        "msix_architecture": {
            "required": False,
            "description": "Expected ProcessorArchitecture for an MSIX installer.",
        },
        "gorilla_file_version": {
            "required": False,
            "description": "Default numeric file check version when it differs from the package version.",
        },
        "gorilla_version": {
            "required": True,
            "description": "Dotted numeric application version.",
        },
    }
    output_variables = {
        "gorilla_repo_changed": {"description": "Whether new records were staged."},
        "gorilla_import_summary_result": {
            "description": "New Gorilla package-info records."
        },
    }

    def main(self):
        self.env.pop("gorilla_import_summary_result", None)
        self.env["gorilla_repo_changed"] = False
        try:
            self.stage()
        except (
            OSError,
            KeyError,
            TypeError,
            AttributeError,
            ValueError,
            yaml.YAMLError,
        ) as err:
            raise ProcessorError(f"Gorilla import failed: {err}") from err

    def stage(self):
        root = Path(self.env["GORILLA_REPO"])
        if (
            root.is_symlink()
            or not root.is_absolute()
            or not repository_path(root, "packages-info").is_dir()
        ):
            raise ProcessorError(
                "Set GORILLA_REPO to an absolute path containing packages-info/"
            )
        # Share Gorilla admin's atomic directory lock with builds and cleanup.
        lock = root / ".gorilla-admin.lock"
        try:
            lock.mkdir(mode=0o700)
        except FileExistsError as err:
            raise ProcessorError(f"Repository busy or interrupted: {lock}") from err
        try:
            if any(
                p.name.startswith((".catalogs-build-", ".gorilla-cleanup-"))
                for p in root.iterdir()
            ):
                raise ProcessorError("Check for interrupted Gorilla administration")
            self.import_package(root)
        finally:
            lock.rmdir()

    def import_package(self, root):
        catalogs = self.env["GORILLA_CATALOGS"]
        if (
            not isinstance(catalogs, list)
            or not catalogs
            or any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", c) for c in catalogs)
            or len(set(c.lower() for c in catalogs)) != len(catalogs)
        ):
            raise ProcessorError(
                "Supply a nonempty list of distinct portable catalog names"
            )
        source = Path(self.env["pathname"])
        version = self.env["gorilla_version"]
        version_key(version)
        approved = self.env["GORILLA_APPROVED_SHA256"].lower()
        if not re.fullmatch("[a-f0-9]{64}", approved):
            raise ProcessorError(
                "Set GORILLA_APPROVED_SHA256 to an independently verified digest"
            )
        info = package_info(
            self.env["GORILLA_PKGINFO"],
            version,
            approved,
            file_version=self.env.get("gorilla_file_version"),
        )
        name = info["item_name"]
        installer = info["installer"]
        if (
            source.is_symlink()
            or not source.is_file()
            or source.suffix.lower() != "." + installer["type"]
        ):
            raise ProcessorError(f"Expected a regular {installer['type']} installer")
        with source.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != approved:
                raise ProcessorError("Installer differs from GORILLA_APPROVED_SHA256")
            if installer["type"] == "msix":
                stream.seek(0)
                verify_msix(stream, info, self.env.get("msix_architecture"))
        assets = {}
        files = self.env.get("gorilla_installer_files")
        if files is not None:
            if not files or "uninstaller" in info:
                raise ProcessorError(
                    "Supply nonempty companion files and omit uninstaller"
                )
            assets = installer_files(root, info, files)
        script = (
            self.env.get("gorilla_uninstall_script")
            if "uninstaller" not in info
            else None
        )
        if installer["type"] == "msix":
            if script:
                raise ProcessorError("MSIX uses native removal")
        elif script:
            script = script.encode("utf-8")
            location = f"packages/{name}/{name}-{build_tag(info)}-uninstall.ps1"
            if assets:
                location = installer["location"].rsplit("/", 1)[0] + "/remove.ps1"
            script_path = repository_path(root, location)
            info["uninstaller"] = {
                "type": "ps1",
                "location": location,
                "hash": hashlib.sha256(script).hexdigest(),
            }
            if assets:
                info["uninstaller"]["additional_files"] = [
                    {"location": installer["location"], "hash": approved},
                    *deepcopy(installer["additional_files"]),
                ]
        pending, shared_location = pending_catalogs(root, info, catalogs)
        if len(pending) < len(catalogs):
            self.output(f"Preserving existing metadata for {name} {version}.")
        if not pending:
            return
        if shared_location:
            installer["location"] = shared_location
        if "icon" in info:
            icon = repository_path(root, info["icon"])
            if icon.suffix.lower() != ".png" or not icon.is_file():
                raise ProcessorError(f"Missing PNG icon: {icon}")
        if script:
            if script_path.exists() and (
                not script_path.is_file() or script_path.read_bytes() != script
            ):
                raise ProcessorError(f"Uninstaller path occupied: {script_path}")
        elif installer["type"] == "msi" and info.get("uninstaller") == {"type": "msi"}:
            info["uninstaller"].update(location=installer["location"], hash=approved)
        elif "uninstaller" in info and installer["type"] != "msix":
            verify_uninstaller(root, info["uninstaller"])
        records = {}
        for catalog in pending:
            path = repository_path(
                root, f"packages-info/{catalog}/{name}/{build_tag(info)}.yaml"
            )
            if path.exists():
                raise ProcessorError(f"Package-info path occupied: {path}")
            records[path] = dict(info, catalog=catalog)
        target = repository_path(root, installer["location"])
        if not target.exists():
            publish(target, source=source, record=info)
        elif not target.is_file() or digest(target) != approved:
            raise ProcessorError(f"Installer path occupied: {target}")
        for path, data in assets.items():
            if not path.exists():
                publish(path, script=data)
        if script and not script_path.exists():
            publish(script_path, script=script)
        for path, record in records.items():
            publish(path, record=record)
        self.env["gorilla_repo_changed"] = True
        self.env["gorilla_import_summary_result"] = {
            "summary_text": "The following items were staged for Gorilla:",
            "data": {
                "item": name,
                "version": version,
                "catalogs": ", ".join(pending),
                "installer": installer["location"],
                "records": ", ".join(str(p.relative_to(root)) for p in records),
            },
        }


if __name__ == "__main__":
    GorillaImport().execute_shell()
