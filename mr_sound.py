"""Sound editor engine: read a Wwise bank from the game, swap some of its sounds for the player's own audio,
and pack the new bank as a mod.

Replaced sounds are written as plain PCM WEM files embedded in the bank (the game's own sounds are Vorbis),
the way working voice packs do it. Each sound object that plays a replaced source is pointed at the PCM codec,
the new size, and "in the bank" instead of streamed, so no separate media file is needed.
"""
from __future__ import annotations

import array
import hashlib
import os
import re
import shutil
import struct
import subprocess
import threading
import wave

import mr_pak

NOWIN = 0x08000000
PCM_CODEC = 0x00010001
RATE, CHANNELS = 48000, 2          # what files converted with ffmpeg become

KIND_LABELS = {'vo': 'Voix', 'sfx': 'Effets et capacités', 'display': 'Présentation au lobby',
               'display_breath': 'Respirations au lobby'}
LANG_LABELS = {'English(US)': 'anglais', 'Japanese(JP)': 'japonais', 'Chinese(CN)': 'chinois'}
GAME = 'game'                      # the "hero" holding the game's common sounds (combat, menus, announcer)
COMMON_LABELS = {'bnk_ui_battle': 'Combat : touches, kills, alertes', 'bnk_impact_general': 'Impacts des coups',
                 'bnk_ui_interface': 'Menus et interface', 'bnk_vo_system': 'Annonceur',
                 'bnk_ui_share': 'Interface : partage', 'bnk_ui_audiodevice': 'Interface : réglages audio',
                 'bnk_ui_tutorial_level': 'Tutoriel', 'bnk_impact_battlechess': 'Impacts (mode échecs)',
                 'bnk_ui_springfestival': 'Interface : fête du printemps', 'bnk_ui_winterfestival': 'Interface : fête d\'hiver'}
_COMMON_RE = re.compile(r'(?i)^marvel/content/wwiseaudio/(?:([^/]+)/)?(bnk_(?:ui|impact)_[a-z_]+|bnk_vo_system)\.bnk$')
_BANK_RE = re.compile(r'(?i)^marvel/content/wwiseaudio/(?:([^/]+)/)?bnk_(vo|sfx|display_breath|display)_(\d{7})\.bnk$')


# --------------------------------------------------------------------------- the game's sounds

def _patch_key(name):
    return tuple(int(x) for x in re.findall(r'\d+', name))


class GameAudio:
    """Every sound bank and media file of the game, newest patch first."""

    def __init__(self, paks_dir: str, oodle: str):
        self.oodle = oodle
        self.lock = threading.Lock()
        names = [f for f in os.listdir(paks_dir) if f.lower().endswith('.pak') and not f.startswith('~')]
        patches = sorted((f for f in names if f.lower().startswith('patch')), key=_patch_key, reverse=True)
        order = patches + [f for f in names if f.lower() == 'pakchunkwwise-windows.pak']
        self.where = {}             # lower path -> (pak file, path in the pak)
        self._open = {}
        for f in order:
            p = os.path.join(paks_dir, f)
            try:
                pk = self._pak(p)
            except (OSError, ValueError):
                continue
            for e in pk.entries:
                lo = e.lower()
                if (lo.endswith('.bnk') or lo.endswith('.wem')) and lo not in self.where:
                    self.where[lo] = (p, e)
        self.media = {}             # (lang or '', source id) -> lower path
        for lo in self.where:
            m = re.match(r'marvel/content/wwiseaudio/media/(?:([^/]+)/)?\d+/(\d+)\.wem$', lo)
            if m:
                self.media[((m.group(1) or '').lower(), int(m.group(2)))] = lo

    def _pak(self, p):
        if p not in self._open:
            self._open[p] = mr_pak.Pak(p, self.oodle)
        return self._open[p]

    def close(self):
        for pk in self._open.values():
            pk.close()
        self._open.clear()

    def banks(self, hero: str | None = None) -> list[dict]:
        out = []
        if hero == GAME:
            for lo, (_, real) in self.where.items():
                m = _COMMON_RE.match(real)
                if m:
                    out.append(dict(path=real, lang=m.group(1) or '', kind='common', skin='', name=m.group(2).lower()))
            top = list(COMMON_LABELS)
            out.sort(key=lambda b: (top.index(b['name']) if b['name'] in top else 99, b['name'],
                                    b['lang'] != 'English(US)', b['lang']))
            return out
        for lo, (_, real) in self.where.items():
            m = _BANK_RE.match(real)
            if m and (hero is None or m.group(3).startswith(hero)):
                out.append(dict(path=real, lang=m.group(1) or '', kind=m.group(2).lower(), skin=m.group(3)))
        order = {'vo': 0, 'sfx': 1, 'display': 2, 'display_breath': 3}
        out.sort(key=lambda b: (b['skin'], order.get(b['kind'], 9), b['lang'] != 'English(US)', b['lang']))
        return out

    def read(self, path: str) -> bytes:
        p, real = self.where[path.lower()]
        with self.lock:
            return self._pak(p).read(real)

    def full_media(self, sid: int, lang: str = '') -> bytes | None:
        """The whole file of a streamed sound (the bank only keeps its first part)."""
        lo = self.media.get((lang.lower(), sid)) or self.media.get(('', sid))
        return self.read(lo) if lo else None


def bank_label(b: dict, skin_label=None) -> str:
    if b['kind'] == 'common':
        t = COMMON_LABELS.get(b['name']) or b['name'].replace('bnk_', '').replace('_', ' ').capitalize()
        return t + (f' ({LANG_LABELS.get(b["lang"], b["lang"])})' if b['lang'] else '')
    t = KIND_LABELS.get(b['kind'], b['kind'])
    if b['lang']:
        t += f' ({LANG_LABELS.get(b["lang"], b["lang"])})'
    return f'{skin_label(b["skin"]) if skin_label else b["skin"]} · {t}'


# --------------------------------------------------------------------------- bank

class Bank:
    def __init__(self, data: bytes):
        self.data = bytes(data)
        self.secs = []              # (tag, content start, size)
        i = 0
        while i + 8 <= len(self.data):
            tag = self.data[i:i + 4]
            n = struct.unpack_from('<I', self.data, i + 4)[0]
            self.secs.append((tag, i + 8, n))
            i += 8 + n
        s = {t: (a, n) for t, a, n in self.secs}
        if b'BKHD' not in s:
            raise ValueError('ce fichier n\'est pas une banque de sons Wwise')
        self.version = struct.unpack_from('<I', self.data, s[b'BKHD'][0])[0]
        self.media = {}             # source id -> (start, size)
        self.didx = []
        if b'DIDX' in s and b'DATA' in s:
            o, n = s[b'DIDX']
            d0 = s[b'DATA'][0]
            for j in range(o, o + n, 12):
                wid, off, sz = struct.unpack_from('<III', self.data, j)
                self.media[wid] = (d0 + off, sz)
                self.didx.append(wid)
        self.refs = {}              # source id -> positions of its AkBankSourceData in sound objects
        self.stream = {}            # source id -> 0 in the bank, 1 start in the bank + file, 2 file only
        if b'HIRC' in s:
            h0, _ = s[b'HIRC']
            p = h0 + 4
            for _ in range(struct.unpack_from('<I', self.data, h0)[0]):
                t = self.data[p]
                size = struct.unpack_from('<I', self.data, p + 1)[0]
                if t == 2:
                    plugin, stype, sid = struct.unpack_from('<IBI', self.data, p + 9)
                    if plugin & 0xF == 1:           # a codec: the sound plays a media file
                        self.refs.setdefault(sid, []).append(p + 9)
                        self.stream[sid] = stype
                p += 5 + size

    def sounds(self) -> list[int]:
        return list(self.refs)          # in the order of the sound objects: the same after a rebuild

    def wem(self, sid: int) -> bytes | None:
        if sid not in self.media:
            return None
        o, n = self.media[sid]
        return self.data[o:o + n]

    def rebuild(self, repl: dict) -> bytes:
        """The bank with each source id of `repl` playing the given PCM WEM instead."""
        media = [(w, repl.get(w) or self.wem(w)) for w in self.didx]
        media += [(w, repl[w]) for w in sorted(repl) if w not in self.media]
        if self.didx == sorted(self.didx):
            media.sort()
        blob, didx = bytearray(), bytearray()
        for w, b in media:
            blob += b'\0' * (-len(blob) % 16)
            didx += struct.pack('<III', w, len(blob), len(b))
            blob += b
        h = next(((a, n) for t, a, n in self.secs if t == b'HIRC'), None)
        hirc = bytearray(self.data[h[0]:h[0] + h[1]]) if h else None
        for w, b in repl.items():
            for pos in self.refs.get(w, ()):
                q = pos - h[0]
                bits = hirc[q + 13]
                struct.pack_into('<IBII', hirc, q, PCM_CODEC, 0, w, len(b))
                hirc[q + 13] = bits & ~0x02         # no longer prefetched from a streamed file
        parts = []
        for t, a, n in self.secs:
            if t == b'DIDX' or t == b'DATA':
                continue
            parts.append((t, bytes(hirc) if t == b'HIRC' else self.data[a:a + n]))
            if t == b'BKHD':
                parts += [(b'DIDX', bytes(didx)), (b'DATA', bytes(blob))]
        # the media must start on a 16-byte boundary: Wwise pads the header for that
        head = parts[0][1][:40] if len(parts[0][1]) >= 40 else parts[0][1]
        before = 0
        for t, b in parts[1:]:
            if t == b'DATA':
                break
            before += 8 + len(b)
        pad = -(8 + len(head) + before + 8) % 16
        parts[0] = (b'BKHD', head + b'\0' * pad)
        return b''.join(t + struct.pack('<I', len(b)) + b for t, b in parts)


def wem_seconds(wem: bytes | None) -> float:
    """Length of a WEM from its header (Vorbis keeps the sample count there, PCM from the data size)."""
    if not wem or wem[:4] != b'RIFF':
        return 0.0
    i = 12
    fmt = None
    while i + 8 <= len(wem):
        tag = wem[i:i + 4]
        n = struct.unpack_from('<I', wem, i + 4)[0]
        if tag == b'fmt ':
            fmt = i + 8
        elif tag == b'data' and fmt is not None:
            tagf, ch, rate, _, align = struct.unpack_from('<HHIIH', wem, fmt)
            if tagf == 0xFFFF and rate:
                return struct.unpack_from('<I', wem, fmt + 24)[0] / rate
            if align and rate:
                return n / align / rate
            return 0.0
        i += 8 + n + (n & 1)
    if fmt is not None:
        tagf, ch, rate = struct.unpack_from('<HHI', wem, fmt)
        if tagf == 0xFFFF and rate:
            return struct.unpack_from('<I', wem, fmt + 24)[0] / rate
    return 0.0


# --------------------------------------------------------------------------- audio

class Audio:
    """16-bit PCM in memory."""

    def __init__(self, pcm: bytes, rate: int, channels: int):
        self.pcm, self.rate, self.ch = bytes(pcm), rate, channels

    @property
    def seconds(self) -> float:
        return len(self.pcm) / (2 * self.ch * self.rate) if self.rate else 0.0

    def cut(self, start: float, end: float) -> 'Audio':
        fb = 2 * self.ch
        a = max(0, int(start * self.rate)) * fb
        b = len(self.pcm) if end <= 0 else min(len(self.pcm), int(end * self.rate) * fb)
        return Audio(self.pcm[a:max(a, b)], self.rate, self.ch)

    def gain(self, factor: float) -> 'Audio':
        if abs(factor - 1) < 1e-3:
            return self
        a = array.array('h', self.pcm)
        a = array.array('h', (max(-32768, min(32767, int(v * factor))) for v in a))
        return Audio(a.tobytes(), self.rate, self.ch)

    def fade(self, fade_in: float, fade_out: float) -> 'Audio':
        if fade_in <= 0 and fade_out <= 0:
            return self
        a = array.array('h', self.pcm)
        n = len(a) // self.ch
        fi, fo = int(fade_in * self.rate), int(fade_out * self.rate)
        for i in range(min(fi, n)):
            k = i / fi
            for c in range(self.ch):
                a[i * self.ch + c] = int(a[i * self.ch + c] * k)
        for i in range(min(fo, n)):
            k = i / fo
            j = n - 1 - i
            for c in range(self.ch):
                a[j * self.ch + c] = int(a[j * self.ch + c] * k)
        return Audio(a.tobytes(), self.rate, self.ch)

    def peaks(self, cols: int) -> list[tuple[int, int]]:
        a = array.array('h', self.pcm)
        n = len(a)
        if not n or cols <= 0:
            return []
        step = max(1, n // cols)
        sub = max(1, step // 64) * self.ch          # sample a few values per column: fast enough in Python
        out = []
        for i in range(0, n, step):
            seg = a[i:i + step:sub]
            if seg:
                out.append((min(seg), max(seg)))
        return out[:cols]

    def peak_level(self) -> float:
        a = array.array('h', self.pcm)
        return max((abs(v) for v in a[::7]), default=0) / 32768

    def wav(self, path: str):
        with wave.open(path, 'wb') as w:
            w.setnchannels(self.ch)
            w.setsampwidth(2)
            w.setframerate(self.rate)
            w.writeframes(self.pcm)
        return path

    def wem(self) -> bytes:
        """A PCM WEM laid out like the ones in working voice packs."""
        mask = 0x4 if self.ch == 1 else 0x3
        cfg = self.ch | (1 << 8) | (mask << 12)
        fmt = struct.pack('<HHIIHHHHI', 0xFFFE, self.ch, self.rate, self.rate * self.ch * 2, self.ch * 2, 16, 6, 0, cfg)
        chunks = (b'fmt ' + struct.pack('<I', len(fmt)) + fmt
                  + b'hash' + struct.pack('<I', 16) + hashlib.md5(self.pcm).digest()
                  + b'junk' + struct.pack('<I', 12) + b'\0' * 12
                  + b'JUNK' + struct.pack('<I', 4) + b'\0' * 4
                  + b'data' + struct.pack('<I', len(self.pcm)) + self.pcm)
        if len(self.pcm) % 2:
            chunks += b'\0'
        return b'RIFF' + struct.pack('<I', 4 + len(chunks)) + b'WAVE' + chunks


def pcm_from_wem(wem: bytes) -> Audio | None:
    """Read back a PCM WEM made here (or any plain 16-bit PCM RIFF)."""
    if wem[:4] != b'RIFF':
        return None
    i, fmt, data = 12, None, None
    while i + 8 <= len(wem):
        tag = wem[i:i + 4]
        n = struct.unpack_from('<I', wem, i + 4)[0]
        if tag == b'fmt ':
            fmt = struct.unpack_from('<HHIIHH', wem, i + 8)
        elif tag == b'data':
            data = wem[i + 8:i + 8 + n]
        i += 8 + n + (n & 1)
    if not fmt or data is None or fmt[0] not in (1, 0xFFFE) or fmt[5] != 16:
        return None
    return Audio(data, fmt[2], fmt[1])


def ffmpeg_exe() -> str | None:
    p = shutil.which('ffmpeg')
    if p:
        return p
    base = os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Microsoft', 'WinGet', 'Packages')
    if os.path.isdir(base):
        for d in os.listdir(base):
            if d.lower().startswith('gyan.ffmpeg'):
                for root, _, files in os.walk(os.path.join(base, d)):
                    if 'ffmpeg.exe' in files:
                        return os.path.join(root, 'ffmpeg.exe')
    return None


def _read_wav(path: str) -> Audio:
    with wave.open(path, 'rb') as w:
        ch, sw, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        pcm = raw
    elif sw == 1:
        out = bytearray(len(raw) * 2)
        out[1::2] = bytes((b ^ 0x80) for b in raw)
        pcm = bytes(out)
    elif sw in (3, 4):
        out = bytearray(len(raw) // sw * 2)
        out[0::2] = raw[sw - 2::sw]
        out[1::2] = raw[sw - 1::sw]
        pcm = bytes(out)
    else:
        raise ValueError('format WAV non géré')
    if ch > 2:                                   # keep the front left and right
        a = array.array('h', pcm)
        b = array.array('h', bytes(len(a) // ch * 4))
        b[0::2] = a[0::ch]
        b[1::2] = a[1::ch]
        pcm, ch = b.tobytes(), 2
    return Audio(pcm, rate, ch)


def load_audio(path: str, work: str) -> Audio:
    """Any audio file the player picks: WAV directly, the rest (MP3, OGG, M4A, FLAC, video…) through ffmpeg."""
    if path.lower().endswith('.wav'):
        try:
            return _read_wav(path)
        except (wave.Error, ValueError, EOFError):
            pass                                  # float or compressed WAV: let ffmpeg read it
    ff = ffmpeg_exe()
    if not ff:
        raise RuntimeError('Pour ce type de fichier il faut ffmpeg (gratuit). Sinon, choisis un fichier WAV.')
    os.makedirs(work, exist_ok=True)
    out = os.path.join(work, 'import.wav')
    r = subprocess.run([ff, '-v', 'error', '-y', '-i', path, '-vn', '-ac', str(CHANNELS), '-ar', str(RATE),
                        '-c:a', 'pcm_s16le', out], capture_output=True, text=True, creationflags=NOWIN)
    if r.returncode != 0 or not os.path.exists(out):
        raise RuntimeError('ffmpeg n\'a pas pu lire ce fichier : ' + (r.stderr or '').strip()[:200])
    try:
        return _read_wav(out)
    finally:
        os.remove(out)


# --------------------------------------------------------------------------- mod

def safe_name(name: str) -> str:
    s = re.sub(r'[^A-Za-z0-9]+', '_', name).strip('_')
    return s[:40] or 'MonPack'


def mod_base(name: str) -> str:
    return f'SkinShift_Son_{safe_name(name)}_9999999_P'


def build_mod(mods_dir: str, name: str, banks: dict) -> str:
    """Write the pack; `banks` maps each bank path in the game to its new bytes."""
    p = os.path.join(mods_dir, mod_base(name) + '.pak')
    mr_pak.write_pak(p, banks)
    return p
