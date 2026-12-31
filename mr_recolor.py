"""Recolour an outfit: new colours for a mod's own pictures, packed as a small add-on mod.

The original mod is never changed. The outfit's main colours are found automatically; each one can be replaced, and
everything close to it follows, with its shading. Only pictures that are inside the mod are used."""
from __future__ import annotations

import os
import re
import shutil
import struct
import tempfile

import numpy as np

import mr_core as core
import mr_explore as ex

BLOCKS = {'PF_DXT1': 8, 'PF_DXT5': 16, 'PF_DXT3': 16}      # colours stored as two 5:6:5 ends per 4x4 block
FORMATS = set(BLOCKS) | {'PF_BC7', 'PF_B8G8R8A8'}


# ----------------------------------------------------------------------------------------------- colours
_M1 = np.array([[.4122214708, .5363325363, .0514459929], [.2119034982, .6806995451, .1073969566],
                [.0883024619, .2817188376, .6299787005]])
_M2 = np.array([[.2104542553, .7936177850, -.0040720468], [1.9779984951, -2.4285922050, .4505937099],
                [.0259040371, .7827717662, -.8086757660]])
_I1, _I2 = np.linalg.inv(_M1), np.linalg.inv(_M2)


def to_lab(c):
    """sRGB 0..1 -> OKLab (distances close to what the eye sees)."""
    c = np.clip(np.asarray(c, float), 0, 1)
    lin = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)
    return np.cbrt(lin @ _M1.T) @ _M2.T


def to_rgb(lab):
    lin = np.clip(((lab @ _I2.T) ** 3) @ _I1.T, 0, 1)
    return np.where(lin <= .0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - .055)


def _space(lab):
    return lab * np.array([1.0, 2.2, 2.2])        # hue matters more than light: a shadow stays with its colour


def palette(images, most=7):
    """Main colours of the pictures: [(r, g, b) 0..1], the most used first."""
    px = np.concatenate([np.asarray(im.convert('RGB').resize((96, 96)), float).reshape(-1, 3) / 255 for im in images])
    lab = to_lab(px)
    pts = _space(lab)
    rng = np.random.default_rng(1)
    cen = [pts[rng.integers(len(pts))]]                # far apart to begin with, then k-means
    for _ in range(most + 2):
        d = np.min([((pts - c) ** 2).sum(1) for c in cen], 0)
        cen.append(pts[rng.choice(len(pts), p=d / d.sum())] if d.sum() > 0 else pts[0])
    cen = np.array(cen)
    for _ in range(14):
        near = ((pts[:, None] - cen[None]) ** 2).sum(-1).argmin(1)
        cen = np.array([pts[near == i].mean(0) if (near == i).any() else cen[i] for i in range(len(cen))])
    near = ((pts[:, None] - cen[None]) ** 2).sum(-1).argmin(1)
    groups = [[(near == i).sum(), cen[i]] for i in range(len(cen)) if (near == i).any()]
    while len(groups) > 1:                               # join the ones the eye would call the same colour
        best = min(((np.linalg.norm(a[1] - b[1]), i, j) for i, a in enumerate(groups)
                    for j, b in enumerate(groups) if i < j), key=lambda x: x[0])
        if best[0] > .13 and len(groups) <= most:
            break
        _, i, j = best
        a, b = groups[i], groups.pop(j)
        a[1] = (a[1] * a[0] + b[1] * b[0]) / (a[0] + b[0])
        a[0] += b[0]
    groups = [g for g in groups if g[0] >= len(pts) * .004]
    groups.sort(key=lambda g: -g[0])
    return [tuple(float(v) for v in to_rgb(g[1] / np.array([1.0, 2.2, 2.2]))) for g in groups]


def recolor(rgb, pal, changes):
    """rgb (N, 3) 0..1 with the colours of `changes` ({palette index: (r, g, b)}) replaced, shading kept."""
    rgb = np.asarray(rgb, float)
    if not changes or not len(rgb):
        return rgb.copy()
    out = np.empty_like(rgb)
    cen = to_lab(np.array(pal))
    sc = _space(cen)
    for k in range(0, len(rgb), 200_000):
        part = rgb[k:k + 200_000]
        lab = to_lab(part)
        d = ((_space(lab)[:, None] - sc[None]) ** 2).sum(-1)
        w = np.exp(-(d - d.min(1, keepdims=True)) / .006)       # soft edges between two colours
        w /= w.sum(1, keepdims=True)
        res = lab * w[:, [i for i in range(len(pal)) if i not in changes]].sum(1, keepdims=True)
        for i, new in changes.items():
            t = to_lab(np.array(new))
            light = np.clip(lab[:, :1], 0, 1)
            src = max(cen[i][0], .08)
            # same light -> the chosen colour; darker and lighter parts keep their distance, inside 0..1
            low = t[0] * light / src
            high = t[0] + (light - src) * min(t[0] / src, (1 - t[0]) / max(1 - src, .05))
            nl = np.where(light <= src, low, high)
            ab = t[1:] * np.clip(nl / max(t[0], .05), 0, 1.15) * np.clip((1.12 - nl) / max(1.12 - t[0], .1), 0, 1)
            res = res + w[:, i:i + 1] * np.concatenate([nl, ab + (lab[:, 1:] - cen[i][1:]) * .15], 1)
        out[k:k + 200_000] = to_rgb(res)
    return np.clip(out, 0, 1)


# ----------------------------------------------------------------------------------------------- pictures
def _dxt(data, fmt, fn):
    """New colours in a DXT picture without compressing it again: only the two ends of each block change."""
    size = BLOCKS[fmt]
    a = np.frombuffer(data, np.uint8).reshape(-1, size).copy()
    blk = a[:, size - 8:]
    e = blk[:, :4].copy().view('<u2').astype(int)
    ix = blk[:, 4:].copy().view('<u4')[:, 0].astype(np.uint32)
    c = np.stack([(e >> 11 & 31) / 31, (e >> 5 & 63) / 63, (e & 31) / 31], -1)
    n = np.clip(fn(c.reshape(-1, 3)), 0, 1).reshape(-1, 2, 3)
    q = ((np.rint(n[..., 0] * 31).astype(int) << 11) | (np.rint(n[..., 1] * 63).astype(int) << 5)
         | np.rint(n[..., 2] * 31).astype(int))
    if fmt == 'PF_DXT1':                     # the order of the ends says how the block is read: it must not change
        four = e[:, 0] > e[:, 1]
        sw, same = four & (q[:, 0] < q[:, 1]), four & (q[:, 0] == q[:, 1])
        sw3 = ~four & (q[:, 0] > q[:, 1])
        q[sw | sw3] = q[sw | sw3][:, ::-1]
        ix = np.where(sw, ix ^ 0x55555555, ix)
        ix = np.where(sw3, ix ^ (0x55555555 & ~(ix >> 1)), ix)
        ix = np.where(same, 0, ix).astype(np.uint32)
    blk[:, :4] = q.astype('<u2').view(np.uint8).reshape(-1, 4)
    blk[:, 4:] = ix.astype('<u4').view(np.uint8).reshape(-1, 4)
    return a.tobytes()


_W4 = np.array([0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64])


def encode_bc7(im: np.ndarray) -> bytes:
    """(h, w, 4) uint8 -> BC7, mode 6 (one line of 16 shades per block)."""
    h, w = im.shape[:2]
    bh, bw = (h + 3) // 4, (w + 3) // 4
    im = np.pad(im, ((0, bh * 4 - h), (0, bw * 4 - w), (0, 0)), 'edge')
    allpx = im.reshape(bh, 4, bw, 4, 4).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 4)
    out = []
    for k in range(0, len(allpx), 60_000):
        px = allpx[k:k + 60_000].astype(np.float32)
        mean = px.mean(1, keepdims=True)
        d = px - mean
        cov = np.einsum('nik,nil->nkl', d, d)
        ax = np.abs(d).max(1) * np.sign(cov[np.arange(len(px)), np.abs(d).max(1).argmax(1)] + 1e-6) + 1e-3
        for _ in range(6):                                                    # main direction of the 16 colours
            ax = np.einsum('nkl,nl->nk', cov, ax) + ax * 1e-3
            ax /= np.linalg.norm(ax, axis=1, keepdims=True) + 1e-9
        t = np.einsum('nik,nk->ni', d, ax)
        ends = np.stack([mean[:, 0] + ax * t.min(1)[:, None], mean[:, 0] + ax * t.max(1)[:, None]], 1).clip(0, 255)
        best = None
        for p in (0, 1):                                                       # low bit shared by the 4 channels
            v = np.clip(np.rint((ends - p) / 2), 0, 127).astype(int)
            err = ((v * 2 + p - ends) ** 2).sum(-1)
            best = (v, np.full(err.shape, p), err) if best is None else (
                np.where((err < best[2])[..., None], v, best[0]), np.where(err < best[2], p, best[1]), None)
        v, pb = best[0], best[1]
        full = v * 2 + pb[..., None]
        shades = (full[:, None, 0] * (64 - _W4)[None, :, None] + full[:, None, 1] * _W4[None, :, None] + 32) >> 6
        idx = np.zeros((len(px), 16), int)
        low = np.full((len(px), 16), np.inf, np.float32)
        for s in range(16):
            e = ((px - shades[:, s:s + 1]) ** 2).sum(-1)
            m = e < low
            low[m], idx[m] = e[m], s
        flip = idx[:, 0] >= 8                                                  # the first index has 3 bits only
        idx[flip] = 15 - idx[flip]
        v[flip], pb[flip] = v[flip][:, ::-1], pb[flip][:, ::-1]
        lo = np.full(len(px), 1 << 6, np.uint64)
        hi = np.zeros(len(px), np.uint64)
        pos = 7
        for ch in range(4):
            for end in range(2):
                lo |= v[:, end, ch].astype(np.uint64) << np.uint64(pos)
                pos += 7
        lo |= pb[:, 0].astype(np.uint64) << np.uint64(63)
        hi |= pb[:, 1].astype(np.uint64)
        pos = 1
        for i in range(16):
            hi |= idx[:, i].astype(np.uint64) << np.uint64(pos)
            pos += 3 if i == 0 else 4
        out.append(np.stack([lo, hi], 1).astype('<u8').tobytes())
    return b''.join(out)


def new_mip(fmt, w, h, data, fn):
    if fmt in BLOCKS:
        return _dxt(data, fmt, fn)
    if fmt == 'PF_B8G8R8A8':
        a = np.frombuffer(data, np.uint8).reshape(-1, 4).copy()
        a[:, 2::-1] = np.rint(fn(a[:, 2::-1] / 255) * 255)
        return a.tobytes()
    a = np.asarray(ex.decode_mip(fmt, w, h, data)).copy()
    a[..., :3] = np.rint(fn(a[..., :3].reshape(-1, 3) / 255) * 255).reshape(h, w, 3)
    return encode_bc7(a)


def _where(a, ux, side, r, data):
    """(buffer, offset) of a picture's bytes: in the .uexp, the .ubulk or the .uptnl."""
    if r['legacy'] & ex.BULK_SEPARATE:
        return side['.uptnl' if r['legacy'] & ex.BULK_OPTIONAL else '.ubulk'], r['off']
    for o in (r['off'], r['off'] - len(a.d)):
        if 0 <= o and bytes(ux[o:o + len(data)]) == data:
            return ux, o
    o = bytes(ux).find(data)
    if o < 0:
        raise ValueError('image introuvable dans son fichier')
    return ux, o


def write_texture(f: str, dest: str, fn):
    """Copy of a texture asset with new colours, every size of it."""
    a = core.Asset(open(f, 'rb').read())
    ux = bytearray(open(f[:-7] + '.uexp', 'rb').read())
    side = {x: bytearray(open(f[:-7] + x, 'rb').read()) for x in ('.ubulk', '.uptnl') if os.path.exists(f[:-7] + x)}
    fmt, mips = ex.texture_info(f)
    i = ux.find(b'PF_')
    done = 0
    used = set()
    for w, h, data in mips:
        size = ex._mip_size(fmt, w, h)
        if not data or len(data) < size:
            continue
        data = bytes(data[:size])
        new = new_mip(fmt, w, h, data, fn)
        r = next((r for k, r in enumerate(ex.data_resources(a)) if k not in used and r['size'] >= size
                  and _holds(f, a, ux, r, data)), None)
        if r is not None:
            used.add(ex.data_resources(a).index(r))
            buf, o = _where(a, ux, side, r, data)
        else:                                        # small sizes written in the middle of the asset itself
            buf, o = ux, bytes(ux).find(data, max(i, 0))
            if o < 0:
                raise ValueError('image introuvable dans son fichier')
        buf[o:o + size] = new
        done += 1
    if not done:
        raise ValueError('aucune taille lisible')
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    open(dest, 'wb').write(a.d)
    open(dest[:-7] + '.uexp', 'wb').write(ux)
    for x, d in side.items():
        open(dest[:-7] + x, 'wb').write(d)


def _holds(f, a, ux, r, data):
    d = ex.bulk_bytes(f, a, bytes(ux), r)
    return d is not None and bytes(d[:len(data)]) == data


# ----------------------------------------------------------------------------------------------- one mod
class Job:
    """An opened mod: its colour pictures, its palette, a quick 3D preview, and the new mod."""

    def __init__(self, retoc, paks, oodle, files, base, log=print):
        self.retoc, self.base = retoc, base
        self.tmp = tempfile.mkdtemp(prefix='skinshift_recolor_')
        self.c = None
        try:
            fs = {}
            for ext, src in files.items():
                e = 'pak' if ext in ('.pak', '.bak_repak', '.disabled') else ext.lstrip('.')
                if e in ('pak', 'utoc', 'ucas'):
                    fs[e] = os.path.join(self.tmp, base + '.' + e)
                    shutil.copyfile(src, fs[e])
            self.c = ex.Contents(retoc, paks, fs, oodle, log=log).load()
            self.tex, self.images, self.skipped = {}, {}, []
            for i in self.c.items:
                stem = i.path.rsplit('/', 1)[-1].rsplit('.', 1)[0]
                if (i.kind != 'texture' or not i.file or not ex.COLOR_RE.search(stem) or ex.NOT_COLOR.search(stem)
                        or re.search(r'/(UI|VFX|Slots)/', i.path)):
                    continue
                try:
                    fmt, mips = ex.texture_info(i.file)
                    if fmt not in FORMATS or not mips:
                        raise ValueError(fmt)
                    self.images[i.path] = ex.decode_texture(i.file, 256)[0].convert('RGB')
                    self.tex[i.path] = i.file
                except Exception as e:
                    self.skipped.append((stem, str(e)))
            self.palette = palette(list(self.images.values())) if self.tex else []
            self.model = None
        except Exception:
            self.close()
            raise

    def load_model(self):
        """Its main 3D model, for the preview (None when it has none that can be read)."""
        meshes = sorted((i for i in self.c.items if i.kind == 'mesh' and i.file), key=lambda i: ('Lobby' in i.name, -(i.size or 0)))
        for m in meshes[:2]:
            try:
                self.c.tri_tex = None
                P, T, C, _ = ex.textured_model(self.c, m.file, log=lambda *a: None)
                if C is None or self.c.tri_tex is None:
                    continue
                mine = {os.path.normcase(os.path.abspath(f)) for f in self.tex.values()}
                own = np.array([bool(t) and os.path.normcase(os.path.abspath(t)) in mine for t in self.c.tri_tex])
                self.model = (P, T, C, own)
                return self.model
            except Exception:
                continue
        return None

    def preview(self, changes, size=420):
        """Front and back of the outfit with these colours."""
        from PIL import Image
        if self.model is None:                       # no 3D: the pictures themselves
            out = Image.new('RGB', (size * 3 // 2, size), (20, 22, 29))
            for k, im in enumerate(list(self.images.values())[:6]):
                a = np.asarray(im.resize((size // 2 - 4, size // 2 - 4)), float) / 255
                a = recolor(a.reshape(-1, 3), self.palette, changes).reshape(a.shape)
                out.paste(Image.fromarray((a * 255).astype(np.uint8)), (k % 3 * (size // 2), k // 3 * (size // 2)))
            return out
        P, T, C, own = self.model
        col = C.copy()
        col[own] = recolor(C[own], self.palette, changes)
        w = size * 3 // 4
        out = Image.new('RGB', (w * 2, size), (20, 22, 29))
        for k, yaw in enumerate((1.5708, 4.7124)):
            im = ex.render_mesh(P, T, size=size, colors=col, yaw=yaw, zoom=1.05)
            out.paste(im.crop(((size - w) // 2, 0, (size + w) // 2, size)), (k * w, 0))
        return out

    def build(self, changes, name, dest):
        """Write the new mod's three files into dest; returns its paths inside the game."""
        work = os.path.join(self.tmp, 'new')
        shutil.rmtree(work, ignore_errors=True)
        fn = lambda c: recolor(c, self.palette, changes)
        paths = []
        for p, f in self.tex.items():
            a = np.asarray(self.images[p], float).reshape(-1, 3) / 255
            if np.abs(fn(a) - a).max() < .02:
                continue                             # none of the changed colours in this picture
            write_texture(f, os.path.join(work, *p.split('/')), fn)
            paths.append(p.rsplit('.', 1)[0])
        if not paths:
            raise core.RetargetError('Aucune image ne change avec ces couleurs.')
        os.makedirs(dest, exist_ok=True)
        u = os.path.join(dest, name + '.utoc')
        self.retoc.run('to-zen', '--version', core.UE_VERSION, work, u)
        self.retoc.run('verify', u)
        shutil.copyfile(core.STANDARD_PAK, os.path.join(dest, name + '.pak'))
        return paths

    def close(self):
        if self.c is not None:
            self.c.close()
            self.c = None
        shutil.rmtree(self.tmp, ignore_errors=True)


def mod_name(base: str, label: str, taken) -> str:
    """File name of the recolour: read by the game after the mod it recolours (more nines = later)."""
    m = re.search(r'_(9+)_P$', base)
    nines = min(9, max(8, len(m.group(1)) + 1 if m else 8))
    stem = re.sub(r'(_\d+)?_P$', '', base)
    lab = re.sub(r'[^\w-]+', '', label.strip().replace(' ', '-')) or 'Recolor'
    n, k = f'{stem}_Recolor-{lab}', 2
    while f'{n}_{"9" * nines}_P'.lower() in taken:
        n, k = f'{stem}_Recolor-{lab}-{k}', k + 1
    return f'{n}_{"9" * nines}_P'
