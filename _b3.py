"""Minimal pure-Python BLAKE3 (single chunk, input <= 1024 bytes): enough for short file paths."""
import struct

IV = (0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A, 0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19)
PERM = (2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8)
M32 = 0xFFFFFFFF
CHUNK_START, CHUNK_END, ROOT = 1, 2, 8


def _rotr(x, n):
    return ((x >> n) | (x << (32 - n))) & M32


def _g(s, a, b, c, d, x, y):
    s[a] = (s[a] + s[b] + x) & M32; s[d] = _rotr(s[d] ^ s[a], 16)
    s[c] = (s[c] + s[d]) & M32; s[b] = _rotr(s[b] ^ s[c], 12)
    s[a] = (s[a] + s[b] + y) & M32; s[d] = _rotr(s[d] ^ s[a], 8)
    s[c] = (s[c] + s[d]) & M32; s[b] = _rotr(s[b] ^ s[c], 7)


def _compress(cv, block, blen, counter, flags):
    m = list(struct.unpack('<16I', block))
    s = list(cv) + list(IV[:4]) + [counter & M32, (counter >> 32) & M32, blen, flags]
    for r in range(7):
        _g(s, 0, 4, 8, 12, m[0], m[1]); _g(s, 1, 5, 9, 13, m[2], m[3])
        _g(s, 2, 6, 10, 14, m[4], m[5]); _g(s, 3, 7, 11, 15, m[6], m[7])
        _g(s, 0, 5, 10, 15, m[8], m[9]); _g(s, 1, 6, 11, 12, m[10], m[11])
        _g(s, 2, 7, 8, 13, m[12], m[13]); _g(s, 3, 4, 9, 14, m[14], m[15])
        if r < 6:
            m = [m[PERM[i]] for i in range(16)]
    return [s[i] ^ s[i + 8] for i in range(8)]


def blake3_32(data: bytes) -> bytes:
    if len(data) > 1024:
        raise ValueError('only single-chunk inputs supported')
    blocks = [data[i:i + 64] for i in range(0, len(data), 64)] or [b'']
    cv = IV
    for i, b in enumerate(blocks):
        flags = (CHUNK_START if i == 0 else 0) | (CHUNK_END | ROOT if i == len(blocks) - 1 else 0)
        cv = _compress(cv, b.ljust(64, b'\0'), len(b), 0, flags)
    return struct.pack('<8I', *cv)


if __name__ == '__main__':
    # official test vectors (input = bytes(i % 251 for i in range(n)))
    assert blake3_32(b'').hex() == 'af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262'
    assert blake3_32(bytes([0])).hex() == '2d3adedff11b61f14c886e35afa036736dcd87a74d27b5c1510225d0f592e213'
    assert blake3_32(bytes(i % 251 for i in range(1023))).hex().startswith('10108970eeda3eb932baac1428c7a2163b0e924c9a9e25b35bba72b28f70bd11')
    print('blake3 ok')
