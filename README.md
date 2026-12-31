# SkinShift

Put any **Marvel Rivals** skin mod on the skin of your choice for the same hero, in one click.
*(FR : mets n'importe quel mod de skin Marvel Rivals sur le skin de ton choix, en un clic.)*

![logo](assets/logo_128.png)

Most skin mods replace one specific skin, often a paid one. SkinShift moves the mod's 3D models onto another skin
of the same hero, for example the default skin, and creates a new small mod for it in `~mods`.

## Features
- Lists the skin mods installed in `~mods`, with hero portraits, skin icons and French names read from the game files.
- Shows every skin of the hero, and warns when the game shares a model between several skins.
- Renames the mesh packages (`SK_<hero>_<skin>`), repacks them as IoStore (`.utoc/.ucas` plus the standard `.pak`)
  and checks the result after repacking.
- Removes the materials that a skin's blueprint (`<skin>_ShowBP` / `_ChildBP`) forces per slot. Without this, the
  moved model can show wrong colours, such as a dark face in the hero profile.
- Leaves the original mod installed: it still supplies the materials and textures.
- **Mod explorer** (🔍 Explorer): look inside any mod in `~mods`:
  - 3D models with their textures, which you can rotate, zoom and save as an image;
  - textures and UI images, which you can view full size and export as PNG;
  - Wwise voice and sound banks, which you can play and export as WAV;
  - materials and data files (references, names, `.locres`, `.json`…).
- **My outfits** (👗 Mes tenues, the home tab): your mods as outfits you can wear, grouped by hero.
  - Heroes with two bodies are split by form (Magik / Darkchylde, Dagger / Cloak); searching a form's name finds only its mods.
  - One card per outfit, with a picture: a 3D render of the mod (made in the background, in a separate low-priority
    process, never while the game runs), the screenshots shipped with the mod, or your own pictures (several per
    outfit, with ‹ › arrows; paste a screenshot from the clipboard).
  - **Wear** switches the outfit on with what it needs (the original mod a moved version relies on) and switches off
    the other outfits of the same skin. Add-ons (physics, sweat, colour variants…) are checkboxes explained in plain
    words; add-ons that replace the same files are mutually exclusive.
  - **Recolour** an outfit (palette button): its main colours are found for you, pick new ones with a 3D preview; the result
    is a small add-on mod tied to the outfit, the original is not changed. Only pictures inside the mod are recoloured.
  - Tie an accessory or effect to the outfits of your choice (chain icon, or right-click): it goes on and off with them.
  - Favourites, custom names, accessories (items that work with any outfit) and mods you cannot use are shown apart.
  - **Your skins**: tick the skins you own per hero. A mod made for a skin you don't own is moved onto your base skin
    automatically (installed switched off), and a card warns when two active mods change the same skin.
  - **All files** view: every mod in `~mods` with what it replaces, size, clashes and an on/off switch (renames the
    `.pak` to `.bak_repak`, the same method repak-x uses: nothing is deleted).
  - Warns when the game is running, because it locks the files. **Launch game** starts Marvel Rivals through Steam.
  - **Import**: drop in `.zip` / `.7z` / `.rar` archives (via 7-Zip), folders or `.pak` / `.utoc` / `.ucas` files. Mods
    are installed switched off, already installed ones are skipped, and screenshots shipped in the archive become the
    outfit's pictures.
  - **Packs**: save the mods that are switched on as a named pack and switch back to it in one click.
  - **Tags** (NSFW or your own) shown on cards, with a tag filter and options to hide or blur NSFW pictures.
  - Only one SkinShift window runs at a time; opening it again brings the existing window to the front.
  - **Delete** an outfit or mod (⋯ menu): files go to the Windows Recycle Bin, together with what only it needs (its
    original mod, moved versions relying on it, its add-ons) after a confirmation listing them.

## Download
Get `SkinShift-windows.zip` from the [releases](https://github.com/Flaimeur/skinshift/releases), extract the whole folder and
run `SkinShift.exe`. Python is not needed. Settings and pictures are kept in that folder.

To build it yourself: `pip install pyinstaller pillow numpy`, then `python build_exe.py`.

## Requirements
To run from source:
- Windows, Python 3.12+ with tkinter, and Pillow (`pip install pillow`).
- [retoc](https://github.com/trumank/retoc) at `%USERPROFILE%\Tools\retoc\retoc.exe`, with `oo2core_9_win64.dll`
  next to it. The app can download retoc for you.
- For audio: [vgmstream](https://github.com/vgmstream/vgmstream) `vgmstream-cli.exe` in `%USERPROFILE%\Tools\vgmstream\`.
- NumPy (`pip install numpy`) for the 3D preview.
- Marvel Rivals installed (Steam), with mods loaded by a loader that reads `Paks\~mods`.

## Usage
```
pythonw app.pyw
```
1. Pick your mod on the left. 2. Pick the target skin on the right. 3. Click **Créer le mod**.

There is also a CLI: `python mr_core.py --help`.

**Updating**: SkinShift.exe looks for a newer [release](https://github.com/Flaimeur/skinshift/releases) when it starts and
offers to install it (it asks first; the check can be switched off in ⚙ Réglages). To publish a version, change `VERSION` in
`mr_update.py` and publish a release with the same number as its tag.

On its first start in a new folder, SkinShift looks for an older SkinShift folder and offers to take over
its favourites, pictures and settings (also in ⚙ Réglages). The old folder is only read.

## Files
| File | Role |
|---|---|
| `app.pyw` | GUI (tkinter) |
| `mr_core.py` | Retarget engine: uasset name rewriting, blueprint patch, retoc pipeline, checks |
| `mr_assets.py` | Hero/skin names (locres) and pictures from the game files, cached in `cache/` |
| `mr_pak.py` | Reader for encrypted legacy `.pak` files (NetEase partial encryption, Oodle) |
| `_b3.py` | Small pure-Python BLAKE3, used by the pak reader |
| `mr_manage.py` | My outfits: mod contents (cached in `mods_cache.json`), outfits and add-ons, clashes, switch on/off, moving to an owned skin |
| `mr_migrate.py` | Finds an older SkinShift folder and takes over its favourites, pictures and settings |
| `mr_update.py` | Updates from the GitHub releases: check, download (SHA-256 verified), install |
| `mr_recolor.py` | New colours for an outfit: palette, preview, DXT/BC7 pictures, packing the add-on mod |
| `mr_thumbs.py` | Outfit pictures: 3D renders in a separate process, your own pictures, cached in `cache/thumbs/` |
| `mr_explore.py` | Mod explorer: extraction, texture decoding (inline and streamed mips), mesh geometry, UVs, sections and material colours, software renderer, Wwise banks |
| `make_logo.py` | Generates the logo in `assets/` |

## Disclaimer
Fan-made tool, not affiliated with NetEase or Marvel. It only creates local mod files. Modding may break
the game's terms of service, so use it at your own risk and in modes where mods are allowed.
