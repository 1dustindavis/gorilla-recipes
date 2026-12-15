# Gorilla Recipes

These [AutoPkg](https://github.com/autopkg/autopkg) recipes and processors
prepare Windows software for [Gorilla](https://github.com/1dustindavis/gorilla).

**You don't need to run AutoPkg on Windows.** You can use any platform
AutoPkg supports, including macOS and Linux. Gorilla installs the
software on Windows. This repository doesn't add Windows support to AutoPkg.
Individual recipes may depend on platform-specific tools or paths listed below.

`GorillaImport` adds an installer and one package-info record per catalog.
Run `MakeCatalogs.gorilla` after importing to rebuild the catalogs.

Both recipes verify the installer with [osslsigncode](https://github.com/mtrojnar/osslsigncode)
and check the vendor's signing certificate. New versions signed with the
same certificate can be imported without approving a new hash each time.

## Setup

The examples use AutoPkg 3.0 and a Unix shell. Use a private, local staging
copy of a Gorilla repository managed with `packages-info/` on a filesystem
that supports hard links. Staged files are private to the runner by default.

Imports, builds and cleanup share Gorilla's repository lock. If another
operation is running, wait for it to finish and retry. For an interrupted
operation, follow the recovery instructions below before clearing a lock.

Install `osslsigncode` (tested with 2.16) with a working CA bundle. On
macOS you can use `brew install osslsigncode`. If AutoPkg has a limited
PATH, set `OSSLSIGNCODE` and `GORILLA_ADMIN` in the relevant overrides to
absolute executable paths.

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

Once you've created all three overrides and set the same `GORILLA_REPO`
in each, save your import recipes in a plain text file named `gorilla.txt`.

```text
Firefox-Win64.gorilla
ChromeEnterprise-Win64.gorilla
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

## Signing certificates

`AuthenticodeVerify` verifies a private copy and compares the signer's
certificate against the SHA-256 fingerprint in the reviewed recipe.
`GorillaImport` checks the resulting file digest again before staging.
The initial pins came from the verified Mozilla Corporation Firefox 162.0
and Google LLC Chrome Enterprise 159.0.8154.59 installers. Verification
uses the runner's osslsigncode trust configuration. Missing tools, an
invalid signature or an unexpected certificate stop the import.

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
  name, MSI or EXE installer, and a file or registry check. Check versions
  default to the application version. Use dotted numeric versions if installed versions differ.
  Use a list of strings for `dependencies` and a string for `description`.
  An optional `icon` must reference
  an existing PNG such as `icons/firefox.png`.
- Use simple portable names with letters, digits, underscores and hyphens.
  The importer sets the catalog, version, installer location and SHA-256.
  Pass `gorilla_version: "%version%"` in the processor step to use the
  upstream version. See the two recipes for examples.
- Gorilla supplies silent MSI flags. Chrome opts into reusing its MSI for
  removal. Firefox uses the full EXE's `/S` install flag. The recipe supplies
  a short PowerShell script that runs the installed
  [Firefox helper with /S](https://support.mozilla.org/en-US/kb/silently-install-uninstall-firefox-enterprise)
  from the default 64-bit installation directory. The importer stages the
  script and records its SHA-256. A site-provided `uninstaller` dictionary
  takes precedence. Supply its type, existing repository path and hash.

## Repeated and interrupted imports

Existing records are matched by item, catalog and numeric version, including
equivalent versions like `1.10` and `1.10.0`. Unchanged imports preserve local
edits. Edit existing package-info deliberately and rebuild for metadata-only
changes. Keep future defaults in the override. A different payload at the
same version or a downgrade requires review. Repeat imports check the recorded
installer and uninstaller hashes and stop if either file is missing or changed.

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
