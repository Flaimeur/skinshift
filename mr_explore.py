"""SkinShift mod explorer: list what a mod contains and decode it (textures, meshes, Wwise audio, text).

Everything is read from a private extraction of the mod (retoc to-legacy with the game as context, retoc unpack for
raw files, mr_pak for legacy .pak mods). Nothing in the game folder is changed.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import struct
import subprocess
import tempfile

import mr_core as core

HERE = os.path.dirname(os.path.abspath(__file__))
VGMSTREAM = os.path.join(os.path.expanduser('~'), 'Tools', 'vgmstream', 'vgmstream-cli.exe')
NOWIN = 0x08000000 if os.name == 'nt' else 0

# ----------------------------------------------------------------------------------------------- categories
KINDS = [  # (key, label) in display order
    ('mesh', 'Modèles 3D'),
    ('texture', 'Textures'),
    ('ui', 'Interface'),
    ('audio', 'Audio'),
    ('material', 'Matériaux'),
    ('data', 'Données / texte'),
    ('other', 'Autres'),
]
TEXT_EXT = {'.json', '.ini', '.txt', '.xml', '.csv', '.lua', '.cfg'}


def kind_of(path: str, cls: str | None = None) -> str:
    p = path.replace('\\', '/')
    low = p.lower()
    name = os.path.basename(p)
    ext = os.path.splitext(low)[1]
    if ext in ('.bnk', '.wem') or '/wwiseaudio/' in low:
        return 'audio'
    if ext in TEXT_EXT or ext == '.locres':
        return 'data'
    if cls in ('SkeletalMesh', 'StaticMesh') or re.match(r'^(SK|SM)_', name):
        return 'mesh' if not re.search(r'(Skeleton|PhysicsAsset|_PA)\.', name) else 'other'
    if cls and cls.startswith('Texture') or (cls is None and re.match(r'^(T|img|item|Tex)_', name, re.I)):
        return 'ui' if '/ui/' in low else 'texture'
    if cls and 'Material' in cls or re.match(r'^(MI|M|MF)_', name):
        return 'material'
    if cls and ('DataTable' in cls or 'StringTable' in cls or 'CurveTable' in cls):
        return 'data'
    if cls and ('Ak' in cls or 'Sound' in cls):
        return 'audio'
    return 'other'


class Item:
    def __init__(self, path, kind, file=None, cls=None, size=0):
        self.path, self.kind, self.file, self.cls, self.size = path, kind, file, cls, size

    @property
    def name(self):
        return os.path.basename(self.path)

    def __repr__(self):
        return f'<{self.kind} {self.path}>'


# ----------------------------------------------------------------------------------------------- extraction
class Contents:
    """Extracted contents of one mod (all its files: .pak/.utoc/.ucas)."""

    def __init__(self, retoc: core.Retoc, paks: str, files: dict, oodle: str, log=print):
        self.retoc, self.paks, self.files, self.oodle, self.log = retoc, paks, files, oodle, log
        self.dir = tempfile.mkdtemp(prefix='skinshift_explore_')
        self.items: list[Item] = []
        self.inp = None
        self.extra = os.path.join(self.dir, 'extra')
        self.tex_cache = {}
        self.tex_from = {}               # material -> picture file its colour came from
        self.tri_tex = None              # of the last model read: that file for each triangle
        self.missing = set()

    def _rel(self, pkg):
        return 'Marvel/Content/' + pkg[len('/Game/'):] + '.uasset' if pkg and pkg.startswith('/Game/') else None

    def _local(self, rel):
        # classic .pak mods are unpacked under out/pak
        for root in (os.path.join(self.dir, 'out'), os.path.join(self.dir, 'out', 'pak'), self.extra):
            f = os.path.join(root, rel)
            if os.path.exists(f):
                return f
        return None

    def prefetch(self, pkgs):
        """Extract several game packages in one retoc run (much faster than one by one)."""
        rels = [r for r in {self._rel(p) for p in pkgs} if r and not self._local(r)]
        if not rels:
            return
        if not self.inp:
            self.inp = os.path.join(self.dir, 'in')
            core._hardlink_game(self.paks, self.inp, lambda *a: None)
            for f in self.files.values():
                shutil.copy2(f, self.inp)
        for i in range(0, len(rels), 120):
            try:
                self.retoc.run('to-legacy', '--no-shaders', '--version', core.UE_VERSION,
                               *sum((['--filter', r[:-7] + '.'] for r in rels[i:i + 120]), []), self.inp, self.extra)
            except core.RetargetError:
                pass

    def package_file(self, pkg: str) -> str | None:
        """Local legacy .uasset for a /Game/... package (mod first, then game), extracting it if needed."""
        rel = 'Marvel/Content/' + pkg[len('/Game/'):] + '.uasset' if pkg.startswith('/Game/') else None
        if not rel:
            return None
        f = self._local(rel)
        if f:
            return f
        if rel in self.missing:          # one retoc run each: never ask twice
            return None
        if not self.inp:
            self.inp = os.path.join(self.dir, 'in')
            core._hardlink_game(self.paks, self.inp, lambda *a: None)
            for f in self.files.values():
                shutil.copy2(f, self.inp)
        try:
            self.retoc.run('to-legacy', '--no-shaders', '--version', core.UE_VERSION, '--filter', rel[:-7] + '.',
                           self.inp, self.extra)
        except core.RetargetError:
            pass
        f = os.path.join(self.extra, rel)
        if os.path.exists(f):
            return f
        self.missing.add(rel)
        return None

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def by_kind(self, kind):
        return [i for i in self.items if i.kind == kind]

    def load(self):
        out = os.path.join(self.dir, 'out')
        os.makedirs(out)
        if 'utoc' in self.files:
            self._load_iostore(out)
        pak = self.files.get('pak')
        if pak and os.path.getsize(pak) > 4096:
            self._load_legacy_pak(pak, out)
        self.items.sort(key=lambda i: (i.kind, i.path.lower()))
        return self

    def _load_iostore(self, out):
        utoc = self.files['utoc']
        listing = self.retoc.run('list', '--path', utoc)
        pkgs, raws = [], []
        for line in listing.splitlines():
            if '../../../' not in line:
                continue
            p = line.split('../../../', 1)[1].strip()
            if p.endswith('.uasset') or p.endswith('.umap'):
                pkgs.append(p)
            elif not (p.endswith('.uexp') or p.endswith('.ubulk') or p.endswith('.uptnl')):
                raws.append(p)
        if pkgs:
            inp = os.path.join(self.dir, 'in')
            core._hardlink_game(self.paks, inp, lambda *a: None)
            for f in self.files.values():
                shutil.copy2(f, inp)
            # filters on the command line: batches, to stay under the Windows length limit
            batch, size = [], 0
            batches = []
            for p in pkgs:
                f = p.rsplit('.', 1)[0] + '.'
                batch.append(f); size += len(f) + 12
                if size > 20000:
                    batches.append(batch); batch, size = [], 0
            if batch:
                batches.append(batch)
            for b in batches:
                try:
                    self.retoc.run('to-legacy', '--no-shaders', '--version', core.UE_VERSION,
                                   *sum((['--filter', f] for f in b), []), inp, out)
                except core.RetargetError as e:
                    self.log(f'  extraction partielle : {e}')
            self.inp = inp
            for p in pkgs:
                f = os.path.join(out, p)
                cls = None
                if os.path.exists(f):
                    try:
                        cls = main_class(open(f, 'rb').read())
                    except Exception:
                        pass
                self.items.append(Item(p, kind_of(p, cls), f if os.path.exists(f) else None, cls,
                                       _size(f) + _size(f[:-7] + '.uexp') + _size(f[:-7] + '.ubulk')))
        if raws:
            raw = os.path.join(self.dir, 'raw')
            try:
                self.retoc.run('unpack', utoc, raw)
            except core.RetargetError as e:
                self.log(f'  fichiers bruts non extraits : {e}')
            for p in raws:
                f = _find(raw, p)
                self.items.append(Item(p, kind_of(p), f, None, _size(f)))

    def _load_legacy_pak(self, pak, out):
        import mr_pak
        try:
            pk = mr_pak.Pak(pak, self.oodle)
        except Exception as e:
            self.log(f'  .pak illisible : {e}')
            return
        root = os.path.join(out, 'pak')

        def local(q):          # never outside the extraction folder, whatever the path stored in the .pak
            parts = [x for x in q.replace('\\', '/').split('/') if x not in ('', '.', '..') and ':' not in x]
            return os.path.join(root, *parts) if parts else None
        for p in pk.entries:
            if p.endswith('.uexp') or p.endswith('.ubulk'):
                continue
            f = local(p)
            if not f:
                continue
            os.makedirs(os.path.dirname(f), exist_ok=True)
            try:
                for q in (p, p[:-7] + '.uexp', p[:-7] + '.ubulk') if p.endswith('.uasset') else (p,):
                    if q in pk.entries:
                        open(local(q), 'wb').write(pk.read(q))
            except Exception as e:
                self.log(f'  {p} : {e}')
                continue
            cls = None
            if p.endswith('.uasset'):
                try:
                    cls = main_class(open(f, 'rb').read())
                except Exception:
                    pass
            self.items.append(Item(p, kind_of(p, cls), f, cls, _size(f)))


def _size(f):
    try:
        return os.path.getsize(f) if f else 0
    except OSError:
        return 0


def _find(root, rel):
    if not os.path.isdir(root):
        return None
    tail = rel.replace('\\', '/').split('/')
    for r, _, fs in os.walk(root):
        if tail[-1] in fs:
            cand = os.path.join(r, tail[-1])
            if cand.replace('\\', '/').endswith('/'.join(tail[-3:])) or len(tail) < 3:
                return cand
    return None


def main_class(uasset: bytes) -> str | None:
    a = core.Asset(uasset)
    imps = a.imports()
    exps = a.exports()
    best = max(exps, key=lambda e: e['size']) if exps else None
    for e in sorted(exps, key=lambda e: -e['size']):
        c = e['cls']
        if c < 0:
            name = imps[-c - 1]['name']
            if not name.startswith('Default__'):
                return name
    return None


def _uexp(f):
    return f[:-7] + '.uexp'


# ----------------------------------------------------------------------------------------------- data resources
def data_resources(a: core.Asset):
    """UE5 data resource table: list of dicts (flags, offset, size, raw)."""
    if a.data_resource_off <= 0:
        return []
    d = a.d
    ver, n = struct.unpack_from('<ii', d, a.data_resource_off)
    out = []
    p = a.data_resource_off + 8
    for _ in range(n):
        flags, off, dup, size, raw, outer, legacy = struct.unpack_from('<IqqqqiI', d, p)
        out.append(dict(flags=flags, off=off, size=size, raw=raw, legacy=legacy))
        p += 44
    return out


BULK_SEPARATE = 0x0100    # BULKDATA_PayloadInSeperateFile
BULK_OPTIONAL = 0x0800    # BULKDATA_OptionalPayload: in the .uptnl (biggest size of some pictures)
BULK_AT_END = 0x0001      # BULKDATA_PayloadAtEndOfFile


def bulk_bytes(f: str, a: core.Asset, uexp: bytes, res: dict) -> bytes | None:
    if res['legacy'] & BULK_SEPARATE:
        b = f[:-7] + ('.uptnl' if res['legacy'] & BULK_OPTIONAL else '.ubulk')
        if not os.path.exists(b):
            return None
        with open(b, 'rb') as fh:
            fh.seek(res['off'])
            return fh.read(res['size'])
    # inline payloads: offset inside the .uexp; end-of-file payloads: offset from the start of the .uasset
    o = res['off'] - len(a.d) if (res['legacy'] & BULK_AT_END and res['off'] >= len(a.d)) else res['off']
    if 0 <= o and o + res['size'] <= len(uexp):
        return uexp[o:o + res['size']]
    return None


# ----------------------------------------------------------------------------------------------- textures
DXGI = {'PF_BC7': (98, 16), 'PF_DXT5': (77, 16), 'PF_DXT1': (71, 8), 'PF_BC5': (83, 16), 'PF_BC4': (80, 8),
        'PF_BC6H': (95, 16), 'PF_DXT3': (74, 16)}
RAW = {'PF_B8G8R8A8': ('RGBA', 4, 'BGRA'), 'PF_R8G8B8A8': ('RGBA', 4, 'RGBA'), 'PF_G8': ('L', 1, 'L'),
       'PF_R8': ('L', 1, 'L')}


def texture_info(f: str):
    """(format, [(w, h, bytes or None)], asset) for every mip of a cooked UTexture2D."""
    ua = open(f, 'rb').read(); a = core.Asset(ua)
    uexp = open(_uexp(f), 'rb').read()
    i = uexp.find(b'PF_')
    if i < 0:
        raise ValueError('pas une texture')
    n = struct.unpack_from('<i', uexp, i - 4)[0]
    fmt = uexp[i:i + n - 1].decode('latin1')
    p = i + n
    tw, th = struct.unpack_from('<II', uexp, i - 16)
    res = data_resources(a)
    # after the format string: FirstMipToSerialize (i32), [bool], NumMips (i32), then per mip:
    # resource index (i32), SizeX, SizeY, SizeZ
    # after the format string: FirstMipToSerialize (i32), NumMips (i32), then per mip: bulk data (resource index,
    # followed by the payload itself when it is inline) and SizeX, SizeY, SizeZ
    def parse(q):
        nm = struct.unpack_from('<i', uexp, q)[0]
        if not 0 < nm <= 16:
            return None
        q += 4; mips = []
        for lv in range(nm):
            if q + 4 > len(uexp):
                return None
            ri = struct.unpack_from('<i', uexp, q)[0]; q += 4
            if not 0 <= ri < len(res):
                return None
            r = res[ri]; data = None
            if r['legacy'] & BULK_SEPARATE:
                data = bulk_bytes(f, a, uexp, r)
            elif not (r['legacy'] & BULK_AT_END):
                data = uexp[q:q + r['size']]; q += r['size']
            else:
                data = bulk_bytes(f, a, uexp, r)
            if q + 12 > len(uexp):
                return None
            w, h, z = struct.unpack_from('<iii', uexp, q); q += 12
            if w == h == z == 0:
                w, h, z = max(tw >> lv, 1), max(th >> lv, 1), 1
            if not (0 < w <= 16384 and 0 < h <= 16384 and z == 1):
                return None
            mips.append((w, h, data))
        return mips
    for skip in (4, 8, 5):
        m = parse(p + skip)
        if m:
            return fmt, m
    return fmt, []


def _mip_size(fmt, w, h):
    if fmt in DXGI:
        return ((w + 3) // 4) * ((h + 3) // 4) * DXGI[fmt][1]
    if fmt in RAW:
        return w * h * RAW[fmt][1]
    return -1


def decode_mip(fmt, w, h, data):
    from PIL import Image
    if fmt in RAW:
        mode, _, raw = RAW[fmt]
        return Image.frombytes(mode, (w, h), data[:w * h * RAW[fmt][1]], 'raw', raw).convert('RGBA')
    if fmt not in DXGI:
        raise ValueError(f'format {fmt} non géré')
    dx, _ = DXGI[fmt]
    need = _mip_size(fmt, w, h)
    data = data[:need]
    hdr = (b'DDS ' + struct.pack('<7I44x', 124, 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000, h, w, len(data), 0, 1)
           + struct.pack('<2I4s5I', 32, 4, b'DX10', 0, 0, 0, 0, 0)
           + struct.pack('<5I', 0x1000, 0, 0, 0, 0)
           + struct.pack('<5I', dx, 3, 0, 1, 0))
    im = Image.open(io.BytesIO(hdr + data))
    im = im.convert('RGBA')
    if fmt in ('PF_BC5',):  # normal maps: rebuild a visible blue channel
        r, g, b, _ = im.split()
        im = Image.merge('RGBA', (r, g, Image.new('L', im.size, 255), Image.new('L', im.size, 255)))
    return im


def decode_texture(f: str, max_side=2048):
    """(image, info text). Picks the biggest mip that has data and is not larger than max_side."""
    fmt, mips = texture_info(f)
    if not mips:
        raise ValueError('mips introuvables')
    full = mips[0]
    usable = [(w, h, d) for w, h, d in mips if d and len(d) >= _mip_size(fmt, w, h) > 0]
    if usable:
        small = [m for m in usable if max(m[0], m[1]) <= max_side]
        w, h, data = small[0] if small else usable[-1]
        im = decode_mip(fmt, w, h, data)
        if max(im.size) > max_side:
            im.thumbnail((max_side, max_side))
        return im, f'{full[0]}×{full[1]} · {fmt[3:]} · {len(mips)} mip(s)'
    raise ValueError(f'aucun mip lisible ({fmt})')


# ----------------------------------------------------------------------------------------------- audio
def bank_sounds(data: bytes):
    """[(wem id, bytes)] from a Wwise .bnk (DIDX + DATA sections)."""
    secs = {}; i = 0
    while i + 8 <= len(data):
        tag = data[i:i + 4]; n = struct.unpack_from('<I', data, i + 4)[0]
        secs[tag] = (i + 8, n); i += 8 + n
    if b'DIDX' not in secs or b'DATA' not in secs:
        return []
    o, n = secs[b'DIDX']; do = secs[b'DATA'][0]
    out = []
    for j in range(o, o + n, 12):
        wid, off, sz = struct.unpack_from('<III', data, j)
        out.append((wid, (do + off, sz)))
    return out


def wem_to_wav(wem: bytes, wav_path: str):
    if not os.path.exists(VGMSTREAM):
        raise FileNotFoundError('vgmstream-cli introuvable (Tools\\vgmstream)')
    src = wav_path + '.wem'
    open(src, 'wb').write(wem)
    try:
        r = subprocess.run([VGMSTREAM, '-o', wav_path, src], capture_output=True, text=True, creationflags=NOWIN)
        if r.returncode != 0 or not os.path.exists(wav_path):
            raise RuntimeError((r.stderr or r.stdout or 'vgmstream a échoué').strip()[:200])
    finally:
        try:
            os.remove(src)
        except OSError:
            pass
    return wav_path


def wav_duration(path):
    import wave
    with wave.open(path) as w:
        return w.getnframes() / float(w.getframerate())


# ----------------------------------------------------------------------------------------------- text
def text_preview(item: Item, limit=200_000) -> str:
    f = item.file
    if not f:
        return '(fichier non extrait)'
    ext = os.path.splitext(f)[1].lower()
    if ext == '.locres':
        import mr_assets
        d = mr_assets._parse_locres(open(f, 'rb').read())
        lines = []
        for k, v in list(d.items())[:5000]:
            lines.append(f'{k} = {v}')
        return '\n'.join(lines)
    if ext in TEXT_EXT:
        return open(f, 'rb').read(limit).decode('utf-8', 'replace')
    if ext == '.uasset':
        a = core.Asset(open(f, 'rb').read())
        imps = a.imports()
        refs = sorted({a.import_path(imps, -i - 1) for i, e in enumerate(imps) if e['cls'] != 'Package'})
        strings = [n for n in a.names if n and not n.startswith('/Script/')]
        return (f'Classe : {item.cls or "?"}\n\nRéférences ({len(refs)}) :\n  ' + '\n  '.join(refs[:400])
                + f'\n\nNoms ({len(strings)}) :\n  ' + '\n  '.join(strings[:1500]))
    return f'{os.path.getsize(f)} octets'


# ----------------------------------------------------------------------------------------------- meshes
def _find_positions(d: bytes):
    """[(offset, count)] of FPositionVertexBuffer blocks: stride 12, count N, then bulk array (12, N, floats)."""
    out = []; j = 0; key = struct.pack('<i', 12)
    while True:
        j = d.find(key, j)
        if j < 0:
            break
        n = struct.unpack_from('<i', d, j + 4)[0] if j + 8 <= len(d) else 0
        if 50 < n < 3_000_000 and d[j + 8:j + 16] == struct.pack('<ii', 12, n) and j + 16 + n * 12 <= len(d):
            out.append((j + 16, n)); j += 16 + n * 12
        else:
            j += 1
    return out


def _find_indices(d: bytes, pos: int, n: int):
    import numpy as np
    for j in range(pos - 8, max(0, pos - 12_000_000), -1):
        es, m = struct.unpack_from('<ii', d, j)
        if es in (2, 4) and m % 3 == 0 and n <= m < n * 16 and j + 8 + m * es <= pos:
            dt = '<u2' if es == 2 else '<u4'
            head = np.frombuffer(d, dtype=dt, count=min(m, 3000), offset=j + 8)
            if head.max() < n and len(set(head[:300].tolist())) > 30:
                idx = np.frombuffer(d, dtype=dt, count=m, offset=j + 8)
                if idx.max() < n:
                    return idx.reshape(-1, 3).astype(np.int64)
    return None


def mesh_geometry(f: str):
    """(positions Nx3, triangles Mx3, info) for the most detailed LOD found in a cooked mesh."""
    import numpy as np
    for ext in ('.uexp', '.ubulk'):
        p = f[:-7] + ext
        if not os.path.exists(p):
            continue
        d = open(p, 'rb').read()
        for off, n in sorted(_find_positions(d), key=lambda x: -x[1]):
            pts = np.frombuffer(d, dtype='<f4', count=n * 3, offset=off).reshape(-1, 3).astype(np.float64)
            if not np.isfinite(pts).all() or np.abs(pts).max() > 1e5:
                continue
            tris = _find_indices(d, off - 16, n)
            if tris is not None:
                return pts, tris, f'{n:,} sommets · {len(tris):,} triangles'.replace(',', ' ')
    raise ValueError('géométrie introuvable')


def render_mesh(pts, tris, yaw=1.5708, pitch=0.0, size=640, zoom=1.0, bg=(20, 22, 29), tint=(1.0, 0.96, 0.9), colors=None):
    """Clay-style render with painter's algorithm (no GPU needed)."""
    import numpy as np
    from PIL import Image, ImageDraw
    c = (pts.min(0) + pts.max(0)) / 2; q = pts - c
    cy, sy = np.cos(yaw), np.sin(yaw); cp, sp = np.cos(pitch), np.sin(pitch)
    x = q[:, 0] * cy - q[:, 1] * sy; y = q[:, 0] * sy + q[:, 1] * cy; z = q[:, 2]
    z2 = z * cp - x * sp; x2 = z * sp + x * cp
    ext = max(np.ptp(pts, 0)) or 1.0
    scale = size * 0.9 / ext * zoom
    sx = size / 2 + y * scale; syy = size / 2 - z2 * scale
    a, b, cc = tris[:, 0], tris[:, 1], tris[:, 2]
    v0 = np.stack([x2[a], y[a], z2[a]], 1); v1 = np.stack([x2[b], y[b], z2[b]], 1); v2 = np.stack([x2[cc], y[cc], z2[cc]], 1)
    nrm = np.cross(v1 - v0, v2 - v0); nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-12
    light = np.array([-0.55, -0.35, 0.75]); light /= np.linalg.norm(light)
    shade = 0.22 + 0.78 * np.abs(nrm @ light)
    order = np.argsort(-(v0[:, 0] + v1[:, 0] + v2[:, 0]))
    im = Image.new('RGB', (size, size), bg); dr = ImageDraw.Draw(im)
    X = sx[tris]; Y = syy[tris]
    if colors is not None:
        cols = (shade[:, None] * 1.15 * colors * 255).clip(0, 255).astype(int)
    else:
        cols = (shade[:, None] * np.array(tint) * 235).clip(0, 255).astype(int)
    # skip triangles fully outside the image
    vis = (X.max(1) >= 0) & (X.min(1) < size) & (Y.max(1) >= 0) & (Y.min(1) < size)
    for k in order:
        if vis[k]:
            dr.polygon(((X[k, 0], Y[k, 0]), (X[k, 1], Y[k, 1]), (X[k, 2], Y[k, 2])), fill=tuple(cols[k]))
    return im


# ----------------------------------------------------------------------------------------------- mods folder
def ui_previews(retoc, paks: str, files: dict, oodle: str, dest: str, max_n: int = 8, size: int = 128) -> list[str]:
    """Small PNG pictures of the interface images (icons, portraits…) a mod changes, saved in dest. Returns their paths."""
    os.makedirs(dest, exist_ok=True)
    c = Contents(retoc, paks, files, oodle, log=lambda *a: None).load()
    out = []
    try:
        items = c.by_kind('ui') or c.by_kind('texture')
        for n, it in enumerate(items[:max_n]):
            if not it.file:
                continue
            try:
                im, _ = decode_texture(it.file, 512)
            except Exception:
                continue
            im.thumbnail((size, size))
            p = os.path.join(dest, f'{n:02d}.png')
            im.save(p)
            out.append(p)
    finally:
        c.close()
    return out


def list_mods(mods_dir: str) -> dict:
    """base name -> {'pak': .., 'utoc': .., 'ucas': ..} for every mod in ~mods, switched off ones included
    (their .bak_repak stands for the .pak), so a mod can be looked at before turning it on."""
    out = {}
    if not os.path.isdir(mods_dir):
        return out
    for f in os.listdir(mods_dir):
        b, e = os.path.splitext(f)
        e = e.lower().lstrip('.')
        if e in ('bak_repak', 'disabled'):
            e = 'pak'
        if e in ('pak', 'utoc', 'ucas'):
            out.setdefault(b, {})[e] = os.path.join(mods_dir, f)
    # a lone 416-byte pak with no utoc holds nothing
    return {b: fs for b, fs in out.items() if 'utoc' in fs or ('pak' in fs and os.path.getsize(fs['pak']) > 4096)}


# ----------------------------------------------------------------------------------------------- textured meshes
def _u32(d, j):
    return struct.unpack_from('<I', d, j)[0]


def mesh_uvs(d: bytes, pos_end: int, n: int):
    """UV channel 0 (N x 2) from the FStaticMeshVertexBuffer that follows the positions."""
    import numpy as np
    for k in range(0, 96):
        es, c = struct.unpack_from('<ii', d, pos_end + k)
        if c == n and es in (8, 16):
            q = pos_end + k + 8 + es * n          # after the tangents
            for k2 in range(0, 32):
                es2, c2 = struct.unpack_from('<ii', d, q + k2)
                # one element per UV channel (half: 4 bytes, float: 8 bytes), channels interleaved per vertex
                if es2 in (4, 8) and c2 % n == 0 and 1 <= c2 // n <= 8:
                    k = c2 // n; off = q + k2 + 8
                    raw = np.frombuffer(d, dtype=np.uint8, count=es2 * c2, offset=off).reshape(n, k * es2)[:, :es2]
                    uv = raw.copy().view('<f2' if es2 == 4 else '<f4').astype(np.float64).reshape(n, 2)
                    if np.isfinite(uv).all() and np.abs(uv).max() < 64:
                        return uv
            return None
    return None


def mesh_sections(d: bytes, idx_off: int, m: int):
    """[(material index, first index, triangles)] by chaining BaseIndex/NumTriangles before the index buffer.

    Sections can carry a lot of data (cloth, bone maps…): the search widens until a full chain is found."""
    import numpy as np
    t = m // 3

    def chain(j, reach):
        base, out, p = 0, [], j
        while True:
            b, n = _u32(d, p), _u32(d, p + 4)
            if b != base or not 0 < n <= t:
                return None
            mat = struct.unpack_from('<H', d, p - 2)[0] if p >= 2 else 0xFFFF
            if mat > 255:
                return None
            out.append((mat, b, n)); base += 3 * n
            if base == m:
                return out
            key = struct.pack('<I', base); q = d.find(key, p + 8, min(idx_off, p + reach))
            while q != -1 and not (0 < _u32(d, q + 4) <= t and base + 3 * _u32(d, q + 4) <= m):
                q = d.find(key, q + 1, min(idx_off, p + reach))
            if q == -1:
                return None
            p = q
    for back, reach in ((400_000, 60_000), (12_000_000, 60_000), (12_000_000, 2_000_000)):
        lo = max(2, idx_off - back)
        starts = []
        for sh in range(4):
            cnt = (idx_off - lo - sh) // 4
            if cnt < 2:
                continue
            u = np.frombuffer(d, dtype='<u4', count=cnt, offset=lo + sh)
            starts.append(np.nonzero((u[:-1] == 0) & (u[1:] > 0) & (u[1:] <= t))[0] * 4 + lo + sh)
        for j in np.sort(np.concatenate(starts)).tolist() if starts else ():
            s = chain(j, reach)
            if s:
                return s
    return None


SLOT_SIG = b'\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00'


def mesh_slots(a: core.Asset, d: bytes):
    """Material slots in order: [(material package path or None, slot name)]."""
    imps = a.imports()
    out = []
    j = d.find(SLOT_SIG, 0, 400_000)
    while j != -1:
        p = j - 12
        if p >= 0:
            mat, ni, nn = struct.unpack_from('<iII', d, p)
            if nn == 0 and ni < len(a.names) and (mat == 0 or -len(imps) <= mat < 0):
                path = None
                if mat < 0:
                    e = imps[-mat - 1]
                    path = a.import_path(imps, e['outer']) if e['outer'] < 0 else None
                out.append((path, a.names[ni]))
        j = d.find(SLOT_SIG, j + 1, 400_000)
    # an unnamed first entry that is no material (a physics asset…) is a misread: it would shift every slot
    if out and out[0][1] in ('', 'None') and '/Materials/' not in (out[0][0] or ''):
        out = out[1:]
    return out


COLOR_RE = re.compile(r'(_D$|_D_|_BC$|BaseColor|Diffuse|Albedo|_C$|_Color|_Col$|_Base$)', re.I)
NOT_COLOR = re.compile(r'(_N$|Normal|_ORM|_MRA|_M$|_S$|Mask|Rough|Spec|_AO|Emis|_ID$|Noise|Ramp|LUT|_E$)', re.I)


def material_color(c: 'Contents', mat_pkg: str, depth=0):
    """Small base colour image (PIL) for a material instance, following its parent if needed."""
    if not mat_pkg or depth > 3:
        return None
    if mat_pkg in c.tex_cache:
        return c.tex_cache[mat_pkg]
    res = None
    f = c.package_file(mat_pkg)
    if f:
        a = core.Asset(open(f, 'rb').read()); imps = a.imports()
        texs, parents = [], []
        for i, e in enumerate(imps):
            if e['cls'].startswith('Texture') and e['outer'] < 0:
                texs.append(a.import_path(imps, e['outer']))
            elif e['cls'] in ('MaterialInstanceConstant', 'Material') and e['outer'] < 0:
                parents.append(a.import_path(imps, e['outer']))
        texs.sort(key=lambda p: (0 if COLOR_RE.search(p.rsplit('/', 1)[-1]) else 1 if not NOT_COLOR.search(p.rsplit('/', 1)[-1]) else 2))
        for tp in texs[:3]:
            if NOT_COLOR.search(tp.rsplit('/', 1)[-1]) and len(texs) > 1:
                continue
            tf = c.package_file(tp)
            if tf:
                try:
                    im, _ = decode_texture(tf, 512)
                    res = im.convert('RGB')
                    c.tex_from[mat_pkg] = tf
                    break
                except Exception:
                    pass
        if res is None:
            for pp in parents:
                res = material_color(c, pp, depth + 1)
                if res is not None:
                    c.tex_from[mat_pkg] = c.tex_from.get(pp)
                    break
    c.tex_cache[mat_pkg] = res
    return res


def textured_model(c: 'Contents', f: str, log=print):
    """(pts, tris, tri_colors Mx3 0..1 or None, info) for a mesh, with colours sampled from its materials."""
    import numpy as np
    pts, tris, info = mesh_geometry(f)
    a = core.Asset(open(f, 'rb').read())
    cols = None
    for ext in ('.uexp', '.ubulk'):
        p = f[:-7] + ext
        if not os.path.exists(p):
            continue
        d = open(p, 'rb').read()
        hit = [(o, n) for o, n in _find_positions(d) if n == len(pts)]
        if not hit:
            continue
        off, n = hit[0]
        uv = mesh_uvs(d, off + n * 12, n)
        # index buffer position (search again for its offset)
        m = len(tris) * 3
        idx_off = None
        for j in range(off - 24, max(0, off - 12_000_000), -1):
            es, mm = struct.unpack_from('<ii', d, j)
            if es in (2, 4) and mm == m:
                idx_off = j; break
        secs = mesh_sections(d, idx_off, m) if idx_off else None
        hd = open(f[:-7] + '.uexp', 'rb').read()
        slots = mesh_slots(a, hd)
        if secs and slots and min(s[0] for s in secs) >= len(slots):    # some mods number their materials from 40
            first = min(s[0] for s in secs)
            secs = [(mi - first, base, nt) for mi, base, nt in secs]
        if uv is None or not secs:
            log(f'  textures : UV={uv is not None} sections={bool(secs)}')
            break
        cols = np.full((len(tris), 3), 0.78)
        keep = np.ones(len(tris), bool)
        tri_tex = np.full(len(tris), None, object)       # picture each triangle takes its colour from
        cen = uv[tris].mean(1)  # UV centre of each triangle
        mats = [slots[mi][0] for mi, _, _ in secs if mi < len(slots) and slots[mi][0]]
        c.prefetch(mats)
        refs = []
        for mp in mats:
            mf = c._local(c._rel(mp)) if c._rel(mp) else None
            if mf:
                ma = core.Asset(open(mf, 'rb').read()); mi_ = ma.imports()
                refs += [ma.import_path(mi_, e['outer']) for e in mi_
                         if e['outer'] < 0 and (e['cls'].startswith('Texture') or e['cls'] in ('MaterialInstanceConstant', 'Material'))]
        c.prefetch(refs)
        for mi, base, nt in secs:
            name = slots[mi][1] if mi < len(slots) else ''
            if re.search(r'(Hide|DUMMY|Shadow|Tear|Wet|Occlusion)', name + ' ' + str(slots[mi][0] if mi < len(slots) else ''), re.I):
                keep[base // 3:base // 3 + nt] = False
                continue
            t0 = base // 3
            mat = slots[mi][0] if mi < len(slots) else None
            img = material_color(c, mat) if mat else None
            if img is None:
                continue
            arr = np.asarray(img.resize((256, 256)), dtype=np.float64) / 255.0
            u = cen[t0:t0 + nt]
            x = ((u[:, 0] % 1.0) * 255).astype(int); y = ((u[:, 1] % 1.0) * 255).astype(int)
            cols[t0:t0 + nt] = arr[y, x]
            tri_tex[t0:t0 + nt] = c.tex_from.get(mat)
        tris, cols = tris[keep], cols[keep]
        c.tri_tex = tri_tex[keep]
        break
    return pts, tris, cols, info
