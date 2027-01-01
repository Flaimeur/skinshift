"""Outfit pictures for SkinShift's "Tenues" view: a picture the user chose, a screenshot shipped with the mod,
or a 3D render of the mod's model with its textures. Cached in cache/thumbs/."""
from __future__ import annotations

import glob
import os
import shutil
import tempfile

import mr_core as core

HERE = os.path.dirname(os.path.abspath(__file__))
THUMBS = os.path.join(HERE, 'cache', 'thumbs')
EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.bmp')
RENDER_VERSION = '2'       # raise it when the 3D rendering changes: the automatic pictures are made again


def drop_old_renders():
    """Forget the automatic 3D pictures made by an older renderer. The player's own pictures are never touched."""
    mark = os.path.join(THUMBS, 'version.txt')
    try:
        if os.path.exists(mark) and open(mark).read().strip() == RENDER_VERSION:
            return
        os.makedirs(THUMBS, exist_ok=True)
        for f in os.listdir(THUMBS):
            if f.endswith('.png') and '.user' not in f and not f.startswith('_'):
                os.remove(os.path.join(THUMBS, f))
        with open(mark, 'w') as fh:
            fh.write(RENDER_VERSION)
    except OSError:
        pass


def user_pictures(base: str) -> list[str]:
    """Every picture the player added for this outfit / mod, oldest first."""
    if not os.path.isdir(THUMBS):
        return []
    pre = base + '.user'
    found = [os.path.join(THUMBS, f) for f in os.listdir(THUMBS)
             if f.startswith(pre) and os.path.splitext(f)[1].lower() in EXTS
             and (f[len(pre):].startswith('.') and (f[len(pre):].count('.') == 1 or f[len(pre) + 1:].split('.')[0].isdigit()))]
    return sorted(found, key=os.path.getmtime)


def user_picture(base: str) -> str | None:
    ps = user_pictures(base)
    return ps[0] if ps else None


def add_user_picture(base: str, src: str) -> str:
    import time
    os.makedirs(THUMBS, exist_ok=True)
    dst = os.path.join(THUMBS, f'{base}.user.{time.time_ns()}{os.path.splitext(src)[1].lower()}')
    shutil.copyfile(src, dst)
    return dst


def remove_picture(path: str):
    if path and os.path.exists(path) and os.path.dirname(os.path.abspath(path)) == os.path.abspath(THUMBS):
        os.remove(path)


def cached(base: str) -> str | None:
    p = user_picture(base)
    if p:
        return p
    p = os.path.join(THUMBS, base + '.png')
    return p if os.path.exists(p) else None


def remove_user_picture(base: str):
    for p in user_pictures(base):
        os.remove(p)


def set_user_picture(base: str, src: str) -> str:
    os.makedirs(THUMBS, exist_ok=True)
    for e in EXTS:
        old = os.path.join(THUMBS, base + '.user' + e)
        if os.path.exists(old):
            os.remove(old)
    dst = os.path.join(THUMBS, base + '.user' + os.path.splitext(src)[1].lower())
    shutil.copyfile(src, dst)
    return dst


def render(retoc, paks: str, oodle: str, files: dict, base: str, size=420) -> str | None:
    """3D picture of the mod's main model (front and back), from its files (on or off)."""
    import mr_explore as ex
    from PIL import Image
    tmp = tempfile.mkdtemp(prefix='skinshift_thumb_')
    try:
        fs = {}
        for ext, src in files.items():
            e = 'pak' if ext in ('.pak', '.bak_repak', '.disabled') else ext.lstrip('.')
            if e not in ('pak', 'utoc', 'ucas'):
                continue
            dst = os.path.join(tmp, base + '.' + e)
            shutil.copyfile(src, dst)
            fs[e] = dst
        if 'utoc' not in fs:
            return None
        c = ex.Contents(retoc, paks, fs, oodle, log=lambda *a: None).load()
        try:
            meshes = [i for i in c.items if i.kind == 'mesh']
            meshes.sort(key=lambda i: ('Lobby' in i.name, -(i.size or 0)))
            if not meshes:
                return None
            P, T, C, _ = ex.textured_model(c, meshes[0].file, log=lambda *a: None)
            a = ex.render_mesh(P, T, size=size, colors=C, zoom=1.05)
            b = ex.render_mesh(P, T, size=size, colors=C, yaw=1.5708 + 3.1416, zoom=1.05)
            w = size * 3 // 4
            out = Image.new('RGB', (w * 2, size), (20, 22, 29))
            out.paste(a.crop(((size - w) // 2, 0, (size + w) // 2, size)), (0, 0))
            out.paste(b.crop(((size - w) // 2, 0, (size + w) // 2, size)), (w, 0))
        finally:
            c.close()
        os.makedirs(THUMBS, exist_ok=True)
        p = os.path.join(THUMBS, base + '.png')
        out.save(p)
        return p
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def render_in_subprocess(retoc_exe: str, paks: str, oodle: str, files: dict, base: str, timeout=240) -> str | None:
    """Same as render(), in a separate Python process: its memory (meshes, textures) is given back to Windows
    as soon as the picture is saved, so SkinShift itself stays light."""
    import json
    import subprocess
    import sys
    if getattr(sys, 'frozen', False):            # packaged SkinShift.exe: it renders when started with --thumb
        cmd = [sys.executable, '--thumb']
    else:
        exe = sys.executable
        console = os.path.join(os.path.dirname(exe), 'python.exe')     # pythonw.exe or runtime\\SkinShift.exe
        cmd = [console if os.path.exists(console) else exe, os.path.abspath(__file__)]
    job = json.dumps({'retoc': retoc_exe, 'paks': paks, 'oodle': oodle, 'files': files, 'base': base})
    try:
        r = subprocess.run(cmd, input=job, capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=timeout, cwd=HERE, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                           | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
    except subprocess.TimeoutExpired:
        return None
    p = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ''
    return p if p and os.path.exists(p) else None


def _watchdog(parent: int, limit: float):
    """Never outlive SkinShift, nor run for ever: a left-over renderer holds the program's files, and an update
    then cannot replace them."""
    import ctypes
    import threading
    import time

    def alive(pid):
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259          # STILL_ACTIVE

    def watch():
        end = time.time() + limit
        while time.time() < end and alive(parent):
            time.sleep(2)
        os._exit(1)
    threading.Thread(target=watch, daemon=True).start()


def render_job():
    """The separate process: one job (JSON) on stdin, the picture's path on stdout."""
    import json
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    _watchdog(os.getppid(), 300)
    j = json.loads(sys.stdin.read())
    print(render(core.Retoc(j['retoc']), j['paks'], j['oodle'], j['files'], j['base']) or '')


if __name__ == '__main__':
    import sys
    sys.path.insert(0, HERE)
    render_job()
