"""Installed mods overview for SkinShift: what each mod changes, which ones clash, switching them on and off.

A mod is switched off the same way repak-x does it: its .pak is renamed .bak_repak (the game then skips it),
so both tools see the same state. Nothing is ever deleted.
"""
from __future__ import annotations

import json
import os
import shutil
import re
import struct
import subprocess
import time
from dataclasses import dataclass, field

import mr_core as core

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(HERE, 'mods_cache.json')
OFF_EXTS = ('.bak_repak', '.disabled')
GAME_EXE = 'Marvel-Win64-Shipping.exe'
_SKIN_RE = re.compile(r'/Characters/(\d{4})/(\d{7})/')
_AUDIO_RE = re.compile(r'(?i)wwiseaudio/(?:(.+)/)?([^/]+)\.(bnk|wem)$')
LANGS = {'english(us)': 'anglais', 'french(france)': 'français', 'japanese': 'japonais', 'chinese': 'chinois',
         'korean': 'coréen', 'spanish(spain)': 'espagnol', 'german': 'allemand'}


def _ue4_pak(path) -> bool:
    """A pak of version 1-4 (Unreal Engine 4): written for a far older game, its 3D models crash the game now."""
    try:
        with open(path, 'rb') as f:
            f.seek(-44, 2)
            magic, ver = struct.unpack('<II', f.read(8))
        return magic == 0x5A6F12E1 and ver < 5
    except (OSError, struct.error):
        return False


def is_outdated(entries: dict, e) -> bool:
    """The mod, or the original a moved copy was made from, is an Unreal Engine 4 mod."""
    m = main_of(entries, e)
    return e.outdated or bool(m and m.outdated)


def audio_parts(paths) -> list[dict]:
    """What the sound files of a mod replace: [{bank, lang, kind, hero, skin}] (Wwise banks of the game)."""
    out = []
    for p in paths:
        m = _AUDIO_RE.search(p.replace('\\', '/'))
        if not m:
            continue
        folder, bank, ext = m.groups()
        # the language is one of the folders: English(US)/x.bnk, Media/English(US)/23/x.wem…
        lang = next((LANGS[s] for s in (folder or '').lower().split('/') if s in LANGS), '')
        v = re.match(r'(?i)bnk_(vo|sfx|bgm|amb)_?(\d{4})(\d{3})?', bank)
        kind = {'vo': 'voix', 'sfx': 'effets sonores', 'bgm': 'musique', 'amb': 'ambiance'}.get(v.group(1).lower() if v else '', 'sons')
        hero = v.group(2) if v else ''
        skin = v.group(2) + v.group(3) if v and v.group(3) else ''
        out.append(dict(bank=bank, lang=lang, kind=kind, hero=hero, skin=skin, path=p))
    return out


class ModLocked(Exception):
    """A mod file is in use (the game is running)."""


@dataclass
class Entry:
    base: str
    files: dict                      # '.pak' / '.bak_repak' / '.utoc' / '.ucas' -> path
    enabled: bool
    complete: bool
    legacy: bool = False             # classic .pak mod (no .utoc)
    outdated: bool = False           # made for Unreal Engine 4 (pak v1-v4): its models crash today's game
    paths: list = field(default_factory=list)
    mesh_skins: set = field(default_factory=set)   # {(hero, skin)} whose 3D models it replaces
    skins: set = field(default_factory=set)        # {(hero, skin)} it touches in any way
    kind: str = 'autre'              # skin / retouche / son / interface / autre
    error: str = ''
    conflicts: list = field(default_factory=list)  # [(other_base, severity 'model'|'files', count)]
    ids: dict = field(default_factory=dict)        # package id -> path, for every package it ships
    mesh_imports: set = field(default_factory=set) # package ids its 3D models import
    needs: list = field(default_factory=list)      # other mods its 3D models take materials etc. from
    audio: list = field(default_factory=list)      # sound banks it replaces (audio_parts)
    sounds: int = -1                               # sounds inside those banks (-1: not counted)
    hint: str = ''                                 # hero guessed from icon, effect… names when no skin is touched

    @property
    def hero(self) -> str:
        hs = sorted({h for h, _ in (self.mesh_skins or self.skins)} or {a['hero'] for a in self.audio if a['hero']})
        return hs[0] if len(hs) == 1 else '' if hs else self.hint

    @property
    def empty(self) -> bool:
        """Packed with nothing inside: no file in the container, and a .pak that is only a header."""
        pak = next((p for x, p in self.files.items() if x == '.pak' or x in OFF_EXTS), '')
        return (self.complete and not self.legacy and not self.error and not self.paths
                and os.path.exists(pak) and os.path.getsize(pak) < 1024)

    @property
    def size(self) -> int:
        return sum(os.path.getsize(p) for p in self.files.values() if os.path.exists(p))


def game_running() -> bool:
    try:
        out = subprocess.run(['tasklist', '/FI', f'IMAGENAME eq {GAME_EXE}', '/NH'], capture_output=True, text=True, errors='replace',
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=10).stdout
        return GAME_EXE.lower() in out.lower()
    except Exception:
        return False


def _norm(p: str) -> str:
    p = p.replace('\\', '/').replace('../../../', '')
    return re.sub(r'\.(uasset|uexp|ubulk|uptnl)$', '', p)


_HERO_DIR = re.compile(r'/(10\d\d)(?:/|$)')
_HERO_NAME = re.compile(r'(?:^|_)2?(10\d\d)\d{0,3}(?=_|$)')       # img_selecthero_1050001, img_battle_21031020_avatar


def hero_hint(paths) -> str:
    """The hero a mod without any skin file is about (effects, icons…), '' when it is not clear."""
    from collections import Counter
    c = Counter()
    for p in paths:
        name = p.rsplit('/', 1)[-1]
        m = _HERO_DIR.search(p) or _HERO_NAME.search(name)
        if m:
            c[m.group(1)] += 1
    if not c:
        return ''
    hero, n = c.most_common(1)[0]
    return hero if n >= 0.8 * sum(c.values()) and 2 * n >= len(paths) else ''


def toc_paths(utoc: str) -> list[str]:
    """Package paths from a container's own file list, read directly. Some packing tools mark the container as
    encrypted while the list is in clear: retoc stops on those. Raises ValueError when the list cannot be read."""
    with open(utoc, 'rb') as f:
        d = f.read()
    try:
        if d[:16] != b'-==--==--==--==-':
            raise ValueError('pas un .utoc')
        head, chunks, blocks, block_size, methods, method_len, _, index_size = struct.unpack_from('<8I', d, 20)
        seeds, = struct.unpack_from('<I', d, 84)
        plain, = struct.unpack_from('<I', d, 96)
        pos = head + chunks * 22 + (seeds + plain) * 4 + blocks * block_size + methods * method_len
        if d[80] & 4:                                  # signed: two signatures and one hash per block
            n, = struct.unpack_from('<I', d, pos)
            pos += 4 + 2 * n + 20 * blocks
        end = pos + index_size
        if not index_size or end > len(d):
            raise ValueError('pas de liste de fichiers')

        def u32():
            nonlocal pos
            if pos + 4 > end:
                raise ValueError('liste de fichiers illisible')
            pos += 4
            return struct.unpack_from('<I', d, pos - 4)[0]

        def text():
            nonlocal pos
            n = u32()
            n = n - (1 << 32) if n >> 31 else n
            size = -2 * n if n < 0 else n
            if pos + size > end:
                raise ValueError('liste de fichiers illisible')
            raw = d[pos:pos + size]
            pos += size
            return raw.decode('utf-16-le' if n < 0 else 'utf-8').rstrip('\0')

        def table(width):
            n = u32()
            if pos + 4 * width * n > end:
                raise ValueError('liste de fichiers illisible')
            return [tuple(u32() for _ in range(width)) for _ in range(n)]
        mount = text()
        dirs, files = table(4), table(3)
        names = [text() for _ in range(u32())]
        none, out, todo, seen = 0xFFFFFFFF, [], [(0, mount)], set()
        while todo and dirs:
            i, parent = todo.pop()
            while i != none and i not in seen:
                seen.add(i)
                name, child, i_next, file = dirs[i]
                here = parent if name == none else parent + names[name] + '/'
                if child != none:
                    todo.append((child, here))
                while file != none and len(out) <= len(files):
                    fname, file, _ = files[file]
                    out.append(here + names[fname])
                i = i_next
        return [p.replace('../../../', '') for p in out if p.endswith(('.uasset', '.umap'))]
    except (struct.error, IndexError, UnicodeDecodeError) as ex:
        raise ValueError('liste de fichiers illisible') from ex


def find(mods_dir: str) -> dict[str, Entry]:
    """Every mod in ~mods, on or off, complete or not (contents not read yet)."""
    groups: dict[str, dict] = {}
    if not os.path.isdir(mods_dir):
        return {}
    for f in os.listdir(mods_dir):
        b, e = os.path.splitext(f)
        e = e.lower()
        if e in ('.pak', '.utoc', '.ucas') + OFF_EXTS:
            groups.setdefault(b, {})[e] = os.path.join(mods_dir, f)
    out = {}
    for b, fs in groups.items():
        on = '.pak' in fs
        has_pak = on or any(x in fs for x in OFF_EXTS)
        pak = fs.get('.pak') or next((fs[x] for x in OFF_EXTS if x in fs), None)
        if '.utoc' in fs:
            complete = has_pak and '.ucas' in fs
            legacy = False
        else:
            legacy = bool(pak) and os.path.getsize(pak) > 4096
            complete = legacy
        out[b] = Entry(base=b, files=fs, enabled=on, complete=complete, legacy=legacy,
                       outdated=legacy and _ue4_pak(pak))
    return out


class Scanner:
    """Reads what each mod contains, with a cache keyed on file size and date (renaming the .pak keeps it valid)."""

    def __init__(self, retoc, oodle_dll: str):
        self.retoc, self.oodle = retoc, oodle_dll
        try:
            self.cache = json.load(open(CACHE_FILE, encoding='utf-8'))
        except Exception:
            self.cache = {}

    def save(self):
        try:
            json.dump(self.cache, open(CACHE_FILE, 'w', encoding='utf-8'))
        except OSError:
            pass

    def _paths(self, e: Entry) -> list[str]:
        src = e.files.get('.utoc') if not e.legacy else (e.files.get('.pak') or next(e.files[x] for x in OFF_EXTS if x in e.files))
        if not e.legacy:
            try:        # a container encrypted by halves breaks retoc: make it a plain one (same content), game closed
                import mr_pak
                mr_pak.repair_half_encrypted(src, allowed=lambda: not game_running())
            except Exception:
                pass
        st = os.stat(src)
        key = f'{os.path.basename(src) if not e.legacy else e.base}|{st.st_size}|{int(st.st_mtime)}'
        if key in self.cache:
            return self.cache[key]
        if e.legacy:
            import mr_pak
            pk = mr_pak.Pak(src, self.oodle)
            try:
                paths = sorted({_norm(p) for p in pk.entries})
            finally:
                pk.close()
        else:
            try:
                paths = sorted({_norm(p) for p in self.retoc.list_paths(src)})
            except core.RetargetError:
                try:
                    paths = sorted({_norm(p) for p in toc_paths(src)})
                except ValueError:
                    paths = []
                if not paths:
                    raise
        self.cache[key] = paths
        return paths

    def _ids(self, e: Entry):
        """(package id -> path, ids imported by its 3D models) from the container's package store."""
        src = e.files.get('.utoc')
        st = os.stat(src)
        key = f'ids|{os.path.basename(src)}|{st.st_size}|{int(st.st_mtime)}'
        if key not in self.cache:
            ids, imps = {}, set()
            out = self.retoc.run('list', '--path', '--store', src, check=False)
            for line in out.splitlines():
                m = _STORE_RE.match(line)
                if not m:
                    continue
                cid, path, store = m.groups()
                pid = int.from_bytes(bytes.fromhex(cid[:16]), 'little')
                ids[str(pid)] = _norm(path)
                if '/Meshes/' in path:
                    imps |= {int(x) for x in re.findall(r'FPackageId\((\d+)\)', store)}
            self.cache[key] = [ids, sorted(imps)]
        ids, imps = self.cache[key]
        return {int(k): v for k, v in ids.items()}, set(imps)

    def _sound_count(self, e: Entry) -> int:
        """Number of sounds in the banks of a classic .pak sound mod (cached)."""
        if not e.legacy:
            return -1
        src = e.files.get('.pak') or next(e.files[x] for x in OFF_EXTS if x in e.files)
        st = os.stat(src)
        key = f'snd|{e.base}|{st.st_size}|{int(st.st_mtime)}'
        if key not in self.cache:
            import mr_pak, mr_explore
            n = 0
            try:
                pk = mr_pak.Pak(src, self.oodle)
                try:
                    for p in pk.entries:
                        if p.lower().endswith('.bnk'):
                            n += len(mr_explore.bank_sounds(pk.read(p)))
                        elif p.lower().endswith('.wem'):
                            n += 1
                finally:
                    pk.close()
            except Exception:
                n = -1
            self.cache[key] = n
        return self.cache[key]

    def read(self, e: Entry):
        if not e.complete:
            return
        try:
            e.paths = [p for p in self._paths(e) if p.strip('/') != 'patched_files']   # a packing tool's marker
            if not e.legacy:
                e.ids, e.mesh_imports = self._ids(e)
        except Exception as ex:      # unreadable: still listed, just without details
            e.error = str(ex).strip().splitlines()[-1][:160] if str(ex).strip() else type(ex).__name__
            return
        for p in e.paths:
            m = core.Mesh.parse(p + '.uasset') if not p.endswith('.uasset') else core.Mesh.parse(p)
            if m:
                e.mesh_skins.add((m.hero, m.skin))
            s = _SKIN_RE.search('/' + p)
            if s:
                e.skins.add((s.group(1), s.group(2)))
        e.audio = audio_parts(e.paths)
        e.hint = hero_hint(e.paths)
        if e.audio:
            e.sounds = self._sound_count(e)
        low = ' '.join(e.paths).lower()
        if e.mesh_skins:
            e.kind = 'skin'
        elif e.skins:
            e.kind = 'retouche'
        elif 'wwise' in low or '.bnk' in low or '.wem' in low:
            e.kind = 'son'
        elif '/ui/' in low:
            e.kind = 'interface'
        else:
            e.kind = 'autre'


_STORE_RE = re.compile(r'\S.*? ([0-9a-f]{24}) ExportBundleData\s+(\S+) "(.*)"$')
GAME_PATHS: set = set()      # the game's own character packages (normalised paths), set once the game is read


def find_needs(entries: dict[str, Entry]):
    """For each 3D-model mod: the other mods it takes packages from that the game does not have (for example a
    "fix" variant that only ships the 3D model and uses the materials of the main mod). A moved copy needs what its
    original needs. Without the game's list nothing is guessed."""
    for e in entries.values():
        e.needs = []
    if not GAME_PATHS:
        return
    owners: dict[int, list[Entry]] = {}
    for e in entries.values():
        if e.complete and not main_of(entries, e):
            for pid in e.ids:
                owners.setdefault(pid, []).append(e)
    for e in entries.values():
        if not (e.complete and e.mesh_skins):
            continue
        src = main_of(entries, e) or e
        missing = {}
        for pid in src.mesh_imports - set(src.ids):
            cands = [o for o in owners.get(pid, []) if o is not src and o.ids[pid] + '.uasset' not in GAME_PATHS]
            if cands:
                missing[pid] = cands
        picked = []
        while missing:                      # fewest mods covering every missing package, the active ones first
            score = {}
            for cands in missing.values():
                for o in cands:
                    score[o.base] = score.get(o.base, 0) + 1
            best = max(score, key=lambda b: (score[b], entries[b].enabled,
                                             len(_tokens(b) & _tokens(src.base)), -len(b)))
            picked.append(best)
            missing = {k: v for k, v in missing.items() if best not in {o.base for o in v}}
        e.needs = picked


def find_conflicts(entries: dict[str, Entry]):
    """Two active mods shipping the same file: the game shows only one of them."""
    find_needs(entries)
    for e in entries.values():
        e.conflicts = []
    owners: dict[str, list[str]] = {}
    for e in entries.values():
        if e.enabled and e.complete:
            for p in e.paths:
                owners.setdefault(p, []).append(e.base)
    shared: dict[tuple, list[str]] = {}
    for p, bs in owners.items():
        if len(bs) > 1:
            for a in bs:
                for b in bs:
                    if a != b:
                        shared.setdefault((a, b), []).append(p)
    for (a, b), ps in shared.items():
        model = any(core.Mesh.parse(p + '.uasset') for p in ps)
        entries[a].conflicts.append((b, 'model' if model else 'files', len(ps)))
    for e in entries.values():
        e.conflicts.sort(key=lambda c: (c[1] != 'model', c[0].lower()))


def sync_state(e: Entry):
    """Read the mod's real state from the disk (it may have changed behind our back)."""
    base = next(iter(e.files.values()), None)
    if not base:
        return
    stem = os.path.join(os.path.dirname(base), e.base)
    on = os.path.exists(stem + '.pak')
    off = next((stem + x for x in OFF_EXTS if os.path.exists(stem + x)), None)
    if on and not off:
        for x in OFF_EXTS:
            e.files.pop(x, None)
        e.files['.pak'] = stem + '.pak'; e.enabled = True
    elif off and not on:
        e.files.pop('.pak', None)
        e.files[os.path.splitext(off)[1].lower()] = off; e.enabled = False


def set_enabled(e: Entry, on: bool):
    """Switch a mod on (.bak_repak -> .pak) or off (.pak -> .bak_repak)."""
    sync_state(e)
    if e.enabled == on:
        return
    if on:
        src = next((e.files[x] for x in OFF_EXTS if x in e.files), None)
        if not src:
            raise core.RetargetError('Fichier .pak introuvable pour ce mod.')
        dst = os.path.splitext(src)[0] + '.pak'
    else:
        src = e.files['.pak']
        dst = os.path.splitext(src)[0] + '.bak_repak'
    if os.path.exists(dst):
        raise core.RetargetError(f'{os.path.basename(dst)} existe déjà dans ~mods : renomme ou retire-le d\'abord.')
    try:
        os.replace(src, dst)
    except PermissionError as ex:
        raise ModLocked(str(ex)) from ex
    for x in ('.pak',) + OFF_EXTS:
        e.files.pop(x, None)
    e.files[os.path.splitext(dst)[1].lower()] = dst
    e.enabled = on


def rivals(entries: dict[str, Entry], e: Entry) -> list[Entry]:
    """Other mods (on or off) that replace one of the same 3D models: only one of them can be used at a time."""
    mesh = {p for p in e.paths if core.Mesh.parse(p + '.uasset')}
    if not mesh:
        return []
    return [o for o in entries.values() if o is not e and o.complete and mesh & set(o.paths)]


_GENERIC = {'a', 'as', 'p', 'z', 'jubilee', 'mod', 'addon', 'add', 'on', 'the'}


def _tokens(base: str) -> set[str]:
    return {w for w in re.split(r'[^a-z0-9]+', base.lower()) if w and not w.isdigit() and w not in _GENERIC}


def main_of(entries: dict[str, Entry], e: Entry) -> Entry | None:
    """For a mod SkinShift moved to another skin (X_to_<skin>_..._P), the original X it relies on."""
    m = re.match(r'(.+)_to_\d{7}(_\d+_P)$', e.base)
    if not m:
        return None
    return entries.get(m.group(1) + m.group(2)) or entries.get(m.group(1))   # originals named "X_P" (no number)


def addon_mains(entries: dict[str, Entry], a: Entry) -> list[Entry]:
    """The main mod(s) an add-on without its own 3D model belongs to (by name, among mods of the same skin)."""
    if a.mesh_skins or not a.skins or len({h for h, _ in a.skins}) > 1:   # multi-hero mods stand alone
        return []
    best, out = 0, []
    for m in entries.values():
        if m is a or not m.mesh_skins or main_of(entries, m) or not (m.mesh_skins & a.skins):
            continue
        prefix = len(os.path.commonprefix([a.base.lower(), m.base.lower()]))
        score = 100 * len(_tokens(a.base) & _tokens(m.base)) + prefix
        if score > best:
            best, out = score, [m]
        elif score == best:
            out.append(m)
    if best >= 12:
        return out
    # short names (A_ElsaCammySweat / A_ElsaCammyVA): too little in common for the score, but the same stem
    stem = addon_stem(a.base)
    if not stem or len(stem) < 6:
        return []
    glued = a.base[len(stem):len(stem) + 1] != '_'
    return [m for m in entries.values()
            if m.mesh_skins and m.mesh_skins & a.skins and not main_of(entries, m)
            and m.base.lower().startswith(stem.lower()) and (m.base[len(stem):len(stem) + 1] != '_') == glued]


_ADDON_RE = re.compile(r'(?i:add[-_ ]?ons?(?![a-z])|addons|p?sweat|jiggle|heavybush|smallareola|blacklip|skinfix|opaque)'
                       r'|Fade(?=_)')


def addon_stem(base: str) -> str | None:
    """What comes before the add-on word in a file name (A_Hela_XSweat_999_P -> A_Hela_X), None: not an add-on."""
    m = _ADDON_RE.search(base)
    return base[:m.start()].rstrip('_- ') if m else None


def missing_main(entries: dict[str, Entry], a: Entry) -> str | None:
    """None: not an add-on, or its main mod is there. Otherwise the start of the missing mod's file name
    ('' when the add-on's name does not tell)."""
    if a.mesh_skins:
        return None
    stem = addon_stem(a.base)
    if stem is None or addon_mains(entries, a):
        return None
    if len(stem) < 6:
        return ''
    heroes = {h for h, _ in a.skins}
    for m in entries.values():                # main mod on another skin, or made of textures only
        if (m is not a and m.complete and m.base.lower().startswith(stem.lower()) and addon_stem(m.base) is None
                and heroes & {h for h, _ in m.mesh_skins | m.skins}):
            return None
    return stem


def use_only(entries: dict[str, Entry], e: Entry) -> list[str]:
    """Switch e on (with the original it relies on) and every rival outfit off, with its original and add-ons.
    Returns the names switched off."""
    dep = main_of(entries, e)
    need = [entries[b] for b in e.needs if b in entries]
    keep = {e.base} | ({dep.base} if dep else set()) | {n.base for n in need}
    gone = {o.base: o for x in (e, dep) if x for o in rivals(entries, x) if o.base not in keep}
    for o in list(gone.values()):                      # a rival moved outfit also takes its original with it
        d = main_of(entries, o)
        if d and d.base not in keep:
            gone[d.base] = d
    for a in entries.values():                         # add-ons of the mains being switched off
        if a.enabled and a.base not in keep and not a.mesh_skins:
            ms = {m.base for m in addon_mains(entries, a)}
            if ms and ms & set(gone) and not ms & keep:
                gone[a.base] = a
    # colour tweaks of another outfit that overwrite this outfit's own files (textures…): they would mix in
    mine = {p for b in keep for p in entries[b].paths}
    hero = e.hero
    for a in entries.values():
        if (a.enabled and a.complete and not a.mesh_skins and a.base not in keep and a.base not in gone
                and {h for h, _ in a.skins} == {hero} and mine & set(a.paths)
                and not {m.base for m in addon_mains(entries, a)} & keep):
            gone[a.base] = a
    # custom colours of the skin this outfit goes on: "Porter" means this outfit only
    if e.mesh_skins:
        for skin in {s for _, s in e.mesh_skins}:
            for r in _recolors_on(entries, skin):
                if r.base not in keep:
                    gone.setdefault(r.base, r)
    # an original that an outfit staying on (on another skin) relies on, for its model or its materials, stays on
    changed = True
    while changed:
        changed = False
        for x in entries.values():
            if not (x.enabled or x.base in keep) or x.base in gone:
                continue
            m = main_of(entries, x)
            for b in ([m.base] if m else []) + list(x.needs):
                if b in gone:
                    del gone[b]
                    changed = True
    off = []
    for o in gone.values():
        if o.enabled:
            set_enabled(o, False)
            off.append(o.base)
    for n in need:
        set_enabled(n, True)
    if dep:
        set_enabled(dep, True)
    set_enabled(e, True)
    return off


# ----------------------------------------------------------------------------------------- outfits view
OPTION_WORDS = [  # (word in the file name, plain explanation)
    ('jiggle', 'Physique : le corps bouge de façon plus souple'),
    ('sweat', 'Effet sueur : peau brillante'),
    ('heavybush', 'Variante de la texture du corps (HeavyBush)'),
    ('smallareola', 'Variante de la texture du corps (SmallAreola)'),
    ('blacklip', 'Lèvres noires'),
    ('lightbrown', 'Couleurs châtain clair'),
    ('shiny', 'Couleurs « shiny » (variante de couleur)'),
    ('skinfix', 'Correctif de la peau'),
    ('barefoot', 'Pieds nus'),
    ('physics', 'Physique'),
    ('hair', 'Cheveux'), ('eyes', 'Yeux'), ('makeup', 'Maquillage'), ('nails', 'Ongles'), ('outfit', 'Couleurs de la tenue'),
]


def explain(base: str) -> str:
    low = base.lower().replace(' ', '')
    for w, t in OPTION_WORDS:
        if w in low:
            return t
    return ''


@dataclass
class Outfit:
    key: str                       # base of the mod that is worn ('' + skin for the game's own look)
    hero: str
    skin: str                      # skin it shows on
    wear: Entry | None             # None: the skin as the game made it (plus colour tweaks)
    main: Entry | None = None      # original mod the moved version relies on
    options: list = field(default_factory=list)   # add-ons of this outfit
    colors: list = field(default_factory=list)    # texture-only mods that may recolour it (untested)
    linked: list = field(default_factory=list)    # mods the player tied to this outfit by hand
    recolor: bool = False          # wear is a texture-only mod made for this very skin (custom colours)
    locked: bool = False           # made for a skin the player does not own: it never shows in game as is

    @property
    def files(self) -> list[Entry]:
        return [x for x in (self.wear, self.main) if x]

    @property
    def picture_base(self) -> str | None:
        src = self.main or self.wear
        return src.base if src else None


def base_skin(hero: str) -> str:
    return hero + '001'


def owns(owned: dict | None, hero: str, skin: str) -> bool:
    if owned is None or hero not in owned:      # not told yet: don't guess
        return True
    return skin == base_skin(hero) or skin in owned[hero]


def outfits(entries: dict[str, Entry], owned: dict | None = None, links: dict | None = None):
    """(outfits by hero, extras by hero, unusable, orphans): the mods arranged the way a player thinks about them.
    owned: hero -> skins the player has (the base skin always counts); None = don't check.
    unusable: colours of a skin the player said they do not have, with no outfit to put them on.
    orphans: [(add-on, start of the missing main mod's name or '')].
    Mods that fit nowhere else are extras of their hero (effects, icons…), or under '' without a clear hero.
    links: mod -> keys of the outfits the player tied it to; it shows with them only."""
    es = [e for e in entries.values() if e.complete]
    moved = {main_of(entries, e).base for e in es if main_of(entries, e)}
    outs: dict[str, list[Outfit]] = {}
    family = set()
    for e in es:
        if not e.mesh_skins or len({h for h, _ in e.mesh_skins}) != 1:
            continue
        # an original with a moved copy hides behind it, unless the player said they have its own skin
        if e.base in moved and not any(h in (owned or {}) and owns(owned, h, sk) for h, sk in e.mesh_skins):
            continue
        # one mod may replace a skin and its colour variants: it shows on the one the player has
        hero, skin = sorted(e.mesh_skins, key=lambda x: (not owns(owned, *x), x))[0]
        o = Outfit(key=e.base, hero=hero, skin=skin, wear=e, main=main_of(entries, e))
        o.locked = not owns(owned, hero, skin)
        mains = {x.base for x in o.files}
        family |= mains
        outs.setdefault(hero, []).append(o)
    used = set(family)
    all_outs = [o for lst in outs.values() for o in lst]
    for a in es:
        if a.mesh_skins:
            continue
        ms = {m.base for m in addon_mains(entries, a)}
        for o in all_outs:
            if ms & {x.base for x in o.files}:
                o.options.append(a)
                used.add(a.base)
    # skins that receive an outfit: the game's own look stays wearable, with its colour tweaks
    extras: dict[str, list[Entry]] = {}
    unusable, orphans = [], []
    for hero, lst in list(outs.items()):
        for skin in sorted({o.skin for o in lst}):
            lst.insert(0, Outfit(key='vanilla:' + skin, hero=hero, skin=skin, wear=None))
    for a in es:
        if a.base in used or a.mesh_skins:
            continue
        heroes = {h for h, _ in a.skins}
        if len(heroes) != 1:
            continue                      # sounds, UI, multi-hero: listed in "all files"
        hero = next(iter(heroes))
        if any('/Slots/' in p or '/UI/' in p for p in a.paths):
            extras.setdefault(hero, []).append(a)          # accessories (plush, pendant…), icons
            continue
        lost = missing_main(entries, a)
        if lost is not None:
            orphans.append((a, lost))
            continue
        skin = main_skin(a)
        placed = False
        if owns(owned, hero, skin) and not any(o.wear is None and o.skin == skin for o in outs.get(hero, [])):
            # it shows in game as it is, even without any 3D mod on that skin
            outs.setdefault(hero, []).append(Outfit(key='vanilla:' + skin, hero=hero, skin=skin, wear=None))
        for o in outs.get(hero, []):
            src = o.main or o.wear            # the skin whose textures this outfit really uses
            if (o.wear is None and o.skin == skin) or (src is not None and skin in {s for _, s in src.mesh_skins}):
                o.colors.append(a); placed = True
        if not placed:
            unusable.append(a)
    # a recolour made for a skin shown here is an outfit of its own (e.g. a custom skin): own card
    for hero, lst in outs.items():
        for v in [o for o in lst if o.wear is None]:
            for a in list(v.colors):
                if main_skin(a) == v.skin:
                    lst.insert(lst.index(v) + 1, Outfit(key=a.base, hero=hero, skin=v.skin, wear=a, recolor=True))
                    for o in lst:             # an outfit moved to another skin keeps it as a possible colour
                        if a in o.colors and o.skin == v.skin:
                            o.colors.remove(a)
    shown = {x.base for lst in outs.values() for o in lst for x in o.files + o.options + o.colors}
    shown |= {a.base for lst in extras.values() for a in lst} | {a.base for a in unusable} | {a.base for a, _ in orphans}
    for e in entries.values():
        if e.base not in shown and not e.audio and e.base not in moved:         # sounds have their own page
            extras.setdefault(e.hero, []).append(e)
    by_key = {o.key: o for lst in outs.values() for o in lst}
    for base, keys in (links or {}).items():
        a = entries.get(base)
        to = [by_key[k] for k in keys if k in by_key and k != base]
        if a is None or not a.complete or a.mesh_skins or not to:
            continue                      # its outfits are gone: it is back at its usual place
        for lst in [o.options for o in by_key.values()] + [o.colors for o in by_key.values()] + [unusable] + list(extras.values()):
            lst[:] = [x for x in lst if x is not a]
        orphans[:] = [x for x in orphans if x[0] is not a]
        for o in to:
            o.linked.append(a)
    return outs, {h: lst for h, lst in extras.items() if lst}, unusable, orphans


def worn_links(entries: dict[str, Entry], outs: dict[str, list[Outfit]]) -> dict[str, list[str]]:
    """Worn outfits that have mods tied to them -> those switched on. To be read before outfits change."""
    return {o.key: [a.base for a in o.linked if a.enabled]
            for lst in outs.values() for o in lst if o.linked and worn(entries, o)}


def follow_links(entries: dict[str, Entry], outs: dict[str, list[Outfit]], before: dict, wanted: dict) -> list[str]:
    """Mods tied to an outfit go off and on with it. before: worn_links() from before the change.
    wanted: outfit not worn -> its tied mods that come back with it (kept up to date here).
    Returns the names switched on or off."""
    tied = [o for lst in outs.values() for o in lst if o.linked]
    now = {o.key for o in tied if worn(entries, o)}
    done = []
    for key, bases in before.items():
        if key not in now:
            wanted[key] = bases
    for o in tied:
        for a in o.linked:
            if a.enabled and not any(a in x.linked and x.key in now for x in tied):
                if o.key not in before and a.base not in wanted.setdefault(o.key, []):
                    wanted[o.key].append(a.base)          # on without its outfit: it waits for it
    for o in tied:
        if o.key in now and o.key not in before:
            for base in wanted.pop(o.key, []):
                a = next((x for x in o.linked if x.base == base), None)
                if a is None or a.enabled:
                    continue
                for b in option_clashes(entries, a, [x for x in entries.values() if x.enabled and not x.mesh_skins]):
                    set_enabled(b, False)
                    done.append(b.base)
                set_enabled(a, True)
                done.append(a.base)
    for a in {id(x): x for o in tied for x in o.linked}.values():
        if a.enabled and not any(a in x.linked and x.key in now for x in tied):
            set_enabled(a, False)
            done.append(a.base)
    for key in [k for k, v in wanted.items() if not v]:
        del wanted[key]
    return done


# heroes with two bodies: the game numbers them hero + 0 / 1 (Meshes/10290/SK_10290_1029001 is Magik)
FORMS = {'1029': ('Magik', 'Darkchylde'), '1025': ('Dagger', 'Cloak')}
_FORM_WORDS = {'1029': (r'magik', r'dark_?ch[iy]ld'), '1025': (r'dagger', r'cloak')}


def form_of(o: Outfit) -> int | None:
    """0 or 1: the only form of a two-bodied hero this outfit changes. None: both, or not known."""
    if o.hero not in FORMS or o.wear is None:
        return None
    paths = [p for f in o.files for p in f.paths]
    num = re.compile(rf'(?<!\d){o.hero}([01])(?!\d)')
    for some in ([p for p in paths if '/Meshes/' in p], paths):        # its models tell best, then its textures
        found = {int(x) for p in some for x in num.findall(p)}
        if found:
            return found.pop() if len(found) == 1 else None
    first, second = (bool(re.search(w, o.key, re.I)) for w in _FORM_WORDS[o.hero])
    return 1 if second else 0 if first else None


def main_skin(e: Entry) -> str:
    """The skin most of a mod's files belong to."""
    from collections import Counter
    c = Counter(m.group(2) for p in e.paths for m in [_SKIN_RE.search('/' + p)] if m)
    return c.most_common(1)[0][0] if c else ''


def _mesh_outfit_on(entries, skin) -> bool:
    return any(e.enabled and e.complete and skin in {s for _, s in e.mesh_skins} for e in entries.values())


def _recolors_on(entries, skin) -> list[Entry]:
    return [e for e in entries.values() if e.enabled and e.complete and not e.mesh_skins
            and not any('/Slots/' in p or '/UI/' in p for p in e.paths) and main_skin(e) == skin]


def worn(entries: dict[str, Entry], o: Outfit) -> bool:
    if o.wear is None:
        return not _mesh_outfit_on(entries, o.skin) and not [r for r in _recolors_on(entries, o.skin) if r not in o.linked]
    if o.recolor:            # still on next to another outfit (Activer en plus): it is worn too
        return o.wear.enabled and (o.main is None or o.main.enabled)
    return (o.wear.enabled and (o.main is None or o.main.enabled)
            and all(entries[b].enabled for b in o.wear.needs if b in entries))


def wear_also(entries: dict[str, Entry], o: Outfit) -> list[str]:
    """Switch this outfit on as well, keeping whatever is on (the user's choice, even if they clash).
    Returns the names switched on."""
    on = []
    for x in [entries[b] for b in o.wear.needs if b in entries] + [o.main, o.wear]:
        if x is not None and not x.enabled:
            set_enabled(x, True)
            on.append(x.base)
    return on


def _copies_off(entries: dict[str, Entry], e: Entry) -> list[str]:
    """Switch off the moved copies of e: without their original they would miss their materials."""
    off = [x for x in entries.values() if x.enabled and main_of(entries, x) is e]
    for x in off:
        set_enabled(x, False)
    return [x.base for x in off]


def take_off(entries: dict[str, Entry], o: Outfit) -> list[str]:
    """Switch this outfit off. Its original goes off too, unless another mod that stays on relies on it."""
    off = _copies_off(entries, o.wear)
    if o.wear.enabled:
        set_enabled(o.wear, False)
        off.append(o.wear.base)
    m = o.main
    if m is not None and m.enabled:
        used = any(x.enabled and x is not m and (main_of(entries, x) is m or m.base in x.needs)
                   for x in entries.values())
        if not used:
            set_enabled(m, False)
            off.append(m.base)
    return off


def pack_on(entries: dict[str, Entry], names) -> dict:
    """Switch a mod pack on next to the usual mods. Only the usual mods that replace the same game files are
    paused. Returns what pack_off needs to put things back exactly as they were."""
    mine = [entries[b] for b in names if b in entries and entries[b].complete]
    mine_set = {e.base for e in mine}
    files = {p for e in mine for p in e.paths}
    was_on = sorted(e.base for e in mine if e.enabled)
    paused = sorted(e.base for e in entries.values()
                    if e.enabled and e.complete and e.base not in mine_set and files.intersection(e.paths))
    for b in paused:
        set_enabled(entries[b], False)
    extra = []
    for e in mine:
        for b in e.needs:
            if b in entries and not entries[b].enabled:
                set_enabled(entries[b], True)
                extra.append(b)
        if not e.enabled:
            set_enabled(e, True)
    return {'paused': paused, 'was_on': was_on, 'extra': extra}


def pack_off(entries: dict[str, Entry], names, state: dict | None) -> list[str]:
    """Switch a pack off and give back the usual mods it paused. Returns those mods."""
    state = state or {}
    keep = set(state.get('was_on', []))
    for b in list(names) + state.get('extra', []):
        if b in entries and entries[b].enabled and b not in keep:
            set_enabled(entries[b], False)
    back = []
    for b in state.get('paused', []):
        if b in entries and not entries[b].enabled:
            set_enabled(entries[b], True)
            back.append(b)
    return back


def wear(entries: dict[str, Entry], o: Outfit) -> list[str]:
    if o.wear is not None and not o.recolor:
        return use_only(entries, o.wear)
    off = []                                   # the game's own look: switch off every outfit on this skin
    for e in list(entries.values()):
        if e.enabled and e.complete and o.skin in {s for _, s in e.mesh_skins}:
            for x in [e] + [a for a in entries.values() if a.enabled and not a.mesh_skins
                            and {m.base for m in addon_mains(entries, a)} & {e.base}]:
                if x.enabled:
                    set_enabled(x, False)
                    off.append(x.base)
            off += _copies_off(entries, e)
            d = main_of(entries, e)
            if d and d.enabled:
                set_enabled(d, False)
                off.append(d.base)
    for r in _recolors_on(entries, o.skin):           # other custom colours of this skin
        if r is not o.wear:
            set_enabled(r, False)
            off.append(r.base)
    if o.recolor:
        set_enabled(o.wear, True)
    return off


def sound_rivals(entries: dict[str, Entry], e: Entry) -> list[Entry]:
    """Other sound mods replacing one of the same banks: the game plays only one of them."""
    mine = {(a['bank'].lower(), a['lang']) for a in e.audio}
    return [o for o in entries.values() if o is not e and o.complete
            and mine & {(a['bank'].lower(), a['lang']) for a in o.audio}]


def option_clashes(entries: dict[str, Entry], a: Entry, pool: list[Entry]) -> list[Entry]:
    """Other options of the same outfit that replace one of the same files."""
    ps = set(a.paths)
    return [b for b in pool if b is not a and ps & set(b.paths)]


# ----------------------------------------------------------------------------------------- moving to an owned skin
def mod_info(retoc, e: Entry) -> core.ModInfo:
    """The retarget engine's view of a mod, whether it is switched on or off."""
    if e.legacy:
        import mr_pak
        src = e.files.get('.pak') or next(e.files[x] for x in OFF_EXTS if x in e.files)
        oodle = os.path.join(os.path.dirname(retoc.exe), 'oo2core_9_win64.dll')
        pk = mr_pak.Pak(src, oodle)
        try:
            paths = sorted({p.replace('\\', '/').lstrip('/') for p in pk.entries if p.endswith('.uasset')})
        finally:
            pk.close()
        meshes = [m for m in (core.Mesh.parse(p) for p in paths) if m]
        skins = {(m.hero, m.skin) for m in meshes}
        if len(skins) != 1:
            raise core.RetargetError('ce mod ne remplace pas un seul skin')
        hero, skin = next(iter(skins))
        return core.ModInfo(utoc=src, base=e.base, files={'pak': src}, meshes=meshes,
                            other_paths=[p for p in paths if not core.Mesh.parse(p)], hero=hero, skin=skin,
                            legacy_pak=src, oodle=oodle)
    files = {'utoc': e.files['.utoc'], 'ucas': e.files['.ucas'],
             'pak': e.files.get('.pak') or e.files.get('.bak_repak') or e.files.get('.disabled')}
    paths = retoc.list_paths(files['utoc'])
    meshes = [m for m in (core.Mesh.parse(p) for p in paths) if m]
    skins = {(m.hero, m.skin) for m in meshes}
    if len(skins) != 1:
        raise core.RetargetError('ce mod ne remplace pas un seul skin')
    hero, skin = next(iter(skins))
    return core.ModInfo(utoc=files['utoc'], base=e.base, files=files, meshes=meshes,
                        other_paths=[p for p in paths if not core.Mesh.parse(p)], hero=hero, skin=skin)


def move_to_owned(retoc, paks: str, game, e: Entry, targets: list[str], log=print, entries=None) -> str:
    """Make a copy of mod e on the first owned skin it maps onto completely; install it switched OFF.
    entries: every mod, so the ones e takes materials from are read too. Returns the new mod's base name."""
    mod = mod_info(retoc, e)
    for b in (e.needs if entries else []):
        x = entries.get(b)
        if x and x.complete and not x.legacy:
            mod.extra.append({'utoc': x.files['.utoc'], 'ucas': x.files['.ucas'],
                              'pak': x.files.get('.pak') or next(x.files[k] for k in OFF_EXTS if k in x.files)})
    best = None
    for t in targets:
        pairs, problems = core.plan_mapping(mod, game, t)
        if pairs and not problems:
            best = (t, pairs)
            break
        if pairs and best is None:
            best = (t, pairs)
    if best is None:
        raise core.RetargetError('aucun de tes skins n\'a les mêmes pièces que ce mod')
    target, pairs = best
    if len(pairs) < len(mod.meshes):
        left = sorted({m.name for m in mod.meshes} - {s.name for s, _ in pairs})
        log(f'  ATTENTION : pièces sans équivalent sur le skin {target}, non déplacées : {", ".join(left)}')
    r = core.run(retoc, paks, mod, pairs, install=False, log=log)
    mods = os.path.join(paks, '~mods')
    name = core.output_name(mod, target)
    for f in r.files:
        ext = os.path.splitext(f)[1]
        shutil.copy2(f, os.path.join(mods, name + ('.bak_repak' if ext == '.pak' else ext)))
    return name


def game_skin_base(skin: str) -> str:
    """Name of the mod holding a game skin's own 3D model, made to wear that skin on an owned one."""
    return f'SkinShift_Skin_{skin}_9999999_P'


def wear_game_skin(retoc, paks: str, game, hero: str, skin: str, targets: list[str], log=print,
                   mods: str | None = None) -> str:
    """Wear a game skin the player does not own on one they own: its 3D model, taken from the game files,
    becomes a mod (kept switched off: SKIN_<skin>) and a copy of it goes onto the first owned skin it maps onto
    (installed switched off, like any move). Recolours made for that skin then apply to the copy.
    Returns the copy's base name."""
    mods = mods or os.path.join(paks, '~mods')
    meshes = game.skin_meshes(hero, skin)
    if not meshes:
        raise core.RetargetError(f'le skin {skin} n\'a pas de modèle 3D à lui dans le jeu (il reprend celui d\'un autre)')
    base = game_skin_base(skin)
    stamp = time.strftime('%Y%m%d_%H%M%S')
    work = os.path.join(core._work_root(paks), 'skin_' + stamp)
    try:
        log(f'Modèle 3D du skin {skin} : {len(meshes)} pièce(s) prise(s) dans le jeu…')
        inp = os.path.join(work, 'in'); core._hardlink_game(paks, inp, lambda *a: None)
        leg = os.path.join(work, 'legacy')
        retoc.run('to-legacy', '--no-shaders', '--version', core.UE_VERSION,
                  *sum((['--filter', m.path] for m in meshes), []), inp, leg)
        missing = [m.name for m in meshes if not os.path.exists(os.path.join(leg, m.path))]
        if missing:
            raise core.RetargetError('pièces non extraites du jeu : ' + ', '.join(missing))
        pack = os.path.join(work, 'pack'); os.makedirs(pack)
        utoc = os.path.join(pack, base + '.utoc')
        retoc.run('to-zen', '--version', core.UE_VERSION, leg, utoc)
        shutil.copyfile(core.STANDARD_PAK, os.path.join(pack, base + '.pak'))
        mod = core.scan_mod(retoc, utoc)
        best = None
        for t in targets:
            if t == skin:
                continue
            pairs, problems = core.plan_mapping(mod, game, t)
            if pairs and not problems:
                best = (t, pairs)
                break
            if pairs and best is None:
                best = (t, pairs)
        if best is None:
            raise core.RetargetError('aucun de tes skins n\'a les mêmes pièces que ce skin')
        target, pairs = best
        if len(pairs) < len(mod.meshes):
            left = sorted({m.name for m in mod.meshes} - {s.name for s, _ in pairs})
            log(f'  ATTENTION : pièces sans équivalent sur le skin {target}, non déplacées : {", ".join(left)}')
        r = core.run(retoc, paks, mod, pairs, install=False, log=log, out_root=os.path.join(work, 'out'))
        os.makedirs(mods, exist_ok=True)
        for ext in ('.utoc', '.ucas', '.pak'):       # the skin's own model: kept off, the copy relies on its name only
            shutil.copy2(os.path.join(pack, base + ext), os.path.join(mods, base + ('.bak_repak' if ext == '.pak' else ext)))
        name = core.output_name(mod, target)
        for f in r.files:
            ext = os.path.splitext(f)[1]
            shutil.copy2(f, os.path.join(mods, name + ('.bak_repak' if ext == '.pak' else ext)))
        return name
    finally:
        if not os.environ.get('MR_KEEP_WORK'):
            shutil.rmtree(work, ignore_errors=True)


# ----------------------------------------------------------------------------------------- importing mods
ARCHIVES = ('.zip', '.7z', '.rar')
IMAGES = ('.png', '.jpg', '.jpeg', '.webp')
SEVEN_ZIP = [r'C:\Program Files\7-Zip\7z.exe', r'C:\Program Files (x86)\7-Zip\7z.exe']


def _extract(archive: str, dest: str):
    import zipfile
    os.makedirs(dest, exist_ok=True)
    exe = next((p for p in SEVEN_ZIP if os.path.exists(p)), None) or shutil.which('7z')
    if exe:
        r = subprocess.run([exe, 'x', '-y', f'-o{dest}', archive], capture_output=True, text=True, errors='replace',
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if r.returncode not in (0, 1):
            raise core.RetargetError(f'7-Zip n\'a pas pu ouvrir {os.path.basename(archive)}')
    elif archive.lower().endswith('.zip'):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
    else:
        raise core.RetargetError(f'{os.path.basename(archive)} : installe 7-Zip pour ouvrir les .7z et .rar')


def _collect(roots: list[str], tmp: str, depth=0):
    """Mod file groups (base -> {ext: path}) and pictures (folder -> [images]) under roots; archives are opened."""
    groups, pics = {}, {}
    for root in roots:
        if os.path.isfile(root):
            walk = [(os.path.dirname(root), [], [os.path.basename(root)])]
            if root.lower().endswith(('.utoc', '.ucas', '.pak', '.bak_repak')):   # take its two companions too
                d, stem = os.path.dirname(root), os.path.splitext(os.path.basename(root))[0]
                walk = [(d, [], [f for f in os.listdir(d) if os.path.splitext(f)[0] == stem])]
        else:
            walk = os.walk(root)
        for d, _, files in walk:
            for f in files:
                p = os.path.join(d, f)
                stem, ext = os.path.splitext(f)
                ext = ext.lower()
                if ext in ARCHIVES and depth < 2:
                    sub = os.path.join(tmp, f'{depth}_{len(os.listdir(tmp)) if os.path.isdir(tmp) else 0}_{stem}'[:80])
                    _extract(p, sub)
                    g, pi = _collect([sub], tmp, depth + 1)
                    for k, v in g.items():
                        groups.setdefault(k, {}).update(v)
                    for k, v in pi.items():
                        pics.setdefault(k, []).extend(v)
                elif ext in ('.pak', '.utoc', '.ucas', '.bak_repak'):
                    groups.setdefault(stem, {})['.pak' if ext == '.bak_repak' else ext] = p
                elif ext in IMAGES:
                    pics.setdefault(d, []).append(p)
    return groups, pics


def import_mods(paths: list[str], mods_dir: str, add_picture=None):
    """Install mods from archives, folders or files into ~mods, switched OFF (wear them from the outfits page).
    Screenshots found next to a mod become its pictures through add_picture(base, image_path).
    Returns (installed, skipped, problems)."""
    import tempfile
    tmp = tempfile.mkdtemp(prefix='skinshift_import_')
    installed, skipped, problems = [], [], []
    try:
        groups, pics = _collect(paths, tmp)
        for base, fs in sorted(groups.items()):
            if '.utoc' in fs or '.ucas' in fs:
                if not ('.utoc' in fs and '.ucas' in fs):
                    problems.append(f'{base} : fichier .utoc ou .ucas manquant')
                    continue
                pak = fs.get('.pak') or core.STANDARD_PAK
            elif '.pak' in fs:
                pak = fs['.pak']                       # old single-file .pak mod
            else:
                continue
            dst = {e: os.path.join(mods_dir, base + e) for e in ('.pak', '.bak_repak', '.utoc', '.ucas')}
            if '.utoc' in fs:
                same = all(os.path.exists(dst[e]) and os.path.getsize(dst[e]) == os.path.getsize(fs[e]) for e in ('.utoc', '.ucas'))
            else:
                cur = dst['.pak'] if os.path.exists(dst['.pak']) else dst['.bak_repak']
                same = os.path.exists(cur) and os.path.getsize(cur) == os.path.getsize(pak)
            if same:
                skipped.append(base)
                continue
            try:
                for e in ('.utoc', '.ucas'):
                    if e in fs:
                        shutil.copyfile(fs[e], dst[e])
                if os.path.exists(dst['.pak']):          # an older version was switched on: keep it on
                    shutil.copyfile(pak, dst['.pak'])
                else:
                    shutil.copyfile(pak, dst['.bak_repak'])
            except PermissionError:
                problems.append(f'{base} : fichier bloqué par le jeu (ferme Marvel Rivals)')
                continue
            installed.append(base)
            if add_picture:
                src_dir = os.path.normcase(os.path.dirname(fs.get('.utoc') or fs['.pak']))
                imgs = sorted(i for d, lst in pics.items() if os.path.normcase(d).startswith(src_dir) for i in lst)
                for i in imgs[:4]:
                    try:
                        add_picture(base, i)
                    except OSError:
                        pass
        return installed, skipped, problems
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------------------------------- deleting
def to_recycle_bin(paths: list[str]):
    """Send files to the Windows Recycle Bin (they can be restored from there)."""
    import ctypes
    from ctypes import wintypes
    paths = [os.path.abspath(p) for p in paths if os.path.exists(p)]
    if not paths:
        return

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [('hwnd', wintypes.HWND), ('wFunc', wintypes.UINT), ('pFrom', wintypes.LPCWSTR),
                    ('pTo', wintypes.LPCWSTR), ('fFlags', ctypes.c_uint16), ('fAnyOperationsAborted', wintypes.BOOL),
                    ('hNameMappings', ctypes.c_void_p), ('lpszProgressTitle', wintypes.LPCWSTR)]
    op = SHFILEOPSTRUCTW(None, 3, '\0'.join(paths) + '\0\0', None, 0x0040 | 0x0010 | 0x0004 | 0x0400, False, None, None)
    # FO_DELETE, FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if r != 0 or op.fAnyOperationsAborted or any(os.path.exists(p) for p in paths):
        raise ModLocked('fichiers bloqués (le jeu est peut-être ouvert)')


def delete_mods(entries: dict[str, Entry], es: list[Entry]) -> list[str]:
    """Move these mods' files to the Recycle Bin and forget them."""
    files = [p for e in es for p in e.files.values()]
    to_recycle_bin(files)
    for e in es:
        entries.pop(e.base, None)
    return [e.base for e in es]
