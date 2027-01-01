"""Minimal reader for Marvel Rivals legacy .pak files (UE pak v11, encrypted index, Oodle).

AES-256-ECB comes from Windows CNG (bcrypt.dll), Oodle from oo2core_9_win64.dll (shipped with retoc).
Read only: lists files and extracts the ones asked for.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import struct
from ctypes import wintypes

AES_KEY_HEX = '0C263D8C22DCB085894899C3A3796383E9BF9DE0CBFB08C9BF2DEF2E84F29D74'


# --------------------------------------------------------------------------- AES (Windows CNG)

def _swap32(b: bytes) -> bytes:
    a = bytearray(b)
    for i in range(0, len(a) - len(a) % 4, 4):
        a[i:i + 4] = a[i:i + 4][::-1]
    return bytes(a)


class _Aes:
    """AES-256-ECB with Unreal's 32-bit word byte order (key and data words are byte-swapped)."""

    def __init__(self, key: bytes, swap: bool = True):
        self.swap = swap
        key = _swap32(key) if swap else key
        bc = ctypes.WinDLL('bcrypt')
        self.bc = bc
        self.alg = ctypes.c_void_p()
        if bc.BCryptOpenAlgorithmProvider(ctypes.byref(self.alg), ctypes.c_wchar_p('AES'), None, 0):
            raise OSError('BCryptOpenAlgorithmProvider')
        mode = ctypes.create_unicode_buffer('ChainingModeECB')
        if bc.BCryptSetProperty(self.alg, ctypes.c_wchar_p('ChainingMode'), mode, ctypes.sizeof(mode), 0):
            raise OSError('BCryptSetProperty')
        self.key = ctypes.c_void_p()
        kb = ctypes.create_string_buffer(key, len(key))
        if bc.BCryptGenerateSymmetricKey(self.alg, ctypes.byref(self.key), None, 0, kb, len(key), 0):
            raise OSError('BCryptGenerateSymmetricKey')

    def decrypt(self, data: bytes) -> bytes:
        if len(data) % 16:
            raise ValueError('AES data not aligned')
        src = ctypes.create_string_buffer(_swap32(data) if self.swap else data, len(data))
        dst = ctypes.create_string_buffer(len(data))
        out = wintypes.ULONG()
        if self.bc.BCryptDecrypt(self.key, src, len(data), None, None, 0, dst, len(data), ctypes.byref(out), 0):
            raise OSError('BCryptDecrypt')
        return _swap32(dst.raw[:out.value]) if self.swap else dst.raw[:out.value]

    def encrypt(self, data: bytes) -> bytes:
        if len(data) % 16:
            raise ValueError('AES data not aligned')
        src = ctypes.create_string_buffer(_swap32(data) if self.swap else data, len(data))
        dst = ctypes.create_string_buffer(len(data))
        out = wintypes.ULONG()
        if self.bc.BCryptEncrypt(self.key, src, len(data), None, None, 0, dst, len(data), ctypes.byref(out), 0):
            raise OSError('BCryptEncrypt')
        return _swap32(dst.raw[:out.value]) if self.swap else dst.raw[:out.value]


# --------------------------------------------------------------------------- Oodle

class _Oodle:
    def __init__(self, dll: str):
        self.lib = ctypes.WinDLL(dll)
        f = self.lib.OodleLZ_Decompress
        f.restype = ctypes.c_int64
        f.argtypes = [ctypes.c_void_p, ctypes.c_int64, ctypes.c_void_p, ctypes.c_int64, ctypes.c_int, ctypes.c_int,
                      ctypes.c_int, ctypes.c_void_p, ctypes.c_int64, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                      ctypes.c_int64, ctypes.c_int]
        self.f = f

    def decompress(self, data: bytes, raw_len: int) -> bytes:
        src = ctypes.create_string_buffer(bytes(data), len(data))
        dst = ctypes.create_string_buffer(raw_len)
        n = self.f(src, len(data), dst, raw_len, 1, 0, 0, None, 0, None, None, None, 0, 3)
        if n != raw_len:
            raise OSError(f'Oodle decompression failed ({n} != {raw_len})')
        return dst.raw


# --------------------------------------------------------------------------- pak

# --------------------------------------------------------------------------- half-encrypted IoStore mods

_TOC_MAGIC = b'-==--==--==--==-'


def repair_half_encrypted(utoc: str, key_hex: str = AES_KEY_HEX, allowed=lambda: True) -> bool:
    """Some mod tools encrypt a container's data blocks but leave its directory index in clear while the .utoc
    still says "encrypted": the game copes, retoc does not (it panics decrypting the index). Rewrite such a
    container as a plain one: data blocks decrypted, flag cleared. Returns True when the files were rewritten.
    allowed() is asked only when a repair is needed (e.g. False while the game runs)."""
    with open(utoc, 'rb') as f:
        d = f.read(144)
        if len(d) < 144 or d[:16] != _TOC_MAGIC or not d[80] & 2:           # most mods: not encrypted, done
            return False
        d += f.read()
    if len(d) < 144 or d[:16] != _TOC_MAGIC or not d[80] & 2 or d[80] & 4:       # not encrypted, or signed
        return False
    ver = d[16]
    hs, n, nb, bs, nm, ml, cbs, dis, parts = struct.unpack_from('<9I', d, 20)
    seeds = struct.unpack_from('<I', d, 84)[0] if ver >= 4 else 0
    nohash = struct.unpack_from('<I', d, 96)[0] if ver >= 5 else 0
    if parts != 1 or bs != 12 or dis < 13:
        return False
    blocks_at = hs + n * 12 + n * 10 + seeds * 4 + nohash * 4
    dir_at = blocks_at + nb * bs + nm * ml
    if d[dir_at:dir_at + 13] != b'\x0a\x00\x00\x00../../../':     # index really encrypted: a normal container
        return False
    ucas = utoc[:-5] + '.ucas'
    if not os.path.exists(ucas) or not allowed():
        return False
    aes = _Aes(bytes.fromhex(key_hex), swap=False)
    blocks = []
    for i in range(nb):
        b = d[blocks_at + i * 12:blocks_at + i * 12 + 12]
        blocks.append((int.from_bytes(b[0:5], 'little'), _align16(int.from_bytes(b[5:8], 'little')), b[11]))
    tmp_cas, tmp_toc = ucas + '.fix', utoc + '.fix'
    try:
        import shutil
        shutil.copyfile(ucas, tmp_cas)
        with open(tmp_cas, 'r+b') as f:
            checked = False
            for off, size, method in blocks:
                f.seek(off)
                raw = f.read(size)
                if len(raw) != size:
                    raise ValueError('bloc hors du fichier')
                plain = aes.decrypt(raw)
                if method and not checked:          # an Oodle block must start with 0x8C once decrypted
                    if plain[0] != 0x8C:
                        raise ValueError('clé différente')
                    checked = True
                f.seek(off)
                f.write(plain)
        t = bytearray(d)
        t[80] &= ~2 & 0xFF
        with open(tmp_toc, 'wb') as f:
            f.write(t)
        os.replace(tmp_cas, ucas)
        os.replace(tmp_toc, utoc)
        return True
    finally:
        for x in (tmp_cas, tmp_toc):
            if os.path.exists(x):
                os.remove(x)


def encrypted_bytes(path: str) -> int:
    """Marvel Rivals encrypts only the start of each entry; the length comes from a BLAKE3 of the path."""
    from _b3 import blake3_32
    h = blake3_32(struct.pack('<I', 0x44332211) + path.lower().encode('utf-8'))
    v = struct.unpack_from('<Q', h)[0]
    return (63 * (v % 0x3D) + 319) & ~63


class _R:
    def __init__(self, d, p=0):
        self.d, self.p = d, p

    def u8(self):
        v = self.d[self.p]; self.p += 1; return v

    def u32(self):
        v = struct.unpack_from('<I', self.d, self.p)[0]; self.p += 4; return v

    def i32(self):
        v = struct.unpack_from('<i', self.d, self.p)[0]; self.p += 4; return v

    def u64(self):
        v = struct.unpack_from('<Q', self.d, self.p)[0]; self.p += 8; return v

    def fstr(self):
        n = self.i32()
        if n == 0:
            return ''
        if n > 0:
            s = self.d[self.p:self.p + n - 1].decode('latin1'); self.p += n
        else:
            s = self.d[self.p:self.p - 2 * n - 2].decode('utf-16le'); self.p += -2 * n
        return s


def _align16(n):
    return (n + 15) & ~15


class Entry:
    __slots__ = ('path', 'offset', 'size', 'raw_size', 'method', 'encrypted', 'blocks', 'block_size')


class Pak:
    MAGIC = 0x5A6F12E1

    def __init__(self, path: str, oodle_dll: str, key_hex: str = AES_KEY_HEX):
        self.path = path
        self.aes = _Aes(bytes.fromhex(key_hex))
        self.oodle_dll = oodle_dll
        self._oodle = None
        self.f = open(path, 'rb')
        size = os.path.getsize(path)
        self.old = None
        self.f.seek(max(0, size - 44))
        tail = self.f.read(44)
        if len(tail) == 44 and struct.unpack_from('<I', tail)[0] == self.MAGIC and struct.unpack_from('<I', tail, 4)[0] < 5:
            self._read_old(tail)            # UE4 pak (v1-v4): plain index, zlib blocks at absolute offsets
            return
        footer_len = 16 + 1 + 4 + 4 + 8 + 8 + 20 + 5 * 32
        self.f.seek(size - footer_len)
        r = _R(self.f.read(footer_len))
        r.p = 16
        self.encrypted_index = r.u8()
        if r.u32() != self.MAGIC:
            raise ValueError('not a pak v11 file')
        self.version = r.u32()
        index_off, index_size = r.u64(), r.u64()
        r.p += 20
        self.methods = [None] + [r.d[r.p + 32 * i:r.p + 32 * (i + 1)].split(b'\0')[0].decode() or None for i in range(5)]
        index = self._read_maybe_encrypted(index_off, index_size, self.encrypted_index)
        self.plain = None
        if self.version < 10:                # v5-v9: full entries in the index, no directory index
            self._read_plain_index(index)
            return
        r = _R(index)
        self.mount = r.fstr()
        self.num_entries = r.i32()
        r.u64()  # path hash seed
        if r.u32():
            r.p += 8 + 8 + 20
        has_full = r.u32()
        if not has_full:
            raise ValueError('pak without full directory index')
        fdi_off, fdi_size = r.u64(), r.u64(); r.p += 20
        enc_size = r.u32()
        self.encoded = index[r.p:r.p + enc_size]
        r.p += enc_size
        fdi = _R(self._read_maybe_encrypted(fdi_off, fdi_size, self.encrypted_index))
        self.entries: dict[str, int] = {}
        for _ in range(fdi.u32()):
            d = fdi.fstr()
            for _ in range(fdi.u32()):
                name = fdi.fstr(); off = fdi.i32()
                self.entries[(self.mount + d + name).replace('../../../', '').replace('//', '/')] = off

    def _read_plain_index(self, index: bytes):
        r = _R(index)
        self.mount = r.fstr()
        self.plain, self.entries = {}, {}
        for i in range(r.i32()):
            name = r.fstr()
            e = Entry(); e.path = (self.mount + name).replace('../../../', '').replace('//', '/')
            e.offset, e.size, e.raw_size = r.u64(), r.u64(), r.u64()
            e.method = r.u32(); r.p += 20
            e.blocks = []
            if e.method:
                for _ in range(r.u32()):
                    a, b = r.u64(), r.u64(); e.blocks.append((e.offset + a, b - a))      # relative to the entry
            e.encrypted = bool(r.u8() & 1)
            e.block_size = r.u32()
            if not e.blocks:
                e.blocks = [(e.offset + 8 + 8 + 8 + 4 + 20 + 1 + 4, e.size)]
            self.plain[e.path] = e
            self.entries[e.path] = i

    def _read_old(self, tail: bytes):
        self.version, index_off, index_size = struct.unpack_from('<IQQ', tail, 4)
        self.f.seek(index_off)
        r = _R(self.f.read(index_size))
        self.mount = r.fstr()
        self.old, self.entries = {}, {}
        for i in range(r.i32()):
            name = r.fstr()
            e = Entry(); e.path = (self.mount + name).replace('../../../', '').replace('//', '/')
            e.offset, e.size, e.raw_size = r.u64(), r.u64(), r.u64()
            e.method = r.u32(); r.p += 20
            e.blocks = []
            if e.method and self.version >= 3:
                for _ in range(r.u32()):
                    a, b = r.u64(), r.u64(); e.blocks.append((a, b - a))
            e.encrypted = bool(r.u8()) if self.version >= 3 else False
            e.block_size = r.u32() if self.version >= 3 else 0
            if not e.blocks:
                header = 8 + 8 + 8 + 4 + 20 + (1 + 4 if self.version >= 3 else 0)
                e.blocks = [(e.offset + header, e.size)]
            self.old[e.path] = e
            self.entries[e.path] = i

    def _read_old_entry(self, e) -> bytes:
        import zlib
        out = bytearray()
        for start, size in e.blocks:
            self.f.seek(start)
            chunk = self.f.read(size)
            if e.encrypted:
                chunk = self.aes.decrypt(self.f.seek(start) and self.f.read(_align16(size)) or chunk)[:size]
            out += zlib.decompress(chunk) if e.method == 1 else chunk
        return bytes(out[:e.raw_size])

    def _read_maybe_encrypted(self, off, size, enc):
        self.f.seek(off)
        data = self.f.read(_align16(size) if enc else size)
        return self.aes.decrypt(data)[:size] if enc else data

    def _entry(self, path) -> Entry:
        r = _R(self.encoded, self.entries[path])
        bits = r.u32()
        e = Entry(); e.path = path
        e.method = (bits >> 23) & 0x3F
        e.encrypted = bool(bits & (1 << 22))
        nblocks = (bits >> 6) & 0xFFFF
        bs = bits & 0x3F
        e.block_size = r.u32() if bs == 0x3F else bs << 11
        e.offset = r.u32() if bits & (1 << 31) else r.u64()
        e.raw_size = r.u32() if bits & (1 << 30) else r.u64()
        e.size = (r.u32() if bits & (1 << 29) else r.u64()) if e.method else e.raw_size
        if e.method and not e.block_size:     # a single block may leave its size out: it is the whole file
            e.block_size = e.raw_size
        header = 8 + 8 + 8 + 4 + 20 + (4 + 16 * nblocks if e.method else 0) + 1 + 4
        e.blocks = []
        if nblocks:
            if nblocks == 1 and not e.encrypted:
                sizes = [e.size]
            else:
                sizes = [r.u32() for _ in range(nblocks)]
            start = e.offset + header
            for s in sizes:
                e.blocks.append((start, s))
                start += _align16(s) if e.encrypted else s
        else:
            e.blocks.append((e.offset + header, e.size))
        return e

    def read(self, path: str) -> bytes:
        if self.old is not None:
            return self._read_old_entry(self.old[path])
        e = self.plain[path] if self.plain is not None else self._entry(path)
        out = bytearray()
        remaining = e.raw_size
        limit = encrypted_bytes(path) if e.encrypted else 0
        for start, size in e.blocks:
            self.f.seek(start)
            chunk = self.f.read(size)
            if limit > 0:
                # NetEase partial encryption: only the first `limit` bytes of the entry are AES encrypted
                src = _align16(size)
                n = src if size < limit else limit
                self.f.seek(start)
                head = self.aes.decrypt(self.f.read(n))
                chunk = (head + chunk[n:])[:size]
                limit -= src
            if e.method:
                if self.methods[e.method] != 'Oodle':
                    raise ValueError(f'compression {self.methods[e.method]} non gérée')
                if self._oodle is None:
                    self._oodle = _Oodle(self.oodle_dll)
                raw = min(e.block_size, remaining)
                chunk = self._oodle.decompress(chunk, raw)
                remaining -= raw
            out += chunk
        return bytes(out[:e.raw_size])

    def close(self):
        self.f.close()


if __name__ == '__main__':
    import sys
    p = Pak(sys.argv[1], os.path.join(os.path.expanduser('~'), 'Tools', 'retoc', 'oo2core_9_win64.dll'))
    print(p.mount, p.num_entries, len(p.entries), p.methods)
    for k in list(p.entries)[:int(sys.argv[2]) if len(sys.argv) > 2 else 20]:
        print(k)


# --------------------------------------------------------------------------- writer

def _fnv64_path(path: str, seed: int = 0) -> int:
    h = (0xCBF29CE484222325 + seed) & 0xFFFFFFFFFFFFFFFF
    for b in path.lower().encode('utf-16-le'):
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def _fstr(s: str) -> bytes:
    b = s.encode('ascii') + b'\0'
    return struct.pack('<i', len(b)) + b


def _pad16(b: bytes) -> bytes:
    return b + b'\0' * (_align16(len(b)) - len(b))


def write_pak(path: str, files: dict, key_hex: str = AES_KEY_HEX):
    """Write a pak v11 laid out like the sound mods that work in the game: encrypted index, the start of each
    file encrypted, no compression, and the empty `patched_files` marker at the root. `files` maps a path
    under the game root ("Marvel/Content/...") to its bytes."""
    aes = _Aes(bytes.fromhex(key_hex))
    items = [('patched_files', b'')] + sorted((k.replace('\\', '/').lstrip('/'), v) for k, v in files.items())
    body, enc, where = bytearray(), bytearray(), {}
    for rel, data in items:
        off = len(body)
        stored = bytearray(_pad16(data))
        limit = encrypted_bytes('/' + rel if rel == 'patched_files' else rel)
        n = len(stored) if len(data) < limit else limit
        if n:
            stored[:n] = aes.encrypt(bytes(stored[:n]))
        body += struct.pack('<QQQI', 0, len(stored), len(data), 0) + hashlib.sha1(data).digest() + b'\x01' + struct.pack('<I', 0)
        body += stored
        if off >= 1 << 32 or len(data) >= 1 << 32:
            raise ValueError('fichier trop gros pour ce format')
        where[rel] = len(enc)
        enc += struct.pack('<III', 0xE0400000, off, len(data))
    phi = struct.pack('<I', len(items)) + b''.join(struct.pack('<Qi', _fnv64_path(r), where[r]) for r, _ in items) + struct.pack('<I', 0)
    dirs = {'/': []}
    for rel, _ in items:
        d, _, name = rel.rpartition('/')
        d = d + '/' if d else '/'
        dirs.setdefault(d, []).append((name, where[rel]))
        while d != '/':
            d = d[:-1].rpartition('/')[0]
            d = d + '/' if d else '/'
            dirs.setdefault(d, [])
    fdi = struct.pack('<I', len(dirs))
    for d in sorted(dirs):
        fdi += _fstr(d) + struct.pack('<I', len(dirs[d])) + b''.join(_fstr(n) + struct.pack('<i', o) for n, o in dirs[d])
    phi, fdi = _pad16(phi), _pad16(fdi)
    mount = _fstr('../../../')
    idx_len = _align16(len(mount) + 4 + 8 + (4 + 8 + 8 + 20) * 2 + 4 + len(enc) + 4)
    idx_off = len(body)
    phi_off = idx_off + idx_len
    fdi_off = phi_off + len(phi)
    idx = (mount + struct.pack('<iQ', len(items), 0)
           + struct.pack('<IQQ', 1, phi_off, len(phi)) + hashlib.sha1(phi).digest()
           + struct.pack('<IQQ', 1, fdi_off, len(fdi)) + hashlib.sha1(fdi).digest()
           + struct.pack('<I', len(enc)) + bytes(enc) + struct.pack('<I', 0))
    idx = _pad16(idx)
    assert len(idx) == idx_len
    methods = b'Oodle'.ljust(32, b'\0') + b'\0' * 128
    footer = (b'\0' * 16 + b'\x01' + struct.pack('<IIQQ', Pak.MAGIC, 11, idx_off, len(idx)) + hashlib.sha1(idx).digest() + methods)
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(body + aes.encrypt(idx) + aes.encrypt(phi) + aes.encrypt(fdi) + footer)
    os.replace(tmp, path)
