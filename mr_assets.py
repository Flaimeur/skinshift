"""Game artwork and names for the UI: hero portraits, skin icons, French names.

Built once from the game files into app/cache/ and rebuilt when the game is updated:
- names come from Game.locres (legacy .pak, read with mr_pak),
- pictures from pakchunkHQ (IoStore, extracted with retoc and decoded with Pillow).
"""
from __future__ import annotations

import glob
import io
import json
import os
import re
import shutil
import struct
import tempfile

import mr_pak

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, 'cache')
CACHE_VERSION = 1
NAMES_VERSION = 2          # raise it when the names are read differently: only they are read again
LANGS = ('fr', 'en')


def game_stamp(paks: str) -> str:
    """Changes whenever the game is patched."""
    parts = []
    for f in sorted(glob.glob(os.path.join(paks, '*.utoc')) + glob.glob(os.path.join(paks, '*.pak'))):
        st = os.stat(f)
        parts.append(f'{os.path.basename(f)}:{st.st_size}:{int(st.st_mtime)}')
    return f'v{CACHE_VERSION}|' + '|'.join(parts)


# --------------------------------------------------------------------------- names

def _parse_locres(d: bytes) -> dict:
    r = mr_pak._R(d, 16)
    ver = r.u8()
    if ver < 2:
        raise ValueError('locres version non gérée')
    stroff = r.u64(); r.u32(); nns = r.u32()
    rs = mr_pak._R(d, stroff)
    strings = []
    for _ in range(rs.u32()):
        strings.append(rs.fstr()); rs.u32()
    out = {}
    for _ in range(nns):
        r.u32(); ns = r.fstr()
        for _ in range(r.u32()):
            r.u32(); k = r.fstr(); r.u32(); idx = r.i32()
            out[(ns, k)] = strings[idx]
    return out


def _locres(paks: str, oodle: str, lang: str) -> dict:
    """The newest Game.locres for a language (patch paks override the base ones)."""
    path = f'Marvel/Content/Localization/Game/{lang}/Game.locres'
    paks_files = sorted(glob.glob(os.path.join(paks, '*.pak')), key=lambda f: ('_P' in os.path.basename(f), f))
    found = None
    for f in paks_files:
        try:
            p = mr_pak.Pak(f, oodle)
        except Exception:
            continue
        try:
            if path in p.entries:
                found = p.read(path)
        except Exception as e:
            print(f'{os.path.basename(f)} : {path} illisible ({e})')
        finally:
            p.close()
    return _parse_locres(found) if found else {}


ITEM_RE = re.compile(r'^MarvelItemTable_(?:[a-z]{1,3})?(\d{4}|\d{7})_ItemName$')
HERO_RE = re.compile(r'^UIHeroTable_(\d{4})0_HeroBasic_TName$')     # the hero list: has those the item table forgets


def _nice(v: str) -> str:
    v = v.strip()
    return v.title() if v.isupper() and len(v) > 3 else v


def build_names(paks: str, oodle: str, log=print) -> dict:
    heroes, skins = {}, {}
    for lang in reversed(LANGS):  # en first, then fr overrides
        try:
            loc = _locres(paks, oodle, lang)
        except Exception as e:
            log(f'  noms ({lang}) : {e}')
            continue
        lh, ls, more = {}, {}, {}
        for (ns, k), v in loc.items():
            m = HERO_RE.match(k)
            if m and v.strip():
                more[m.group(1)] = _nice(v)
            m = ITEM_RE.match(k)
            if not m or not ns.startswith('123_Customize_') or not v.strip():
                continue
            i = m.group(1)
            d = lh if len(i) == 4 else ls
            if k.startswith('MarvelItemTable_' + i) or i not in d:  # plain key wins over prefixed variants (ps…)
                d[i] = _nice(v)
        heroes.update({**more, **lh}); skins.update(ls)
    return {'v': NAMES_VERSION, 'heroes': heroes, 'skins': skins}


# --------------------------------------------------------------------------- pictures

DXGI = {'PF_BC7': (98, 16), 'PF_DXT5': (77, 16), 'PF_DXT1': (71, 8), 'PF_BC5': (83, 16), 'PF_BC4': (80, 8)}


def decode_texture(uexp: bytes):
    """Top mip of a cooked UTexture2D (.uexp with inline mips) as a Pillow image."""
    from PIL import Image
    i = uexp.find(b'PF_')
    n = struct.unpack_from('<i', uexp, i - 4)[0]
    fmt = uexp[i:i + n - 1].decode()
    w, h = struct.unpack_from('<II', uexp, i - 16)
    if fmt in DXGI:
        dx, bpb = DXGI[fmt]
        size = ((w + 3) // 4) * ((h + 3) // 4) * bpb
    elif fmt == 'PF_B8G8R8A8':
        size = w * h * 4
    else:
        raise ValueError(fmt)
    trailer = struct.pack('<III', w, h, 1)
    j = uexp.find(trailer, i)
    while j != -1 and j - size < i:
        j = uexp.find(trailer, j + 1)
    if j == -1:
        raise ValueError('mip introuvable')
    data = uexp[j - size:j]
    if fmt == 'PF_B8G8R8A8':
        return Image.frombytes('RGBA', (w, h), data, 'raw', 'BGRA')
    hdr = (b'DDS ' + struct.pack('<7I44x', 124, 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000, h, w, len(data), 0, 1)
           + struct.pack('<2I4s5I', 32, 4, b'DX10', 0, 0, 0, 0, 0)
           + struct.pack('<5I', 0x1000, 0, 0, 0, 0)
           + struct.pack('<5I', dx, 3, 0, 1, 0))
    im = Image.open(io.BytesIO(hdr + data))
    return im.convert('RGBA')


PICS = [
    # (retoc filter, regex on the extracted file name, cache sub-folder, id transform)
    ('SquareHeroHead/img_squarehead_', re.compile(r'^img_squarehead_(\d{4})0010_avatar$'), 'heroes'),
    ('Item/Skin/item_skin_', re.compile(r'^item_skin_(\d{7})$'), 'skins'),
]


def build_pictures(retoc, paks: str, log=print, size=160) -> int:
    hq = [f for f in glob.glob(os.path.join(paks, 'pakchunkHQ*.utoc'))]
    if not hq:
        log('  pakchunkHQ introuvable : pas de portraits.')
        return 0
    work = tempfile.mkdtemp(prefix='mr_pics_', dir=os.path.dirname(CACHE) if os.access(HERE, os.W_OK) else None)
    count = 0
    try:
        src = os.path.join(work, 'in'); os.makedirs(src)
        for utoc in hq + [os.path.join(paks, 'global.utoc')]:
            for ext in ('.utoc', '.ucas'):
                f = utoc[:-5] + ext
                dst = os.path.join(src, os.path.basename(f))
                try:
                    os.link(f, dst)
                except OSError:
                    shutil.copy2(f, dst)
        args = ['to-legacy', '--no-shaders', '--version', 'UE5_3']
        for flt, _, _ in PICS:
            args += ['--filter', flt]
        retoc.run(*args, src, os.path.join(work, 'out'))
        for root, _, files in os.walk(os.path.join(work, 'out')):
            for f in files:
                if not f.endswith('.uexp'):
                    continue
                stem = f[:-5]
                for _, rx, sub in PICS:
                    m = rx.match(stem)
                    if not m:
                        continue
                    try:
                        im = decode_texture(open(os.path.join(root, f), 'rb').read())
                        im.thumbnail((size, size))
                        os.makedirs(os.path.join(CACHE, sub), exist_ok=True)
                        im.save(os.path.join(CACHE, sub, m.group(1) + '.png'))
                        count += 1
                    except Exception as e:
                        log(f'  image {stem} : {e}')
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return count


# --------------------------------------------------------------------------- cache

class Assets:
    def __init__(self):
        self.heroes: dict[str, str] = {}
        self.skins: dict[str, str] = {}
        self.load()

    def load(self):
        try:
            d = json.load(open(os.path.join(CACHE, 'names.json'), encoding='utf-8'))
            self.heroes, self.skins = d.get('heroes', {}), d.get('skins', {})
        except Exception:
            pass

    @staticmethod
    def is_current(paks: str) -> bool:
        try:
            names = json.load(open(os.path.join(CACHE, 'names.json'), encoding='utf-8'))
            if not names.get('heroes') or names.get('v') != NAMES_VERSION:   # not readable then, or read the old way
                return False
            return Assets._pictures_current(paks)
        except Exception:
            return False

    @staticmethod
    def _pictures_current(paks: str) -> bool:
        try:
            return json.load(open(os.path.join(CACHE, 'stamp.json'), encoding='utf-8')).get('stamp') == game_stamp(paks)
        except Exception:
            return False

    def build(self, retoc, paks: str, oodle: str, log=print):
        os.makedirs(CACHE, exist_ok=True)
        # pictures first: on a fresh install, retoc's first run is what fetches the Oodle DLL the names need
        if not (self.heroes and self._pictures_current(paks)):       # else only the names are to be read again
            log('Extraction des portraits…')
            n = build_pictures(retoc, paks, log)
            log(f'  {n} images.')
        log('Lecture des noms des héros et des skins…')
        names = build_names(paks, oodle, log)
        if names['heroes'] or not self.heroes:     # never replace good names by an empty list
            json.dump(names, open(os.path.join(CACHE, 'names.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1, sort_keys=True)
        log(f'  {len(names["heroes"])} héros, {len(names["skins"])} skins.')
        if not names['heroes']:
            log('  ATTENTION : noms illisibles, nouvel essai au prochain lancement.')
        json.dump({'stamp': game_stamp(paks)}, open(os.path.join(CACHE, 'stamp.json'), 'w', encoding='utf-8'))
        self.load()

    def hero_pic(self, hero: str) -> str | None:
        p = os.path.join(CACHE, 'heroes', hero + '.png')
        return p if os.path.exists(p) else None

    def skin_pic(self, skin: str) -> str | None:
        p = os.path.join(CACHE, 'skins', skin + '.png')
        if os.path.exists(p):
            return p
        return self.hero_pic(skin[:4]) if skin.endswith('001') else None

    def hero_name(self, hero: str) -> str | None:
        return self.heroes.get(hero)

    def skin_name(self, skin: str) -> str | None:
        n = self.skins.get(skin)
        if skin.endswith('001') and (not n or n.upper() == 'PAR DÉFAUT'):
            return 'Skin de base'
        return n
