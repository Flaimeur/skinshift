"""Take over the favourites, pictures and other settings of an older SkinShift folder.

The old folder is only read, never changed.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass

import mr_manage
import mr_thumbs

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAMS = ('app.pyw', 'skinshift.exe')
PERSONAL = ('fav_outfits', 'owned_skins', 'outfit_names', 'mod_labels', 'tags', 'packs', 'links')
SKIP = {'node_modules', '__pycache__', '.git', 'appdata', 'cache', 'work', 'windows', '$recycle.bin', 'steamapps',
        'program files', 'program files (x86)', 'programdata', 'system volume information'}


@dataclass
class Old:
    folder: str
    date: float
    favs: int
    pictures: int
    richness: int

    def describe(self) -> str:
        return (f'{self.folder}\n{self.favs} favori(s), {self.pictures} image(s), utilisé pour la dernière fois le '
                + time.strftime('%d/%m/%Y', time.localtime(self.date)))


def _load(path, default):
    try:
        d = json.load(open(path, encoding='utf-8'))
        return d if isinstance(d, type(default)) else default
    except (OSError, ValueError):
        return default


def _pictures(folder: str) -> list[str]:
    try:
        return [f for f in os.listdir(os.path.join(folder, 'cache', 'thumbs')) if '.user.' in f]
    except OSError:
        return []


def inspect(folder: str) -> Old | None:
    """The folder as an older SkinShift with something worth taking over, or None."""
    folder = os.path.abspath(folder)
    path = os.path.join(folder, 'settings.json')
    if os.path.normcase(folder) == os.path.normcase(HERE) or not os.path.isfile(path):
        return None
    try:
        if not {f.lower() for f in os.listdir(folder)} & set(PROGRAMS):
            return None
    except OSError:
        return None
    s = _load(path, {})
    pics = _pictures(folder)
    rich = sum(len(s[k]) for k in PERSONAL if isinstance(s.get(k), (list, dict))) + len(pics)
    if not rich:
        return None
    return Old(folder, os.path.getmtime(path), len(s.get('fav_outfits') or []), len(pics), rich)


def find_old(roots=None, depth=4, seconds=8.0) -> list[Old]:
    """Older SkinShift folders in the usual places, the last used first."""
    if roots is None:
        home = os.path.expanduser('~')
        roots = [os.path.dirname(HERE), os.path.dirname(os.path.dirname(HERE)), os.path.join(home, 'Tools'),
                 os.path.join(home, 'Downloads'), os.path.join(home, 'Desktop'), os.path.join(home, 'Documents'), home]
        roots += [d + ':\\' for d in 'CDEFGHIJ' if os.path.isdir(d + ':\\')]
    end, seen, found = time.time() + seconds, set(), {}
    level = [(r, 0) for r in roots]
    while level and time.time() < end:                 # breadth first: near folders before deep ones
        folder, d = level.pop(0)
        key = os.path.normcase(os.path.abspath(folder))
        if key in seen:
            continue
        seen.add(key)
        old = inspect(folder)
        if old:
            found[key] = old
            continue
        if d >= depth:
            continue
        try:
            with os.scandir(folder) as it:
                level += [(x.path, d + 1) for x in it if x.is_dir(follow_symlinks=False)
                          and x.name.lower() not in SKIP and not x.name.startswith('.')]
        except OSError:
            pass
    return sorted(found.values(), key=lambda o: -o.date)


def _write(path, data, **kw):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, **kw)
    os.replace(tmp, path)


def take_over(folder: str, settings: dict) -> dict:
    """Copy the old folder's data next to this SkinShift and return the new settings. The current settings are kept
    in settings.avant-reprise-<date>.json. Pictures already here are not replaced."""
    mine = os.path.join(HERE, 'settings.json')
    if os.path.exists(mine):
        shutil.copy2(mine, os.path.join(HERE, time.strftime('settings.avant-reprise-%Y%m%d-%H%M%S.json')))
    old = _load(os.path.join(folder, 'settings.json'), {})
    new = {**settings, **old}
    for k in ('paks', 'retoc'):                        # paths that no longer exist are not worth keeping
        if k in old and not os.path.exists(str(old[k])):
            new.pop(k)
            if k in settings:
                new[k] = settings[k]
    os.makedirs(mr_thumbs.THUMBS, exist_ok=True)
    for f in _pictures(folder):
        dst = os.path.join(mr_thumbs.THUMBS, f)
        if not os.path.exists(dst):
            shutil.copy2(os.path.join(folder, 'cache', 'thumbs', f), dst)
    # what each mod contains (keyed on size and date, so still right): saves reading them all again
    cache = _load(os.path.join(folder, 'mods_cache.json'), {})
    if cache:
        _write(mr_manage.CACHE_FILE, {**cache, **_load(mr_manage.CACHE_FILE, {})})
    seen_file = os.path.join(HERE, 'skin_meshes_seen.json')
    seen = _load(seen_file, {})
    for mesh, skins in _load(os.path.join(folder, 'skin_meshes_seen.json'), {}).items():
        have = seen.setdefault(mesh, [])
        have += [s for s in skins if s not in have]
    _write(seen_file, seen)
    _write(mine, new, indent=2)
    return new
