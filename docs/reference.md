# Gorilla recipe reference

[Setup and available recipes](../README.md)

## Catalog builds and cleanup

`GorillaImport` stages the installer and one package-info record per catalog.
Staged files are private to the runner by default. Imports, builds and cleanup
share Gorilla's repository lock. Wait for active operations to finish.
If an operation was interrupted, see [recovery](#repeated-and-interrupted-imports)
before clearing a lock.

Run `MakeCatalogs.gorilla` after importing or editing package-info. It calls
`gorilla-admin admin build --repo` and refuses an empty source tree.
Every build replaces the entire `catalogs/` directory.

`gorilla-admin admin cleanup --repo "$repo"` previews abandoned items,
including newly staged apps without manifest references. Review the preview
before considering `--apply`. Cleanup never runs automatically.

If you want a build even when some imports fail, put `MakeCatalogs.gorilla`
last in the same runlist.

## Device architecture

The supplied Win64 recipes set `supported_architectures: [amd64]` in
`GORILLA_PKGINFO`. This checks the native Windows architecture, regardless
of where AutoPkg runs. It does not assume x64 emulation on Arm.
For separate x64 and Arm builds, give both recipes the same `item_name`.
Use `[amd64]` in one and `[arm64]` in the other. Each needs its own matching
installer and checks. Changing this list alone won't change the download.
Gorilla picks the newest compatible build for each device. New restricted
builds include the architecture in their filenames or bundle directory.

Use [Gorilla 2.31.12](https://github.com/1dustindavis/gorilla/releases/tag/v2.31.12)
or newer on the catalog builder, cleanup tool and Windows clients before
relying on architecture filtering. Older builders drop the field, older clients
ignore it and older cleanup tools can delete a build you still need.

Review any overrides that supply their own `GORILLA_PKGINFO`. For existing
packages, add the list to the relevant `packages-info` records, rebuild and
confirm the field is present in the published catalogs. A same-version import
stops for review if different lists overlap or one is unrestricted.
The importer never rewrites your records. If you tested the earlier Office
bundle layout, stage it in a fresh directory or wait for the next build.

## File detection

These recipes check the numeric file version at the default machine-wide x64
location. This avoids substring matches on other editions or channels.

| Recipe | Default file |
| --- | --- |
| Chrome Enterprise | `C:\Program Files\Google\Chrome\Application\chrome.exe` |
| PowerShell 7 | `C:\Program Files\PowerShell\7\pwsh.exe` |
| Tailscale | `C:\Program Files\Tailscale\tailscaled.exe` |
| Zoom Workplace | `C:\Program Files\Zoom\bin\Zoom.exe` |

Verify the path on existing machines first. Some upgraded Chrome installations
still use `Program Files (x86)`. If the file is absent, a managed install can
repeat and a managed update or removal can skip the app. Adjust the path in
your override or retain a registry check when locations vary. MSI removal
still uses the configured upgrade code.

For future imports, replace the old `check` block in any custom
`GORILLA_PKGINFO` with the one from the recipe. Review the recipe and shared
processor changes before refreshing AutoPkg trust. For existing packages, edit
the selected `packages-info/` records in each catalog, keeping a numeric
`version` on the file check. Reimporting the same version preserves the old
check. Rebuild with `MakeCatalogs.gorilla` and preview the staged catalog
with `gorilla -C` on a pilot device.

**Zoom** keeps its three-part MSI package version for catalog ordering and
uses the four-part release version for `Zoom.exe`. For example, package
`7.2.51704` checks file version `7.2.5.51704`. When editing existing records,
look up the full release version or wait for the next import. The MSI
version omits the patch number.

**Microsoft 365 Apps** keeps its product and language registry check. Individual
Office apps can be excluded and several products share the same binaries.

## Microsoft 365 Apps

`Microsoft365Apps-Win64.gorilla` installs Microsoft 365 Apps for enterprise
(64-bit, en-us, Current Channel) from Microsoft's CDN.

- **AutoPkg runner:** AutoPkg 3.0+, [jgstew-recipes](https://github.com/autopkg/jgstew-recipes),
  Python `looseversion` in AutoPkg's environment and 7-Zip (`7zz` or `7z` on
  PATH, or set `sevenzip_path`).
- **Catalog builder and Windows clients:** Gorilla 2.31.9 or newer.

To exclude apps, set `OFFICE_EXCLUDE_APPS` in your recipe override before
the first import. The default `[]` adds no exclusions.

```yaml
OFFICE_EXCLUDE_APPS: [Access, OneNote, Teams]
```

Use Microsoft's [ExcludeApp IDs](https://learn.microsoft.com/en-us/microsoft-365-apps/deploy/office-deployment-tool-configuration-options#excludeapp-element).
The list adds to exclusions in `OFFICE_CONFIGURATION_XML`. When setup runs
again, it can remove previously installed apps on the list.

To let Gorilla control updates, set this string in your AutoPkg override
before the first import:

```yaml
OFFICE_AUTO_UPDATE: "FALSE"
```

- `"TRUE"` (default) lets Office update itself. Installation requests the latest
  available build on the channel, which can be newer than the catalog.
  Gorilla can still upgrade an older installation when the catalog advances.
- `"FALSE"` disables Office's automatic checks and pins setup to the catalog
  build. Run AutoPkg regularly and promote tested builds while Microsoft
  still serves them. Office policy can override this setting.

Set `OFFICE_CHANNEL` to `Current` or `MonthlyEnterprise`. AutoPkg reads the
[Office release feed](https://clients.config.office.net/releases/v1.0/OfficeReleases)
and uses the channel build for both the package version and the registry check.
Gorilla skips equal or newer installations. Use `Microsoft365AppsWin64` in
`managed_installs` for new installs and upgrades or `managed_updates` for
existing installations only. A settings change alone won't rerun setup.

The downloader uses the [WinGet manifest](https://github.com/microsoft/winget-pkgs/tree/master/manifests/m/Microsoft/OfficeDeploymentTool)
to locate Microsoft's deployment tool. `PrepareOffice` checks the wrapper's
SHA-256 before extracting only `setup.exe`. Gorilla stages it with hashed
`install.xml` and `remove.xml` files. If the tool or configuration changes at
the same Office build, the import stops for review. Use distinct item names for different
Office configurations targeting the same architecture.

Assign only to clean devices or existing 64-bit en-us enterprise installs.
The registry display name also matches 32-bit Office, so Gorilla can report
it as installed. Setup checks the Click-to-Run platform before making changes
and refuses to migrate 32-bit Office. Removal requires the x64 platform and
`O365ProPlusRetail` and removes all languages of that product only.

Keep the 64-bit enterprise product and include en-us in the configuration.
Setup runs silently and accepts the license terms. Test on a Windows pilot
before deployment.

## Recipe notes

- 1Password uses the latest x64 machine-wide MSI listed in
  [WinGet](https://github.com/microsoft/winget-pkgs/tree/master/manifests/a/AgileBits/1Password).
  This can lag the vendor release. The version comparison processor needs
  `looseversion` in AutoPkg's Python environment. WinGet itself isn't required.
- Chrome's `sevenzip_path` can point to an executable such as `/usr/bin/7zz`.
- Git's parent downloader uses Python's `certifi` CA bundle.
- Node.js follows the latest LTS major. PowerShell tracks the 7.6 LTS MSI line.
- Tailscale installs the client without signing in or joining a tailnet.
- WinSCP requires **Gorilla 2.31.9 or newer** on Windows clients for
  [MSI argument quoting](https://github.com/1dustindavis/gorilla/pull/307).
  It installs the 32-bit MSI in `C:\Program Files (x86)\WinSCP MSI` so
  detection and removal target that installation. Remove any standalone
  EXE installation before deploying the MSI. The recipe stops if it finds
  a machine-wide EXE registration. For an existing MSI in another directory,
  set the check path and `INSTALLDIR` in your override to match.
- Zoom resolves the download URL first and caches each release separately.
- VS Code uses the stable system installer for all users.
- Slack checks the provisioned x64 MSIX package.

## Installer verification

7-Zip, Git, Notepad++ and PowerShell check the SHA-256 of the selected
GitHub release asset. Node.js checks the x64 MSI against the release's
`SHASUMS256.txt`. VS Code uses the SHA-256 from
[Microsoft's update feed](https://update.code.visualstudio.com/api/update/win32-x64/stable/latest).
PuTTY checks the 64-bit MSI against the project's `sha256sums` file.
Tailscale checks the versioned AMD64 MSI against its `.sha256` file.
1Password checks the MSI against the WinGet community manifest.
These imports trust the release metadata served over HTTPS. They stop if the
digest is missing or mismatched and don't verify a publisher certificate.

### Signing certificates

`AuthenticodeVerify` verifies a private copy and compares the signer's
certificate against the SHA-256 fingerprint in the reviewed recipe.
`GorillaImport` checks the resulting file digest again before staging.
The recipes use osslsigncode (tested with 2.16) and pin the
signing certificates for Chrome, Firefox, Slack, SumatraPDF, VLC, WinSCP and Zoom.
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
  Set `msix_architecture` in the import step. The manifest name, architecture
  and version must match before import.
  Check versions default to the package version. Set `gorilla_file_version`
  in the import step to supply a different default for file checks, as in Zoom.
  An explicit numeric `version` on a check takes precedence.
  Use a list of strings for `dependencies` and a string for `description`.
  An optional `icon` must reference
  an existing PNG such as `icons/firefox.png`.
- Use simple portable names with letters, digits, underscores and hyphens.
  The importer sets the catalog, version, installer location and SHA-256.
  Pass `gorilla_version: "%version%"` in the processor step to use the
  upstream version. See the application recipes for examples.
- The MSI recipes use upgrade codes for removal.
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
  from the default 64-bit installation directory. VLC, VS Code, Git, SumatraPDF and Notepad++ also use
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
A different payload at the same version or a downgrade for the same architecture requires review.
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
