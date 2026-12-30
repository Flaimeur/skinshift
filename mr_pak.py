"""Minimal reader for Marvel Rivals legacy .pak files (UE pak v11, encrypted index, Oodle).

AES-256-ECB comes from Windows CNG (bcrypt.dll), Oodle from oo2core_9_win64.dll (shipped with retoc).
Read only: lists files and extracts the ones asked for.
"""
from __future__ import annotations

import ctypes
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

    def __init__(self, key: bytes):
        key = _swap32(key)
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
        src = ctypes.create_string_buffer(_swap32(data), len(data))
        dst = ctypes.create_string_buffer(len(data))
        out = wintypes.ULONG()
        if self.bc.BCryptDecrypt(self.key, src, len(data), None, None, 0, dst, len(data), ctypes.byref(out), 0):
            raise OSError('BCryptDecrypt')
        return _swap32(dst.raw[:out.value])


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
