"""Marvel Rivals skin mod retarget engine.

Moves the skeletal meshes of a skin mod (IoStore .pak/.utoc/.ucas) from the skin they replace
to another skin of the same hero, using retoc. Materials/textures are not touched: the new mod
depends on the original mod staying installed.

CLI:  python -I mr_core.py <mod.utoc> <target_skin_id> [--no-install]
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
AES_KEY = '0x0C263D8C22DCB085894899C3A3796383E9BF9DE0CBFB08C9BF2DEF2E84F29D74'
UE_VERSION = 'UE5_3'
STANDARD_PAK = os.path.join(HERE, 'standard_9999999_P.pak')
STANDARD_PAK_SHA256 = '5ae1ed86deb66c2d7feaa38219554977f7fb554f639dc43c80bbc3672443f9e9'
DEFAULT_RETOC = os.path.join(os.path.expanduser('~'), 'Tools', 'retoc', 'retoc.exe')
RETOC_RELEASE = 'https://github.com/trumank/retoc/releases/download/v0.1.5/retoc_cli-x86_64-pc-windows-msvc.zip'
NO_WINDOW = 0x08000000 if os.name == 'nt' else 0

MESH_RE = re.compile(r'Marvel/Content/Marvel/Characters/(\d+)/(\d+)/Meshes/((?:[^/]+/)*)(SK_(.+)_(\d+)((?:_Lobby)?))\.uasset$')


class RetargetError(Exception):
    pass


# --------------------------------------------------------------------------- game / tools discovery

def find_paks_dirs() -> list[str]:
    roots = []
    vdf = r'C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf'
    if os.path.exists(vdf):
        roots += [p.replace('\\\\', '\\') for p in re.findall(r'"path"\s+"([^"]+)"', open(vdf, encoding='utf-8', errors='ignore').read())]
    roots += [r'C:\Program Files (x86)\Steam']
    cands = [os.path.join(r, r'steamapps\common\MarvelRivals\MarvelGame\Marvel\Content\Paks') for r in roots]
    cands += [r'C:\Program Files\Epic Games\MarvelRivals\MarvelGame\Marvel\Content\Paks',
              r'C:\Program Files\Epic Games\MarvelRivalsjKtnW\MarvelGame\Marvel\Content\Paks']
    out = []
    for c in cands:
        if os.path.isdir(c) and c.lower() not in [o.lower() for o in out]:
            out.append(c)
    return out


def download_retoc(dest_exe: str, log=print) -> str:
    os.makedirs(os.path.dirname(dest_exe), exist_ok=True)
    zpath = os.path.join(os.path.dirname(dest_exe), 'retoc.zip')
    log('Téléchargement de retoc v0.1.5 (GitHub officiel)…')
    urllib.request.urlretrieve(RETOC_RELEASE, zpath)
    expected = urllib.request.urlopen(RETOC_RELEASE + '.sha256').read().decode().split()[0].lower()
    got = hashlib.sha256(open(zpath, 'rb').read()).hexdigest()
    if got != expected:
        os.remove(zpath)
        raise RetargetError(f'Empreinte retoc invalide ({got} ≠ {expected})')
    with zipfile.ZipFile(zpath) as z:
        with z.open('retoc.exe') as src, open(dest_exe, 'wb') as dst:
            shutil.copyfileobj(src, dst)
    log('retoc téléchargé et vérifié (SHA-256).')
    return dest_exe


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


# --------------------------------------------------------------------------- retoc wrapper

class Retoc:
    def __init__(self, exe: str, log=print):
        if not os.path.exists(exe):
            raise RetargetError(f'retoc introuvable : {exe}')
        self.exe, self.log = exe, log

    def run(self, *args, check=True) -> str:
        p = subprocess.run([self.exe, '--aes-key', AES_KEY, *args], capture_output=True, text=True,
                           encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
        out = (p.stdout or '') + (p.stderr or '')
        if check and p.returncode != 0:
            raise RetargetError(f'retoc {args[0]} a échoué :\n{out.strip()[-1500:]}')
        return out

    def list_paths(self, utoc: str) -> list[str]:
        out = self.run('list', '--path', utoc)
        return [l.split('../../../', 1)[1].strip() for l in out.splitlines() if 'ExportBundleData' in l and '../../../' in l]


# --------------------------------------------------------------------------- data model

@dataclass
class Mesh:
    path: str          # Marvel/Content/Marvel/Characters/1050/1050800/Meshes/SK_1050_1050800.uasset
    hero: str
    skin: str
    subdir: str        # '' or '10600/'
    name: str          # SK_1050_1050800
    prefix: str        # 1050
    suffix: str        # '' or '_Lobby'

    @property
    def key(self):
        return (self.subdir, self.prefix, self.suffix)

    @property
    def pkg(self) -> str:  # /Game/... package name
        return '/Game/' + self.path[len('Marvel/Content/'):-len('.uasset')]

    @staticmethod
    def parse(path: str) -> 'Mesh | None':
        m = MESH_RE.search(path)
        if not m or m.group(2) != m.group(6):
            return None
        return Mesh(path=m.group(0), hero=m.group(1), skin=m.group(2), subdir=m.group(3), name=m.group(4),
                    prefix=m.group(5), suffix=m.group(7))


@dataclass
class ModInfo:
    utoc: str
    base: str                       # file name without extension
    files: dict                     # ext -> path
    meshes: list                    # [Mesh]
    other_paths: list               # every other package path
    hero: str = ''
    skin: str = ''
    extra: list = field(default_factory=list)   # file dicts of other mods its meshes take packages from
    legacy_pak: str = ''            # classic .pak mod: its assets are already in legacy form, read straight from it
    oodle: str = ''


def mod_files(utoc: str) -> dict:
    base = utoc[:-5]
    return {e: base + '.' + e for e in ('pak', 'utoc', 'ucas') if os.path.exists(base + '.' + e)}


def scan_mod(retoc: Retoc, utoc: str) -> ModInfo:
    files = mod_files(utoc)
    if set(files) != {'pak', 'utoc', 'ucas'}:
        raise RetargetError(f'Il manque des fichiers à côté du mod : {sorted({"pak","utoc","ucas"} - set(files))}')
    paths = retoc.list_paths(utoc)
    meshes = [m for m in (Mesh.parse(p) for p in paths) if m]
    info = ModInfo(utoc=utoc, base=os.path.basename(utoc)[:-5], files=files, meshes=meshes,
                   other_paths=[p for p in paths if not Mesh.parse(p)])
    skins = {(m.hero, m.skin) for m in meshes}
    if not meshes:
        raise RetargetError('Aucun mesh de skin (Characters/<héros>/<skin>/Meshes/SK_*) trouvé dans ce mod.')
    if len(skins) > 1:
        raise RetargetError(f'Ce mod remplace plusieurs skins à la fois ({sorted(skins)}) : non géré.')
    info.hero, info.skin = next(iter(skins))
    return info


class GameIndex:
    """Mesh paths of the game, from the character containers (+ Patch)."""

    def __init__(self, retoc: Retoc, paks: str):
        self.paks = paks
        self.paths = []
        for f in sorted(os.listdir(paks)):
            if f.endswith('.utoc') and ('Character' in f or f.startswith('Patch_')):
                self.paths += retoc.list_paths(os.path.join(paks, f))
        self.meshes = [m for m in (Mesh.parse(p) for p in self.paths) if m]
        self.path_set = set(self.paths)

    def hero_skins(self, hero: str) -> list[str]:
        return sorted({m.skin for m in self.meshes if m.hero == hero})

    def skin_meshes(self, hero: str, skin: str) -> list[Mesh]:
        return [m for m in self.meshes if m.hero == hero and m.skin == skin]


def plan_mapping(mod: ModInfo, game: GameIndex, target: str) -> tuple[list[tuple[Mesh, Mesh]], list[str]]:
    """Map each mod mesh to the target skin's mesh with the same subfolder/prefix/suffix."""
    tmeshes = {m.key: m for m in game.skin_meshes(mod.hero, target)}
    pairs, problems = [], []
    for m in mod.meshes:
        t = tmeshes.get(m.key)
        if not t:
            problems.append(f'{m.name} : pas d\'équivalent dans le skin {target}')
        elif len(t.pkg) != len(m.pkg) or len(t.name) != len(m.name):
            problems.append(f'{m.name} → {t.name} : longueur de chemin différente (non géré)')
        else:
            pairs.append((m, t))
    return pairs, problems


def galacta_shared(target_pkgs: list[str]) -> dict[str, set]:
    """Skins seen in Galacta.log that display one of target_pkgs (shared meshes)."""
    # Galacta.log is rewritten at every game launch, so observations are accumulated in a cache.
    import json
    cache_path = os.path.join(HERE, 'skin_meshes_seen.json')
    try:
        seen = json.load(open(cache_path, encoding='utf-8'))
    except Exception:
        seen = {}
    log = os.path.join(os.environ.get('LOCALAPPDATA', ''), r'Marvel\Saved\Galacta.log')
    if os.path.exists(log):
        for skin, mesh in re.findall(r'skin=(\d+) configs=\d+ mesh=(\S+?)\.', open(log, encoding='utf-8', errors='ignore').read()):
            seen.setdefault(mesh, [])
            if skin not in seen[mesh]:
                seen[mesh].append(skin)
        try:
            json.dump(seen, open(cache_path, 'w', encoding='utf-8'), indent=1, sort_keys=True)
        except OSError:
            pass
    out = {}
    for mesh in target_pkgs:
        # a Lobby mesh shared means the in-game mesh of the same skin is shared too
        for key in (mesh, mesh + '_Lobby'):
            if key in seen:
                out.setdefault(mesh, set()).update(seen[key])
    return out


# --------------------------------------------------------------------------- legacy uasset parsing (UE 5.3 cooked)

class _R:
    def __init__(self, d, p=0):
        self.d, self.p = d, p

    def i32(self):
        v = struct.unpack_from('<i', self.d, self.p)[0]; self.p += 4; return v

    def u32(self):
        v = struct.unpack_from('<I', self.d, self.p)[0]; self.p += 4; return v

    def i64(self):
        v = struct.unpack_from('<q', self.d, self.p)[0]; self.p += 8; return v

    def fstr(self):
        n = self.i32()
        if n == 0:
            return ''
        if n > 0:
            s = self.d[self.p:self.p + n - 1].decode('latin1'); self.p += n
        else:
            s = self.d[self.p:self.p - 2 * n - 2].decode('utf-16le'); self.p += -2 * n
        return s


EXPORT_SIZE = 96  # FObjectExport, cooked UE 5.3


class Asset:
    def __init__(self, data: bytes):
        self.d = bytearray(data)
        r = _R(self.d)
        if r.u32() != 0x9E2A83C1:
            raise RetargetError('fichier .uasset invalide')
        legacy = r.i32()
        if legacy != -4:
            r.i32()
        r.i32()  # ue4
        r.i32()  # ue5 (unversioned = 0, treated as 5.3)
        r.i32()  # licensee
        # positions of every absolute offset stored in the summary, so the name map can grow
        self.off32, self.off64 = [], []
        if legacy <= -9:
            r.p += 20; self.total_header_pos = r.p; r.p += 4
        n = r.i32(); r.p += n * 20
        if legacy > -9:
            self.total_header_pos = r.p; r.i32()
        self.pkg_off = r.p + 4
        self.pkg = r.fstr()
        self.flags = r.u32()
        self.name_count_pos = r.p
        self.name_count, self.name_off = r.i32(), r.i32()
        r.i32(); self.off32.append(r.p); r.i32()  # soft object paths count / offset
        if not (self.flags & 0x80000000):
            r.fstr()
        r.i32(); self.off32.append(r.p); r.i32()  # gatherable text count / offset
        self.exp_count = r.i32(); self.off32.append(r.p); self.exp_off = r.i32()
        self.imp_count = r.i32(); self.off32.append(r.p); self.imp_off = r.i32()
        self.off32.append(r.p); r.i32()  # DependsOffset
        r.i32(); self.off32.append(r.p); r.i32()  # soft package references
        self.off32.append(r.p); r.i32()  # SearchableNamesOffset
        self.off32.append(r.p); r.i32()  # ThumbnailTableOffset
        r.p += 16
        g = r.i32(); r.p += g * 8
        for _ in range(2):
            r.p += 10; r.fstr()
        r.u32()
        if r.i32() != 0:
            raise RetargetError('asset compressé non géré')
        r.u32()
        if r.i32() != 0:
            raise RetargetError('format inattendu (AdditionalPackagesToCook)')
        self.off32.append(r.p); r.i32()  # AssetRegistryDataOffset
        self.off64.append(r.p); self.bulk_start = r.i64()
        self.off32.append(r.p); r.i32()  # WorldTileInfoDataOffset
        n = r.i32(); r.p += 4 * n
        r.i32(); self.off32.append(r.p); r.i32()  # preload dependencies count / offset
        r.i32()  # NamesReferencedFromExportDataCount
        self.off64.append(r.p); r.i64()  # PayloadTocOffset
        self.off32.append(r.p); self.data_resource_off = r.i32()
        self._names()

    def append_name(self, text: str) -> int:
        """Add a name at the end of the name map; shift every offset after it."""
        r = _R(self.d, self.name_off)
        for _ in range(self.name_count):
            n = r.i32(); r.p += (n if n >= 0 else -2 * n) + 4
        ins = r.p
        raw = text.encode('latin1') + b'\0'
        blob = struct.pack('<i', len(raw)) + raw + b'\0\0\0\0'
        delta = len(blob)
        exps = self.exports()
        self.d[ins:ins] = blob
        for pos in self.off32:
            v = struct.unpack_from('<i', self.d, pos)[0]
            if v >= ins:
                struct.pack_into('<i', self.d, pos, v + delta)
        for pos in self.off64:
            v = struct.unpack_from('<q', self.d, pos)[0]
            if v >= ins:
                struct.pack_into('<q', self.d, pos, v + delta)
        th = struct.unpack_from('<i', self.d, self.total_header_pos)[0]
        struct.pack_into('<i', self.d, self.total_header_pos, th + delta)
        struct.pack_into('<i', self.d, self.name_count_pos, self.name_count + 1)
        new_exp_off = self.exp_off + (delta if self.exp_off >= ins else 0)
        for i, e in enumerate(exps):  # export SerialOffset is absolute in .uasset+.uexp
            struct.pack_into('<q', self.d, new_exp_off + EXPORT_SIZE * i + 36, e['off'] + delta)
        self.__init__(bytes(self.d))
        return self.name_count - 1

    def _resize(self, pos: int, old_len: int, new: bytes):
        """Replace old_len bytes at pos (inside the header) by new; shift every offset stored after it."""
        delta = len(new) - old_len
        exps = self.exports()
        name_off_pos = self.name_count_pos + 4
        self.d[pos:pos + old_len] = new
        if not delta:
            self.__init__(bytes(self.d))
            return
        for lst, fmt in ((self.off32, '<i'), (self.off64, '<q')):
            for q in lst:
                q2 = q + (delta if q > pos else 0)
                v = struct.unpack_from(fmt, self.d, q2)[0]
                if v > pos:
                    struct.pack_into(fmt, self.d, q2, v + delta)
        for q in (self.total_header_pos, name_off_pos):
            q2 = q + (delta if q > pos else 0)
            v = struct.unpack_from('<i', self.d, q2)[0]
            if q == self.total_header_pos or v > pos:
                struct.pack_into('<i', self.d, q2, v + delta)
        exp_off = self.exp_off + (delta if self.exp_off > pos else 0)
        for i, e in enumerate(exps):  # export data lives in the .uexp, after the header: always moves
            struct.pack_into('<q', self.d, exp_off + EXPORT_SIZE * i + 36, e['off'] + delta)
        self.__init__(bytes(self.d))

    def rename_package(self, new_pkg: str):
        """Give the package (and its main object) a new path: /Game/A/X -> /Game/B/Y, X -> Y."""
        old_pkg, old_obj, new_obj = self.pkg, self.pkg.rsplit('/', 1)[1], new_pkg.rsplit('/', 1)[1]
        for old, new in ((old_pkg, new_pkg), (old_obj, new_obj)):
            if old not in self.names:
                raise RetargetError(f'nom « {old} » absent du paquet')
            i = self.names.index(old)
            if not self.name_pos[i]:
                raise RetargetError(f'nom « {old} » en UTF-16 : non géré')
            off, ln = self.name_pos[i]
            raw = new.encode('latin1') + b'\0'
            self._resize(off - 4, 4 + ln + 1, struct.pack('<i', len(raw)) + raw)
        # summary PackageName (FString)
        r = _R(self.d, self.pkg_off - 4); n = r.i32()
        raw = new_pkg.encode('latin1') + b'\0'
        self._resize(self.pkg_off - 4, 4 + n, struct.pack('<i', len(raw)) + raw)
        if self.pkg != new_pkg or new_obj not in self.names or not any(e['name'] == new_obj and e['outer'] == 0 for e in self.exports()):
            raise RetargetError(f'renommage incomplet {old_pkg} -> {new_pkg} (paquet lu : {self.pkg}, '
                                f'objets : {[e["name"] for e in self.exports() if e["outer"] == 0]})')
        return bytes(self.d)

    def _names(self):
        r = _R(self.d, self.name_off)
        self.names, self.name_pos = [], []
        for _ in range(self.name_count):
            start = r.p
            n = r.i32()
            if n >= 0:
                self.names.append(self.d[r.p:r.p + max(n - 1, 0)].decode('latin1')); self.name_pos.append((start + 4, max(n - 1, 0)))
                r.p += n
            else:
                self.names.append(self.d[r.p:r.p - 2 * n - 2].decode('utf-16le')); self.name_pos.append(None)
                r.p += -2 * n
            r.p += 4

    def fname(self, idx, num):
        return self.names[idx] + (f'_{num - 1}' if num else '')

    def imports(self):
        r = _R(self.d, self.imp_off); out = []
        for _ in range(self.imp_count):
            cp = self.fname(r.i32(), r.i32()); cn = self.fname(r.i32(), r.i32())
            outer = r.i32(); on = self.fname(r.i32(), r.i32())
            if not (self.flags & 0x80000000):
                r.i32(); r.i32()
            r.i32()
            out.append(dict(class_pkg=cp, cls=cn, outer=outer, name=on))
        return out

    def import_path(self, imps, i):
        parts = []
        while i < 0:
            e = imps[-i - 1]; parts.append(e['name']); i = e['outer']
        return '.'.join(reversed(parts))

    def exports(self):
        out = []
        for i in range(self.exp_count):
            p = self.exp_off + EXPORT_SIZE * i
            cls, sup, tmpl, outer, ni, nn = struct.unpack_from('<iiiiii', self.d, p)
            flags, size, off = struct.unpack_from('<Iqq', self.d, p + 24)
            out.append(dict(pos=p, cls=cls, outer=outer, name_idx=ni, name_num=nn, name=self.fname(ni, nn), size=size, off=off))
        return out

    def data_resources(self) -> int:
        if self.data_resource_off <= 0:
            return 0
        return struct.unpack_from('<i', self.d, self.data_resource_off + 4)[0]

    def check_layout(self, uexp_len: int):
        exps = self.exports()
        if not exps or exps[0]['off'] != len(self.d):
            raise RetargetError('table des exports inattendue (version du jeu changée ?)')
        end = max(e['off'] + e['size'] for e in exps)
        if end != len(self.d) + uexp_len - 4:
            raise RetargetError('taille .uexp incohérente avec les exports')

    def skeleton(self) -> str | None:
        imps = self.imports()
        for i, e in enumerate(imps):
            if e['cls'] == 'Skeleton':
                return self.import_path(imps, -i - 1)
        return None

    def unknown_imports(self) -> int:
        return sum(1 for e in self.imports() if e['name'] == '/Engine/UnknownPackage')


def retarget_asset(data: bytes, src: Mesh, dst: Mesh) -> tuple[bytes, list[str]]:
    a = Asset(data)
    if a.pkg != src.pkg:
        raise RetargetError(f'{src.name} : nom de package inattendu {a.pkg}')
    changes = []
    # name indices used by the import table / other exports: those entries must not be renamed
    shared = set()
    r = _R(a.d, a.imp_off)
    for _ in range(a.imp_count):
        shared.add(r.i32()); r.i32(); shared.add(r.i32()); r.i32(); r.i32(); shared.add(r.i32()); r.i32()
        if not (a.flags & 0x80000000):
            r.p += 8
        r.p += 4
    exps = a.exports()
    mesh_exp = [e for e in exps if e['outer'] == 0 and e['name'] == src.name]
    for e in exps:
        if e not in mesh_exp:
            shared.add(e['name_idx'])
    repl = {src.pkg: dst.pkg, src.name: dst.name}
    for i, text in enumerate(list(a.names)):
        if text not in repl or not a.name_pos[i]:
            continue
        if text == src.name and i in shared:
            new_idx = a.append_name(dst.name)
            for e in a.exports():
                if e['outer'] == 0 and e['name_idx'] == i and e['name_num'] == 0:
                    struct.pack_into('<i', a.d, e['pos'] + 16, new_idx)
            changes.append(f'nom « {text} » partagé avec une autre référence : nouvelle entrée « {dst.name} » pour le mesh')
            continue
        off, ln = a.name_pos[i]
        new = repl[text].encode('latin1')
        assert len(new) == ln
        a.d[off:off + ln] = new
        changes.append(f'nom « {text} » → « {repl[text]} »')
    # FName stored as base + number (SK_1050 #1050801 == SK_1050_1050800)
    sp, _, sn = src.name.rpartition('_')
    dp, _, dn = dst.name.rpartition('_')
    if sn.isdigit() and dn.isdigit() and sp == dp:
        for e in a.exports():
            if a.names[e['name_idx']] == sp and e['name_num'] == int(sn) + 1:
                struct.pack_into('<i', a.d, e['pos'] + 20, int(dn) + 1)
                changes.append(f'export « {sp}#{e["name_num"]} » → « {sp}#{int(dn) + 1} »')
    # summary PackageName
    old = src.pkg.encode('latin1')
    if a.d[a.pkg_off:a.pkg_off + len(old)] == old:
        a.d[a.pkg_off:a.pkg_off + len(old)] = dst.pkg.encode('latin1')
        changes.append('PackageName du résumé')
    out = bytes(a.d)
    b = Asset(out)
    if b.pkg != dst.pkg or not any(e['outer'] == 0 and e['name'] == dst.name for e in b.exports()):
        raise RetargetError(f'{src.name} : renommage incomplet (nom d\'objet sous une forme inconnue)')
    return out, changes


# --------------------------------------------------------------------------- pipeline

PATCH_SKIN_BP = False


FAKE_FORCED_MATERIALS = True


def skin_bp_forced(uasset: bytes, uexp: bytes, hero: str, skin: str) -> list[tuple[int | None, str]]:
    """[(material slot, package path)] a skin blueprint forces on the skin's mesh.

    They sit in an array of soft object paths (20 bytes each, None/None where nothing is forced): the position in
    the array is the slot. The slot is None when the array around an entry cannot be read."""
    a = Asset(uasset)
    prefix = f'/Game/Marvel/Characters/{hero}/{skin}/Materials/'
    short = {n: i for i, n in enumerate(a.names) if '/' not in n}
    mats = {i: short[n.rsplit('/', 1)[1]] for i, n in enumerate(a.names)
            if n.startswith(prefix) and n.rsplit('/', 1)[1] in short}
    none = a.names.index('None') if 'None' in a.names else -1
    d = uexp

    def entry(p):
        if p < 0 or p + 20 > len(d):
            return False
        pi, pn, ai, an, sub = struct.unpack_from('<iiiii', d, p)
        return pn == an == sub == 0 and ((pi == none and ai == none) or (pi in mats and ai == mats[pi]))

    def slot_of(p):
        start = p
        while True:                      # walk back to the array's element count
            if start >= 4:
                n = struct.unpack_from('<i', d, start - 4)[0]
                if (p - start) // 20 < n <= 256 and all(entry(start + 20 * i) for i in range(n)):
                    return (p - start) // 20
            if not entry(start - 20):
                return None
            start -= 20
    out, j = [], 0
    while j + 20 <= len(d):
        pi = struct.unpack_from('<i', d, j)[0]
        if pi in mats and entry(j):
            out.append((slot_of(j), a.names[pi])); j += 20
        else:
            j += 1
    return list(dict.fromkeys(out))


def _other_form(package: str, mesh: Mesh) -> bool:
    """True when a material belongs to the hero's other form (10290 Magik / 10291 Darkchylde), not to this mesh."""
    own = re.findall(rf'_({mesh.hero}\d)_', package.rsplit('/', 1)[1])
    return len(mesh.prefix) == len(mesh.hero) + 1 and bool(own) and mesh.prefix not in own


def _fake_forced_materials(retoc, work, inp, outl, legt, pairs, mod, log) -> list[str]:
    import mr_explore
    hero, target = pairs[0][1].hero, pairs[0][1].skin
    bps = {k: f'Marvel/Content/Marvel/Characters/{hero}/{target}/{target}_{k}' for k in ('ShowBP', 'ChildBP')}
    bps = {k: b for k, b in bps.items() if b + '.uasset' not in mod.other_paths}
    if not bps:
        return []
    legb = os.path.join(work, 'legacy_bp_forced')
    try:
        retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION,
                  *sum((['--filter', b + '.'] for b in bps.values()), []), inp, legb)
    except RetargetError:
        return []
    want = {}                                     # forced package -> material package to put there
    for kind, b in bps.items():
        f = os.path.join(legb, b)
        if not os.path.exists(f + '.uasset'):
            continue
        forced = skin_bp_forced(open(f + '.uasset', 'rb').read(), open(f + '.uexp', 'rb').read(), hero, target)
        if not forced:
            continue
        for s, tm in pairs:                       # ShowBP: lobby / profile mesh; ChildBP: the match mesh
            if tm.name.endswith('_Lobby') != (kind == 'ShowBP'):
                continue
            vp, np_ = os.path.join(legt, tm.path[:-7]), os.path.join(outl, tm.path[:-7])
            vs = mr_explore.mesh_slots(Asset(open(vp + '.uasset', 'rb').read()), open(vp + '.uexp', 'rb').read())
            ns = mr_explore.mesh_slots(Asset(open(np_ + '.uasset', 'rb').read()), open(np_ + '.uexp', 'rb').read())
            if os.environ.get('MR_DEBUG_SLOTS'):
                log(f'  DEBUG {tm.name} vs={vs[:3]} ns={ns[:3]}')
            used = {p for p, _ in ns}
            for slot, fp in forced:
                if _other_form(fp, tm):   # Magik's material in Darkchylde's copy: it would break the Magik worn with it
                    continue
                if slot is None:          # not read from the blueprint: only sure when one vanilla slot has it
                    idx = [i for i, (p, _) in enumerate(vs) if p == fp]
                    slot = idx[0] if len(idx) == 1 else None
                if slot is None:
                    log(f'  {fp.rsplit("/", 1)[1]} : emplacement imposé inconnu, non corrigé')
                    continue
                if slot >= len(ns) or not ns[slot][0] or fp in used:
                    continue
                src = ns[slot][0]
                if '/Materials/' not in src or ns[slot][1] in (None, '', 'None'):
                    continue      # empty slot or not a material: leave the forced one alone
                if src == fp:
                    continue
                if want.setdefault(fp, src) != src:
                    log(f'  {fp.rsplit("/", 1)[1]} : imposé à plusieurs emplacements différents, un seul est corrigé')
    if not want:
        return []
    rel = lambda pkg: 'Marvel/Content' + pkg[len('/Game'):]
    legs = os.path.join(work, 'legacy_forced_src')
    need = [s for s in set(want.values()) if not os.path.exists(os.path.join(outl, rel(s)) + '.uasset')]
    if need:
        retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION,
                  *sum((['--filter', rel(s) + '.'] for s in need), []), inp, legs)
    done = []
    for fp, src in want.items():
        sp = os.path.join(outl, rel(src))
        if not os.path.exists(sp + '.uasset'):
            sp = os.path.join(legs, rel(src))
        if not os.path.exists(sp + '.uasset'):
            continue
        try:
            new = Asset(open(sp + '.uasset', 'rb').read()).rename_package(fp)
        except RetargetError as ex:
            log(f'  {fp.rsplit("/", 1)[1]} : non remplacé ({ex}) [source {src} lue dans {sp}]')
            continue
        dp = os.path.join(outl, rel(fp)); os.makedirs(os.path.dirname(dp), exist_ok=True)
        open(dp + '.uasset', 'wb').write(new)
        for ext in ('.uexp', '.ubulk'):
            if os.path.exists(sp + ext):
                shutil.copy2(sp + ext, dp + ext)
        done.append(fp)
    return done


def patch_skin_bp(uasset: bytes, uexp: bytes, hero: str, skin: str) -> tuple[bytes, list[str]]:
    """Clear the per-slot material overrides a skin blueprint (ShowBP / ChildBP) forces on the skin's own mesh.

    They are soft object paths (package FName, asset FName, empty sub-path) indexed by material slot. They match the
    vanilla mesh's slots, so on a moved mesh they land on the wrong slots (e.g. a dark face in the hero profile).
    Each entry becomes None/None, so the mesh's own materials are used. The file size does not change."""
    a = Asset(uasset)
    if 'None' not in a.names:
        return uexp, []
    none = a.names.index('None')
    prefix = f'/Game/Marvel/Characters/{hero}/{skin}/Materials/'
    short = {n: i for i, n in enumerate(a.names) if '/' not in n}
    mats = {}
    for i, n in enumerate(a.names):
        if n.startswith(prefix) and n.rsplit('/', 1)[1] in short:
            mats[i] = short[n.rsplit('/', 1)[1]]
    d = bytearray(uexp); cleared = []
    j = 0
    while j + 20 <= len(d):
        pi, pn, ai, an, sub = struct.unpack_from('<iiiii', d, j)
        if pi in mats and pn == 0 and ai == mats[pi] and an == 0 and sub == 0:
            struct.pack_into('<iiiii', d, j, none, 0, none, 0, 0)
            cleared.append(a.names[ai]); j += 20
        else:
            j += 1
    return bytes(d), cleared


@dataclass
class Result:
    out_dir: str
    files: list
    installed: bool
    warnings: list = field(default_factory=list)


def _same_refs(mod: ModInfo, ia, ib, strip) -> bool:
    """Imports of the packed mesh read back the same. For a classic .pak mod two differences are expected: the
    zen format keeps no class names (the game's real class is read back), and packages that only exist in the
    mod's own .pak or in the Patch containers cannot be resolved here (the game has them all). So: the same
    imports, each read back either under its own name or as unresolved."""
    if not mod.legacy_pak:
        return strip(ia) == strip(ib)
    unk = ('/Engine/UnknownPackage', 'UnknownExport')
    names_a = {e['name'] for e in ia}
    names_b = {e['name'] for e in ib}
    missing = names_a - names_b                       # unresolved ones are read back merged into one placeholder
    return (all(e['name'] in unk or e['name'] in names_a for e in ib)
            and (not missing or '/Engine/UnknownPackage' in names_b))


def _legacy_extract_rest(mod: ModInfo, skip: set, dest: str) -> int:
    """Write every cooked file of a classic .pak mod except the given package stems; returns the packages written."""
    import mr_pak
    pk = mr_pak.Pak(mod.legacy_pak, mod.oodle)
    n = 0
    try:
        for src in pk.entries:
            p = src.replace('\\', '/').lstrip('/').replace('../../../', '')
            stem, ext = os.path.splitext(p)
            if ext not in ('.uasset', '.uexp', '.ubulk', '.uptnl', '.umap') or stem in skip:
                continue
            f = os.path.join(dest, p)
            os.makedirs(os.path.dirname(f), exist_ok=True)
            open(f, 'wb').write(pk.read(src))
            n += ext in ('.uasset', '.umap')
    finally:
        pk.close()
    return n


def _legacy_extract(mod: ModInfo, meshes: list, dest: str, log) -> set:
    """Write the meshes of a classic .pak mod (already cooked in legacy form) to dest; returns those with a .ubulk."""
    import mr_pak
    pk = mr_pak.Pak(mod.legacy_pak, mod.oodle)
    bulk = set()
    try:
        have = {p.replace('\\', '/').lstrip('/').replace('../../../', ''): p for p in pk.entries}
        for m in meshes:
            stem = m.path[:-len('.uasset')]
            for ext in ('.uasset', '.uexp', '.ubulk'):
                src = have.get(stem + ext)
                if src is None:
                    if ext == '.ubulk':
                        continue
                    raise RetargetError(f'{m.name}{ext} absent du .pak')
                f = os.path.join(dest, stem + ext)
                os.makedirs(os.path.dirname(f), exist_ok=True)
                open(f, 'wb').write(pk.read(src))
                if ext == '.ubulk':
                    bulk.add(stem + ext)
    finally:
        pk.close()
    log(f'  {len(meshes)} modèle(s) lu(s) directement dans le .pak (ancien format)')
    return bulk


def _hardlink_game(paks: str, dest: str, log):
    os.makedirs(dest, exist_ok=True)
    n = 0
    for f in os.listdir(paks):
        # Patch_ included: recent skins only exist there, and the game reads it over the base files.
        # Mods still win over it (checked after each extraction).
        if f.endswith('.utoc') or f.endswith('.ucas'):
            os.link(os.path.join(paks, f), os.path.join(dest, f)); n += 1
    log(f'  {n} fichiers du jeu liés (hardlinks, rien n\'est copié).')


def _work_root(paks: str) -> str:
    drive = os.path.splitdrive(paks)[0].upper()
    if drive == os.path.splitdrive(HERE)[0].upper():
        return os.path.join(os.path.dirname(HERE), 'work')
    return os.path.join(drive + '\\', 'mr_retarget_work')


def output_name(mod: ModInfo, target: str) -> str:
    base = re.sub(r'_9999999_P$', '', mod.base, flags=re.I)
    return f'{base}_to_{target}_9999999_P'


def run(retoc: Retoc, paks: str, mod: ModInfo, pairs: list[tuple[Mesh, Mesh]], install: bool, log=print,
        out_root: str | None = None) -> Result:
    if not pairs:
        raise RetargetError('Rien à faire.')
    target = pairs[0][1].skin
    name = output_name(mod, target)
    stamp = _dt.datetime.now().strftime('%Y%m%d_%H%M%S')
    work = os.path.join(_work_root(paks), stamp)
    warnings = []
    log(f'Dossier de travail : {work}')
    try:
        # 1. inputs
        log('1/6  Préparation (jeu + mod)…')
        inp = os.path.join(work, 'in'); _hardlink_game(paks, inp, log)
        modonly = os.path.join(work, 'modonly'); os.makedirs(modonly)
        for p in ([] if mod.legacy_pak else mod.files.values()):
            shutil.copy2(p, inp); shutil.copy2(p, modonly)
        plain = None
        if mod.extra:            # mods it takes materials from: without them those references would be lost
            plain = os.path.join(work, 'plain'); _hardlink_game(paks, plain, lambda *a: None)
            for p in mod.files.values():
                os.link(os.path.join(inp, os.path.basename(p)), os.path.join(plain, os.path.basename(p)))
            for x in mod.extra:
                for p in x.values():
                    q = '!!!0_' + os.path.basename(p)     # sorts first: the mod's own files win over it
                    if q.endswith('.bak_repak'):
                        q = q[:-len('.bak_repak')] + '.pak'
                    shutil.copy2(p, os.path.join(inp, q))
                log(f'  + {os.path.splitext(os.path.basename(x["utoc"]))[0]} (fournit des matériaux à ce mod)')
        for g in ('global.utoc', 'global.ucas'):
            shutil.copy2(os.path.join(paks, g), modonly)

        # 2. extract
        log('2/6  Extraction des meshes…')
        filters = []
        for s, t in pairs:
            filters += ['--filter', s.path]
        leg = os.path.join(work, 'legacy'); legm = os.path.join(work, 'legacy_modonly')
        if mod.legacy_pak:
            legm = legg = None
            mod_bulk = _legacy_extract(mod, [s for s, _ in pairs], leg, log)
        else:
            retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION, *filters, inp, leg)
            if plain:                # the mod's own 3D model must still be the one extracted, not the other mod's
                legp = os.path.join(work, 'legacy_plain')
                retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION, *filters, plain, legp)
                for s, _ in pairs:
                    a_, b_ = (os.path.join(d, s.path[:-7] + '.uexp') for d in (leg, legp))
                    if os.path.exists(b_) and open(a_, 'rb').read() != open(b_, 'rb').read():
                        raise RetargetError(f'{s.name} : le modèle extrait est celui d\'un autre mod')
            try:
                retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION, *filters, modonly, legm)
            except RetargetError:
                # some meshes reference game packages and cannot be converted without the game (retoc panics):
                # check against the vanilla version instead
                log('  (contrôle « mod seul » impossible pour ce mod : comparaison avec la version du jeu à la place)')
                legm = None
                gameonly = os.path.join(work, 'gameonly'); _hardlink_game(paks, gameonly, lambda *a: None)
                legg = os.path.join(work, 'legacy_game')
                try:
                    retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION, *filters, gameonly, legg)
                except RetargetError:
                    legg = None
            mod_bulk = {l.split('../../../', 1)[1].strip() for l in retoc.run('list', '--path', mod.files['utoc']).splitlines()
                        if 'BulkData' in l and '../../../' in l}
        tfilters = []
        for s, t in pairs:
            tfilters += ['--filter', t.path]
        legt = os.path.join(work, 'legacy_target')
        retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION, *tfilters, inp, legt)

        # 3. retarget
        log('3/6  Renommage vers le skin ' + target + '…')
        outl = os.path.join(work, 'out_legacy')
        for s, t in pairs:
            sp = os.path.join(leg, s.path[:-7]); mp = os.path.join(legm, s.path[:-7]) if legm else None; tp = os.path.join(legt, t.path[:-7])
            for ext in ('.uasset', '.uexp'):
                if not os.path.exists(sp + ext):
                    raise RetargetError(f'{s.name}{ext} non extrait')
            if legm:
                if open(sp + '.uexp', 'rb').read() != open(mp + '.uexp', 'rb').read():
                    raise RetargetError(f'{s.name} : la version extraite n\'est pas celle du mod')
            elif legg and os.path.exists(os.path.join(legg, s.path[:-7]) + '.uexp'):
                if open(sp + '.uexp', 'rb').read() == open(os.path.join(legg, s.path[:-7]) + '.uexp', 'rb').read():
                    raise RetargetError(f'{s.name} : la version extraite est celle du jeu, pas celle du mod')
            data = open(sp + '.uasset', 'rb').read()
            a = Asset(data)
            a.check_layout(os.path.getsize(sp + '.uexp'))
            has_own_bulk = (s.path[:-7] + '.ubulk') in mod_bulk
            if a.data_resources() and not has_own_bulk:
                raise RetargetError(f'{s.name} : le mesh dépend d\'un .ubulk du jeu (non géré)')
            if a.unknown_imports():
                log(f'  note : {s.name} a {a.unknown_imports()} référence(s) introuvable(s) dans le jeu (déjà le cas dans le mod d\'origine).')
            sk = a.skeleton()
            if os.path.exists(tp + '.uasset'):
                tsk = Asset(open(tp + '.uasset', 'rb').read()).skeleton()
                sk_path = 'Marvel/Content/' + sk.split('.')[0][len('/Game/'):] + '.uasset' if sk else ''
                if sk and tsk and sk != tsk and sk_path in mod.other_paths:
                    log(f'  squelette personnalisé fourni par le mod d\'origine ({sk.split(".")[-1]}) : OK tant que le mod d\'origine reste installé')
                elif sk and tsk and sk != tsk:
                    w = f'{s.name} utilise le squelette {sk} mais le skin {target} utilise {tsk} : risque de déformation.'
                    warnings.append(w); log('  ATTENTION : ' + w)
                else:
                    log(f'  squelette OK ({(sk or "?").split(".")[-1]})')
            new, changes = retarget_asset(data, s, t)
            dp = os.path.join(outl, t.path[:-7])
            os.makedirs(os.path.dirname(dp), exist_ok=True)
            open(dp + '.uasset', 'wb').write(new)
            shutil.copy2(sp + '.uexp', dp + '.uexp')
            if has_own_bulk:
                shutil.copy2(sp + '.ubulk', dp + '.ubulk')
            log(f'  {s.name} → {t.name}')
            for c in changes:
                log('     ' + c)

        # 3b. skin blueprints: clear the material overrides they force on the (now replaced) mesh
        hero = pairs[0][1].hero
        bps = [f'Marvel/Content/Marvel/Characters/{hero}/{target}/{target}_{k}' for k in ('ShowBP', 'ChildBP')]
        bps = [b for b in bps if b + '.uasset' not in mod.other_paths]
        # Disabled: the game rejects the patched blueprint ("Bad import index") and crashes
        # on the profile screen. Kept for reference until the soft path format is understood.
        if not PATCH_SKIN_BP:
            bps = []
        bp_done = []
        if bps:
            legb = os.path.join(work, 'legacy_bp')
            try:
                retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION,
                          *sum((['--filter', b + '.'] for b in bps), []), inp, legb)
            except RetargetError:
                legb = None
            for b in bps:
                src = os.path.join(legb, b) if legb else None
                if not src or not os.path.exists(src + '.uasset'):
                    continue
                ua = open(src + '.uasset', 'rb').read()
                new, cleared = patch_skin_bp(ua, open(src + '.uexp', 'rb').read(), hero, target)
                if not cleared:
                    continue
                dp = os.path.join(outl, b); os.makedirs(os.path.dirname(dp), exist_ok=True)
                open(dp + '.uasset', 'wb').write(ua); open(dp + '.uexp', 'wb').write(new)
                if os.path.exists(src + '.ubulk'):
                    shutil.copy2(src + '.ubulk', dp + '.ubulk')
                bp_done.append(b)
                log(f'  {os.path.basename(b)} : {len(cleared)} matériau(x) imposé(s) retiré(s) ({", ".join(sorted(set(cleared)))})')

        # 3d. materials the skin blueprints force on the target skin's slots (lobby / hero profile): they were meant
        # for the vanilla mesh's slots and land on the wrong pieces of the moved one. The copy gets a stand-in for
        # each forced material, under its name, holding the material the moved mesh has at that slot.
        if FAKE_FORCED_MATERIALS:
            try:
                fakes = _fake_forced_materials(retoc, work, inp, outl, legt, pairs, mod, log)
            except Exception as ex:       # never fail a move for this: the copy just keeps the old behaviour
                fakes = []
                log(f'  matériaux imposés : non corrigés ({ex})')
            if fakes:
                log(f'  {len(fakes)} matériau(x) imposé(s) par le skin remplacé(s) : ' + ', '.join(f.rsplit('/', 1)[1] for f in fakes))

        # 3c. classic .pak mod: its other files (materials, textures…) go into the copy too. A package in the
        # IoStore copy cannot load one that only lives in a classic .pak: the game would show its default grey.
        if mod.legacy_pak:
            n = _legacy_extract_rest(mod, {s.path[:-7] for s, _ in pairs}, outl)
            if n:
                log(f'  {n} fichier(s) du mod (matériaux, textures…) ajouté(s) à la copie')

        # 4. pack
        log('4/6  Recompression (IoStore)…')
        pack = os.path.join(work, 'pack'); os.makedirs(pack)
        utoc = os.path.join(pack, name + '.utoc')
        retoc.run('to-zen', '--version', UE_VERSION, outl, utoc)
        std = mod.files['pak'] if not mod.legacy_pak and sha256(mod.files['pak']) == STANDARD_PAK_SHA256 else STANDARD_PAK
        shutil.copyfile(std, os.path.join(pack, name + '.pak'))
        log('  .pak remplacé par le .pak standard chiffré.')

        # 5. verify
        log('5/6  Vérification…')
        if 'verified' not in retoc.run('verify', utoc):
            raise RetargetError('retoc verify a échoué')
        ver = os.path.join(work, 'verify_in'); _hardlink_game(paks, ver, lambda *_: None)
        for p in ([] if mod.legacy_pak else list(mod.files.values())) + [os.path.join(pack, name + e) for e in ('.utoc', '.ucas')]:
            shutil.copy2(p, ver)
        for x in mod.extra:      # same inputs as the extraction, so the references read back the same
            for p in x.values():
                q = '!!!0_' + os.path.basename(p)
                shutil.copy2(p, os.path.join(ver, q[:-len('.bak_repak')] + '.pak' if q.endswith('.bak_repak') else q))
        vleg = os.path.join(work, 'verify')
        retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION, *tfilters, ver, vleg)
        strip = lambda imps: sorted((e['class_pkg'], e['cls'], e['name']) for e in imps)
        for s, t in pairs:
            a = os.path.join(outl, t.path[:-7]); b = os.path.join(vleg, t.path[:-7])
            if open(a + '.uexp', 'rb').read() != open(b + '.uexp', 'rb').read():
                raise RetargetError(f'{t.name} : données différentes après recompression')
            if not _same_refs(mod, Asset(open(a + '.uasset', 'rb').read()).imports(),
                              Asset(open(b + '.uasset', 'rb').read()).imports(), strip):
                ia = strip(Asset(open(a + '.uasset', 'rb').read()).imports())
                ib = strip(Asset(open(b + '.uasset', 'rb').read()).imports())
                diff = [x for x in ia if x not in ib][:4] + [('→',) + x for x in ib if x not in ia][:4]
                raise RetargetError(f'{t.name} : références différentes après recompression {diff}')
            log(f'  {t.name} : identique à l\'original, références OK')
        if bp_done:
            vbp = os.path.join(work, 'verify_bp')
            retoc.run('to-legacy', '--no-shaders', '--version', UE_VERSION, *sum((['--filter', b + '.'] for b in bp_done), []), ver, vbp)
            for b in bp_done:
                if open(os.path.join(outl, b) + '.uexp', 'rb').read() != open(os.path.join(vbp, b) + '.uexp', 'rb').read():
                    raise RetargetError(f'{os.path.basename(b)} : données différentes après recompression')
                log(f'  {os.path.basename(b)} : correction présente après recompression')

        # 6. output / install
        log('6/6  Copie du résultat…')
        out_dir = os.path.join(out_root or default_out_root(mod, paks), f'Version skin {target}')
        os.makedirs(out_dir, exist_ok=True)
        files = []
        for e in ('.pak', '.utoc', '.ucas'):
            shutil.copy2(os.path.join(pack, name + e), out_dir); files.append(os.path.join(out_dir, name + e))
        log(f'  copie : {out_dir}')
        if install:
            mods = os.path.join(paks, '~mods'); os.makedirs(mods, exist_ok=True)
            for f in files:
                shutil.copy2(f, mods)
            log(f'  installé dans {mods}')
            ensure_original_installed(mod, mods, log, warnings)
        return Result(out_dir=out_dir, files=files, installed=install, warnings=warnings)
    finally:
        if not os.environ.get("MR_KEEP_WORK"):
            shutil.rmtree(work, ignore_errors=True)


def default_out_root(mod: ModInfo, paks: str) -> str:
    """Next to the mod, unless the mod sits in ~mods (never write results there)."""
    d = os.path.dirname(os.path.abspath(mod.utoc))
    if os.path.normcase(d) == os.path.normcase(os.path.join(paks, '~mods')):
        return os.path.join(os.path.expanduser('~'), 'Documents', 'SkinShift', mod.base)
    return d


def ensure_original_installed(mod: ModInfo, mods: str, log, warnings):
    """The new mod needs the original mod's materials: make sure its 3 files are in ~mods."""
    here = {e: os.path.join(mods, os.path.basename(p)) for e, p in mod.files.items()}
    if os.path.normcase(os.path.dirname(mod.utoc)) == os.path.normcase(mods):
        return
    missing = [e for e, p in here.items() if not os.path.exists(p)]
    present_differs = [e for e, p in here.items() if os.path.exists(p) and sha256(p) != sha256(mod.files[e])]
    if present_differs:
        w = f'Le mod d\'origine dans ~mods est différent de celui choisi ({", ".join(present_differs)}) : pas touché.'
        warnings.append(w); log('  ATTENTION : ' + w)
        return
    for e in missing:
        shutil.copy2(mod.files[e], mods)
    if missing:
        log(f'  mod d\'origine complété dans ~mods ({", ".join(missing)}).')
    else:
        log('  mod d\'origine déjà installé (nécessaire pour les matériaux).')


def incomplete_mods(mods: str) -> list[str]:
    if not os.path.isdir(mods):
        return []
    bases, disabled = {}, set()
    for f in os.listdir(mods):
        b, e = os.path.splitext(f)
        if e.lower() in ('.pak', '.utoc', '.ucas'):
            bases.setdefault(b, set()).add(e.lower())
        elif e.lower() in ('.bak_repak', '.disabled', '.bak'):
            disabled.add(b)  # switched off on purpose by a mod manager (repak-x renames the .pak)
    def legacy_pak(b, es):
        # a .pak alone holding real content (audio, voices, UI…) is a classic pak mod: complete on its own
        return es == {'.pak'} and os.path.getsize(os.path.join(mods, b + '.pak')) > 4096
    return sorted(b for b, es in bases.items()
                  if es != {'.pak', '.utoc', '.ucas'} and b not in disabled and not legacy_pak(b, es))


if __name__ == '__main__':
    import argparse
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser()
    ap.add_argument('utoc'); ap.add_argument('target'); ap.add_argument('--no-install', action='store_true')
    ap.add_argument('--paks'); ap.add_argument('--retoc', default=DEFAULT_RETOC)
    a = ap.parse_args()
    paks = a.paks or find_paks_dirs()[0]
    rt = Retoc(a.retoc)
    mod = scan_mod(rt, a.utoc)
    print(f'mod : héros {mod.hero}, skin {mod.skin}, meshes {[m.name for m in mod.meshes]}')
    game = GameIndex(rt, paks)
    pairs, problems = plan_mapping(mod, game, a.target)
    for p in problems:
        print('problème :', p)
    if problems:
        sys.exit(1)
    shared = galacta_shared([t.pkg for _, t in pairs])
    for mesh, skins in shared.items():
        print(f'info : {mesh.rsplit("/", 1)[-1]} est aussi affiché par les skins {sorted(skins)}')
    r = run(rt, paks, mod, pairs, install=not a.no_install)
    print('OK', r)
