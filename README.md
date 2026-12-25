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

## Requirements
- Windows, Python 3.12+ with tkinter, and Pillow (`pip install pillow`).
- [retoc](https://github.com/trumank/retoc) at `%USERPROFILE%\Tools\retoc\retoc.exe`, with `oo2core_9_win64.dll`
  next to it. The app can download retoc for you.
- Marvel Rivals installed (Steam), with mods loaded by a loader that reads `Paks\~mods`.

## Usage
```
pythonw app.pyw
```
1. Pick your mod on the left. 2. Pick the target skin on the right. 3. Click **Créer le mod**.

There is also a CLI: `python mr_core.py --help`.

## Files
| File | Role |
|---|---|
| `app.pyw` | GUI (tkinter) |
| `mr_core.py` | Retarget engine: uasset name rewriting, blueprint patch, retoc pipeline, checks |
| `mr_assets.py` | Hero/skin names (locres) and pictures from the game files, cached in `cache/` |
| `mr_pak.py` | Reader for encrypted legacy `.pak` files (NetEase partial encryption, Oodle) |
| `_b3.py` | Small pure-Python BLAKE3, used by the pak reader |
| `make_logo.py` | Generates the logo in `assets/` |

## Disclaimer
Fan-made tool, not affiliated with NetEase or Marvel. It only creates local mod files. Modding may break
the game's terms of service, so use it at your own risk and in modes where mods are allowed.
