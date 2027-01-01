"""Interface creator engine: swap images of the game's interface (portraits, icons, kill banners…) for the
player's own pictures, and pack them as a mod.

Only the pixels change: each new picture is resized to the original's size and written in the original's
format (uncompressed BGRA or DXT1/DXT5, which Pillow encodes), over the original bytes. The package keeps the
same size and headers, so nothing else in it has to be rewritten.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import threading
import time

from PIL import Image

import mr_core as core
import mr_explore

UI_MARK = '/UI/Textures/'
GROUPS = [   # (label, folder part of the path); the first matching one wins
    ('Portraits de sélection', '/HeroPortrait/SelectHero/'),
    ('Têtes de héros (carrées)', '/HeroPortrait/SquareHeroHead/'),
    ('Têtes de héros (en longueur)', '/HeroPortrait/TransverseHeroHead/'),
    ('Autres portraits', '/HeroPortrait/'),
    ('Kills', '/Battle/Kill/'),
    ('Combat (HUD)', '/Battle/'),
    ('Icônes de capacités', '/Ability/'),
    ('Cartes de skin', '/Item/Skin/'),
    ('Images des skins', '/Show/Skin/'),
    ('Avatars de joueur', '/Show/Playerhead/'),
    ('Plaques de nom', '/Nameplate/'),
    ('Sprays', '/Item/Spray/'),
    ('Emotes', '/Item/Emote/'),
    ('MVP', '/Item/MVP/'),
    ('Accueil', '/Lobby'),
    ('Fiche des héros', '/HeroDetail/'),
    ('Galerie des héros', '/HeroGallery'),
    ('Boutique', '/Mall/'),
    ('Carrière', '/Career/'),
    ('Chat', '/Chat/'),
    ('Événements', '/Activity/'),
    ('Modes de jeu', '/GameMode/'),
    ('Tout le reste', ''),
]
WRITABLE = ('PF_B8G8R8A8', 'PF_DXT5', 'PF_DXT1', 'PF_BC7')


def group_of(path: str) -> str:
    for label, part in GROUPS:
        if part in path:
            return label
    return GROUPS[-1][0]


def heroes_in(path: str) -> set[str]:
    """Hero ids a file name mentions (img_selecthero_21029020, img_skin_1029502, img_squarehead_10290010…)."""
    name = path.rsplit('/', 1)[-1]
    out = set()
    for m in re.finditer(r'(?<!\d)(?:2|3|4)?(10[1-6]\d)(?:\d{3,4})?(?!\d)', name):
        out.add(m.group(1))
    return out


class UiIndex:
    """Every interface picture of the game (package paths), newest patch first."""

    def __init__(self, retoc: core.Retoc, paks: str):
        seen, self.paths = set(), []
        names = sorted(os.listdir(paks))
        order = [f for f in names if f.startswith('Patch_') and f.endswith('.utoc')][::-1]
        order += [f for f in names if f.endswith('.utoc') and (f.startswith('pakchunkHQ') or f.startswith('pakchunkUI'))]
        for f in order:
            for p in retoc.list_paths(os.path.join(paks, f)):
                if UI_MARK in p and p.endswith('.uasset') and p not in seen:
                    seen.add(p)
                    self.paths.append(p)
        self.paths.sort(key=lambda p: p.lower())
        self.groups = {}
        for p in self.paths:
            self.groups.setdefault(group_of(p), []).append(p)

    def find(self, group: str | None = None, hero: str | None = None, q: str = '') -> list[str]:
        src = self.groups.get(group, []) if group else self.paths
        q = q.lower().strip()
        return [p for p in src if (not hero or hero in heroes_in(p)) and (not q or q in p.lower())]


class Extractor:
    """Takes packages out of the game as classic files (retoc to-legacy), a few at a time."""

    def __init__(self, retoc: core.Retoc, paks: str):
        self.retoc, self.paks = retoc, paks
        self.work = os.path.join(core._work_root(paks), 'ui_' + time.strftime('%Y%m%d_%H%M%S'))
        self.inp = os.path.join(self.work, 'in')
        self.out = os.path.join(self.work, 'out')
        self._linked = False
        self._lock = threading.Lock()     # one retoc at a time in the same folder
        root = os.path.dirname(self.work)
        for old in os.listdir(root) if os.path.isdir(root) else ():   # left by a window that did not close cleanly
            f = os.path.join(root, old)
            if (old.startswith('ui_') or old.startswith('uipack_')) and time.time() - os.path.getmtime(f) > 86400:
                shutil.rmtree(f, ignore_errors=True)

    def _link(self):
        if not self._linked:
            core._hardlink_game(self.paks, self.inp, lambda *a: None)
            self._linked = True

    def get(self, paths: list[str]) -> dict[str, str]:
        """path -> extracted .uasset, for those that could be taken out."""
        with self._lock:
            return self._get(paths)

    def _get(self, paths: list[str]) -> dict[str, str]:
        todo = [p for p in paths if not os.path.exists(os.path.join(self.out, p))]
        if todo:
            self._link()
            for i in range(0, len(todo), 80):                 # keep the command line short
                args = ['to-legacy', '--no-shaders', '--version', core.UE_VERSION]
                for p in todo[i:i + 80]:
                    args += ['--filter', p]
                self.retoc.run(*args, self.inp, self.out, check=False)
        return {p: os.path.join(self.out, p) for p in paths if os.path.exists(os.path.join(self.out, p))}

    def close(self):
        with self._lock:
            shutil.rmtree(self.work, ignore_errors=True)


def info(f: str):
    """(format, width, height) of an extracted texture."""
    fmt, mips = mr_explore.texture_info(f)
    if not mips:
        raise ValueError('image illisible')
    return fmt, mips[0][0], mips[0][1]


def fit(img: Image.Image, w: int, h: int, mode: str = 'cover') -> Image.Image:
    """The picture at w×h: 'cover' fills it and crops the overflow, 'contain' keeps everything on a transparent
    background, 'stretch' distorts."""
    img = img.convert('RGBA')
    if mode == 'stretch':
        return img.resize((w, h), Image.LANCZOS)
    sw, sh = img.size
    if mode == 'contain':
        k = min(w / sw, h / sh)
        im = img.resize((max(1, round(sw * k)), max(1, round(sh * k))), Image.LANCZOS)
        out = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        out.paste(im, ((w - im.width) // 2, (h - im.height) // 2))
        return out
    k = max(w / sw, h / sh)
    im = img.resize((max(w, round(sw * k)), max(h, round(sh * k))), Image.LANCZOS)
    x, y = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


def encode(im: Image.Image, fmt: str) -> bytes:
    im = im.convert('RGBA')
    if fmt == 'PF_B8G8R8A8':
        r, g, b, a = im.split()
        return Image.merge('RGBA', (b, g, r, a)).tobytes()
    if fmt in ('PF_DXT5', 'PF_DXT1'):
        buf = io.BytesIO()
        im.save(buf, 'DDS', pixel_format=fmt[3:])
        return buf.getvalue()[128:]
    if fmt == 'PF_BC7':
        return bc7_encode(im)
    raise ValueError(f'format {fmt[3:]} pas encore géré')


_W4 = (0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64)


def bc7_encode(im: Image.Image) -> bytes:
    """BC7 in mode 6 (one RGBA line per 4×4 block, 16 steps): simple, and close to the original for pictures.
    The line of each block follows its main colour direction."""
    import numpy as np
    im = im.convert('RGBA')
    w, h = im.size
    bw, bh = (w + 3) // 4, (h + 3) // 4
    a = np.zeros((bh * 4, bw * 4, 4), np.float32)
    a[:h, :w] = np.asarray(im, np.float32)
    if w % 4:
        a[:, w:] = a[:, w - 1:w]
    if h % 4:
        a[h:, :] = a[h - 1:h, :]
    blocks = a.reshape(bh, 4, bw, 4, 4).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 4)
    wts = np.array(_W4, np.float32) / 64.0
    out = np.empty((len(blocks), 16), np.uint8)
    for s0 in range(0, len(blocks), 8192):
        px = blocks[s0:s0 + 8192]
        n = len(px)
        mean = px.mean(1, keepdims=True)
        d = px - mean
        cov = np.einsum('nki,nkj->nij', d, d)
        axis = np.ones((n, 4), np.float32)
        for _ in range(8):                       # power iteration: the main direction of the colours
            axis = np.einsum('nij,nj->ni', cov, axis)
            axis /= np.maximum(np.linalg.norm(axis, axis=1, keepdims=True), 1e-6)
        t = np.einsum('nki,ni->nk', d, axis)
        e0 = np.clip(mean[:, 0] + t.min(1)[:, None] * axis, 0, 255)
        e1 = np.clip(mean[:, 0] + t.max(1)[:, None] * axis, 0, 255)
        ends = []
        for e in (e0, e1):                       # 7 bits per channel + one shared low bit per endpoint
            best = None
            for pb in (0, 1):
                q = np.clip(np.round((e - pb) / 2), 0, 127)
                r = q * 2 + pb
                err = ((r - e) ** 2).sum(1)
                if best is None:
                    best = [q.copy(), np.full(n, pb), r.copy(), err]
                else:
                    m = err < best[3]
                    best[0][m], best[1][m], best[2][m], best[3][m] = q[m], pb, r[m], err[m]
            ends.append(best)
        (q0, p0, r0, _), (q1, p1, r1, _) = ends
        pal = np.floor(((1 - wts)[None, :, None] * 64 * r0[:, None, :] + wts[None, :, None] * 64 * r1[:, None, :] + 32) / 64)
        dist = ((px[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(3)
        idx = dist.argmin(2).astype(np.int64)
        flip = idx[:, 0] >= 8                    # the first pixel's index must fit in 3 bits
        idx[flip] = 15 - idx[flip]
        q0[flip], q1[flip] = q1[flip].copy(), q0[flip].copy()
        p0[flip], p1[flip] = p1[flip].copy(), p0[flip].copy()
        q0, q1 = q0.astype(np.int64), q1.astype(np.int64)
        lo = np.full(n, 1 << 6, np.uint64)
        hi = np.zeros(n, np.uint64)
        bits = [(q0[:, 0], 7), (q1[:, 0], 7), (q0[:, 1], 7), (q1[:, 1], 7), (q0[:, 2], 7), (q1[:, 2], 7),
                (q0[:, 3], 7), (q1[:, 3], 7), (p0, 1), (p1, 1), (idx[:, 0], 3)] + [(idx[:, k], 4) for k in range(1, 16)]
        pos = 7
        for v, nb in bits:
            v = v.astype(np.uint64)
            if pos >= 64:
                hi |= v << np.uint64(pos - 64)
            elif pos + nb <= 64:
                lo |= v << np.uint64(pos)
            else:
                lo |= (v << np.uint64(pos)) & np.uint64(0xFFFFFFFFFFFFFFFF)
                hi |= v >> np.uint64(64 - pos)
            pos += nb
        out[s0:s0 + n, :8] = lo.astype('<u8').view(np.uint8).reshape(n, 8)
        out[s0:s0 + n, 8:] = hi.astype('<u8').view(np.uint8).reshape(n, 8)
    return out.tobytes()


def patch(f: str, img: Image.Image, mode: str = 'cover') -> dict[str, bytes]:
    """The texture's files with `img` in place of every mip: {'.uasset': …, '.uexp': …, ['.ubulk': …]}."""
    fmt, mips = mr_explore.texture_info(f)
    if fmt not in WRITABLE:
        raise ValueError(f'format {fmt[3:]} pas encore géré')
    stem = f[:-len('.uasset')]
    files = {'.uasset': open(f, 'rb').read(), '.uexp': bytearray(open(stem + '.uexp', 'rb').read())}
    if os.path.exists(stem + '.ubulk'):
        files['.ubulk'] = bytearray(open(stem + '.ubulk', 'rb').read())
    for w, h, data in mips:
        if not data:
            continue
        new = encode(fit(img, w, h, mode), fmt)
        if len(new) < len(data):                  # UE may pad the last mip: keep its padding
            new = new + bytes(data[len(new):])
        if len(new) != len(data):
            raise ValueError(f'taille inattendue pour {w}×{h}')
        for ext in ('.uexp', '.ubulk'):
            buf = files.get(ext)
            i = buf.find(data) if buf is not None else -1
            if i >= 0:
                buf[i:i + len(data)] = new
                break
        else:
            raise ValueError('pixels introuvables dans le fichier')
    return {k: bytes(v) for k, v in files.items()}


# --------------------------------------------------------------------------- pack

def safe_name(name: str) -> str:
    return re.sub(r'[^A-Za-z0-9]+', '_', name).strip('_')[:40] or 'MonInterface'


def mod_base(name: str) -> str:
    return f'SkinShift_UI_{safe_name(name)}_9999999_P'


def build_mod(retoc: core.Retoc, paks: str, mods_dir: str, name: str, files: dict[str, dict[str, bytes]]) -> str:
    """files: package path ("Marvel/Content/....uasset") -> its patched files. Returns the .utoc installed."""
    base = mod_base(name)
    work = os.path.join(core._work_root(paks), 'uipack_' + time.strftime('%Y%m%d_%H%M%S'))
    try:
        leg = os.path.join(work, 'legacy')
        for path, parts in files.items():
            stem = os.path.join(leg, path[:-len('.uasset')])
            os.makedirs(os.path.dirname(stem), exist_ok=True)
            for ext, data in parts.items():
                with open(stem + ext, 'wb') as fh:
                    fh.write(data)
        pack = os.path.join(work, 'pack')
        os.makedirs(pack)
        retoc.run('to-zen', '--version', core.UE_VERSION, leg, os.path.join(pack, base + '.utoc'))
        shutil.copyfile(core.STANDARD_PAK, os.path.join(pack, base + '.pak'))
        for x in ('.bak_repak', '.disabled'):              # a switched-off older copy of the same pack
            p = os.path.join(mods_dir, base + x)
            if os.path.exists(p):
                os.remove(p)
        for ext in ('.ucas', '.utoc', '.pak'):             # the .pak last: the game sees the mod once complete
            shutil.copyfile(os.path.join(pack, base + ext), os.path.join(mods_dir, base + ext) + '.tmp')
            os.replace(os.path.join(mods_dir, base + ext) + '.tmp', os.path.join(mods_dir, base + ext))
        return os.path.join(mods_dir, base + '.utoc')
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- project (the player's pictures)

def project_dir(cache: str, base: str) -> str:
    return os.path.join(cache, 'ui_projects', base)


def save_project(cache: str, base: str, edits: dict):
    """edits: path -> dict(src=picture file, mode). The pictures are copied next to the project file."""
    d = project_dir(cache, base)
    os.makedirs(d, exist_ok=True)
    out = {}
    for n, (path, e) in enumerate(sorted(edits.items())):
        ext = os.path.splitext(e['src'])[1].lower() or '.png'
        keep = os.path.join(d, f'{n:03d}{ext}')
        if os.path.abspath(e['src']) != os.path.abspath(keep):
            shutil.copyfile(e['src'], keep + '.tmp')
            os.replace(keep + '.tmp', keep)
        out[path] = dict(src=os.path.basename(keep), mode=e['mode'], name=e.get('name') or os.path.basename(e['src']))
    for f in os.listdir(d):
        if f != 'project.json' and f not in {v['src'] for v in out.values()}:
            os.remove(os.path.join(d, f))
    json.dump(out, open(os.path.join(d, 'project.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def load_project(cache: str, base: str) -> dict:
    d = project_dir(cache, base)
    try:
        raw = json.load(open(os.path.join(d, 'project.json'), encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return {p: dict(src=os.path.join(d, v['src']), mode=v.get('mode', 'cover'), name=v.get('name', ''))
            for p, v in raw.items() if os.path.exists(os.path.join(d, v['src']))}
