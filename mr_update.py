"""Updates from GitHub: looks for a newer release, downloads SkinShift-windows.zip, checks it, installs it.

A running program cannot replace its own files. So the new version is unpacked in a temporary folder and started
from there with --apply-update: it waits for the old one to close, puts the new files in place (the old ones are kept
until the end and come back if anything fails), then starts SkinShift again. The player's own files (settings,
pictures, caches) are never touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

VERSION = '1.0.15'                 # the release tag is this with a "v" in front (checked when the exe is built)
REPO = 'Flaimeur/skinshift'
ASSET = 'SkinShift-windows.zip'
PAGE = f'https://github.com/{REPO}/releases'
API = f'https://api.github.com/repos/{REPO}/releases?per_page=20'   # pre-releases too, unlike /latest
EXE = 'SkinShift.exe'
HERE = os.path.dirname(os.path.abspath(__file__))
OLD = '_ancienne_version'         # the replaced files, inside the program folder, until the next start
KEEP = {'settings.json', 'mods_cache.json', 'skin_meshes_seen.json', 'heroes.json', 'cache', 'work', OLD}
MAX_ZIP, MAX_UNPACKED = 300 << 20, 1 << 30


class UpdateError(Exception):
    pass


def _number(v: str) -> tuple:
    m = re.fullmatch(r'v?(\d+(?:\.\d+)*)', v.strip())
    if not m:
        return ()
    n = [int(x) for x in m.group(1).split('.')]
    while n and n[-1] == 0:
        n.pop()
    return tuple(n)


def can_install() -> bool:
    """Only the packaged exe updates itself; from source, git does it."""
    return bool(getattr(sys, 'frozen', False))


def _get(url: str, timeout: float):
    r = urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'SkinShift'}), timeout=timeout)
    if not r.geturl().startswith('https://'):
        r.close()
        raise UpdateError('adresse de téléchargement non sécurisée')
    return r


def check(timeout=10) -> dict | None:
    """The newer release: {version, url, sha256, size}, or None when this one is up to date."""
    with _get(API, timeout) as r:
        rels = json.loads(r.read(8 << 20))
    newer = [x for x in rels if not x.get('draft') and _number(str(x.get('tag_name') or '')) > _number(VERSION)]
    for rel in sorted(newer, key=lambda x: _number(x['tag_name']), reverse=True):
        for a in rel.get('assets') or []:          # none yet while GitHub is still building the exe
            m = re.fullmatch(r'sha256:([0-9a-f]{64})', str(a.get('digest') or ''))
            url = str(a.get('browser_download_url') or '')
            if a.get('name') == ASSET and m and url.startswith(f'https://github.com/{REPO}/releases/download/'):
                return dict(version=rel['tag_name'].lstrip('v'), url=url, sha256=m.group(1), size=int(a.get('size') or 0))
    return None


def download(rel: dict, progress=lambda done, total: None) -> str:
    """Download and check the release, unpack it; returns the folder of the new version."""
    tmp = tempfile.mkdtemp(prefix='skinshift_maj_')
    try:
        path, h, done = os.path.join(tmp, ASSET), hashlib.sha256(), 0
        with _get(rel['url'], 30) as r, open(path, 'wb') as f:
            while chunk := r.read(1 << 18):
                done += len(chunk)
                if done > MAX_ZIP:
                    raise UpdateError('fichier trop gros')
                h.update(chunk)
                f.write(chunk)
                progress(done, rel['size'])
        if h.hexdigest() != rel['sha256']:
            raise UpdateError('le fichier téléchargé est abîmé (empreinte différente de celle de GitHub)')
        return unpack(path, tmp)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def unpack(path: str, tmp: str) -> str:
    dest = os.path.join(tmp, 'new')
    with zipfile.ZipFile(path) as z:
        root = os.path.realpath(dest) + os.sep
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED or any(
                not os.path.realpath(os.path.join(dest, i.filename)).startswith(root) for i in z.infolist()
                if i.filename.strip('/.')):
            raise UpdateError('archive inattendue')
        z.extractall(dest)
    new = os.path.join(dest, 'SkinShift')
    if not os.path.isfile(os.path.join(new, EXE)):
        raise UpdateError(f'{EXE} manque dans l\'archive')
    return new


def _start(args, cwd):
    # PYINSTALLER_RESET_ENVIRONMENT: the started exe is a program of its own, not a helper of this one
    subprocess.Popen(args, cwd=cwd, env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'}, close_fds=True)


def start_install(new: str):
    """Start the new version's installer. SkinShift must close right after."""
    _start([os.path.join(new, EXE), '--apply-update', HERE, str(os.getpid())], new)


def writable() -> bool:
    try:
        p = os.path.join(HERE, '_ecriture_test')
        os.mkdir(p)
        os.rmdir(p)
        return True
    except OSError:
        return False


def _wait_closed(pid: int, seconds: int):
    import ctypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if h:
        done = k.WaitForSingleObject(ctypes.c_void_p(h), seconds * 1000) == 0
        k.CloseHandle(ctypes.c_void_p(h))
        if not done:
            raise UpdateError('SkinShift est resté ouvert')


def _move(src: str, dst: str, seconds: float):
    """Rename, trying again for a while: an antivirus or a closing program may still hold the file."""
    end = time.time() + seconds
    while True:
        try:
            return os.rename(src, dst)
        except PermissionError:
            if time.time() > end:
                raise
            time.sleep(0.5)


def replace_files(new: str, target: str, seconds: float = 30):
    """Put the new version's files in the program folder. All or nothing: on failure the old files come back."""
    if not os.path.isfile(os.path.join(target, EXE)):
        raise UpdateError(f'{target} n\'est pas un dossier SkinShift')
    old = os.path.join(target, OLD)
    shutil.rmtree(old, ignore_errors=True)
    if os.path.exists(old):         # still held by a program started from the old version: use another folder
        old = os.path.join(target, f'{OLD}_{int(time.time())}')
    os.makedirs(old, exist_ok=True)
    put, moved = [], []
    try:
        for name in os.listdir(new):
            dst = os.path.join(target, name)
            if name.lower() in KEEP and os.path.exists(dst):
                continue
            if os.path.exists(dst):
                _move(dst, os.path.join(old, name), seconds)
                moved.append(name)
            put.append(name)
            src = os.path.join(new, name)
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
    except BaseException:
        for name in put:
            dst = os.path.join(target, name)
            if os.path.isdir(dst):
                shutil.rmtree(dst, ignore_errors=True)
            elif os.path.exists(dst):
                os.remove(dst)
        for name in moved:
            os.rename(os.path.join(old, name), os.path.join(target, name))
        raise


def apply_update(target: str, pid: int):
    """What the new version does when started with --apply-update."""
    try:
        _wait_closed(pid, 60)
        replace_files(HERE, target)
    except Exception as e:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f'La mise à jour n\'a pas pu être installée :\n{e}\n\nTon ancienne version est '
                                               'toujours là.', 'SkinShift', 0x30)
    _start([os.path.join(target, EXE)], target)


def clean_up():
    """Remove what the last update left: the replaced files and the unpacked download."""
    if not can_install():
        return
    for f in os.listdir(HERE):
        if f == OLD or f.startswith(OLD + '_'):
            shutil.rmtree(os.path.join(HERE, f), ignore_errors=True)
    tmp = tempfile.gettempdir()
    for f in os.listdir(tmp):
        p = os.path.join(tmp, f)
        try:
            if f.startswith('skinshift_maj_') and time.time() - os.path.getmtime(p) > 20:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass
