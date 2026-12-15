# Gorilla Recipes

Use [AutoPkg](https://github.com/autopkg/autopkg) to download and verify
Windows installers, import them into a [Gorilla](https://github.com/1dustindavis/gorilla)
repository and build catalogs.

**Run AutoPkg on any platform it supports, including macOS and Linux.**
You don't need a Windows runner. This repo doesn't add Windows support to AutoPkg.

## Quick start

This example uses AutoPkg 3.0 and a Unix shell. The VS Code recipe includes
its downloader and needs no extra tools beyond AutoPkg and Gorilla.

1. Download [Gorilla](https://github.com/1dustindavis/gorilla/releases) for
   your runner and verify its checksum. Put `gorilla-admin` on your PATH.
   On Windows, set `GORILLA_ADMIN` in the build override to the full path
   to `gorilla.exe`. MSI removal by upgrade code requires **Gorilla 2.31.3
   or newer** on the builder and clients.
2. Use a private staging directory on a local filesystem that supports hard
   links. **Building replaces the entire `catalogs/` directory.** Back up
   hand-written catalogs and migrate them to `packages-info/` first.

```sh
repo="$HOME/gorilla-staging"
mkdir -p "$repo/packages-info" "$repo/packages" "$repo/manifests"
autopkg repo-add https://github.com/1dustindavis/gorilla-recipes
autopkg audit VSCode-Win64.gorilla
autopkg audit MakeCatalogs.gorilla
```

Review the recipes and shared processors before creating trusted overrides.

```sh
autopkg make-override VSCode-Win64.gorilla
autopkg make-override MakeCatalogs.gorilla

autopkg run -v VSCode-Win64.gorilla -k "GORILLA_REPO=$repo" -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes &&
  autopkg run -v MakeCatalogs.gorilla -k "GORILLA_REPO=$repo" -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes
```

Check `catalogs/alpha.yaml`. To offer VS Code in App Catalog, add
`VSCodeWin64` to `optional_installs` in a test manifest and configure the
client to use `alpha`. Publish the reviewed files with read permissions for
your clients. The recipes don't publish or assign software automatically.

## Available recipes

Use `autopkg repo-add` with the linked repository URL where listed.

| Recipe | Additional recipe repo | Extra tools |
| --- | --- | --- |
| 7-Zip-Win64.gorilla | [hansen-m-recipes][hansen] | — |
| ChromeEnterprise-Win64.gorilla | [hansen-m-recipes][hansen] | 7-Zip, osslsigncode |
| Firefox-Win64.gorilla | [jgstew-recipes][jgstew] | osslsigncode, Python packages below |
| Git-Win64.gorilla | [jgstew-recipes][jgstew] | — |
| NodeJS-Win64.gorilla | — | — |
| NotepadPlusPlus-Win64.gorilla | [hansen-m-recipes][hansen] | — |
| PowerShell-Win64.gorilla | — | — |
| Slack-Win64.gorilla | — | osslsigncode |
| VLC-Win64.gorilla | [hansen-m-recipes][hansen] | osslsigncode |
| VSCode-Win64.gorilla | — | — |
| Zoom-Win64.gorilla | — | osslsigncode |

[hansen]: https://github.com/autopkg/hansen-m-recipes
[jgstew]: https://github.com/autopkg/jgstew-recipes

- [osslsigncode](https://github.com/mtrojnar/osslsigncode) needs a working
  CA bundle. On macOS, use `brew install osslsigncode`. Set `OSSLSIGNCODE`
  or Chrome's `sevenzip_path` in an override for custom tool paths.
- Firefox's Windows downloader inherits a [shared Mozilla recipe](https://github.com/autopkg/jgstew-recipes/blob/main/Mozilla/Firefox-Mac.download.recipe.yaml)
  that prepares BigFix metadata. Install `bigfix-prefetch` and
  `generate-bes-from-template` in AutoPkg's Python environment.
  You don't need a BigFix agent or server.

## Run multiple recipes

Audit and create an override for each recipe, including `MakeCatalogs.gorilla`.
Set `GORILLA_REPO` to the same absolute path in each override.
Put one recipe name per line in `gorilla.txt`, for example

```text
VSCode-Win64.gorilla
NodeJS-Win64.gorilla
```

AutoPkg continues after individual failures. Run the build separately so
it only runs when every import succeeds.

```sh
autopkg run --recipe-list gorilla.txt -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes &&
  autopkg run MakeCatalogs.gorilla -k FAIL_RECIPES_WITHOUT_TRUST_INFO=yes
```

Rerun for updates. Review upstream changes before refreshing trust.
Use `GORILLA_CATALOGS` to change the default `[alpha]` and `GORILLA_PKGINFO`
to customize metadata for future imports. Repeat imports preserve existing
records.

See the [reference](docs/reference.md) for verification, overrides, cleanup,
recovery and tests.
