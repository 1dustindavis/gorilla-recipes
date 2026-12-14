# Gorilla Recipes

Stage Windows software for [Gorilla](https://github.com/1dustindavis/gorilla)
using [AutoPkg](https://github.com/autopkg/autopkg) download recipes.
`GorillaImport` adds an installer and one package-info record per catalog.
Use Gorilla's existing admin tools to build and review the catalogs.

These pilot recipes require an independently approved SHA-256 for each release.
They do not check Authenticode themselves. Verify the Windows installation,
detection and removal behavior in a lab before deployment.

## Setup

Use AutoPkg 3.0 on macOS and a private, local staging copy of a Gorilla
repository managed with `packages-info/`. Use one writer at a time, including
builds and cleanup. The importer checks for Gorilla's lock and interrupted
operations but cannot coordinate concurrent writers. Use a filesystem that
supports hard links. Staged files are private to the runner by default.

Install the [Gorilla admin binary](https://github.com/1dustindavis/gorilla/releases/tag/v2.31.0)
for your architecture, verify the published checksum and make it available as
`gorilla-admin`. To start with an empty test repository:

```sh
repo="$HOME/gorilla-staging"
mkdir -p "$repo/packages-info" "$repo/packages" "$repo/manifests"
autopkg repo-add https://github.com/1dustindavis/gorilla-recipes
```

Add the parent repo for each application you need.

| Recipe | Parent repo | Additional requirements |
| --- | --- | --- |
| Firefox-Win64.gorilla | [autopkg/jgstew-recipes](https://github.com/autopkg/jgstew-recipes) | The inherited BigFix steps require `bigfix-prefetch` and `generate-bes-from-template` in AutoPkg's Python environment. |
| ChromeEnterprise-Win64.gorilla | [autopkg/hansen-m-recipes](https://github.com/autopkg/hansen-m-recipes) | The parent version extractor invokes 7-Zip at `/opt/homebrew/bin/7z` on Apple silicon or `/usr/local/bin/7z` on Intel. Check the actual path before use. |

## Import Firefox

```sh
autopkg repo-add https://github.com/autopkg/jgstew-recipes
autopkg audit Firefox-Win64.gorilla
```

Review the parent recipes and shared processors, then create a local override.

```sh
autopkg make-override Firefox-Win64.gorilla
autopkg verify-trust-info Firefox-Win64.gorilla
```

Set `GORILLA_REPO` in the generated override to the absolute staging path.
For each vendor release, obtain the full installer from the trusted vendor
and verify its signature and expected publisher independently. For example,
on Windows check `signtool verify /pa /v FirefoxSetup.exe` and confirm the
signer is Mozilla Corporation. Stop on failure or unexpected signer changes.
Compute the approved digest of that verified file with
`Get-FileHash -Algorithm SHA256 FirefoxSetup.exe`. Set
`GORILLA_APPROVED_SHA256` in the override to that hex digest. Reusing a
downloader's computed hash without checking authenticity defeats this step.

```sh
autopkg run -v Firefox-Win64.gorilla -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes
```

After successful imports, build once and inspect the generated files.

```sh
gorilla-admin admin build --repo "$repo"
gorilla-admin admin cleanup --repo "$repo"
```

Build replaces the entire `catalogs/` directory. Back up any hand-written
catalogs and migrate them before using this workflow. Cleanup previews
abandoned items, including newly staged apps with no manifest references.
Review the preview before considering `--apply`. No assignment, cleanup or
publication runs automatically.

To offer Firefox in App Catalog, add `FirefoxWin64` to `optional_installs`
in a test manifest and configure the test client to use the `pilot` catalog.
Publish reviewed files with appropriate read permissions for your repository.
For a new version, approve the new digest, rerun the override and rebuild.
After upstream recipe updates, inspect the changes before updating trust info.

## Customize an override

- `GORILLA_CATALOGS` is a list of catalog names, initially `[pilot]`.
  Additional catalogs share the installer. Removing a name does not delete records.
- `GORILLA_PKGINFO` holds [Gorilla item metadata](https://github.com/1dustindavis/gorilla/blob/main/docs/catalogs.md).
  Customize the full dictionary in your override. Specify an item name, display
  name, MSI or EXE installer, and a file or registry check. Check versions
  default to the application version. Use explicit values if installed versions differ.
  Dependencies and descriptions pass through. An optional `icon` must reference
  an existing PNG such as `icons/firefox.png`.
- Use simple portable names with letters, digits, underscores and hyphens.
  The importer sets the catalog, version, installer location and SHA-256.
  Pass `gorilla_version: "%version%"` in the processor step to use the
  upstream version. See the two recipes for examples.
- Gorilla supplies silent MSI flags. Chrome opts into reusing its MSI for
  removal. Firefox uses the full EXE's `/S` install flag. For removal,
  supply your own tested repository script that runs the installed
  [Firefox helper with /S](https://support.mozilla.org/en-US/kb/silently-install-uninstall-firefox-enterprise).
  Set `uninstaller.type` to `ps1` and supply its repository-relative
  `location` and approved `hash`. The default Firefox recipe is install-only.

## Repeated and interrupted imports

Existing records are matched by item, catalog and numeric version, including
equivalent versions like `1.10` and `1.10.0`. Unchanged imports preserve local
edits. Edit existing package-info deliberately and rebuild for metadata-only
changes. Keep future defaults in the override. A different payload at the
same version, a missing referenced installer or a downgrade requires review.

The importer publishes complete files individually, assets first. If interrupted,
inspect the staging copy and rerun with the same inputs to reuse matching
assets and finish missing records. Check the
[admin recovery instructions](https://github.com/1dustindavis/gorilla/blob/main/docs/repo-admin-tools.md)
if a Gorilla operation was interrupted. Repeat a failed build even when the
importer reports no changes.

## Tests

With upstream AutoPkg 3.0 source on `PYTHONPATH` and its Python dependencies installed:

```sh
PYTHONPATH=/path/to/autopkg/Code GORILLA_ADMIN=/path/to/gorilla-admin \
  python3 -m unittest discover -s tests -v
```

Tests use temporary repositories and fixture bytes. The released catalog
build test skips when `GORILLA_ADMIN` is unset. Vendor downloads and Windows
deployment checks are separate manual tests.
