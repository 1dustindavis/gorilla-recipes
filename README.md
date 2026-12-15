# Gorilla Recipes

These [AutoPkg](https://github.com/autopkg/autopkg) recipes and processors
prepare Windows software for [Gorilla](https://github.com/1dustindavis/gorilla).

**You don't need to run AutoPkg on Windows.** You can use any platform
AutoPkg supports, including macOS and Linux. Gorilla installs the
software on Windows. This repository doesn't add Windows support to AutoPkg.
Individual recipes may depend on platform-specific tools or paths listed below.

`GorillaImport` adds an installer and one package-info record per catalog.
Run `MakeCatalogs.gorilla` after importing to rebuild the catalogs.

The recipes check each installer against a pinned signing certificate or a
published SHA-256 before importing it into the `alpha` catalog.

## Setup

The examples use AutoPkg 3.0 and a Unix shell. Use a private, local staging
copy of a Gorilla repository managed with `packages-info/` on a filesystem
that supports hard links. Staged files are private to the runner by default.

Imports, builds and cleanup share Gorilla's repository lock. If another
operation is running, wait for it to finish and retry. For an interrupted
operation, follow the recovery instructions below before clearing a lock.

For Firefox, Chrome, VLC, Zoom and Slack, install [osslsigncode](https://github.com/mtrojnar/osslsigncode)
(tested with 2.16) with a working CA bundle. On macOS you can use
`brew install osslsigncode`.

**MSI removal by upgrade code requires Gorilla 2.31.3 or newer**
on both the catalog builder and Windows clients. Older builders drop MSI codes.

Download [Gorilla](https://github.com/1dustindavis/gorilla/releases/tag/v2.31.3)
for your runner and verify the published checksum. On macOS and Linux, put
`gorilla-admin` on your PATH. On Windows, set `GORILLA_ADMIN` in the
`MakeCatalogs.gorilla` override to the full path to `gorilla.exe`.
You can also set `OSSLSIGNCODE` and `GORILLA_ADMIN` to absolute paths
if AutoPkg has a limited PATH.

To start with an empty test repository:

```sh
repo="$HOME/gorilla-staging"
mkdir -p "$repo/packages-info" "$repo/packages" "$repo/manifests"
autopkg repo-add https://github.com/1dustindavis/gorilla-recipes
```

Add the listed recipe repos for the apps you need.

| Recipe | Recipe repos | Additional requirements |
| --- | --- | --- |
| Firefox-Win64.gorilla | [autopkg/jgstew-recipes](https://github.com/autopkg/jgstew-recipes) | The inherited BigFix steps require `bigfix-prefetch` and `generate-bes-from-template` in AutoPkg's Python environment. |
| ChromeEnterprise-Win64.gorilla | [autopkg/hansen-m-recipes](https://github.com/autopkg/hansen-m-recipes) | Install 7-Zip. To use a custom path, set `sevenzip_path` in your override (for example, `/usr/bin/7zz`). |
| 7-Zip-Win64.gorilla | [autopkg/hansen-m-recipes](https://github.com/autopkg/hansen-m-recipes) | Access to the GitHub release asset API for the MSI checksum. |
| VLC-Win64.gorilla | [autopkg/hansen-m-recipes](https://github.com/autopkg/hansen-m-recipes) | `osslsigncode` for the VideoLAN signature. |
| VSCode-Win64.gorilla | Included here | Uses the stable system installer for all users. |
| Zoom-Win64.gorilla | [autopkg/NickETH-recipes](https://github.com/autopkg/NickETH-recipes) and [autopkg/jgstew-recipes](https://github.com/autopkg/jgstew-recipes) | Uses the x64 Zoom Workplace MSI and the version in the download URL. |
| NotepadPlusPlus-Win64.gorilla | [autopkg/hansen-m-recipes](https://github.com/autopkg/hansen-m-recipes) | Notepad++ x64 installer from GitHub. |
| Git-Win64.gorilla | [autopkg/jgstew-recipes](https://github.com/autopkg/jgstew-recipes) | Git for Windows. The parent downloader uses Python's `certifi` CA bundle. |
| NodeJS-Win64.gorilla | Included here | Latest Node.js LTS x64 MSI. Follows new LTS majors. |
| PowerShell-Win64.gorilla | Included here | Tracks the PowerShell 7.6 LTS x64 MSI line. |
| Slack-Win64.gorilla | Included here | Provisions the x64 MSIX. Detection checks the provisioned package. |

## Import and build

For example, to set up Firefox and catalog generation:

```sh
autopkg repo-add https://github.com/autopkg/jgstew-recipes
autopkg audit Firefox-Win64.gorilla
autopkg audit MakeCatalogs.gorilla
```

Review the parent recipes and shared processors, then create local overrides.

```sh
autopkg make-override Firefox-Win64.gorilla
autopkg make-override MakeCatalogs.gorilla
```

Set `GORILLA_REPO` in both overrides to the same absolute staging path,
or pass it at run time as shown below. For Chrome, add the Hansen repo,
audit and make an override for `ChromeEnterprise-Win64.gorilla`, then add
it alongside Firefox in the first command.

```sh
autopkg run -v Firefox-Win64.gorilla -k "GORILLA_REPO=$repo" -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes &&
  autopkg run -v MakeCatalogs.gorilla -k "GORILLA_REPO=$repo" -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes
```

## Using a runlist

Add the parent repos you need and create an override for each recipe you plan
to run, including `MakeCatalogs.gorilla`. Set the same `GORILLA_REPO` in each.
For example, a plain text runlist named `gorilla.txt` could contain

```text
Firefox-Win64.gorilla
ChromeEnterprise-Win64.gorilla
7-Zip-Win64.gorilla
VLC-Win64.gorilla
VSCode-Win64.gorilla
Zoom-Win64.gorilla
NotepadPlusPlus-Win64.gorilla
Git-Win64.gorilla
NodeJS-Win64.gorilla
PowerShell-Win64.gorilla
Slack-Win64.gorilla
```

To require trust information and build only when every import succeeds, run

```sh
autopkg run --recipe-list gorilla.txt -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes &&
  autopkg run MakeCatalogs.gorilla -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes
```

AutoPkg continues through the list even if a recipe fails trust verification
or an import fails. If you want to rebuild with the successful imports anyway,
add `MakeCatalogs.gorilla` as the last line of `gorilla.txt` and run

```sh
autopkg run --recipe-list gorilla.txt -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes
```

## Building catalogs

You can also run
`MakeCatalogs.gorilla` by itself after editing package-info. It calls
`gorilla-admin admin build --repo` with the configured path and refuses an
empty source tree. Every explicit build regenerates the catalogs.

Build replaces the entire `catalogs/` directory. Back up any hand-written
catalogs and migrate them before using this workflow. `gorilla-admin admin cleanup --repo "$repo"` previews
abandoned items, including newly staged apps with no manifest references.
Review the preview before considering `--apply`. No assignment, cleanup or
publication runs automatically.

To offer Firefox in App Catalog, add `FirefoxWin64` to `optional_installs`
in a test manifest and configure the test client to use the `alpha` catalog.
Publish reviewed files with appropriate read permissions for your repository.
For a new version, rerun the same commands.
After upstream recipe updates, inspect the changes before updating trust info.

## Installer verification

7-Zip, Git, Notepad++ and PowerShell check the SHA-256 of the selected
GitHub release asset. Node.js checks the x64 MSI against the release's
`SHASUMS256.txt`. VS Code uses the SHA-256 from
[Microsoft's update feed](https://update.code.visualstudio.com/api/update/win32-x64/stable/latest).
These imports trust the release metadata served over HTTPS. They stop if the
digest is missing or mismatched and don't verify a publisher certificate.

### Signing certificates

`AuthenticodeVerify` verifies a private copy and compares the signer's
certificate against the SHA-256 fingerprint in the reviewed recipe.
`GorillaImport` checks the resulting file digest again before staging.
The recipes pin Mozilla, Google, VideoLAN, Zoom and Slack signing certificates.
Verification uses the runner's osslsigncode trust configuration. Missing tools,
an invalid signature or an unexpected certificate stop the import.

When a vendor rotates certificates, independently verify the new publisher
and signature before updating the recipe's `signer_sha256`. On a trusted
Windows machine, inspect the installer with `signtool verify /pa /v`.
For a verified signer, get the SHA-256 fingerprint in PowerShell with
`(Get-AuthenticodeSignature $path).SignerCertificate.GetCertHashString('SHA256')`.
Review the recipe change before refreshing override trust. Never auto-accept
a new fingerprint from a failed check.

## Customize an override

- `GORILLA_CATALOGS` is a list of catalog names, initially `[alpha]`.
  Additional catalogs share the installer. Removing a name does not delete records.
- `GORILLA_PKGINFO` holds [Gorilla item metadata](https://github.com/1dustindavis/gorilla/blob/main/docs/catalogs.md).
  Customize the full dictionary in your override. Specify an item name, display
  name, MSI or EXE installer, and a file or registry check. For MSIX, use
  `check.appx.name` with the manifest identity and `uninstaller: {type: msix}`.
  Check versions default to the application version. Use dotted numeric versions if installed versions differ.
  Use a list of strings for `dependencies` and a string for `description`.
  An optional `icon` must reference
  an existing PNG such as `icons/firefox.png`.
- Use simple portable names with letters, digits, underscores and hyphens.
  The importer sets the catalog, version, installer location and SHA-256.
  Pass `gorilla_version: "%version%"` in the processor step to use the
  upstream version. See the application recipes for examples.
- Chrome, 7-Zip, Zoom, Node.js and PowerShell use MSI upgrade codes.
  Gorilla requires exactly one matching machine-wide installation. Chrome's
  code covers x86, x64 and ARM64. To target a specific MSI, replace
  `upgrade_code` with its `product_code` in `GORILLA_PKGINFO.uninstaller`.
- Slack uses Gorilla's native MSIX provisioning and removal. It leaves
  legacy Slack EXE installations alone.
- VS Code uses `/NOCLOSEAPPLICATIONS` during setup. If files are in use,
  close VS Code and retry the upgrade.
- Firefox uses the full EXE's `/S` install flag. The recipe supplies
  a short PowerShell script that runs the installed
  [Firefox helper with /S](https://support.mozilla.org/en-US/kb/silently-install-uninstall-firefox-enterprise)
  from the default 64-bit installation directory. VLC, VS Code, Git and Notepad++ also use
  scripts to run their installed uninstallers in the default Program Files
  directories. The importer stages each script and records its SHA-256.
  A site-provided `uninstaller` takes precedence over the script. For a
  file-based uninstaller, supply its type, repository path and hash.

## Repeated and interrupted imports

Existing records are matched by item, catalog and numeric version, including
equivalent versions like `1.10` and `1.10.0`. Unchanged imports preserve local
edits. Edit existing package-info deliberately and rebuild for metadata-only
changes. Keep future defaults in the override. For existing Chrome or 7-Zip
overrides, copy the recipe's `uninstaller` block into `GORILLA_PKGINFO` to
use native MSI removal on future imports. Existing records stay unchanged.
A different payload at the same version or a downgrade requires review.
Repeat imports verify the installer and any file-based uninstaller against
their recorded hashes.

The importer publishes complete files individually, assets first. If interrupted,
inspect the staging copy and rerun with the same inputs to reuse matching
assets and finish missing records. Check the
[admin recovery instructions](https://github.com/1dustindavis/gorilla/blob/main/docs/repo-admin-tools.md)
if an import, build or cleanup was interrupted. Repeat a failed build even when the
importer reports no changes.

## Tests

With upstream AutoPkg 3.0 source on `PYTHONPATH` and its Python dependencies installed:

```sh
PYTHONPATH=/path/to/autopkg/Code GORILLA_ADMIN=/path/to/gorilla-admin \
  python3 -m unittest discover -s tests -v
```

Tests use temporary repositories and fixture bytes. Set `GORILLA_ADMIN` to
include catalog builds and lock contention tests. On Linux, the suite also
runs an offline AutoPkg runlist with isolated preferences, a fixture download
recipe and a stand-in for `osslsigncode`. It checks overrides, repeat imports
and rejection of an untrusted processor change. Live downloads, signature
verification and Windows deployment remain separate manual checks.
