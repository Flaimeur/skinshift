"""SkinShift (ex MR Skin Retarget) — move a Marvel Rivals skin mod onto another skin of the same hero."""
import ctypes
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
import tkinter.font as tkfont
import types
import webbrowser
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mr_core as core  # noqa: E402
import mr_assets
import mr_explore  # noqa: E402
import mr_manage  # noqa: E402
import mr_migrate  # noqa: E402
import mr_pak  # noqa: E402
import mr_sound  # noqa: E402
import mr_thumbs  # noqa: E402
import mr_ui  # noqa: E402
import mr_update  # noqa: E402

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # the app still works, without pictures
    Image = None

SETTINGS = os.path.join(HERE, 'settings.json')

# ---------------------------------------------------------------- theme
BG = '#0d0e12'
PANEL = '#14161d'
CARD = '#1a1d26'
CARD_HOVER = '#222634'
CARD_SEL = '#2a1b22'
LINE = '#2a2e3b'
TEXT = '#eef0f6'
MUTED = '#8b91a3'
FAINT = '#7d8396'
ACCENT = '#e62437'
ACCENT_HOVER = '#ff3a4d'
ACCENT_DIM = '#5a1a22'
OK = '#2fbf71'
WARN = '#f0a93b'

FONT = 'Segoe UI'
FONT_TITLE = 'Bahnschrift SemiBold'
FONT_D = 'Bahnschrift'
APP_NAME = 'SkinShift'
GOLD = '#ffc23d'


def load_json(path, default):
    try:
        return json.load(open(path, encoding='utf-8'))
    except Exception:
        return default


def pretty_mod_name(base: str) -> str:
    s = re.sub(r'_P$', '', re.sub(r'_\d+_P$', '', base))
    s = re.sub(r'_to_\d{7}$', '', s)
    while True:                         # sort prefixes modders add: "!", "z_", "A_", "1111"
        n = re.sub(r'^(?:[!~#]+|[A-Za-z]_(?=[A-Z0-9])|\d+(?=[A-Z])|\d{4}_(?=[A-Z]))', '', s)
        if n == s or not n:
            break
        s = n
    s = re.sub(r'[_\-]+', ' ', s).strip()
    s = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', s)
    s = ' '.join(w[:1].upper() + w[1:] if w.islower() else w for w in s.split())
    return s or base


# ---------------------------------------------------------------- icons
# Real vector icons from Windows' own icon font (Segoe Fluent Icons on Windows 11, Segoe MDL2 Assets on 10)
# in place of emoji: any label, button or menu entry whose text starts with one of these symbols gets the
# icon, drawn in the text colour.
ICONS = {
    '⚙': 0xE713, '🔍': 0xE721, '⌕': 0xE721, '📁': 0xE8B7, '⟳': 0xE72C, '↺': 0xE72C, '⟲': 0xE72C, '＋': 0xE710,
    '📦': 0xE7B8, '▶': 0xE768, '⚠': 0xE7BA, '☆': 0xE734, '★': 0xE735, '✎': 0xE70F, '🖼': 0xE91B, '⋯': 0xE712,
    '✓': 0xE73E, '✔': 0xE73E, '🏷': 0xE8EC, '🗑': 0xE74D, '🔗': 0xE71B, '🎨': 0xE790, '💾': 0xE74E, '⇄': 0xE8AB, '⏳': 0xE823, '📋': 0xE77F,
    '📄': 0xE8A5, '🔊': 0xE767, '➜': 0xE72A, '✕': 0xE711, '🎨': 0xE790, '👗': 0xE771, '👕': 0xE77B, '🎽': 0xE716,
    '☑': 0xE73A, '☐': 0xE739,
}
_ICON_FONT = next((f for f in (r'C:\Windows\Fonts\SegoeIcons.ttf', r'C:\Windows\Fonts\segmdl2.ttf') if os.path.exists(f)), None)
_icon_cache = {}


def split_icon(text):
    """'💾  Save' -> (0xE74E, 'Save'); text without a leading icon -> (None, text)."""
    if not isinstance(text, str) or not text or not _ICON_FONT:
        return None, text
    head = text[0]
    if head in ICONS:
        rest = text[1:].lstrip('\ufe0f').strip()
        return ICONS[head], rest
    return None, text


def icon_image(cp, px, color):
    """The icon as a Tk image, px pixels high, in this colour (cached)."""
    key = (cp, px, color)
    im = _icon_cache.get(key)
    if im is None:
        from PIL import Image, ImageDraw, ImageFont, ImageTk
        big = px * 4                                     # draw large, then shrink: smooth edges
        f = ImageFont.truetype(_ICON_FONT, big)
        mask = Image.new('L', (big + 8, big + 8), 0)
        ImageDraw.Draw(mask).text(((big + 8) // 2, (big + 8) // 2), chr(cp), font=f, fill=255, anchor='mm')
        mask = mask.resize((px + 2, px + 2), Image.LANCZOS)
        rgba = Image.new('RGBA', mask.size, color)
        rgba.putalpha(mask)
        im = _icon_cache[key] = ImageTk.PhotoImage(rgba)
    return im


def _font_px(widget, font, default=10):
    try:
        size = font[1] if isinstance(font, (tuple, list)) else int(str(font).split()[1])
    except Exception:
        size = default
    size = abs(int(size)) if int(size) > 0 else abs(int(size)) / max(1.0, float(widget.tk.call('tk', 'scaling')))
    return max(10, int(round(size * float(widget.tk.call('tk', 'scaling')) * 1.05)))


def _label_icons(cls):
    """Teach a Tk widget class to show a leading icon symbol as the real icon image (recoloured with fg)."""
    init, conf, cget = cls.__init__, cls.configure, cls.cget

    def convert(self, kw):
        """Rewrite configure options: icon symbol -> image; recolour the icon when fg or font change."""
        if 'text' in kw:
            cp, rest = split_icon(kw['text'])
            if cp is not None:
                kw['text'] = (' ' + rest) if rest else ''
                kw.setdefault('compound', 'left')
            elif getattr(self, '_icon', None) is not None:
                kw['image'] = ''                         # plain text again
            self._icon = cp
        if 'font' in kw:
            self._icon_font = kw['font']
        if getattr(self, '_icon', None) is not None and {'text', 'fg', 'foreground', 'font'} & kw.keys():
            fg = kw.get('fg') or kw.get('foreground') or str(cget(self, 'fg'))
            kw['image'] = icon_image(self._icon, _font_px(self, getattr(self, '_icon_font', (FONT, 10))), fg)
        return kw

    def __init__(self, master=None, cnf=None, **kw):
        kw = dict(cnf or {}, **kw)
        self._icon = None
        self._icon_font = kw.get('font', (FONT, 10))
        if split_icon(kw.get('text'))[0] is None:
            return init(self, master, **kw)
        text = kw.pop('text')
        init(self, master, **kw)
        conf(self, **convert(self, {'text': text}))

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, str):                          # option query
            return conf(self, cnf)
        kw = dict(cnf or {}, **kw)
        if not kw:
            return conf(self)
        return conf(self, **convert(self, kw))

    cls.__init__ = __init__
    cls.configure = cls.config = configure


_label_icons(tk.Label)


def _menu_icons():
    """Menu entries: a leading icon symbol becomes the icon image."""
    def wrap(orig):
        def f(self, cnf=None, **kw):
            kw = dict(cnf or {}, **kw)
            cp, rest = split_icon(kw.get('label'))
            if cp is not None:
                kw['label'] = '  ' + rest
                kw['image'] = icon_image(cp, _font_px(self, (FONT, 10)), TEXT)
                kw['compound'] = 'left'
            return orig(self, **kw)
        return f
    tk.Menu.add_command = wrap(tk.Menu.add_command)
    tk.Menu.add_cascade = wrap(tk.Menu.add_cascade)


_menu_icons()


# ---------------------------------------------------------------- widgets

class Images:
    """Rounded thumbnails from the asset cache, with a generated fallback (initials)."""

    def __init__(self, scale):
        self.scale = scale
        self.cache = {}

    def get(self, path, size, radius=10, label='?', dim=False):
        size = int(size * self.scale)
        key = (path, size, radius, label, dim)
        if key in self.cache:
            return self.cache[key]
        if Image is None:
            return None
        if path and os.path.exists(path):
            im = Image.open(path).convert('RGBA')
            w, h = im.size
            side = min(w, h)
            im = im.crop(((w - side) // 2, 0, (w - side) // 2 + side, side)).resize((size, size), Image.LANCZOS)
            bg = Image.new('RGBA', (size, size), '#262a36')
            bg.alpha_composite(im)
            im = bg
        else:
            im = Image.new('RGBA', (size, size), '#262a36')
            d = ImageDraw.Draw(im)
            d.text((size / 2, size / 2), label[:2].upper(), fill='#8b91a3', anchor='mm')
        if dim:
            im = Image.blend(im, Image.new('RGBA', im.size, CARD), 0.6)
        mask = Image.new('L', (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), int(radius * self.scale), fill=255)
        out = Image.new('RGBA', (size, size), (0, 0, 0, 0))
        out.paste(im, (0, 0), mask)
        photo = ImageTk.PhotoImage(out)
        self.cache[key] = photo
        return photo


class Scrollable(tk.Frame):
    """Vertical scroll area; mouse wheel works while the pointer is over it."""

    def __init__(self, parent, bg=PANEL):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, yscrollincrement=40)
        self.bar = ttk.Scrollbar(self, orient='vertical', command=self._bar, style='Dark.Vertical.TScrollbar')
        self._acc = 0.0
        self._wheel_pending = False
        self._tracked = []
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor='nw')
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.pack(side='left', fill='both', expand=True)
        self.bar.pack(side='right', fill='y')
        self.inner.bind('<Configure>', lambda e: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>', lambda e: (self.canvas.itemconfigure(self.win, width=e.width),
                                                   self.after_idle(self._virtual)))
        if not Scrollable._bound:                    # one wheel handler for the whole app, not one per list
            Scrollable._bound = True
            # on the main window: a handler registered by a widget dies with that widget
            Scrollable._top = self._root()
            Scrollable._top.bind_all('<MouseWheel>', Scrollable._dispatch, add='+')

    _bound = False

    @staticmethod
    def _dispatch(e):
        """Scroll the innermost list under the pointer."""
        try:
            w = Scrollable._top.winfo_containing(e.x_root, e.y_root)
        except (KeyError, tk.TclError, AttributeError):    # pointer over a menu or a closed window
            return
        while w is not None:
            if isinstance(w, Scrollable):
                return w._wheel(e)
            w = w.master

    def _wheel(self, e):
        if self.canvas.yview() != (0.0, 1.0):
            self._acc += -e.delta / 120 * 3        # 3 steps of 40 px per notch
            if not self._wheel_pending:
                # first notch moves at once; notches arriving while the list repaints (fast spins) are merged
                # into one bigger move, at most ~30 per second, so the list never falls behind the wheel
                self._wheel_pending = True
                now = time.perf_counter()
                wait = max(0, int((getattr(self, '_last_move', 0) + 0.033 - now) * 1000))
                if wait:
                    self.after(wait, self._apply_wheel)
                else:
                    self.after_idle(self._apply_wheel)

    def _apply_wheel(self):
        self._wheel_pending = False
        self._last_move = time.perf_counter()
        steps = int(self._acc)
        self._acc -= steps
        if steps:
            self._frozen(lambda: self.canvas.yview_scroll(steps, 'units'))

    def _bar(self, *args):
        self._frozen(lambda: self.canvas.yview(*args))

    def _frozen(self, move):
        """Move the list, then draw the cards that came near the screen. (Pausing Windows painting while moving
        left ghost copies of the cards.)"""
        move()
        self._virtual()

    def clear(self):
        for c in self.inner.winfo_children():
            c.destroy()
        self.canvas.yview_moveto(0)

    def track(self, card):
        """(Kept for callers: hiding far-away cards cost more than it saved, so nothing is done here.)"""

    def _virtual(self):
        pass

    def begin(self):
        """Start building a new content frame while the old one stays on screen; call commit() when done."""
        self._tracked = []
        self._old = self.inner
        self.inner = tk.Frame(self.canvas, bg=self._old.cget('bg'))
        self.inner.bind('<Configure>', lambda e: self.canvas.configure(scrollregion=self.canvas.bbox('all')))

    def commit(self, y=0.0):
        """Swap in the content built since begin(). (No painting freeze here: pausing Windows painting while
        child windows move leaves ghost copies of them on screen.)"""
        old = getattr(self, '_old', None)
        self.canvas.itemconfigure(self.win, window=self.inner)
        self._old = None
        if old is not None and old is not self.inner:
            old.destroy()
        self.inner.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))
        self.canvas.yview_moveto(y)
        self._virtual()


class Card(tk.Frame):
    """Clickable surface: hover and selected states, children inherit the background."""

    def __init__(self, parent, on_click=None, enabled=True, **kw):
        super().__init__(parent, bg=CARD, highlightthickness=2, highlightbackground=CARD, highlightcolor=CARD, cursor='hand2' if enabled else '', **kw)
        self.on_click, self.enabled, self.selected = on_click, enabled, False
        self.bind('<Enter>', lambda e: self._paint(hover=True))
        self.bind('<Leave>', lambda e: self._paint())
        self.bind('<Button-1>', self._click)

    def finish(self):
        """Call once children are added: bind them like the card."""
        def walk(w):
            for c in w.winfo_children():
                c.bind('<Button-1>', self._click)
                c.bind('<Enter>', lambda e: self._paint(hover=True))
                if self.enabled:
                    c.configure(cursor='hand2')
                walk(c)
        walk(self)
        self._paint()

    def _click(self, e=None):
        if self.enabled and self.on_click:
            self.on_click(self)

    def set_selected(self, v):
        self.selected = v
        self._paint()

    def _paint(self, hover=False):
        if self.selected:
            bg, border = CARD_SEL, ACCENT
        elif hover and self.enabled:
            bg, border = CARD_HOVER, LINE
        else:
            bg, border = CARD, CARD
        self.configure(bg=bg, highlightbackground=border, highlightcolor=border)

        def walk(w):
            for c in w.winfo_children():
                if getattr(c, 'keep_bg', False):
                    continue
                try:
                    c.configure(bg=bg)
                except tk.TclError:
                    pass
                walk(c)
        walk(self)


class Tooltip:
    def __init__(self, widget, text):
        self.w, self.text, self.tip = widget, text, None
        widget.bind('<Enter>', self.show, add='+')
        widget.bind('<Leave>', self.hide, add='+')

    def show(self, e=None):
        if self.tip:
            return
        x, y = self.w.winfo_rootx(), self.w.winfo_rooty() + self.w.winfo_height() + 4
        self.tip = tk.Toplevel(self.w)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f'+{x}+{y}')
        tk.Label(self.tip, text=self.text, bg='#2a2e3b', fg=TEXT, font=(FONT, 8), padx=8, pady=3).pack()

    def hide(self, e=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


class Pill(tk.Label):
    def __init__(self, parent, text, fg, bg):
        super().__init__(parent, text=text, fg=fg, bg=bg, font=(FONT, 7, 'bold'), padx=6, pady=1)
        self.keep_bg = True


class Button(tk.Canvas):
    """Flat rounded button drawn on a canvas."""

    def __init__(self, parent, text, command, primary=True, width=200, height=46, font_size=12, bg=PANEL):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, bd=0, cursor='hand2')
        self.text, self.command, self.primary = text, command, primary
        self.w, self.h, self.fs = width, height, font_size
        self.enabled, self.hover = True, False
        self.bind('<Enter>', lambda e: self._set(hover=True))
        self.bind('<Leave>', lambda e: self._set(hover=False))
        self.bind('<Button-1>', lambda e: self.enabled and self.command())
        self.bind('<Configure>', lambda e: self._draw())
        self._draw()

    def _set(self, hover):
        self.hover = hover
        self._draw()

    def set_enabled(self, v):
        self.enabled = v
        self.configure(cursor='hand2' if v else '')
        self._draw()

    def set_text(self, t):
        self.text = t
        self._draw()

    def _draw(self):
        self.delete('all')
        w, h, r = self.winfo_width() if self.winfo_width() > 1 else self.w, self.h, 10
        if self.primary:
            fill = (ACCENT_HOVER if self.hover else ACCENT) if self.enabled else ACCENT_DIM
            fg = TEXT if self.enabled else '#a77a80'
            outline = fill
        else:
            fill = CARD_HOVER if self.hover and self.enabled else CARD
            fg = TEXT if self.enabled else FAINT
            outline = LINE
        pts = [r, 0, w - r, 0, w, 0, w, r, w, h - r, w, h, w - r, h, r, h, 0, h, 0, h - r, 0, r, 0, 0]
        self.create_polygon(pts, smooth=True, fill=fill, outline=outline)
        cp, rest = split_icon(self.text)
        if cp is None:
            self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=(FONT, self.fs, 'bold'))
            return
        self._img = icon_image(cp, _font_px(self, (FONT, self.fs + 1)), fg)
        if not rest:
            self.create_image(w / 2, h / 2, image=self._img)
            return
        tid = self.create_text(0, h / 2, text=rest, fill=fg, font=(FONT, self.fs, 'bold'), anchor='w')
        tw = self.bbox(tid)[2] - self.bbox(tid)[0]
        iw = self._img.width()
        x0 = (w - (iw + 8 + tw)) / 2
        self.create_image(x0 + iw / 2, h / 2, image=self._img)
        self.coords(tid, x0 + iw + 8, h / 2)


class Toggle(tk.Frame):
    def __init__(self, parent, text, variable, bg=PANEL):
        super().__init__(parent, bg=bg)
        self.var = variable
        self.c = tk.Canvas(self, width=40, height=22, bg=bg, highlightthickness=0, cursor='hand2')
        self.c.pack(side='left')
        lbl = tk.Label(self, text=text, bg=bg, fg=TEXT, font=(FONT, 10), cursor='hand2')
        lbl.pack(side='left', padx=8)
        for w in (self.c, lbl):
            w.bind('<Button-1>', lambda e: self.var.set(not self.var.get()))
        self.var.trace_add('write', lambda *a: self._draw())
        self._draw()

    def _draw(self):
        c, on = self.c, self.var.get()
        c.delete('all')
        col = ACCENT if on else '#3a3f4f'
        c.create_oval(1, 1, 21, 21, fill=col, outline=col)
        c.create_oval(19, 1, 39, 21, fill=col, outline=col)
        c.create_rectangle(11, 1, 29, 21, fill=col, outline=col)
        x = 29 if on else 11
        c.create_oval(x - 8, 3, x + 8, 19, fill='white', outline='white')


# ---------------------------------------------------------------- app

class App(tk.Tk):
    def __init__(self):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        super().__init__()
        self.title(APP_NAME)
        self.configure(bg=BG)
        ico = os.path.join(HERE, 'assets', 'logo.ico')
        if os.path.exists(ico):
            try:
                self.iconbitmap(default=ico)
            except tk.TclError:
                pass
        try:      # sharp icon at every size (taskbar, Alt+Tab, title bar)
            from PIL import Image, ImageTk
            self._icons = [ImageTk.PhotoImage(Image.open(os.path.join(HERE, 'assets', f'logo_{n}.png')))
                           for n in (256, 64, 48, 32) if os.path.exists(os.path.join(HERE, 'assets', f'logo_{n}.png'))]
            if self._icons:
                self.iconphoto(True, *self._icons)
        except Exception:
            pass
        self.after(10, self._dark_titlebar)
        self.after(50, self._taskbar_icon)
        self.scale = max(1.0, self.winfo_fpixels('1i') / 96)
        self.geometry(f'{int(1200 * self.scale)}x{int(800 * self.scale)}')
        self.minsize(int(980 * self.scale), int(640 * self.scale))
        self.settings = load_json(SETTINGS, {})
        self.assets = mr_assets.Assets()
        self.img = Images(self.scale)
        self.q = queue.Queue()
        self.retoc = None
        self.game = None
        self.mod = None
        self.mods = {}          # base -> ModInfo
        self.mod_cards = {}     # base -> Card
        self.targets = {}       # skin -> (skin, pairs, problems, others)
        self.tile_cards = {}    # skin -> Card
        self.target = None
        self.busy = False
        self.incomplete = []
        self.paks_var = tk.StringVar()
        self.status_var = tk.StringVar(value='Démarrage…')
        self.install_var = tk.BooleanVar(value=self.settings.get('install', True))
        self.search_var = tk.StringVar()
        self._mods_q_after = None
        self.search_var.trace_add('write', lambda *a: self._search_later())
        self._styles()
        self._build()
        self.after(80, self._poll)
        self.after(150, self.init_env)
        self.updating = False
        # the installer of an update has closed by then: its temporary folder can go
        self.after(60000, lambda: self.updating or threading.Thread(target=mr_update.clean_up, daemon=True).start())
        if self.settings.get('check_updates', True):
            self.after(3000, self.check_update)

    # ------------------------------------------------------------------ layout
    def _dark_titlebar(self):
        """Windows 10/11: dark title bar matching the header colour."""
        try:
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            dwm = ctypes.windll.dwmapi
            on = ctypes.c_int(1)
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
            color = ctypes.c_int(0x001C1412)  # COLORREF 0x00BBGGRR = #12141c
            dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), ctypes.sizeof(color))
            text = ctypes.c_int(0x00F6F0EE)
            dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), ctypes.sizeof(text))
        except Exception:
            pass

    def _styles(self):
        s = ttk.Style(self)
        s.theme_use('clam')
        s.configure('Dark.Vertical.TScrollbar', background=CARD, troughcolor=PANEL, bordercolor=PANEL,
                    arrowcolor=MUTED, lightcolor=CARD, darkcolor=CARD, gripcount=0, arrowsize=12)
        s.map('Dark.Vertical.TScrollbar', background=[('active', CARD_HOVER)])
        s.configure('Red.Horizontal.TProgressbar', background=ACCENT, troughcolor=BG, bordercolor=BG,
                    lightcolor=ACCENT, darkcolor=ACCENT, thickness=3)
        s.configure('Dark.TCombobox', fieldbackground=CARD, background=CARD, foreground=TEXT, arrowcolor=TEXT,
                    bordercolor=LINE, lightcolor=CARD, darkcolor=CARD, selectbackground=CARD, selectforeground=TEXT)
        self.option_add('*TCombobox*Listbox.background', CARD)
        self.option_add('*TCombobox*Listbox.foreground', TEXT)

    def _build(self):
        # header: gradient band with logo, title, status badge and quick buttons
        HEAD = '#12141c'
        head = tk.Frame(self, bg=HEAD)
        head.pack(fill='x')
        self.head_bg = tk.Canvas(head, height=int(84 * self.scale), bg=HEAD, highlightthickness=0, bd=0)
        self.head_bg.pack(fill='x')
        self.head_bg.bind('<Configure>', self._draw_header)
        hin = tk.Frame(self.head_bg, bg=HEAD)   # right-hand controls; logo and title are drawn on the canvas
        self._head_inner = hin
        self.head_win = None
        self.gear = Button(hin, '⚙  Réglages', self.open_settings, primary=False, width=118, height=34, font_size=9, bg=HEAD)
        self.gear.pack(side='right', padx=(6, 0))
        Button(hin, '📁  ~mods', lambda: self.open_folder(os.path.join(self.paks_var.get(), '~mods')),
               primary=False, width=100, height=34, font_size=9, bg=HEAD).pack(side='right', padx=6)
        Button(hin, '🔍  Explorer', lambda: self.open_explorer(), primary=False, width=110, height=34, font_size=9,
               bg=HEAD).pack(side='right', padx=6)
        Button(hin, '🖼  Interface', lambda: self.open_ui_editor(), primary=False, width=116, height=34, font_size=9,
               bg=HEAD).pack(side='right', padx=6)
        Button(hin, '⟳', lambda: self.reload_game(), primary=False, width=40, height=34, font_size=12, bg=HEAD).pack(side='right', padx=6)
        self.warn_chip = tk.Label(hin, text='', bg='#2b2310', fg=GOLD, font=(FONT_D, 9, 'bold'), padx=10, pady=6, cursor='hand2')
        self.warn_chip.bind('<Button-1>', lambda e: self.show_incomplete())
        st = tk.Frame(hin, bg='#1b1e28', highlightthickness=1, highlightbackground=LINE)
        self.status_box = st           # only shown while something is happening (see _status_changed)
        self._status_hide = None
        self.status_var.trace_add('write', lambda *a: self._status_changed())
        self.status_dot = tk.Canvas(st, width=10, height=10, bg='#1b1e28', highlightthickness=0)
        self.status_dot.pack(side='left', padx=(10, 6), pady=8)
        tk.Label(st, textvariable=self.status_var, bg='#1b1e28', fg=TEXT, font=(FONT, 9)).pack(side='left', padx=(0, 12))
        self.prog = ttk.Progressbar(self, mode='determinate', value=0, style='Red.Horizontal.TProgressbar')
        self.prog.pack(fill='x')
        self.set_dot(WARN)

        # tabs: the two things SkinShift does, and the big Launch button
        tabs = tk.Frame(self, bg=HEAD)
        tabs.pack(fill='x')
        self.tab_btns = {}
        for key, text in (('mods', '👗  Mes tenues'), ('move', '⇄  Déplacer un skin')):
            f = tk.Frame(tabs, bg=HEAD, cursor='hand2')
            f.pack(side='left', padx=(24 if key == 'mods' else 4, 4))
            lbl = tk.Label(f, text=text, bg=HEAD, fg=MUTED, font=(FONT_D, 12, 'bold'), padx=14, pady=9, cursor='hand2')
            lbl.pack()
            bar = tk.Frame(f, bg=HEAD, height=3)
            bar.pack(fill='x')
            for w in (f, lbl):
                w.bind('<Button-1>', lambda e, k=key: self.show_page(k))
                w.bind('<Enter>', lambda e, l=lbl, k=key: l.configure(fg=TEXT) if self.page != k else None)
                w.bind('<Leave>', lambda e, l=lbl, k=key: l.configure(fg=MUTED) if self.page != k else None)
            self.tab_btns[key] = (lbl, bar)
        self.launch_btn = Button(tabs, '▶  Lancer le jeu', self.launch_game, width=170, height=36, font_size=10, bg=HEAD)
        self.launch_btn.pack(side='right', padx=24, pady=6)
        tk.Frame(self, bg=LINE, height=1).pack(fill='x')

        self.banner = tk.Frame(self, bg=BG)
        self.banner.pack(fill='x', padx=24)
        self.pages = tk.Frame(self, bg=BG)
        self.pages.pack(fill='both', expand=True)
        self.page = None
        self.page_mods_holder = tk.Frame(self.pages, bg=BG)
        self.manager = None
        self.page_wait = tk.Label(self.page_mods_holder, text='Lecture des fichiers du jeu…', bg=BG, fg=MUTED, font=(FONT, 11))
        self.page_wait.pack(pady=80)
        pm = self.page_move = tk.Frame(self.pages, bg=BG)

        # body
        body = tk.Frame(pm, bg=BG)
        body.pack(fill='both', expand=True, padx=24, pady=(10, 0))
        body.columnconfigure(0, weight=5, uniform='c')
        body.columnconfigure(1, weight=8, uniform='c')
        body.rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=PANEL)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        self._section(left, '1', 'Ton mod', 'Mods de skins installés dans ~mods')
        self.hero_filter = None
        self.hero_chips = tk.Frame(left, bg=PANEL)
        self.hero_chips.pack(fill='x', padx=16, pady=(0, 8))
        self.hero_chips.bind('<Configure>', lambda e: self._layout_hero_chips())
        sb = tk.Frame(left, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        sb.pack(fill='x', padx=16, pady=(0, 10))
        tk.Label(sb, text='⌕', bg=CARD, fg=MUTED, font=(FONT, 12)).pack(side='left', padx=(10, 4))
        e = tk.Entry(sb, textvariable=self.search_var, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat', font=(FONT, 10))
        e.pack(side='left', fill='x', expand=True, ipady=6)
        hint = tk.Label(sb, text='Rechercher un mod, un héros, un skin…', bg=CARD, fg=FAINT, font=(FONT, 10), cursor='xterm')
        hint.bind('<Button-1>', lambda ev: e.focus_set())

        def show_hint(*a):
            if self.search_var.get() or self.focus_get() is e:
                hint.place_forget()
            else:
                hint.place(in_=e, x=2, rely=0.5, anchor='w')
        self.search_var.trace_add('write', show_hint)
        e.bind('<FocusIn>', show_hint)
        e.bind('<FocusOut>', show_hint)
        self.after(60, show_hint)
        self.mod_list = Scrollable(left)
        self.mod_list.pack(fill='both', expand=True, padx=(16, 4))
        Button(left, '＋  Ouvrir un autre mod (.utoc)…', self.browse_mod, primary=False, height=38, font_size=9).pack(fill='x', padx=16, pady=12)

        right = tk.Frame(body, bg=PANEL)
        right.grid(row=0, column=1, sticky='nsew')
        self._section(right, '2', 'Skin cible', 'Sur quel skin du héros veux-tu voir le mod ?')
        self.hero_bar = tk.Frame(right, bg=PANEL)
        self.hero_bar.pack(fill='x', padx=16, pady=(0, 8))
        self.tiles = Scrollable(right)
        self.tiles.pack(fill='both', expand=True, padx=(16, 4), pady=(0, 12))
        self.tiles.canvas.bind('<Configure>', self._tiles_resized, add='+')
        self._tile_cols = 0

        # footer
        foot = tk.Frame(pm, bg=PANEL)
        foot.pack(fill='x', padx=24, pady=14)
        inner = tk.Frame(foot, bg=PANEL)
        inner.pack(fill='x', padx=18, pady=14)
        self.run_btn = Button(inner, 'Créer le mod', self.start_run, width=220, height=50, font_size=13)
        self.run_btn.pack(side='right')
        Toggle(inner, 'Installer dans ~mods', self.install_var).pack(side='right', padx=24)
        prev = tk.Frame(inner, bg=PANEL)
        prev.pack(side='left', padx=(0, 16))
        self.prev_src = tk.Label(prev, bg=PANEL)
        self.prev_src.pack(side='left')
        tk.Label(prev, text='➜', bg=PANEL, fg=ACCENT, font=(FONT_TITLE, 18)).pack(side='left', padx=10)
        self.prev_dst = tk.Label(prev, bg=PANEL)
        self.prev_dst.pack(side='left')
        self.summary_title = tk.Label(inner, text='Choisis un mod', bg=PANEL, fg=TEXT, font=(FONT_TITLE, 13), anchor='w')
        self.summary_title.pack(fill='x')
        self.summary_sub = tk.Label(inner, text='', bg=PANEL, fg=MUTED, font=(FONT, 9), anchor='w', justify='left', wraplength=int(440 * self.scale))
        self.summary_sub.pack(fill='x')
        self.run_btn.set_enabled(False)

        logbar = tk.Frame(pm, bg=BG)
        logbar.pack(fill='x', padx=24, pady=(0, 4))
        self.log_toggle = tk.Label(logbar, text='▸ Journal', bg=BG, fg=FAINT, font=(FONT, 9), cursor='hand2')
        self.log_toggle.pack(side='left')
        self.log_toggle.bind('<Button-1>', lambda e: self.toggle_log())
        self.log = tk.Text(pm, height=9, bg=PANEL, fg=MUTED, insertbackground=TEXT, relief='flat', font=('Consolas', 9),
                           state='disabled', padx=12, pady=8, highlightthickness=0)
        self.log_shown = False
        self.show_page(self.settings.get('page', 'mods'))

    # ------------------------------------------------------------------ pages
    def show_page(self, key):
        if key == self.page:
            return
        if self.page == 'mods' and self.manager is not None:
            self.manager.leave()
        self.page = key
        for k, (lbl, bar) in self.tab_btns.items():
            on = k == key
            lbl.configure(fg=TEXT if on else MUTED)
            bar.configure(bg=ACCENT if on else '#12141c')
        self.page_mods_holder.pack_forget()
        self.page_move.pack_forget()
        if key == 'mods':
            self.page_mods_holder.pack(fill='both', expand=True)
            if self.manager is not None:
                self.manager.scan()
        else:
            self.page_move.pack(fill='both', expand=True)
            if getattr(self, 'move_list_dirty', False):
                self.move_list_dirty = False
                self.fill_mods()
            if getattr(self, 'mods_dirty', False):
                self.mods_dirty = False
                self.reload_game(mods_only=True)
        self.settings['page'] = key            # saved with the other settings

    def ensure_manager(self):
        """The 'Mes tenues' page is built once the game folder is known."""
        if self.manager is None and self.retoc and os.path.isdir(self.paks_var.get()):
            self.page_wait.destroy()
            self.manager = ModsManager(self, self.page_mods_holder)
            self.manager.pack(fill='both', expand=True)

    def reading(self, done, total):
        """Progress of the reading of ~mods, before the outfits page exists."""
        text = f'Lecture des mods… {done} / {total}'
        self.status_var.set(text)
        if self.manager is None and self.page_wait.winfo_exists():
            self.page_wait.configure(text=text)

    def launch_game(self):
        if mr_manage.game_running():
            messagebox.showinfo(APP_NAME, 'Marvel Rivals est déjà lancé.\nLes changements de tenues comptent au prochain lancement : '
                                          'ferme le jeu puis relance-le d\'ici.')
            return
        try:
            os.startfile('steam://rungameid/2767030')
        except OSError as e:
            messagebox.showerror(APP_NAME, f'Impossible de lancer le jeu via Steam : {e}')
            return
        self.status_var.set('Lancement de Marvel Rivals…')

    def _status_changed(self):
        box = getattr(self, 'status_box', None)
        if box is None:
            return
        if self._status_hide:
            self.after_cancel(self._status_hide)
            self._status_hide = None
        text = self.status_var.get()
        if not text or text.startswith('Prêt'):
            box.pack_forget()
            return
        box.pack(side='right', padx=14)
        self._status_hide = self.after(7000, self._hide_status)

    def _hide_status(self):
        self._status_hide = None
        if self.busy:                                   # still working: keep it up
            self._status_hide = self.after(2000, self._hide_status)
        else:
            self.status_box.pack_forget()

    def _taskbar_icon(self):
        window_identity(self)

    def _section(self, parent, num, title, sub):
        f = tk.Frame(parent, bg=PANEL)
        f.pack(fill='x', padx=16, pady=(16, 12))
        tk.Label(f, text=num, bg=ACCENT, fg='white', font=(FONT_TITLE, 13), width=2).pack(side='left', padx=(0, 12), ipady=2)
        b = tk.Frame(f, bg=PANEL)
        b.pack(side='left')
        tk.Label(b, text=title.upper(), bg=PANEL, fg=TEXT, font=(FONT_TITLE, 14)).pack(anchor='w')
        tk.Label(b, text=sub, bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(anchor='w')

    def toggle_log(self):
        self.log_shown = not self.log_shown
        if self.log_shown:
            self.log.pack(fill='x', padx=24, pady=(0, 16))
            self.log_toggle.configure(text='▾ Journal')
        else:
            self.log.pack_forget()
            self.log_toggle.configure(text='▸ Journal')

    def _logo(self, size):
        if Image is None:
            return None
        key = ('logo', size)
        self._logos = getattr(self, '_logos', {})
        if key not in self._logos:
            src = os.path.join(HERE, 'assets', 'logo_256.png')
            if not os.path.exists(src):
                return None
            n = int(size * self.scale)
            self._logos[key] = ImageTk.PhotoImage(Image.open(src).resize((n, n), Image.LANCZOS))
        return self._logos[key]

    def _draw_header(self, e):
        c, s = self.head_bg, self.scale
        w, h = e.width, e.height
        c.delete('all')
        if Image is not None:
            # dark band, red glow fading from the left, thin accent line at the bottom
            im = Image.new('RGB', (w, h), (18, 20, 28))
            fade = Image.linear_gradient('L').rotate(-90).resize((w, h))   # 255 on the left -> 0 on the right
            im = Image.composite(Image.new('RGB', (w, h), (84, 12, 24)), im, fade.point(lambda v: int(v * 0.6)))
            line = Image.linear_gradient('L').rotate(-90).resize((w, 3))
            im.paste(Image.new('RGB', (w, 3), (230, 36, 55)), (0, h - 3), line)
            # comic-style halftone dots fading to the right
            d = ImageDraw.Draw(im)
            step = max(8, int(9 * s))
            for gx in range(0, int(w * 0.55), step):
                fall = 1 - gx / (w * 0.55)
                for gy in range(0, h - 3, step):
                    rad = fall * step * 0.32 * (0.6 + 0.4 * ((gy // step) % 2))
                    if rad > 0.6:
                        ox = gx + (step / 2 if (gy // step) % 2 else 0)
                        d.ellipse((ox - rad, gy - rad, ox + rad, gy + rad), fill=(110, 22, 36))
            self._head_photo = ImageTk.PhotoImage(im)
            c.create_image(0, 0, image=self._head_photo, anchor='nw')
        x = int(24 * s)
        logo = self._logo(48)
        if logo:
            c.create_image(x, h // 2, image=logo, anchor='w')
            x += int(62 * s)
        t1 = c.create_text(x, h // 2 - int(10 * s), text='SKIN', fill=TEXT, font=(FONT_TITLE, 22), anchor='w')
        t2 = c.create_text(c.bbox(t1)[2] + 1, h // 2 - int(10 * s), text='SHIFT', fill=ACCENT, font=(FONT_TITLE, 22), anchor='w')
        x3 = c.bbox(t2)[2] + int(14 * s)
        bx = c.create_text(x3 + int(6 * s), h // 2 - int(8 * s), text='POUR MARVEL RIVALS', fill='#ff8592', font=(FONT_D, 7, 'bold'), anchor='w')
        bb = c.bbox(bx)
        r = c.create_rectangle(bb[0] - 7, bb[1] - 3, bb[2] + 7, bb[3] + 3, fill='#3a1720', outline='#6a2030')
        c.tag_raise(bx, r)
        c.create_text(x + 2, h // 2 + int(15 * s), text='Mets tes mods de skin sur le skin de ton choix, en un clic', fill=MUTED, font=(FONT, 9), anchor='w')
        self.head_win = c.create_window(w - int(24 * s), (h - 3) // 2, window=self._head_inner, anchor='e')

    def set_dot(self, color):
        self.status_dot.delete('all')
        self.status_dot.create_oval(1, 1, 9, 9, fill=color, outline=color)

    def show_banner(self, text, color=WARN, action=None, action_text=None):
        for c in self.banner.winfo_children():
            c.destroy()
        if not text:
            return
        f = tk.Frame(self.banner, bg=CARD, highlightthickness=1, highlightbackground=color)
        f.pack(fill='x', pady=(10, 0))
        tk.Frame(f, bg=color, width=4).pack(side='left', fill='y')
        tk.Label(f, text=text, bg=CARD, fg=TEXT, font=(FONT, 9), justify='left', anchor='w',
                 wraplength=int(950 * self.scale)).pack(side='left', fill='x', expand=True, padx=12, pady=8)
        x = tk.Label(f, text='✕', bg=CARD, fg=MUTED, font=(FONT, 10), cursor='hand2')
        x.pack(side='right', padx=10)
        x.bind('<Button-1>', lambda e: self.show_banner(None))
        if action:
            a = tk.Label(f, text=action_text, bg=CARD, fg=color, font=(FONT, 9, 'bold'), cursor='hand2')
            a.pack(side='right', padx=8)
            a.bind('<Button-1>', lambda e: action())

    # ------------------------------------------------------------------ helpers
    def hero_name(self, hid):
        return self.assets.hero_name(hid) or f'Héros {hid}'

    def skin_label(self, skin):
        return self.assets.skin_name(skin) or f'Skin {skin}'

    def write(self, msg):
        self.q.put(('log', msg))

    def _poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == 'log':
                    self.log.configure(state='normal')
                    self.log.insert('end', val + '\n')
                    self.log.see('end')
                    self.log.configure(state='disabled')
                elif kind == 'call':
                    val()
        except queue.Empty:
            pass
        self.after(80, self._poll)

    def ui(self, fn):
        self.q.put(('call', fn))

    def background(self, label, fn, done=None):
        if self.busy:
            return
        self.busy = True
        self.prog.configure(mode='indeterminate')
        self.prog.start(10)
        self.status_var.set(label)
        self.set_dot(WARN)
        self.refresh_run_state()

        def worker():
            try:
                res, err = fn(), None
            except core.RetargetError as e:
                res, err = None, str(e)
            except Exception:
                res, err = None, traceback.format_exc()

            def finish():
                self.busy = False
                self.prog.stop()
                self.prog.configure(mode='determinate', value=0)
                if err:
                    self.write('ERREUR : ' + err)
                    self.status_var.set('Erreur')
                    self.set_dot(ACCENT)
                    if not self.log_shown:
                        self.toggle_log()
                    messagebox.showerror('Erreur', err[-1200:])
                else:
                    self.set_dot(OK)
                    if done:
                        done(res)
                self.refresh_run_state()
            self.ui(finish)
        threading.Thread(target=worker, daemon=True).start()

    def save_settings(self):
        self.settings.update(paks=self.paks_var.get(), install=self.install_var.get())
        try:
            json.dump(self.settings, open(SETTINGS, 'w', encoding='utf-8'), indent=2)
        except OSError:
            pass

    # ------------------------------------------------------------------ environment
    def init_env(self):
        if os.path.exists(SETTINGS):
            return self.start_env()
        # first start in this folder: look for an older SkinShift with favourites and pictures
        self.status_var.set('Recherche d\'un ancien SkinShift…')
        self.page_wait.configure(text='Première ouverture : recherche d\'un ancien SkinShift…')

        def worker():
            try:
                olds = mr_migrate.find_old()
            except Exception:
                self.write(traceback.format_exc())
                olds = []
            self.ui(lambda: self._offer_old(olds))
        threading.Thread(target=worker, daemon=True).start()

    def _offer_old(self, olds):
        for o in olds[:3]:
            if messagebox.askyesno(APP_NAME, 'J\'ai trouvé un ancien dossier SkinShift :\n\n' + o.describe()
                                   + '\n\nReprendre ses favoris, images et réglages ? L\'ancien dossier ne sera pas modifié.',
                                   parent=self):
                self._take_over(o.folder)
                break
        self.page_wait.configure(text='Lecture des fichiers du jeu…')
        self.start_env()

    # ------------------------------------------------------------------ updates (GitHub releases)
    def check_update(self, asked=False):
        """Look for a newer version in the background. asked: the player clicked, so always answer."""
        def worker():
            try:
                rel, err = mr_update.check(), None
            except Exception as e:             # offline, GitHub busy…: try again at the next start
                rel, err = None, str(e)
            self.ui(lambda: found(rel, err))

        def found(rel, err):
            if err:
                self.write(f'Recherche de mise à jour impossible : {err}')
            if rel:
                self.offer_update(rel)
            elif asked:
                messagebox.showinfo(APP_NAME, f'Je n\'ai pas pu joindre GitHub :\n{err}' if err
                                    else f'SkinShift {mr_update.VERSION} est à jour.', parent=self)
        threading.Thread(target=worker, daemon=True).start()

    def offer_update(self, rel):
        text = f'SkinShift {rel["version"]} est disponible (tu as la {mr_update.VERSION}).'
        if mr_update.can_install():
            self.show_banner(text + ' Tes favoris, images et réglages sont gardés.', OK, lambda: self.install_update(rel),
                             'Mettre à jour')
        else:
            self.show_banner(text, OK, lambda: webbrowser.open(mr_update.PAGE), 'Voir sur GitHub')

    def install_update(self, rel):
        if self.updating:
            return
        m = self.manager
        if self.busy or (m is not None and (m.scanning or m.moving)):     # e.g. still reading the mods: right after
            self.show_banner('La mise à jour commencera dès que le travail en cours sera fini.', OK)
            self.after(500, lambda: self.install_update(rel))
            return
        if not mr_update.writable():
            messagebox.showwarning(APP_NAME, 'Je n\'ai pas le droit d\'écrire dans le dossier de SkinShift. Déplace-le '
                                   'ailleurs (Documents par exemple) ou télécharge la mise à jour sur GitHub.', parent=self)
            return
        self.updating = True                   # no new 3D preview from now on (see _thumbs)
        self.show_banner(None)

        def progress(done, total):
            text = f'Téléchargement de la mise à jour… {100 * done // total} %' if total else 'Téléchargement…'
            if text != progress.last:
                progress.last = text
                self.ui(lambda: self.status_var.set(text))
        progress.last = ''

        def job():
            try:
                return mr_update.download(rel, progress), None
            except Exception as e:
                return None, str(e)

        def done(res):
            new, err = res
            if err:
                self.updating = False
                self.status_var.set('Mise à jour impossible')
                messagebox.showerror(APP_NAME, f'La mise à jour n\'a pas pu être téléchargée :\n{err}', parent=self)
                self.offer_update(rel)
                return
            self.status_var.set('Installation de la mise à jour…')
            leave()

        def leave():
            m = self.manager
            if self.busy or (m is not None and (m.thumb_busy or m.scanning or m.moving)):
                return self.after(500, leave)  # a 3D preview being made uses the program's files
            self.save_settings()
            try:
                mr_update.start_install(done.new)
            except OSError as e:
                self.updating = False
                messagebox.showerror(APP_NAME, f'La mise à jour n\'a pas pu démarrer : {e}', parent=self)
                return
            self.destroy()

        def finish(res):
            done.new = res[0]
            done(res)
        self.background('Téléchargement de la mise à jour…', job, finish)

    def _take_over(self, folder):
        try:
            self.settings = mr_migrate.take_over(folder, self.settings)
        except OSError as e:
            messagebox.showerror(APP_NAME, f'Reprise impossible : {e}', parent=self)
            return False
        self.install_var.set(self.settings.get('install', True))
        self.img.cache.clear()
        self.write(f'Réglages repris de {folder}')
        return True

    def pick_old(self, parent):
        """Settings window: take over an older folder chosen by hand."""
        d = filedialog.askdirectory(parent=parent, title='Dossier de l\'ancien SkinShift (celui qui contient settings.json)')
        if not d:
            return
        old = mr_migrate.inspect(d)
        if old is None:
            messagebox.showinfo(APP_NAME, 'Je ne trouve ni favoris ni images SkinShift dans ce dossier.', parent=parent)
            return
        if self.busy or (self.manager is not None and self.manager.scanning):
            messagebox.showinfo(APP_NAME, 'Une lecture est en cours : réessaie dans un instant.', parent=parent)
            return
        if not messagebox.askyesno(APP_NAME, old.describe() + '\n\nReprendre ces réglages ? Ils remplacent les réglages '
                                   'actuels, dont une copie est gardée à côté.', parent=parent):
            return
        if self._take_over(old.folder):
            parent.destroy()
            if os.path.isdir(self.settings.get('paks', '')):
                self.paks_var.set(self.settings['paks'])
            if self.manager is not None:
                self.manager.fill()
            self.reload_game()

    def start_env(self):
        found = core.find_paks_dirs()
        saved = self.settings.get('paks')
        self.paks_choices = ([saved] if saved and os.path.isdir(saved) else []) + [f for f in found if f != saved]
        if self.paks_choices:
            self.paks_var.set(self.paks_choices[0])
        exe = self.settings.get('retoc', core.DEFAULT_RETOC)
        if os.path.exists(exe):
            self.retoc = core.Retoc(exe, self.write)
            self.reload_game()
        else:
            self.status_var.set('retoc manquant')
            self.show_banner('L\'outil retoc (gratuit, open source) est nécessaire pour lire les fichiers du jeu.',
                             WARN, self.get_retoc, 'Télécharger retoc')

    def get_retoc(self):
        dest = core.DEFAULT_RETOC

        def job():
            core.download_retoc(dest, self.write)
            return dest

        def done(exe):
            self.settings['retoc'] = exe
            self.save_settings()
            self.show_banner(None)
            self.retoc = core.Retoc(exe, self.write)
            self.reload_game()
        self.background('Téléchargement de retoc…', job, done)

    def oodle_dll(self):
        return os.path.join(os.path.dirname(self.retoc.exe), 'oo2core_9_win64.dll')

    def reload_game(self, rebuild_assets=False, mods_only=False):
        paks = self.paks_var.get()
        if not self.retoc or not os.path.isdir(paks):
            self.status_var.set('Dossier du jeu introuvable')
            self.show_banner('Je ne trouve pas Marvel Rivals. Indique le dossier Paks dans les réglages.', WARN, self.open_settings, 'Réglages')
            return
        self.save_settings()

        def job():
            if rebuild_assets or not mr_assets.Assets.is_current(paks):
                self.ui(lambda: self.status_var.set('Préparation des portraits (une seule fois)…'))
                try:
                    self.assets.build(self.retoc, paks, self.oodle_dll(), self.write)
                except Exception as e:
                    self.write(f'Portraits indisponibles : {e}')
            game = self.game if (mods_only and self.game is not None) else core.GameIndex(self.retoc, paks)
            mods_dir = os.path.join(paks, '~mods')
            found = []
            if os.path.isdir(mods_dir):
                files = [f for f in sorted(os.listdir(mods_dir)) if f.endswith('.utoc')]
                for i, f in enumerate(files):
                    if i % 10 == 0:
                        self.ui(lambda i=i: self.reading(i, len(files)))
                    try:
                        found.append(core.scan_mod(self.retoc, os.path.join(mods_dir, f)))
                    except core.RetargetError:
                        pass
            return game, found, core.incomplete_mods(mods_dir)

        def done(res):
            self.game, found, self.incomplete = res
            mr_manage.GAME_PATHS = self.game.path_set if self.game else set()
            if self.manager is not None and self.manager.entries:
                mr_manage.find_conflicts(self.manager.entries)
                self.manager.fill()
            if rebuild_assets:
                self.img.cache.clear()
            keep = self.mod.base if self.mod else None
            self.mods = {m.base: m for m in found}
            if self.mod and self.mod.base not in self.mods:
                self.mods[self.mod.base] = self.mod
            self.fill_mods()
            self.status_var.set(f'Prêt · {len(found)} mod(s) de skin · {len(self.game.meshes)} modèles dans le jeu')
            hidden = set(self.settings.get('hidden_incomplete', []))
            if self.incomplete and not set(self.incomplete) <= hidden:
                self.warn_chip.configure(text=f'⚠  {len(self.incomplete)}')
                self.warn_chip.pack(side='right', padx=6)
            else:
                self.warn_chip.pack_forget()
            if keep and keep in self.mods:
                self.set_mod(self.mods[keep])
            elif not self.mod and found:
                self.set_mod(found[0])
            if self.manager is None:
                self.ensure_manager()
            elif self.page == 'mods':
                self.manager.scan()
        self.background('Lecture des fichiers du jeu…', job, done)

    def show_incomplete(self):
        self.show_banner(f'{len(self.incomplete)} mod(s) dans ~mods n\'ont pas leurs 3 fichiers (.pak, .utoc, .ucas) : '
                         + ', '.join(pretty_mod_name(b) for b in self.incomplete), WARN, self.hide_incomplete, 'Ne plus afficher')

    def hide_incomplete(self):
        self.settings['hidden_incomplete'] = sorted(set(self.settings.get('hidden_incomplete', [])) | set(self.incomplete))
        self.save_settings()
        self.show_banner(None)
        self.warn_chip.pack_forget()

    # ------------------------------------------------------------------ settings
    def open_settings(self):
        w = tk.Toplevel(self, bg=PANEL)
        w.title('Réglages')
        w.transient(self)
        w.resizable(False, False)
        pad = dict(padx=20)
        tk.Label(w, text='Réglages', bg=PANEL, fg=TEXT, font=(FONT, 14, 'bold')).pack(anchor='w', pady=(18, 10), **pad)
        tk.Label(w, text='Dossier Paks du jeu', bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(anchor='w', **pad)
        row = tk.Frame(w, bg=PANEL)
        row.pack(fill='x', pady=(4, 14), **pad)
        cb = ttk.Combobox(row, textvariable=self.paks_var, values=getattr(self, 'paks_choices', []), width=70, style='Dark.TCombobox')
        cb.pack(side='left', fill='x', expand=True)

        def browse():
            d = filedialog.askdirectory(parent=w, title='Dossier MarvelGame\\Marvel\\Content\\Paks')
            if d:
                self.paks_var.set(os.path.normpath(d))
        Button(row, 'Parcourir…', browse, primary=False, width=100, height=30, font_size=9).pack(side='left', padx=8)
        info = f'retoc : {self.retoc.exe}' if self.retoc else 'retoc : non installé'
        tk.Label(w, text=info, bg=PANEL, fg=FAINT, font=(FONT, 8)).pack(anchor='w', **pad)
        tk.Label(w, text=f'Cache des portraits : {mr_assets.CACHE}', bg=PANEL, fg=FAINT, font=(FONT, 8)).pack(anchor='w', **pad)
        row = tk.Frame(w, bg=PANEL)
        row.pack(fill='x', pady=(12, 0), **pad)
        tk.Label(row, text=f'SkinShift {mr_update.VERSION}', bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side='left')
        Button(row, 'Chercher une mise à jour', lambda: (w.destroy(), self.check_update(asked=True)), primary=False, width=190,
               height=30, font_size=9).pack(side='left', padx=12)
        auto = tk.BooleanVar(value=self.settings.get('check_updates', True))

        def set_auto():
            self.settings['check_updates'] = auto.get()
            self.save_settings()
        tk.Checkbutton(row, text='Chercher à chaque ouverture', variable=auto, command=set_auto, bg=PANEL, fg=MUTED,
                       activebackground=PANEL, activeforeground=TEXT, selectcolor=CARD, font=(FONT, 9)).pack(side='left')
        Button(w, 'Reprendre un ancien dossier SkinShift…', lambda: self.pick_old(w), primary=False, width=290, height=32,
               font_size=9, bg=PANEL).pack(anchor='w', pady=(12, 0), **pad)
        btns = tk.Frame(w, bg=PANEL)
        btns.pack(fill='x', pady=18, **pad)

        def apply(rebuild=False):
            w.destroy()
            self.reload_game(rebuild_assets=rebuild)
        Button(btns, 'Appliquer', lambda: apply(False), width=130, height=36, font_size=10).pack(side='right')
        Button(btns, 'Recharger les portraits', lambda: apply(True), primary=False, width=190, height=36, font_size=9).pack(side='right', padx=10)
        Button(btns, 'Ouvrir ~mods', lambda: self.open_folder(os.path.join(self.paks_var.get(), '~mods')), primary=False, width=130, height=36, font_size=9).pack(side='left')
        w.grab_set()

    @staticmethod
    def open_folder(path):
        if os.path.isdir(path):
            os.startfile(path)

    # ------------------------------------------------------------------ mods
    def _search_later(self):
        if self._mods_q_after:
            self.after_cancel(self._mods_q_after)
        self._mods_q_after = self.after(250, self.fill_mods)

    def fill_mods(self):
        self._mods_q_after = None
        lst = self.mod_list
        lst.begin()
        self.mod_cards.clear()
        q = self.search_var.get().strip().lower()
        self._fill_hero_chips()
        shown = 0
        for base, m in sorted(self.mods.items(), key=lambda kv: (self.hero_name(kv[1].hero), kv[0].lower())):
            hay = f'{base} {self.mod_label(base)} {self.hero_name(m.hero)} {self.skin_label(m.skin)}'.lower()
            if q and q not in hay:
                continue
            if self.hero_filter and m.hero != self.hero_filter:
                continue
            shown += 1
            card = Card(lst.inner, on_click=lambda c, m=m: self.set_mod(m))
            card.pack(fill='x', pady=4, padx=(0, 8))
            # the skin the mod replaces says more than the hero's face (shown in the line under the name)
            pic = self.img.get(self.assets.skin_pic(m.skin) or self.assets.hero_pic(m.hero), 56, 12, self.hero_name(m.hero))
            tk.Label(card, image=pic, bg=CARD).pack(side='left', padx=10, pady=10, anchor='n')
            txt = tk.Frame(card, bg=CARD)
            txt.pack(side='left', fill='x', expand=True, pady=8, padx=(0, 10))
            name = tk.Label(txt, text=self.mod_label(base), bg=CARD, fg=TEXT, font=(FONT_D, 11, 'bold'), anchor='w',
                            justify='left', wraplength=int(260 * self.scale))
            name.pack(fill='x')
            txt.bind('<Configure>', lambda ev, n=name: n.configure(wraplength=max(120, ev.width - 4)))
            if self.mod_label(base).lower() != self.hero_name(m.hero).lower():
                tk.Label(txt, text=self.hero_name(m.hero), bg=CARD, fg=ACCENT, font=(FONT, 9, 'bold'), anchor='w').pack(fill='x')
            tk.Label(txt, text=f'remplace : {self.skin_label(m.skin)}', bg=CARD, fg=MUTED, font=(FONT, 8), anchor='w').pack(fill='x')
            if re.search(r'_to_\d{7}_\d+_P$', base):
                Pill(txt, 'CRÉÉ PAR SKINSHIFT', '#1a1200', GOLD).pack(anchor='w', pady=(2, 0))
            card.finish()
            self.mod_cards[base] = card
            if self.mod and self.mod.base == base:
                card.set_selected(True)
        if not shown:
            msg = 'Aucun mod ne correspond.' if q else 'Aucun mod de skin dans ~mods.\nUtilise « Ouvrir un autre mod ».'
            tk.Label(lst.inner, text=msg, bg=PANEL, fg=MUTED, font=(FONT, 10), justify='center').pack(pady=40)
        lst.commit()

    def _fill_hero_chips(self):
        for c in self.hero_chips.winfo_children():
            c.destroy()
        heroes = sorted({m.hero for m in self.mods.values()}, key=self.hero_name)
        if len(heroes) < 2:
            return

        def chip(hero):
            on = self.hero_filter == hero
            border = ACCENT if on else PANEL
            if hero is None:
                w = tk.Label(self.hero_chips, text='TOUS', bg=ACCENT if on else CARD, fg='white' if on else MUTED,
                             font=(FONT_D, 8, 'bold'), padx=9, pady=8, cursor='hand2')
            else:
                img = self.img.get(self.assets.hero_pic(hero), 30, 15, self.hero_name(hero))
                w = tk.Label(self.hero_chips, image=img, bg=PANEL, cursor='hand2', highlightthickness=2,
                             highlightbackground=border, highlightcolor=border)
                Tooltip(w, self.hero_name(hero))
            w.bind('<Button-1>', lambda e: self._set_hero_filter(hero))
        chip(None)
        for h in heroes:
            chip(h)
        self._chip_cols = 0
        self._layout_hero_chips()

    def _layout_hero_chips(self):
        """Hero filter chips in rows that wrap, instead of one row cut at the edge."""
        kids = [k for k in self.hero_chips.winfo_children() if k.winfo_exists()]   # skip chips being destroyed
        if not kids:
            return
        width = self.hero_chips.winfo_width()
        if width <= 1:
            return
        step = max(k.winfo_reqwidth() for k in kids[1:] or kids) + 6
        cols = max(2, (width - kids[0].winfo_reqwidth() - 6) // step + 1)
        if cols == getattr(self, '_chip_cols', 0):
            return
        self._chip_cols = cols
        for i, k in enumerate(kids):
            k.grid(row=i // cols, column=i % cols, padx=(0, 6), pady=(0, 6), sticky='w')

    def _set_hero_filter(self, hero):
        self.hero_filter = hero
        self.fill_mods()

    def browse_mod(self):
        f = filedialog.askopenfilename(title='Choisis le .utoc du mod', filetypes=[('Mod IoStore', '*.utoc')])
        if not f:
            return

        def job():
            return core.scan_mod(self.retoc, os.path.normpath(f))

        def done(m):
            self.mods[m.base] = m
            self.fill_mods()
            self.set_mod(m)
        self.background('Analyse du mod…', job, done)

    def set_mod(self, mod):
        self.mod = mod
        for base, c in self.mod_cards.items():
            c.set_selected(base == mod.base)
        self.fill_hero_bar()
        self.fill_targets()

    def fill_hero_bar(self):
        for c in self.hero_bar.winfo_children():
            c.destroy()
        m = self.mod
        if not m:
            return
        f = tk.Frame(self.hero_bar, bg=CARD)
        f.pack(fill='x')
        tk.Label(f, image=self.img.get(self.assets.hero_pic(m.hero), 46, 23, self.hero_name(m.hero)), bg=CARD).pack(side='left', padx=10, pady=8)
        t = tk.Frame(f, bg=CARD)
        t.pack(side='left', fill='x', expand=True)
        tk.Label(t, text=self.hero_name(m.hero).upper(), bg=CARD, fg=TEXT, font=(FONT_TITLE, 15), anchor='w').pack(fill='x')
        Button(f, '🔍  Voir le contenu', lambda: self.open_explorer(m.base), primary=False, width=150, height=34,
               font_size=9, bg=CARD).pack(side='right', padx=10)
        tk.Label(t, text=f'{pretty_mod_name(m.base)}  ·  {len(m.meshes)} modèle(s) 3D déplacé(s), le reste du mod reste en place',
                 bg=CARD, fg=MUTED, font=(FONT, 8), anchor='w').pack(fill='x')

    # ------------------------------------------------------------------ targets
    def fill_targets(self):
        self.targets.clear()
        self.target = None
        if not (self.mod and self.game):
            self._layout_tiles()
            return
        rows, all_pkgs = [], []
        for skin in self.game.hero_skins(self.mod.hero):
            pairs, problems = core.plan_mapping(self.mod, self.game, skin)
            rows.append((skin, pairs, problems))
            all_pkgs += [t.pkg for _, t in pairs]
        shared = core.galacta_shared(all_pkgs)
        for skin, pairs, problems in rows:
            others = set()
            for _, t in pairs:
                others |= shared.get(t.pkg, set())
            others.discard(skin)
            self.targets[skin] = (skin, pairs, problems, sorted(others))
        default = next((s for s in self.targets if s.endswith('001') and self.usable(s)), None)
        default = default or next((s for s in self.targets if self.usable(s)), None)
        self.target = default
        self._layout_tiles()
        self.update_summary()

    def usable(self, skin):
        t = self.targets.get(skin)
        return bool(t) and not t[2] and skin != self.mod.skin

    def _tiles_resized(self, e):
        cols = max(2, int(e.width // (150 * self.scale)))
        if cols != self._tile_cols:
            self._tile_cols = cols
            self._layout_tiles()

    def _layout_tiles(self):
        area = self.tiles
        area.clear()
        self.tile_cards.clear()
        if not self.targets:
            tk.Label(area.inner, text='Choisis un mod à gauche.' if not self.mod else 'Aucun skin trouvé pour ce héros.',
                     bg=PANEL, fg=MUTED, font=(FONT, 10)).pack(pady=40)
            return
        cols = self._tile_cols or 4
        grid = tk.Frame(area.inner, bg=PANEL)
        grid.pack(fill='both', expand=True)
        for c in range(cols):
            grid.columnconfigure(c, weight=1, uniform='t')
        for i, (skin, t) in enumerate(self.targets.items()):
            _, pairs, problems, others = t
            is_src = skin == self.mod.skin
            enabled = self.usable(skin)
            card = Card(grid, on_click=lambda c, s=skin: self.select_target(s), enabled=enabled)
            card.grid(row=i // cols, column=i % cols, sticky='nsew', padx=4, pady=4)
            pic = self.img.get(self.assets.skin_pic(skin), 104, 12, skin[-3:], dim=not enabled)
            tk.Label(card, image=pic, bg=CARD).pack(pady=(10, 6))
            tk.Label(card, text=self.skin_label(skin), bg=CARD, fg=TEXT if enabled else FAINT, font=(FONT_D, 10, 'bold'),
                     wraplength=int(130 * self.scale), justify='center').pack(padx=6)
            tk.Label(card, text=skin, bg=CARD, fg=FAINT, font=(FONT, 7)).pack()
            badges = tk.Frame(card, bg=CARD)
            badges.pack(pady=(4, 10))
            if skin.endswith('001'):
                Pill(badges, 'BASE', '#1a1200', GOLD).pack(side='left', padx=2)
            if is_src:
                Pill(badges, 'ORIGINE DU MOD', TEXT, '#3a3f4f').pack(side='left', padx=2)
            elif problems:
                Pill(badges, 'INCOMPATIBLE', TEXT, '#3a3f4f').pack(side='left', padx=2)
            if others and not is_src:
                Pill(badges, f'PARTAGÉ ×{len(others)}', '#1a1200', WARN).pack(side='left', padx=2)
            card.finish()
            self.tile_cards[skin] = card
            if skin == self.target:
                card.set_selected(True)
        self._place_check()

    def _place_check(self):
        old = getattr(self, '_check', None)
        if old is not None:
            try:
                old.destroy()
            except tk.TclError:
                pass
        card = self.tile_cards.get(self.target)
        if card is None:
            return
        self._check = tk.Label(card, text='✓', bg=ACCENT, fg='white', font=(FONT_TITLE, 10), padx=3, pady=3)
        self._check.keep_bg = True
        self._check.place(relx=1.0, x=-6, y=6, anchor='ne')
        self._check.bind('<Button-1>', lambda e: None)

    def select_target(self, skin):
        self.target = skin
        for s, c in self.tile_cards.items():
            c.set_selected(s == skin)
        self._place_check()
        self.update_summary()

    def selected_target(self):
        if self.mod and self.target and self.usable(self.target):
            return self.targets[self.target]
        return None

    def update_summary(self):
        m, t = self.mod, self.selected_target()
        blank = self.img.get(None, 52, 12, '?')
        self.prev_src.configure(image=self.img.get(self.assets.skin_pic(m.skin), 52, 12, m.skin[-3:]) if m else blank)
        self.prev_dst.configure(image=self.img.get(self.assets.skin_pic(t[0]), 52, 12, t[0][-3:]) if t else blank)
        if not m:
            self.summary_title.configure(text='Choisis un mod')
            self.summary_sub.configure(text='')
        elif not t:
            self.summary_title.configure(text=self.skin_label(m.skin) + '  →  ?')
            self.summary_sub.configure(text='Choisis le skin cible à droite.', fg=MUTED)
        else:
            skin, pairs, _, others = t
            self.summary_title.configure(text=f'{self.skin_label(m.skin)}  →  {self.skin_label(skin)}')
            if others:
                names = ', '.join(self.skin_label(o) for o in others)
                self.summary_sub.configure(fg=WARN, text=f'⚠ Le jeu utilise le même modèle pour : {names}. Le mod y apparaîtra aussi.')
            else:
                self.summary_sub.configure(fg=MUTED, text=f'{pretty_mod_name(m.base)} · {self.hero_name(m.hero)} · {len(pairs)} modèle(s) 3D. '
                                                           'Le mod d\'origine reste installé (textures).')
        self.refresh_run_state()

    def refresh_run_state(self):
        ok = bool(not self.busy and self.mod and self.selected_target() and self.retoc)
        self.run_btn.set_enabled(ok)

    # ------------------------------------------------------------------ run
    def start_run(self):
        t = self.selected_target()
        if not t or self.busy:
            return
        skin, pairs, _, _ = t
        mod, paks, install = self.mod, self.paks_var.get(), self.install_var.get()
        self.save_settings()
        self.show_banner(None)
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')
        self.write(f'== {mod.base} : skin {mod.skin} → {skin}')
        self.run_btn.set_text('Création…')

        def job():
            return core.run(self.retoc, paks, mod, pairs, install, log=self.write)

        def done(r):
            self.status_var.set('Terminé !')
            self.write('Terminé.')
            where = 'Installé dans ~mods : relance le jeu pour le voir.' if r.installed else f'Copie les 3 fichiers de « {r.out_dir} » dans ~mods.'
            text = f'✔ {pretty_mod_name(mod.base)} est prêt sur « {self.skin_label(skin)} ». {where} Le mod d\'origine doit rester installé.'
            if r.warnings:
                text += '\n⚠ ' + '\n⚠ '.join(r.warnings)
            self.show_banner(text, OK, lambda: self.open_folder(r.out_dir), 'Ouvrir le dossier')
            if install:
                self.reload_game()

        self.background('Création du mod…', job, done)
        self.after(200, self._restore_run_text)

    def open_explorer(self, base=None):
        if not self.retoc or not self.paks_var.get():
            messagebox.showinfo(APP_NAME, 'Le jeu n\'est pas encore chargé.')
            return
        w = getattr(self, 'explorer', None)
        if w is not None and w.winfo_exists():
            w.deiconify(); w.lift()
        else:
            self.explorer = w = Explorer(self)
        if base:
            w.open_mod(base)

    def open_ui_editor(self, hero=None):
        if not self.retoc or not self.paks_var.get():
            messagebox.showinfo(APP_NAME, 'Le jeu n\'est pas encore chargé.')
            return
        w = getattr(self, 'ui_editor', None)
        if w is not None and w.winfo_exists():
            w.deiconify(); w.lift()
        else:
            self.ui_editor = UiEditor(self, hero)

    def open_manager(self):
        self.show_page('mods')

    def mod_label(self, base):
        own = self.settings.get('mod_labels', {}).get(base)
        if own:
            return own
        m = re.match(r'(.+)_to_(\d{7})(_\d+_P)$', base)
        if m:                                   # a version moved by SkinShift: say where it was moved
            orig = m.group(1) + m.group(3)
            return f'{self.settings.get("mod_labels", {}).get(orig) or pretty_mod_name(orig)} → {self.skin_label(m.group(2))}'
        return pretty_mod_name(base)

    def _restore_run_text(self):
        if self.busy:
            self.after(200, self._restore_run_text)
        else:
            self.run_btn.set_text('Créer le mod')


# ---------------------------------------------------------------- mods manager window

KIND_TEXT = {'son': 'sons / voix', 'interface': 'interface / réglages', 'autre': 'autre contenu (effets, animations…)'}


class Ink:
    """Draws list content straight on a canvas. Every Tk widget is a real Windows window: a page of ~750 of them
    took ~30 ms to move per scroll step, while drawings on a canvas move in ~4 ms. One set of event bindings
    serves every drawn item (no per-item Tcl commands piling up on each redraw)."""

    EVENTS = {'click': '<Button-1>', 'dbl': '<Double-Button-1>', 'menu': '<Button-3>'}

    def __init__(self, canvas):
        self.c = canvas
        self.on, self.tips, self.hover = {}, {}, {}
        self.imgs = []
        self._tip = self._tip_after = None
        self._fonts = {}
        for ev in self.EVENTS.values():
            canvas.tag_bind('act', ev, lambda e, ev=ev: self._fire(ev, e))
        canvas.tag_bind('act', '<Enter>', self._enter)
        canvas.tag_bind('act', '<Leave>', self._leave)

    # ---- bookkeeping
    def clear(self):
        self.c.delete('content')
        self.on.clear()
        self.tips.clear()
        self.hover.clear()
        self.imgs = []
        self._hide_tip()

    def _cur(self):
        ids = self.c.find_withtag('current')
        return ids[0] if ids else None

    def _fire(self, ev, e):
        fn = self.on.get(self._cur(), {}).get(ev)
        if fn:
            self._hide_tip()
            fn(e)

    def _enter(self, e):
        iid = self._cur()
        if self.on.get(iid, {}).keys() & {'<Button-1>', '<Double-Button-1>'}:
            self.c.configure(cursor='hand2')
        g = self.hover.get(iid)
        if g:
            g(True)
        tip = self.tips.get(iid)
        if tip:
            self._hide_tip()
            self._tip_after = self.c.after(450, lambda: self._show_tip(tip))

    def _leave(self, e):
        self.c.configure(cursor='')
        g = self.hover.get(self._cur())
        if g:
            g(False)
        self._hide_tip()

    def _show_tip(self, text):
        self._tip_after = None
        x, y = self.c.winfo_pointerxy()
        t = self._tip = tk.Toplevel(self.c)
        t.wm_overrideredirect(True)
        t.wm_geometry(f'+{x + 12}+{y + 16}')
        tk.Label(t, text=text, bg='#2a2e3b', fg=TEXT, font=(FONT, 8), padx=8, pady=3, justify='left',
                 wraplength=420).pack()

    def _hide_tip(self):
        if self._tip_after:
            self.c.after_cancel(self._tip_after)
            self._tip_after = None
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None

    def bind(self, iids, tip=None, hover=None, **evs):
        for iid in iids:
            self.on[iid] = {self.EVENTS[k]: v for k, v in evs.items()}
            self.c.addtag_withtag('act', iid)
            if tip:
                self.tips[iid] = tip
            if hover:
                self.hover[iid] = hover

    def font(self, spec):
        f = self._fonts.get(spec)
        if f is None:
            f = self._fonts[spec] = tkfont.Font(root=self.c, font=spec)
        return f

    # ---- shapes
    def text(self, x, y, txt, font, fill, width=0, anchor='nw', justify='left'):
        return self.c.create_text(x, y, text=txt, font=font, fill=fill, width=width or 0, anchor=anchor,
                                  justify=justify, tags='content')

    def image(self, x, y, img, anchor='nw'):
        self.imgs.append(img)
        return self.c.create_image(x, y, image=img, anchor=anchor, tags='content')

    def icon(self, x, y, ch, px, color, anchor='nw'):
        return self.image(x, y, icon_image(ICONS[ch], px, color), anchor)

    def rect(self, x0, y0, x1, y1, fill, outline=None, width=1):
        return self.c.create_rectangle(x0, y0, x1, y1, fill=fill, outline=outline or fill, width=width,
                                       tags='content')

    def round(self, x0, y0, x1, y1, r, fill, outline):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1,
               x0, y1 - r, x0, y0 + r, x0, y0]
        return self.c.create_polygon(pts, smooth=True, fill=fill, outline=outline, tags='content')

    def bottom(self, iid):
        return self.c.bbox(iid)[3]

    def pill_width(self, txt):
        return self.font((FONT, 7, 'bold')).measure(txt) + 12

    def pill(self, x, y, txt, fg, bg):
        """Small label in a coloured box; returns its right edge and bottom."""
        t = self.text(x + 6, y + 1, txt, (FONT, 7, 'bold'), fg)
        b = self.c.bbox(t)
        r = self.rect(x, y, b[2] + 6, b[3] + 1, bg)
        self.c.tag_raise(t, r)
        return b[2] + 6, b[3] + 1

    def button(self, x, y, w, h, label, cmd, primary=False, tip=None, fs=9, bg=CARD):
        """Rounded button: optional leading icon symbol, hover colour, click calls cmd(event)."""
        fill = ACCENT if primary else bg
        hov = ACCENT_HOVER if primary else CARD_HOVER
        box = self.round(x, y, x + w, y + h, 9, fill, ACCENT if primary else LINE)
        ids = [box]
        cp, rest = split_icon(label)
        cy = y + h / 2
        if cp is None:
            ids.append(self.text(x + w / 2, cy, label, (FONT, fs, 'bold'), TEXT, anchor='center'))
        else:
            img = icon_image(cp, _font_px(self.c, (FONT, fs + 1)), TEXT)
            if rest:
                tw = self.font((FONT, fs, 'bold')).measure(rest)
                x0 = x + (w - (img.width() + 8 + tw)) / 2
                ids.append(self.image(x0 + img.width() / 2, cy, img, 'center'))
                ids.append(self.text(x0 + img.width() + 8, cy, rest, (FONT, fs, 'bold'), TEXT, anchor='w'))
            else:
                ids.append(self.image(x + w / 2, cy, img, 'center'))
        self.bind(ids, tip=tip, click=cmd, hover=lambda on: self.c.itemconfigure(box, fill=hov if on else fill))
        return ids

    def switch(self, x, y, on, label, cmd):
        """On/off switch with its label; returns its width."""
        col = ACCENT if on else '#3a3f4f'
        ids = [self.round(x, y, x + 40, y + 22, 11, col, col)]
        k = x + (29 if on else 11)
        ids.append(self.c.create_oval(k - 8, y + 3, k + 8, y + 19, fill='white', outline='white', tags='content'))
        ids.append(self.text(x + 48, y + 11, label, (FONT, 10), TEXT, anchor='w'))
        self.bind(ids, click=cmd)
        return 48 + self.font((FONT, 10)).measure(label)


class ModsManager(tk.Frame):
    """Every installed mod by hero: what it replaces, clashes between mods, switch on/off, rename, move to another skin."""

    FILTERS = (('all', 'Tous'), ('fav', '★ Favoris'), ('on', 'Actifs'), ('off', 'Désactivés'), ('clash', 'Conflits'))

    def __init__(self, app, parent):
        super().__init__(parent, bg=BG)
        self.app = app
        self.entries = {}
        self.running = False
        self.changed = False
        self.scanning = False
        self.progress = (0, 0)       # mods read / mods to read
        self.filter = 'all'
        self.view = 'outfits'
        self.thumb_busy = False
        self.thumb_failed = set()
        self.show_colors = set()
        self.only_fav = False
        self.tag_filter = None
        self.skin_filter = {}        # hero -> the one skin whose outfits are shown
        self.ui_prev, self.ui_todo = {}, []   # interface mods: base -> pictures of the images they change
        self.stars, self.pics, self.opt_rows = {}, {}, {}
        self.name_lbls, self.hero_grids = [], {}
        self._sig = None
        self.moving, self.move_failed = set(), {}
        self.pic_idx = {}
        self.outs = {}
        self.q_var = tk.StringVar()
        self._q_after = None
        self.q_var.trace_add('write', lambda *a: self._search_later())
        self._build()
        self.scan()

    # ------------------------------------------------------------ layout
    def _build(self):
        self.notice = tk.Frame(self, bg=BG)
        self.notice.pack(fill='x', padx=24)

        bar = tk.Frame(self, bg=BG)
        bar.pack(fill='x', padx=24, pady=(14, 8))
        self.bar = bar
        self.chips = tk.Frame(bar, bg=BG)
        self.chips.pack(side='left')
        tools = self.tools = tk.Frame(bar, bg=BG)
        tools.pack(side='right')
        bar.bind('<Configure>', lambda e: self.after_idle(self._fit_bar))
        b = Button(tools, '📁', lambda: self.app.open_folder(self.mods_dir()), primary=False, width=38, height=32,
                   font_size=10, bg=BG)
        b.pack(side='right')
        Tooltip(b, 'Ouvrir le dossier ~mods')
        b = Button(tools, '⟳', lambda: self.scan(force=True), primary=False, width=38, height=32, font_size=11, bg=BG)
        b.pack(side='right', padx=(8, 6))
        Tooltip(b, 'Relire tes mods')
        b = Button(tools, '📦  Packs', None, primary=False, width=100, height=32, font_size=9, bg=BG)
        b.command = lambda b=b: self.packs_menu(b)
        b.pack(side='right', padx=(6, 0))
        Tooltip(b, 'Packs de mods : importe un modpack, active-le ou désactive-le sans perdre tes mods habituels')
        b = Button(tools, '＋  Importer', None, primary=False, width=120, height=32, font_size=9, bg=BG)
        b.command = lambda b=b: self.import_menu(b)
        b.pack(side='right', padx=(6, 0))
        Tooltip(b, 'Ajouter des mods : archives .zip / .7z / .rar, dossiers ou fichiers .pak / .utoc / .ucas')
        sb = tk.Frame(tools, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        sb.pack(side='right', padx=8)
        tk.Label(sb, text='⌕', bg=CARD, fg=MUTED, font=(FONT, 12)).pack(side='left', padx=(8, 4))
        ent = tk.Entry(sb, textvariable=self.q_var, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat', width=24,
                       font=(FONT, 10))
        ent.pack(side='left', ipady=5, padx=(0, 8))
        hint = tk.Label(sb, text='Rechercher…', bg=CARD, fg=FAINT, font=(FONT, 10), cursor='xterm')
        hint.bind('<Button-1>', lambda e: ent.focus_set())

        def show_hint(*a):
            if self.q_var.get() or self.focus_get() is ent:
                hint.place_forget()
            else:
                hint.place(in_=ent, x=2, rely=0.5, anchor='w')
        self.q_var.trace_add('write', show_hint)
        ent.bind('<FocusIn>', show_hint)
        ent.bind('<FocusOut>', show_hint)
        self.after(50, show_hint)

        self.list = Scrollable(self, bg=BG)
        self.list.pack(fill='both', expand=True, padx=(24, 8), pady=(0, 6))
        self.ink = Ink(self.list.canvas)                  # cards are drawn on the canvas (smooth scrolling)
        self.list.canvas.bind('<Configure>', self._canvas_resized, add='+')
        self.foot = tk.Label(self, text='', bg=BG, fg=FAINT, font=(FONT, 8), anchor='w', justify='left')
        # (no footer: the help line under the list was not needed)

    def _fit_bar(self):
        """Chips and tools on one row when they fit, else the tools go on a row of their own."""
        if not self.winfo_exists():
            return
        need = self.chips.winfo_reqwidth() + self.tools.winfo_reqwidth() + 16
        two = self.bar.winfo_width() > 1 and self.bar.winfo_width() < need
        if two != getattr(self, '_two_rows', None):
            self._two_rows = two
            self.tools.pack_forget()
            if two:
                self.tools.pack(side='bottom', anchor='e', pady=(8, 0), before=self.chips)
            else:
                self.tools.pack(side='right', before=self.chips)

    def _chips(self):
        for c in self.chips.winfo_children():
            c.destroy()
        n_snd = sum(bool(e.audio) for e in self.entries.values())
        for key, text in (('outfits', '👗  Tenues'), ('sounds', f'🔊  Sons  {n_snd}'), ('files', '📄  Tous les fichiers')):
            sel = key == self.view
            lbl = tk.Label(self.chips, text=text, bg=TEXT if sel else CARD, fg=BG if sel else MUTED,
                           font=(FONT, 9, 'bold'), padx=12, pady=5, cursor='hand2')
            lbl.pack(side='left', padx=(0, 6))
            lbl.bind('<Button-1>', lambda e, k=key: self.set_view(k))
        if self.view == 'sounds':
            return
        if self.view != 'files':
            tk.Frame(self.chips, bg=LINE, width=2, height=24).pack(side='left', padx=(6, 12))
            n = len(self.favs())
            lbl = tk.Label(self.chips, text=f'★  Favoris  {n}', bg=GOLD if self.only_fav else CARD,
                           fg=BG if self.only_fav else (GOLD if n else MUTED), font=(FONT, 9, 'bold'), padx=12, pady=5, cursor='hand2')
            lbl.pack(side='left')
            lbl.bind('<Button-1>', lambda e: self._toggle_only_fav())
            self._tag_chip()
            return
        tk.Frame(self.chips, bg=LINE, width=2, height=24).pack(side='left', padx=(6, 12))
        es = list(self.entries.values())
        counts = {'all': len(es), 'on': sum(e.enabled for e in es), 'off': sum(not e.enabled for e in es),
                  'clash': sum(bool(e.conflicts) for e in es), 'fav': sum(self.mod_ref(e).key in self.favs() for e in es)}
        for key, text in self.FILTERS:
            sel = key == self.filter
            hot = key == 'clash' and counts['clash']
            fg = 'white' if sel else (ACCENT if hot else MUTED)
            lbl = tk.Label(self.chips, text=f'{text}  {counts[key]}', bg=ACCENT if sel else CARD, fg=fg,
                           font=(FONT, 9, 'bold'), padx=12, pady=5, cursor='hand2')
            lbl.pack(side='left', padx=(0, 6))
            lbl.bind('<Button-1>', lambda e, k=key: self.set_filter(k))
        self._tag_chip()

    # ------------------------------------------------------------ outfits view (visual)
    def _search_later(self):
        if self._q_after:
            self.after_cancel(self._q_after)
        self._q_after = self.after(300, self.fill)

    def set_view(self, v):
        self.view = v
        self.fill()

    def outfit_name(self, o):
        own = self.app.settings.get('outfit_names', {}).get(o.key)
        if own:
            return own
        if o.wear is None:
            sk = self.app.skin_label(o.skin)
            if o.skin == mr_manage.base_skin(o.hero) or sk.lower() in ('skin de base', self.app.hero_name(o.hero).lower()):
                return f'{self.app.hero_name(o.hero)} · d\'origine'
            return f'{sk} · d\'origine'
        n = self.app.mod_label(o.wear.base)
        n = re.sub(r' → [^→]+$', '', n).replace(' (fichier principal)', '')   # the card already says « sur : … »
        hero = self.app.hero_name(o.hero)
        return n[len(hero) + 3:] if n.startswith(hero + ' · ') else n

    # ------------------------------------------------------------ drawing (on the list's canvas, see Ink)
    def _layout(self):
        """Width available, columns and card width for the current window size."""
        s = self.app.scale
        W = max(400, self.list.canvas.winfo_width() - int(10 * s))
        gap = int(10 * s)
        cols = max(1, W // int(330 * s))
        return W, gap, cols, (W - gap * (cols - 1)) // cols

    def _begin_draw(self):
        y = self.list.canvas.yview()[0]
        self.stars, self.pics, self.opt_rows = {}, {}, {}
        self.name_lbls, self.hero_grids = [], {}
        self.ink.clear()
        return y

    def _end_draw(self, keep, bottom):
        c = self.list.canvas
        c.configure(scrollregion=(0, 0, c.winfo_width(), max(bottom + 10, c.winfo_height())))
        c.yview_moveto(keep)
        self._drawn_w = c.winfo_width()

    def _canvas_resized(self, e):
        if abs(e.width - getattr(self, '_drawn_w', 0)) > 8:
            self.fill()

    def _outfits(self):
        return mr_manage.outfits(self.entries, self.app.settings.get('owned_skins', {}), self.app.settings.get('links', {}))

    def fill_outfits(self):
        keep = self._begin_draw()
        self._chips()
        ink, s = self.ink, self.app.scale
        outs, extras, unusable, orphans = self._outfits()
        self.outs = outs
        q = self.q_var.get().strip().lower()
        others = extras.pop('', [])
        def hero_of(a):
            h = a.hero or (sorted(a.skins)[0][0] if len({h for h, _ in a.skins}) == 1 else '')
            return self.app.hero_name(h) if h else ''

        def listed(a):
            hero = hero_of(a)
            sk = self.app.skin_label(mr_manage.main_skin(a)) if a.skins else ''
            hay = ' '.join([self.app.mod_label(a.base), a.base, hero, sk] + self.tags_of(a.base)).lower()
            return (not q or q in hay) and (not self.only_fav or a.base in self.favs()) and self._tag_ok(a.base)
        by_name = lambda a: (hero_of(a).lower(), self.app.mod_label(a.base).lower())
        # colours of a skin the player does not have stay under their hero: a mod never vanishes from its place
        off = {}
        for a in sorted((a for a in unusable if listed(a)), key=by_name):
            off.setdefault(a.hero, []).append(a)
        heroes = sorted(set(outs) | set(extras) | set(off), key=lambda h: self.app.hero_name(h).lower())
        W, gap, cols, cw = self._layout()
        y, shown = 0, 0

        def hero_words(o):
            """What a search finds this outfit by: its form's name (Darkchylde) for a hero with two bodies."""
            forms, name = mr_manage.FORMS.get(o.hero), self.app.hero_name(o.hero)
            if not forms:
                return name
            f = mr_manage.form_of(o)
            own = ' '.join(forms if f is None else [forms[f]])
            return own if any(q in x.lower() for x in forms) else f'{name} {own}'    # "cloak": not Dagger's
        for hero in heroes:
            favs = self.favs()
            lst = [o for o in outs.get(hero, [])
                   if (not q or q in (self.outfit_name(o) + ' ' + o.key + ' ' + hero_words(o) + ' '
                                      + ' '.join(self.tags_of(o.key))).lower())
                   and (not self.only_fav or o.key in favs) and self._tag_ok(o.key)]
            # the game's own skins (and their colour outfits) first, then favourites (stable: original order kept)
            lst.sort(key=lambda o: 0 if (o.wear is None or o.recolor) else 1 + (o.key not in favs))
            no_skin = off.get(hero, [])
            if (self.only_fav or self.tag_filter) and not lst and not no_skin:
                continue
            ex = [a for a in extras.get(hero, []) if not (self.only_fav or self.tag_filter) or lst
                  if not q or q in (self.app.mod_label(a.base) + ' ' + a.base + ' ' + self.app.hero_name(hero)).lower()]
            if not lst and not ex and not no_skin:
                continue
            shown += 1
            y = self._draw_hero_head(hero, lst, y + int(14 * s), W, bool(no_skin)) + int(8 * s)
            y, lst = self._skin_chips(hero, lst, y, W)
            for title, part in self._by_form(hero, lst):
                if title:
                    t = ink.text(0, y + int(4 * s), f'{title}  ({len(part)})', (FONT_TITLE, 11), GOLD)
                    y = ink.bottom(t) + int(6 * s)
                for r in range(0, len(part), cols):
                    drawn = [self._draw_outfit(o, k * (cw + gap), y, cw) for k, o in enumerate(part[r:r + cols])]
                    h = max(d[1] for d in drawn)
                    for bg, _ in drawn:                       # cards of a row share its height
                        x0, y0, x1, _ = self.list.canvas.coords(bg)
                        self.list.canvas.coords(bg, x0, y0, x1, y + h)
                    y += h + gap
            if ex:
                y = self._draw_extras(ex, y, W) + int(6 * s)
            if no_skin:
                y = self._draw_leftovers('RECOLORATIONS DE SKINS QUE TU N\'AS PAS COCHÉS', 'Sans effet pour toi : elles changent '
                                         'seulement les couleurs de leur skin. Si tu as le skin, coche-le avec « Mes skins ». '
                                         'Sinon, « Porter le skin … sur le mien » met le modèle de ce skin sur un des tiens.', no_skin,
                                         lambda a: f'pour le skin : {self.app.skin_label(mr_manage.main_skin(a))}', y, W) + int(6 * s)
                y = self._draw_wear_skin_buttons(hero, no_skin, y, W)
        lost = {a.base: name for a, name in orphans}
        rows = sorted((a for a, _ in orphans if listed(a)), key=by_name)
        if rows:
            shown += 1
            y = self._draw_leftovers('ADD-ONS SANS LEUR MOD PRINCIPAL', 'Ces mods complètent un autre mod qui n\'est pas '
                                     'dans ~mods. Installe le mod principal pour qu\'ils servent à quelque chose.', rows,
                                     lambda a: f'il manque : {pretty_mod_name(lost[a.base])}' if lost[a.base]
                                     else 'mod principal introuvable', y, W)
        rows = sorted((a for a in others if listed(a)), key=by_name)
        if rows:
            shown += 1
            y = self._draw_leftovers('AUTRES MODS', 'Interface, effets, plusieurs héros à la fois… : à utiliser avec n\'importe '
                                     'quelle tenue.', rows, self._what_is, y, W)
        rows = sorted((e for e in self.entries.values() if q and e.complete and e.audio and listed(e)), key=by_name)
        if rows:
            shown += 1
            y = self._draw_leftovers('SONS', 'Un seul pack à la fois par banque de sons (détails dans l\'onglet Sons).', rows,
                                     lambda a: 'pack de sons', y, W)
        if not shown:
            t = ink.text(W / 2, y + 40, 'Aucune tenue.' if not q else 'Aucune tenue ne correspond.', (FONT, 10), MUTED,
                         anchor='n')
            y = ink.bottom(t)
        self._end_draw(keep, y)
        self._schedule_thumbs(300)
        if self.app.settings.get('auto_move', True):
            self.after(800, self._auto_move)

    @staticmethod
    def _by_form(hero, lst):
        """[(title, outfits)]: apart for each form of a hero with two bodies (Magik / Darkchylde)."""
        forms = mr_manage.FORMS.get(hero)
        if not forms:
            return [('', lst)]
        parts = [(forms[0].upper(), 0), (forms[1].upper(), 1), ('LES DEUX FORMES', None)]
        base = [o for o in lst if o.wear is None or o.recolor]      # the game's skins: always first, on the left
        rest = [o for o in lst if not (o.wear is None or o.recolor)]
        out = [(t, part) for t, f in parts if (part := [o for o in rest if mr_manage.form_of(o) == f])]
        if base:
            out = [(out[0][0], base + out[0][1])] + out[1:] if out else [('', base)]
        return out

    def _draw_hero_head(self, hero, lst, y, W, recolors=False):
        ink, s = self.ink, self.app.scale
        pic = self.app.img.get(self.app.assets.hero_pic(hero), 34, 8, self.app.hero_name(hero))
        ink.image(0, y, pic)
        ph = pic.height()
        t = ink.text(44, y + ph / 2, self.app.hero_name(hero).upper(), (FONT_TITLE, 14), TEXT, anchor='w')
        ink.text(self.list.canvas.bbox(t)[2] + 12, y + ph / 2,
                 f'{len(lst)} tenue(s)  ·  une par forme : {" et ".join(mr_manage.FORMS[hero])} se portent ensemble'
                 if lst and hero in mr_manage.FORMS
                 else f'{len(lst)} tenue(s)  ·  une portée par skin (clic droit › Activer en plus pour en cumuler)' if lst
                 else 'pas de tenue, seulement des recolorations' if recolors else 'pas de tenue, seulement des extras',
                 (FONT, 9), MUTED, anchor='w')
        known = hero in self.app.settings.get('owned_skins', {})
        n_own = len(self.app.settings.get('owned_skins', {}).get(hero, [])) + 1
        bw = int(170 * s)
        ink.button(W - bw, y + (ph - 30) / 2, bw, 30, f'🎽  Mes skins ({n_own})' if known else '🎽  Quels skins as-tu ?',
                   lambda e, h=hero: self.owned_dialog(h), bg=BG,
                   tip='Coche les skins que tu possèdes : un mod avec un modèle 3D fait pour un skin que tu n\'as pas sera mis '
                       'sur ton skin automatiquement')
        others = self._game_skins_to_wear(hero)
        if others:
            gw = int(150 * s)
            ink.button(W - bw - gw - int(8 * s), y + (ph - 30) / 2, gw, 30, '⇄  Skin du jeu',
                       lambda e, h=hero: self._game_skin_menu(h, e), bg=BG,
                       tip='Mettre sur ton skin un skin du jeu que tu n\'as pas (son modèle 3D, pris dans les fichiers du jeu). '
                           'Rien n\'est acheté ni débloqué : seul ton écran change.')
        return y + ph

    def _skin_chips(self, hero, lst, y, W):
        """A row of chips to show only the outfits worn on one skin; returns the new y and the outfits to draw."""
        ink, s = self.ink, self.app.scale
        skins = list(dict.fromkeys(o.skin for o in lst))
        cur = self.skin_filter.get(hero)
        if cur not in skins:
            self.skin_filter.pop(hero, None)
            cur = None
        if len(skins) < 2:
            return y, lst
        x, h = 0, int(24 * s)
        for sk in [None] + skins:
            n = len(lst) if sk is None else sum(o.skin == sk for o in lst)
            label = f'Tous les skins  {n}' if sk is None else f'{self.app.skin_label(sk)}  {n}'
            on = sk == cur
            if x and x + ink.font((FONT, 9, 'bold')).measure(label) + int(20 * s) > W:
                x, y = 0, y + h + int(6 * s)
            tx = ink.text(x + int(10 * s), y + h / 2, label, (FONT, 9, 'bold'), BG if on else MUTED, anchor='w')
            r = ink.round(x, y, self.list.canvas.bbox(tx)[2] + int(10 * s), y + h, 9, TEXT if on else CARD, LINE)
            self.list.canvas.tag_raise(tx, r)

            def pick(e, sk=sk):
                if sk is None:
                    self.skin_filter.pop(hero, None)
                else:
                    self.skin_filter[hero] = sk
                self.fill()
            ink.bind([r, tx], click=pick, tip='Voir seulement les tenues portées sur ce skin' if sk else 'Voir toutes les tenues')
            x = self.list.canvas.bbox(r)[2] + int(6 * s)
        y += h + int(10 * s)
        return y, [o for o in lst if cur is None or o.skin == cur]

    def _draw_outfit(self, o, x, y, cw):
        """One outfit card; returns (background item, height)."""
        c, ink, s = self.list.canvas, self.ink, self.app.scale
        on = mr_manage.worn(self.entries, o)
        bg = ink.rect(x, y, x + cw, y + 10, CARD, OK if on else CARD, 2)
        menu = lambda e: self._outfit_menu(o, e)
        ink.bind([bg], menu=menu)
        # picture
        w, h = min(int(310 * s), cw - 6), int(206 * s)
        top = y + 2
        ink.rect(x + 2, top, x + cw - 2, top + h, '#14161d')
        base = o.picture_base
        gallery = self.gallery(o)
        i = self.pic_idx.get(o.key, 0) % len(gallery) if gallery else 0
        path = gallery[i] if gallery else None
        photo = self._picture(path, w, h, waiting=base is not None and path is None and base not in self.thumb_failed
                              and not o.recolor, blur=self.blurred(o.key))
        pic = ink.image(x + cw / 2, top + h / 2, photo, 'center')
        ink.bind([pic], click=lambda e: self.zoom_picture(o), menu=menu,
                 tip='Clic : voir en grand (molette pour zoomer) · clic droit : ajouter des images')
        if base:
            self.pics.setdefault(base, []).append((pic, w, h))
        if len(gallery) > 1:                    # several pictures: arrows + counter, changed in place
            cnt = ink.text(x + cw / 2, top + h - 6, f'{i + 1} / {len(gallery)}', (FONT, 8, 'bold'), 'white', anchor='s')
            b = c.bbox(cnt)
            c.tag_raise(cnt, ink.rect(b[0] - 6, b[1], b[2] + 6, b[3], '#000000'))

            def step(d, o=o, pic=pic, cnt=cnt):
                g = self.gallery(o)
                if not g:
                    return
                k = (self.pic_idx.get(o.key, 0) + d) % len(g)
                self.pic_idx[o.key] = k
                ph = self._picture(g[k], w, h, blur=self.blurred(o.key))
                ink.imgs.append(ph)
                c.itemconfigure(pic, image=ph)
                c.itemconfigure(cnt, text=f'{k + 1} / {len(g)}')
            for txt, d, ax, anc in (('‹', -1, x + 14, 'w'), ('›', 1, x + cw - 14, 'e')):
                t = ink.text(ax, top + h / 2, txt, (FONT, 16, 'bold'), 'white', anchor=anc)
                b = c.bbox(t)
                r = ink.rect(b[0] - 8, b[1], b[2] + 8, b[3], '#000000')
                c.tag_raise(t, r)
                ink.bind([t, r], click=lambda e, d=d, step=step: step(d))
        # name row
        bx, bw = x + 12, cw - 24
        by = top + h + 10
        fav = o.key in self.favs()
        sp = _font_px(c, (FONT, 14))
        st = ink.icon(bx, by + 1, '★' if fav else '☆', sp, GOLD if fav else FAINT)
        ink.bind([st], click=lambda e: self.toggle_fav(o), tip='Favori')
        self.stars.setdefault(o.key, []).append((st, sp))
        nm = ink.text(bx + sp + 8, by, self.outfit_name(o), (FONT_D, 12, 'bold'), TEXT, width=min(int(220 * s), bw - sp - 34))
        ink.bind([nm], dbl=lambda e: self.rename_outfit(o), tip='Double-clic : renommer')
        nb = c.bbox(nm)
        pp = _font_px(c, (FONT, 11))
        pen = ink.icon(nb[2] + 8, by + 3, '✎', pp, FAINT)
        ink.bind([pen], click=lambda e: self.rename_outfit(o), tip='Renommer',
                 hover=lambda v: c.itemconfigure(pen, image=icon_image(ICONS['✎'], pp, TEXT if v else FAINT)))
        cy = max(nb[3], by + sp + 2) + 4
        # pills
        pills = []
        if on:
            pills.append(('PORTÉE', '#06210f', OK))
        if o.main is not None:
            pills.append(('DÉPLACÉ PAR SKINSHIFT', '#1a1200', GOLD))
        pills += [(tg.upper(), *self.tag_colors(tg)) for tg in self.tags_of(o.key)]
        if o.locked:
            pills.append(('SKIN QUE TU N\'AS PAS', 'white', ACCENT_DIM))
        if o.wear is not None and mr_manage.is_outdated(self.entries, o.wear):
            pills.append(('⚠ TROP VIEUX : FAIT PLANTER LE JEU', 'white', ACCENT))
        px, line_b = bx, cy
        for txt, fg, bgc in pills:
            if px > bx and px + ink.pill_width(txt) > bx + bw:
                px, cy = bx, line_b + 3
            px, line_b = ink.pill(px, cy, txt, fg, bgc)
            px += 4
        if pills:
            cy = line_b + 4
        others = self._writers(o) if o.wear is not None and o.wear.enabled else []
        if others:
            t = ink.text(bx, cy, '⚠ Conflit : ' + ', '.join(self.app.mod_label(x_.base) for x_ in others[:3])
                         + ' modifie aussi ce skin. Clique « Porter » pour ne garder que celle-ci.', (FONT, 8), WARN, width=bw)
            cy = ink.bottom(t) + 2
        t = ink.text(bx, cy, f'sur : {self.app.skin_label(o.skin)}' + ('  ·  le skin tel que le jeu l\'a fait' if o.wear is None else ''),
                     (FONT, 8), MUTED, width=bw)
        cy = ink.bottom(t) + 8
        # buttons
        bh = 34
        if o.locked:
            if o.key in self.moving:
                ink.text(bx, cy + bh / 2, 'Mise sur ton skin…', (FONT, 9, 'bold'), GOLD, anchor='w')
            else:
                ink.button(bx, cy, int(170 * s), bh, '⇄  Mettre sur mon skin', lambda e: self.move_now(o))
        elif on:
            ok = ink.icon(bx, cy + bh / 2, '✓', _font_px(c, (FONT, 10)), OK, anchor='w')
            ink.text(c.bbox(ok)[2] + 6, cy + bh / 2, 'Tenue portée', (FONT, 10, 'bold'), OK, anchor='w')
        else:
            ink.button(bx, cy, int(130 * s), bh, '👕  Porter', lambda e: self.wear(o), fs=10)
        ink.button(bx + bw - 36, cy, 36, bh, '⋯', lambda e: self._outfit_menu(o, e), fs=12, tip='Renommer, favori, image, tags…')
        ink.button(bx + bw - 76, cy, 36, bh, '🖼', lambda e: self.pick_picture(o), fs=10,
                   tip='Ajouter tes images (plusieurs possibles) · flèches ‹ › sur l\'image pour les faire défiler')
        if o.wear is not None and not o.recolor:
            ink.button(bx + bw - 116, cy, 36, bh, '🎨', lambda e: self.recolor_dialog(o), fs=10,
                       tip='Créer une recoloration : choisis de nouvelles couleurs pour cette tenue')
        cy += bh + 4
        if o.options:
            t = ink.text(bx, cy + 4, 'OPTIONS', (FONT, 7, 'bold'), FAINT)
            cy = ink.bottom(t) + 2
            for a in o.options:
                cy = self._draw_option(bx, cy, bw, a, o.options, mr_manage.explain(a.base) or self.app.mod_label(a.base),
                                       trash=True)
        if o.linked:
            t = ink.text(bx, cy + 4, 'RELIÉS À LA MAIN', (FONT, 7, 'bold'), FAINT)
            cy = ink.bottom(t) + 2
            for a in o.linked:
                cy = self._draw_option(bx, cy, bw, a, o.linked, self.app.mod_label(a.base), trash=True, outfit=o)
        if o.colors:
            key = o.key
            open_ = key in self.show_colors
            t = ink.text(bx, cy + 4, ('▾' if open_ else '▸') + f'  Recolorations possibles ({len(o.colors)}, à tester)',
                         (FONT, 8, 'bold'), MUTED)
            ink.bind([t], click=lambda e: self._toggle_colors(key))
            cy = ink.bottom(t) + 2
            if open_:
                for a in o.colors:
                    cy = self._draw_option(bx, cy, bw, a, o.colors, self.app.mod_label(a.base), trash=True)
        return bg, cy + 10 - y

    def _draw_option(self, x, y, w, a, pool, text, trash=False, link=False, outfit=None):
        """Checkbox line of an option; returns the y below it. trash: with a bin icon after the text, link: with a
        chain icon to tie it to an outfit. outfit: the one it is tied to (ticked = goes on with it)."""
        c, ink = self.list.canvas, self.ink
        bp = _font_px(c, (FONT, 12))
        waits = outfit is not None and not mr_manage.worn(self.entries, outfit)
        ticked = a.base in self.app.settings.get('links_on', {}).get(outfit.key, []) if waits else a.enabled
        box = ink.icon(x, y + 1, '☑' if ticked else '☐', bp, ACCENT if ticked else MUTED)
        room = (bp + 14) * (trash + link)
        lbl = ink.text(x + bp + 8, y + 2, text, (FONT, 9), TEXT if ticked else MUTED, width=max(80, w - bp - 8 - room))
        clash = mr_manage.option_clashes(self.entries, a, pool)
        tip = (f'Une seule à la fois avec : {", ".join(self.app.mod_label(b.base) for b in clash)}' if clash else '') or a.base
        if waits:
            tip += '\nS\'active quand tu portes cette tenue'
        menu = lambda e: self._option_menu(a, e)
        click = (lambda e: self._tick_waiting(a, outfit, clash)) if waits else (lambda e: self.set_option(a, not a.enabled, clash))
        ink.bind([box, lbl], click=click, menu=menu, tip=tip)
        ix = c.bbox(lbl)[2] + 14
        if link:
            ch = ink.icon(ix, y + 1, '🔗', bp, FAINT)
            ink.bind([ch], click=lambda e: self.link_dialog(a), menu=menu, tip='Relier à une tenue de ton choix')
            ix += bp + 14
        if trash:
            can = ink.icon(ix, y + 1, '🗑', bp, FAINT)
            ink.bind([can], click=lambda e: self.delete_item(a), menu=menu, tip='Supprimer ce mod (vers la Corbeille)')
            ix += bp + 14
        if trash or link:
            lo = ink.icon(ix, y + 1, '🔍', bp, FAINT)
            ink.bind([lo], click=lambda e: self.app.open_explorer(a.base), menu=menu,
                     tip='Voir ce que ce mod change : images, sons (à écouter), modèles 3D…')
        if not waits:
            self.opt_rows.setdefault(a.base, []).append((box, lbl, bp))
        bottom = max(ink.bottom(lbl), y + bp + 2) + 3
        if a.kind == 'interface' and a.complete and not a.error:
            bottom = self._draw_ui_strip(x + bp + 8, bottom, w - bp - 8, a)
        return bottom

    # ------------------------------------------------------------ pictures of interface mods
    def _ui_dir(self, a):
        f = a.files.get('.utoc') or a.files.get('.pak') or next(iter(a.files.values()))
        try:
            st = os.stat(f)
        except OSError:
            return None
        return os.path.join(mr_assets.CACHE, 'ui', f'{re.sub(r"[^A-Za-z0-9_.-]", "_", a.base)}_{st.st_size}_{int(st.st_mtime)}')

    def _ui_pictures(self, a):
        """Pictures of the images an interface mod changes: list of paths, or None while they are being made."""
        d = self._ui_dir(a)
        if d is None:
            return []
        if a.base in self.ui_prev and self.ui_prev[a.base][0] == d:
            return self.ui_prev[a.base][1]
        if os.path.exists(os.path.join(d, 'done')):
            pics = sorted(os.path.join(d, x) for x in os.listdir(d) if x.endswith('.png'))
            self.ui_prev[a.base] = (d, pics)
            return pics
        if a.base not in [b for b, _ in self.ui_todo]:
            self.ui_todo.append((a.base, d))
            if len(self.ui_todo) == 1:
                self.after(300, self._ui_next)
        return None

    def _ui_next(self):
        if not self.ui_todo or not self.winfo_exists():
            return
        base, d = self.ui_todo[0]
        e = self.entries.get(base)
        app = self.app
        files = {k.lstrip('.'): v for k, v in (e.files.items() if e else [])}
        if 'pak' not in files:
            off = next((v for k, v in files.items() if k not in ('utoc', 'ucas')), None)
            if off:
                files['pak'] = off
        files = {k: v for k, v in files.items() if k in ('pak', 'utoc', 'ucas')}

        def job():
            try:
                shutil.rmtree(d, ignore_errors=True)
                pics = mr_explore.ui_previews(app.retoc, app.paks_var.get(), files, app.oodle_dll(), d)
                open(os.path.join(d, 'done'), 'w').close()
            except Exception:
                pics = []

            def done():
                self.ui_prev[base] = (d, pics)
                if self.ui_todo and self.ui_todo[0][0] == base:
                    self.ui_todo.pop(0)
                if self.winfo_exists():
                    if pics and self.view == 'outfits':
                        self.fill()
                    if self.ui_todo:
                        self.after(100, self._ui_next)
            app.ui(done)
        threading.Thread(target=job, daemon=True).start()

    def _draw_ui_strip(self, x, y, w, a):
        """A row of small pictures of what an interface mod changes, under its line; returns the y below."""
        ink, s = self.ink, self.app.scale
        pics = self._ui_pictures(a)
        if pics is None:
            t = ink.text(x, y, 'Aperçu des images en préparation…', (FONT, 8), FAINT)
            return ink.bottom(t) + 4
        if not pics:
            return y
        side = int(56 * s)
        px = x
        for p in pics:
            if px + side > x + w:
                break
            ph = self.app.img.get(p, 56, 6)
            iid = ink.image(px, y, ph)
            ink.bind([iid], click=lambda e: self.app.open_explorer(a.base), tip='Clic : voir les images en grand')
            px += side + int(6 * s)
        return y + side + int(6 * s)

    def _option_menu(self, a, event):
        m = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground='white', bd=0,
                    font=(FONT, 10))
        m.add_command(label='✎  Renommer…', command=lambda: self.rename(a))
        m.add_command(label='🔍  Voir le contenu du mod', command=lambda: self.app.open_explorer(a.base))
        if not a.mesh_skins:
            m.add_command(label='🔗  Relier à une tenue…', command=lambda: self.link_dialog(a))
            if self.app.settings.get('links', {}).get(a.base):
                m.add_command(label='✕  Ne plus relier', command=lambda: self.set_links(a, []))
        m.add_separator()
        m.add_command(label='🗑  Supprimer (vers la Corbeille)…', command=lambda: self.delete_item(a))
        m.tk_popup(event.x_root, event.y_root)

    # ------------------------------------------------------------ new colours
    def recolor_dialog(self, o):
        """Choose new colours for an outfit, see them in 3D, and make them an add-on mod tied to it."""
        app, src = self.app, o.main or o.wear
        w = self._recolor_win = tk.Toplevel(self)
        w.title(f'{APP_NAME} — créer une recoloration')
        w.configure(bg=BG)
        w.transient(self.winfo_toplevel())
        w.after(10, lambda: App._dark_titlebar(w))
        st = {'job': None, 'changes': {}, 'after': None, 'turn': 0, 'busy': False, 'gone': False}
        w._st = st
        tk.Label(w, text='CRÉER UNE RECOLORATION', bg=BG, fg=TEXT, font=(FONT_TITLE, 14)).pack(anchor='w', padx=20, pady=(16, 2))
        tk.Label(w, text=f'{self.outfit_name(o)}  ·  le mod d\'origine n\'est pas modifié', bg=BG, fg=MUTED,
                 font=(FONT, 9)).pack(anchor='w', padx=20)
        body = tk.Frame(w, bg=BG)
        body.pack(fill='both', expand=True, padx=20, pady=12)
        side = 460
        view = tk.Canvas(body, width=side * 3 // 2, height=side, bg='#14161d', highlightthickness=0)
        view.pack(side='left')
        wait = view.create_text(side * 3 // 4, side // 2, fill=MUTED, font=(FONT, 10), justify='center', width=side,
                                text='Ouverture du mod…\nÇa peut prendre une minute pour un gros mod.')
        right = tk.Frame(body, bg=BG, width=270)
        right.pack(side='left', fill='y', padx=(18, 0))
        tk.Label(right, text='COULEURS DE LA TENUE', bg=BG, fg=FAINT, font=(FONT, 8, 'bold')).pack(anchor='w')
        tk.Label(right, text='Clique sur une couleur pour la remplacer.', bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor='w', pady=(0, 8))
        rows = tk.Frame(right, bg=BG)
        rows.pack(fill='x')
        tk.Label(right, text='NOM', bg=BG, fg=FAINT, font=(FONT, 8, 'bold')).pack(anchor='w', pady=(14, 2))
        name = tk.StringVar(value='Recolor')
        w._label = name
        tk.Entry(right, textvariable=name, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat',
                 font=(FONT, 10)).pack(fill='x', ipady=6)
        note = tk.Label(right, bg=BG, fg=MUTED, font=(FONT, 9), wraplength=260, justify='left')
        note.pack(anchor='w', pady=10)
        hexa = lambda c: '#%02x%02x%02x' % tuple(int(round(v * 255)) for v in c)

        def alive():
            return not st['gone'] and self.winfo_exists() and w.winfo_exists()

        def closed(e=None):
            if e is not None and e.widget is not w:
                return
            st['gone'] = True
            if st['job'] is not None and not st['busy']:
                job, st['job'] = st['job'], None
                threading.Thread(target=job.close, daemon=True).start()
        w.bind('<Destroy>', closed)

        def show():
            """Draw the preview in the background; only the latest colours are shown."""
            st['after'] = None
            if st['busy'] or st['job'] is None or not alive():
                return
            st['busy'], st['turn'] = True, st['turn'] + 1
            turn, ch, job = st['turn'], dict(st['changes']), st['job']

            def work():
                try:
                    im = job.preview(ch, side)
                except Exception as ex:
                    app.write(f'  aperçu : {ex}')
                    im = None

                def done():
                    st['busy'] = False
                    if not alive():
                        return closed()
                    if im is not None:
                        view.delete('all')
                        w._photo = ImageTk.PhotoImage(im)
                        view.create_image(0, 0, image=w._photo, anchor='nw')
                    if ch != st['changes']:
                        show()
                app.ui(done)
            threading.Thread(target=work, daemon=True).start()

        def pick(i):
            if st['job'] is None:
                return
            now = st['changes'].get(i, st['job'].palette[i])
            new = colorchooser.askcolor(hexa(now), parent=w, title='Nouvelle couleur')[0]
            if new:
                change(i, tuple(v / 255 for v in new))

        def change(i, new):
            if new is None:
                st['changes'].pop(i, None)
            else:
                st['changes'][i] = new
            draw()
            show()
        w._change = change

        def draw():
            for x in rows.winfo_children():
                x.destroy()
            for i, c in enumerate(st['job'].palette):
                f = tk.Frame(rows, bg=BG)
                f.pack(fill='x', pady=3)
                new = st['changes'].get(i)
                for col, wd in ((c, 6), (new or c, 10)):
                    s = tk.Label(f, bg=hexa(col), width=wd, height=1, cursor='hand2', highlightthickness=1,
                                 highlightbackground=ACCENT if new and wd == 10 else LINE)
                    s.pack(side='left')
                    s.bind('<Button-1>', lambda e, i=i: pick(i))
                    if wd == 6:
                        tk.Label(f, text='→', bg=BG, fg=MUTED, font=(FONT, 10)).pack(side='left', padx=6)
                if new:
                    x = tk.Label(f, text='↺', bg=BG, fg=MUTED, font=(FONT, 11), cursor='hand2')
                    x.pack(side='left', padx=8)
                    x.bind('<Button-1>', lambda e, i=i: change(i, None))
            make.set_enabled(bool(st['changes']))

        def create():
            if st['job'] is None or not st['changes']:
                return
            if st['busy']:                        # the preview is being drawn: right after it
                w.after(150, lambda: alive() and create())
                return
            job, ch, label = st['job'], dict(st['changes']), name.get().strip() or 'Recolor'
            st['busy'] = True
            make.set_enabled(False)
            note.configure(text='Fabrication du mod…', fg=GOLD)

            def work():
                import mr_recolor
                try:
                    taken = {os.path.splitext(f)[0].lower() for f in os.listdir(self.mods_dir())}
                    base = mr_recolor.mod_name(src.base, label, taken)
                    out = os.path.join(job.tmp, 'pack')
                    paths = job.build(ch, base, out)
                    res = (base, out, paths, None)
                except Exception as ex:
                    app.write(traceback.format_exc())
                    res = (None, None, None, str(ex))

                def done():
                    st['busy'] = False
                    if not alive():
                        return closed()
                    base, out, paths, err = res
                    if not err:
                        err = self._install_recolor(o, base, label, out, paths)
                    if err:
                        note.configure(text=f'Pas créée : {err}', fg=WARN)
                        make.set_enabled(True)
                        return
                    w.destroy()
                app.ui(done)
            threading.Thread(target=work, daemon=True).start()
        low = tk.Frame(w, bg=BG)
        low.pack(fill='x', padx=20, pady=(0, 16))
        make = Button(low, 'Créer', create, width=150, height=38, font_size=10, bg=BG)
        make.pack(side='right')
        make.set_enabled(False)
        w._create = create
        Button(low, 'Annuler', w.destroy, primary=False, width=110, height=38, font_size=10, bg=BG).pack(side='right', padx=8)
        files, paks, oodle = dict(src.files), app.paks_var.get(), app.oodle_dll()

        def opened(job, err):
            if job is not None:
                st['job'] = job
            if not alive():
                return closed()
            if err or not job.palette:
                view.itemconfigure(wait, text=f'Ce mod n\'a pas pu être ouvert :\n{err}' if err else
                                   'Ce mod n\'a pas ses propres images de couleur : il utilise celles du jeu.\n'
                                   'Il ne peut pas être recoloré ici.')
                return
            view.itemconfigure(wait, text='Préparation de l\'aperçu 3D…')
            draw()
            st['busy'] = True

            def model():
                try:
                    job.load_model()
                except Exception as ex:
                    app.write(f'  aperçu 3D : {ex}')

                def done():
                    st['busy'] = False
                    if not alive():
                        return closed()
                    m = job.model
                    if m is None:
                        note.configure(text='Pas d\'aperçu 3D pour ce mod : ses images sont montrées à la place.')
                    elif m[3].mean() < .97:
                        note.configure(text='Certaines parties utilisent les images du jeu : elles gardent leurs couleurs.')
                    show()
                app.ui(done)
            threading.Thread(target=model, daemon=True).start()

        def load():
            import mr_recolor
            try:
                job, err = mr_recolor.Job(app.retoc, paks, oodle, files, src.base, log=lambda *a: None), None
            except Exception as ex:
                app.write(traceback.format_exc())
                job, err = None, str(ex) or type(ex).__name__
            app.ui(lambda: opened(job, err))
        threading.Thread(target=load, daemon=True).start()

    def _install_recolor(self, o, base, label, folder, paths):
        """Put a new recolour in ~mods, tied to its outfit and ticked. Returns an error text or None."""
        s, mods = self.app.settings, self.mods_dir()
        on = mr_manage.worn(self.entries, o)
        same = [a for a in o.linked + o.options + o.colors if set(a.paths) & set(paths)]    # one set of colours at a time
        try:
            if on:
                for a in same:
                    mr_manage.set_enabled(a, False)
            for ext in ('.ucas', '.utoc', '.pak'):                 # the .pak last: without it the game ignores the mod
                dst = os.path.join(mods, base + (ext if on or ext != '.pak' else '.bak_repak'))
                if os.path.exists(dst):
                    return f'{os.path.basename(dst)} existe déjà'
                shutil.copyfile(os.path.join(folder, base + ext), dst)
        except mr_manage.ModLocked:
            return 'le jeu est ouvert et bloque les fichiers. Ferme Marvel Rivals puis réessaie.'
        except (core.RetargetError, OSError) as ex:
            return str(ex)
        s.setdefault('mod_labels', {})[base] = label
        s.setdefault('links', {})[base] = [o.key]
        if not on:
            want, off = s.setdefault('links_on', {}), {a.base for a in same}
            want[o.key] = [b for b in want.get(o.key, []) if b not in off] + [base]
        self.app.save_settings()
        self.changed = True
        self.app.status_var.set(f'Recoloration « {label} » créée' + (' et activée' if on else ' : porte la tenue pour la voir'))
        self.scan(force=True)
        return None

    # ------------------------------------------------------------ mods tied to an outfit by hand
    def _tick_waiting(self, a, o, clash):
        """Tick a tied mod of an outfit that is not worn: no file changes, it goes on with the outfit."""
        want = self.app.settings.setdefault('links_on', {})
        cur = want.get(o.key, [])
        want[o.key] = ([b for b in cur if b != a.base] if a.base in cur
                       else [b for b in cur if b not in {x.base for x in clash}] + [a.base])
        self.app.save_settings()
        self.fill()

    def _with_links(self, fn, fresh=()):
        """Run a change of outfits, then switch the mods tied by hand off and on with their outfits.
        fresh: outfits to treat as just put on (something was tied to them)."""
        outs = self._outfits()[0]
        before = {k: v for k, v in mr_manage.worn_links(self.entries, outs).items() if k not in fresh}
        res = fn()
        want = self.app.settings.setdefault('links_on', {})
        try:
            done = mr_manage.follow_links(self.entries, outs, before, want)
        finally:
            self.app.save_settings()
        if done:
            self.app.write(f'Mes mods : accessoires reliés, changés avec la tenue : {", ".join(done)}')
        return res

    def set_links(self, a, keys):
        """Tie a mod to these outfits (none: back at its usual place)."""
        links, want = self.app.settings.setdefault('links', {}), self.app.settings.setdefault('links_on', {})
        fresh = [k for k in keys if k not in links.get(a.base, [])]
        by_key = {o.key: o for lst in self._outfits()[0].values() for o in lst}
        for k in fresh:                      # ticked at once, unless another tied mod already does the same job there
            o = by_key.get(k)
            rivals = mr_manage.option_clashes(self.entries, a, o.linked) if o else []
            if not any(b.base in want.get(k, []) or (b.enabled and mr_manage.worn(self.entries, o)) for b in rivals):
                want[k] = [b for b in want.get(k, []) if b != a.base] + [a.base]
        if keys:
            links[a.base] = list(keys)
        else:
            links.pop(a.base, None)
        for k in list(want):
            if k not in keys:
                want[k] = [b for b in want[k] if b != a.base]
        self.app.save_settings()
        self._guard(lambda: self._with_links(lambda: None, fresh))
        mr_manage.find_conflicts(self.entries)
        name = self.app.mod_label(a.base)
        self.app.status_var.set(f'« {name} » relié à {len(keys)} tenue(s)' if keys else f'« {name} » n\'est plus relié')
        self.fill()

    def link_dialog(self, a):
        """Choose the outfits a mod goes with."""
        app, outs = self.app, self.outs
        heroes = {a.hero} if a.hero in outs else {h for h, _ in a.skins} & set(outs) or set(outs)
        pool = sorted((o for h in heroes for o in outs[h] if o.key != a.base),
                      key=lambda o: (app.hero_name(o.hero).lower(), self.outfit_name(o).lower()))
        sel = {k for k in app.settings.get('links', {}).get(a.base, []) if any(o.key == k for o in pool)}
        w = self._link_win = tk.Toplevel(self)
        w.title(f'{APP_NAME} — relier à une tenue')
        w.configure(bg=BG)
        w.transient(self.winfo_toplevel())
        w.after(10, lambda: App._dark_titlebar(w))
        tk.Label(w, text='RELIER À UNE TENUE', bg=BG, fg=TEXT, font=(FONT_TITLE, 14)).pack(anchor='w', padx=20, pady=(16, 2))
        tk.Label(w, text=f'« {app.mod_label(a.base)} » s\'activera et se désactivera avec les tenues choisies.',
                 bg=BG, fg=MUTED, font=(FONT, 9), wraplength=520, justify='left').pack(anchor='w', padx=20)
        var = tk.StringVar()
        ent = tk.Entry(w, textvariable=var, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat', font=(FONT, 10))
        ent.pack(fill='x', padx=20, pady=(12, 6), ipady=6)
        box = tk.Frame(w, bg=BG)
        box.pack(fill='both', expand=True, padx=20)
        bar = tk.Scrollbar(box)
        bar.pack(side='right', fill='y')
        lb = tk.Listbox(box, bg=CARD, fg=TEXT, selectbackground=CARD_HOVER, selectforeground=TEXT, relief='flat', bd=0,
                        highlightthickness=0, activestyle='none', font=(FONT, 10), width=62, height=16, yscrollcommand=bar.set)
        lb.pack(side='left', fill='both', expand=True)
        bar.configure(command=lb.yview)
        rows = []

        def draw(*_):
            top = lb.yview()[0]
            q = var.get().strip().lower()
            rows[:] = [o for o in pool if q in f'{app.hero_name(o.hero)} {self.outfit_name(o)} {o.key}'.lower()]
            lb.delete(0, 'end')
            for i, o in enumerate(rows):
                hero = f'{app.hero_name(o.hero)} · ' if len(heroes) > 1 else ''
                lb.insert('end', f'  {"✓" if o.key in sel else "　"}  {hero}{self.outfit_name(o)}   (sur : {app.skin_label(o.skin)})')
                lb.itemconfigure(i, fg=OK if o.key in sel else TEXT)
            lb.yview_moveto(top)

        def click(e):
            i = lb.nearest(e.y)
            if 0 <= i < len(rows) and lb.bbox(i) and e.y <= sum(lb.bbox(i)[1::2]):
                sel.symmetric_difference_update({rows[i].key})
                draw()
            return 'break'
        lb.bind('<Button-1>', click)
        var.trace_add('write', draw)
        draw()

        def save():
            w.destroy()
            self.set_links(a, [o.key for o in pool if o.key in sel])
        low = tk.Frame(w, bg=BG)
        low.pack(fill='x', padx=20, pady=16)
        Button(low, 'Enregistrer', save, width=150, height=38, font_size=10, bg=BG).pack(side='right')
        Button(low, 'Annuler', w.destroy, primary=False, width=110, height=38, font_size=10, bg=BG).pack(side='right', padx=8)
        w._save, w._sel, w._rows, w._draw = save, sel, rows, draw
        ent.focus_set()

    def zoom_picture(self, o):
        g = self.gallery(o)
        if not g:
            return self.pick_picture(o)
        ImageViewer(self, g, self.pic_idx.get(o.key, 0) % len(g), self.outfit_name(o))

    def _toggle_colors(self, key):
        self.show_colors ^= {key}
        self.fill()

    def refresh_hero(self, hero):
        """After wearing an outfit. The whole page is drawn in one go on the canvas, without flicker."""
        self.fill()

    def refresh_names(self):
        self.fill()

    def _draw_extras(self, items, y, W):
        c, ink = self.list.canvas, self.ink
        bg = ink.rect(0, y, W, y + 10, CARD)
        t = ink.text(12, y + 8, 'ACCESSOIRES ET EXTRAS (peluche, icônes, effets…) : avec n\'importe quelle tenue', (FONT, 7, 'bold'), FAINT)
        cy = ink.bottom(t) + 4
        for a in items:
            cy = self._draw_option(12, cy, W - 24, a, items, self.app.mod_label(a.base), trash=True, link=True)
        c.coords(bg, 0, y, W, cy + 6)
        return cy + 6

    @staticmethod
    def _what_is(a):
        if not a.complete:
            return '⚠ incomplet : il manque le ' + ', le '.join(
                x for x in ('.pak', '.utoc', '.ucas') if x not in a.files
                and not (x == '.pak' and any(k in a.files for k in mr_manage.OFF_EXTS)))
        if a.error:
            return 'contenu illisible par SkinShift'
        if a.empty:
            return '⚠ vide : ce mod ne contient aucun fichier, il ne fait rien. Retélécharge-le'
        return 'plusieurs héros' if a.skins else {'interface': 'interface'}.get(a.kind, 'effets et divers')

    def _draw_leftovers(self, title, why, items, detail, y, W):
        """Mods that have no card: one checkbox line each, with the reason."""
        c, ink, s = self.list.canvas, self.ink, self.app.scale
        t = ink.text(0, y + int(18 * s), f'{title}  ({len(items)})', (FONT_TITLE, 11), MUTED)
        t = ink.text(0, ink.bottom(t) + 4, why, (FONT, 8), FAINT, width=W)
        top = ink.bottom(t) + 6
        bg = ink.rect(0, top, W, top + 10, CARD)
        cy = top + 8
        for a in items:
            hero = self.app.hero_name(a.hero) if a.hero else ''
            name = self.app.mod_label(a.base)
            name = name if not hero or name.lower().startswith(hero.lower()) else f'{hero} · {name}'
            cy = self._draw_option(12, cy, W - 24, a, items, f'{name}  —  {detail(a)}', trash=True, link=True)
        c.coords(bg, 0, top, W, cy + 6)
        return cy + 6

    def _draw_wear_skin_buttons(self, hero, items, y, W):
        """Under recolours of skins the player lacks: one button per skin to wear that skin's model on an owned one."""
        ink, s = self.ink, self.app.scale
        game = self.app.game
        skins = [sk for sk in dict.fromkeys(mr_manage.main_skin(a) for a in items)
                 if sk and game is not None and game.skin_meshes(hero, sk)]
        bh = 34
        for sk in skins:
            label = self.app.skin_label(sk)
            key = 'skin:' + sk
            if key in self.moving:
                ink.text(0, y + bh / 2, f'« {label} » : mise sur ton skin…', (FONT, 9, 'bold'), GOLD, anchor='w')
            else:
                txt = f'⇄  Porter le skin « {label} » sur le mien'
                w = ink.font((FONT, 9, 'bold')).measure(txt) + int(40 * s)
                ink.button(0, y, w, bh, txt, lambda e, sk=sk: self.wear_game_skin(hero, sk),
                           tip='Prend le modèle 3D de ce skin dans les fichiers du jeu et le met sur un skin que tu as : '
                               'ses recolorations s\'appliquent alors. Rien n\'est acheté ni débloqué : seul ton écran change.')
            y += bh + int(6 * s)
        return y + (int(4 * s) if skins else 0)

    def _game_skins_to_wear(self, hero):
        """Game skins of a hero with a 3D model of their own, that the player neither owns nor already wears."""
        game = self.app.game
        if game is None:
            return []
        owned = {mr_manage.base_skin(hero)} | set(self.app.settings.get('owned_skins', {}).get(hero, []))
        done = {b for b in self.entries if b.startswith('SkinShift_Skin_')}
        return [sk for sk in game.hero_skins(hero)
                if sk not in owned and not any(b.startswith(mr_manage.game_skin_base(sk)[:-len('_9999999_P')]) for b in done)]

    def _game_skin_menu(self, hero, e):
        m = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground='white', bd=0, font=(FONT, 10))
        m.add_command(label='Mettre sur mon skin :', state='disabled')
        for sk in self._game_skins_to_wear(hero):
            m.add_command(label='   ' + self.app.skin_label(sk), command=lambda sk=sk: self.wear_game_skin(hero, sk))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def wear_game_skin(self, hero, skin):
        app = self.app
        if self.moving or app.game is None:
            return
        owned = [mr_manage.base_skin(hero)] + app.settings.get('owned_skins', {}).get(hero, [])
        key, label = 'skin:' + skin, app.skin_label(skin)
        self.moving.add(key)
        self.fill()
        app.status_var.set(f'Mise du skin « {label} » sur ton skin…')

        def worker():
            if mr_manage.game_running():
                res = (None, 'le jeu est ouvert : ferme-le et réessaie')
            else:
                try:
                    res = (mr_manage.wear_game_skin(app.retoc, app.paks_var.get(), app.game, hero, skin, owned, log=app.write), None)
                except Exception as ex:
                    res = (None, str(ex))

            def done():
                self.moving.discard(key)
                new, err = res
                if err:
                    app.status_var.set(f'« {label} » : pas mis sur ton skin ({err})')
                    messagebox.showwarning(APP_NAME, f'Le skin « {label} » n\'a pas pu être mis sur ton skin :\n{err}', parent=self)
                else:
                    app.settings.setdefault('mod_labels', {}).setdefault(mr_manage.game_skin_base(skin), label)
                    app.save_settings()
                    app.status_var.set(f'Le skin « {label} » est prêt sur ton skin : clique sur « Porter », puis choisis ses couleurs')
                    self.changed = True
                if self.winfo_exists():
                    self.scan(force=True)
            app.ui(done)
        threading.Thread(target=worker, daemon=True).start()

    def _picture(self, path, w, h, waiting=False, blur=False):
        key = ('outfit', path, os.path.getmtime(path) if path and os.path.exists(path) else 0, w, h, waiting, blur)
        if key in self.app.img.cache:
            return self.app.img.cache[key]
        im = Image.new('RGB', (w, h), '#14161d')
        if path and os.path.exists(path):
            src = Image.open(path).convert('RGB')
            src.thumbnail((w, h), Image.LANCZOS)
            if blur:
                from PIL import ImageFilter
                src = src.filter(ImageFilter.GaussianBlur(max(8, src.width // 18)))
            im.paste(src, ((w - src.width) // 2, (h - src.height) // 2))
        d = ImageDraw.Draw(im)
        try:
            from PIL import ImageFont
            fnt = ImageFont.truetype(r'C:\Windows\Fonts\segoeui.ttf', max(11, int(13 * self.app.scale)))
        except Exception:
            fnt = None
        if waiting:
            d.text((w / 2, h / 2), 'Aperçu 3D en préparation…', fill='#8b91a3', anchor='mm', font=fnt)
        elif not path:
            # a picture placeholder: frame with a mountain and a sun, then what to do
            s = max(1.0, self.app.scale)
            bw, bh = int(54 * s), int(40 * s)
            x0, y0 = (w - bw) // 2, h // 2 - bh - int(6 * s)
            col = '#3a3f4e'
            d.rounded_rectangle((x0, y0, x0 + bw, y0 + bh), radius=int(6 * s), outline=col, width=max(2, int(2 * s)))
            d.polygon([(x0 + 8 * s, y0 + bh - 7 * s), (x0 + 22 * s, y0 + 16 * s), (x0 + 32 * s, y0 + 27 * s),
                       (x0 + 38 * s, y0 + 21 * s), (x0 + bw - 8 * s, y0 + bh - 7 * s)], fill=col)
            r = 4 * s
            d.ellipse((x0 + bw - 17 * s - r, y0 + 12 * s - r, x0 + bw - 17 * s + r, y0 + 12 * s + r), fill=col)
            d.text((w / 2, h / 2 + 8 * s), 'Pas encore d\'image', fill='#8b91a3', anchor='mm', font=fnt)
            try:
                small = ImageFont.truetype(r'C:\Windows\Fonts\segoeui.ttf', max(10, int(11 * self.app.scale)))
            except Exception:
                small = fnt
            d.text((w / 2, h / 2 + 28 * s), 'clic droit › Ajouter des images', fill='#5d6273', anchor='mm', font=small)
        photo = ImageTk.PhotoImage(im)
        self.app.img.cache[key] = photo
        return photo

    def _schedule_thumbs(self, ms):
        if getattr(self, '_thumb_after', None):
            self.after_cancel(self._thumb_after)
        self._thumb_after = self.after(ms, self._thumbs)

    def _thumbs(self):
        """Render missing outfit pictures one by one in the background (never while the game runs)."""
        self._thumb_after = None
        if self.thumb_busy or self.app.updating or not self.winfo_exists() or self.view != 'outfits':
            return
        todo = [o for lst in getattr(self, 'outs', {}).values() for o in lst
                if o.picture_base and not mr_thumbs.cached(o.picture_base) and o.picture_base not in self.thumb_failed
                and not mr_thumbs.user_picture(self.pic_key(o)) and not o.recolor]
        if not todo:
            return
        src = todo[0].main or todo[0].wear
        self.thumb_busy = True
        app = self.app

        def worker():
            if mr_manage.game_running():
                ok, playing = None, True
            else:
                playing = False
                try:
                    ok = mr_thumbs.render_in_subprocess(app.retoc.exe, app.paks_var.get(), app.oodle_dll(), dict(src.files), src.base)
                except Exception as ex:
                    app.write(f'Aperçu impossible pour {src.base} : {ex}')
                    ok = None

            def done():
                self.thumb_busy = False
                if not self.winfo_exists():
                    return
                if playing:
                    return self._schedule_thumbs(60000)      # spare the PC while playing
                if not ok:
                    self.thumb_failed.add(src.base)
                for pic, w, h in self.pics.get(src.base, []):
                    if self.list.canvas.type(pic):
                        ph = self._picture(ok, w, h)
                        self.ink.imgs.append(ph)
                        self.list.canvas.itemconfigure(pic, image=ph)
                self._schedule_thumbs(500)
            app.ui(done)
        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------ skins you own, automatic moves, clashes
    def _writers(self, o):
        """Other switched-on mods that also replace this outfit's 3D models."""
        if o.wear is None or o.recolor:
            return []
        fam = {x.base for x in o.files} | {a.base for a in o.options + o.linked}
        for x in list(o.files):           # mods this outfit needs (it takes their materials) are on on purpose
            fam |= set(x.needs)
            m = mr_manage.main_of(self.entries, x)
            if m:
                fam |= set(m.needs)
        fam |= {mm.base for mm in (mr_manage.main_of(self.entries, self.entries[b]) for b in list(fam) if b in self.entries) if mm}
        fam |= {b for b, e in self.entries.items() if (mr_manage.main_of(self.entries, e) or e).base in fam}
        seen, res = set(), []
        for x in o.files:
            for r in mr_manage.rivals(self.entries, x):
                if r.enabled and r.base not in fam and r.base not in seen:
                    seen.add(r.base); res.append(r)
        mains = {m.base for m in (mr_manage.main_of(self.entries, r) for r in res) if m}
        return [r for r in res if r.base not in mains]        # the moved copy is enough to name

    def owned_dialog(self, hero):
        app, s = self.app, self.app.scale
        skins = app.game.hero_skins(hero) if app.game else []
        base = mr_manage.base_skin(hero)
        cur = set(app.settings.get('owned_skins', {}).get(hero, []))
        w = tk.Toplevel(self)
        w.title(f'{APP_NAME} — skins de {app.hero_name(hero)}')
        w.configure(bg=BG)
        w.transient(self.winfo_toplevel())
        w.after(10, lambda: App._dark_titlebar(w))
        tk.Label(w, text=f'QUELS SKINS DE {app.hero_name(hero).upper()} AS-TU ?', bg=BG, fg=TEXT,
                 font=(FONT_TITLE, 14)).pack(anchor='w', padx=20, pady=(16, 2))
        tk.Label(w, text='Clique sur ceux que tu possèdes. Un mod avec un modèle 3D fait pour un skin que tu n\'as '
                         'pas sera mis automatiquement sur ton skin de base.\nUne simple recoloration ne peut pas être '
                         'déplacée : elle ne marche que sur son propre skin.', bg=BG, fg=MUTED, font=(FONT, 9),
                 justify='left').pack(anchor='w', padx=20)
        grid = tk.Frame(w, bg=BG)
        grid.pack(padx=20, pady=14)
        sel = set(cur)

        def tile(i, sk):
            f = tk.Frame(grid, bg=CARD, highlightthickness=2, cursor='hand2')
            f.grid(row=i // 4, column=i % 4, padx=5, pady=5)
            img = app.img.get(app.assets.skin_pic(sk), 96, 10, '?')
            pic = tk.Label(f, image=img, bg=CARD)
            pic.pack(padx=8, pady=(8, 4))
            name = tk.Label(f, text=app.skin_label(sk), bg=CARD, fg=TEXT, font=(FONT, 8), wraplength=int(110 * s))
            name.pack(padx=6)
            mark = tk.Label(f, bg=CARD, font=(FONT, 9, 'bold'))
            mark.pack(pady=(2, 8))

            def paint():
                on = sk == base or sk in sel
                f.configure(highlightbackground=OK if on else CARD)
                mark.configure(text='✓ je l\'ai' + (' (de base)' if sk == base else '') if on else 'pas à moi',
                               fg=OK if on else FAINT)

            def click(e=None):
                if sk == base:
                    return
                sel.symmetric_difference_update({sk})
                paint()
            for x in (f, pic, name, mark):
                x.bind('<Button-1>', click)
            paint()
        for i, sk in enumerate(skins):
            tile(i, sk)

        def save():
            app.settings.setdefault('owned_skins', {})[hero] = sorted(sel - {base})
            app.save_settings()
            w.destroy()
            self.move_failed.clear()
            self.fill()
            app.status_var.set(self._owned_result(hero))
        bar = tk.Frame(w, bg=BG)
        bar.pack(fill='x', padx=20, pady=(0, 16))
        Button(bar, 'Enregistrer', save, width=150, height=38, font_size=10, bg=BG).pack(side='right')
        Button(bar, 'Annuler', w.destroy, primary=False, width=110, height=38, font_size=10, bg=BG).pack(side='right', padx=8)

    def _owned_result(self, hero):
        """What choosing the owned skins of a hero leads to, in one line."""
        outs, _, unusable, _ = self._outfits()
        n = sum(o.locked for o in outs.get(hero, []))
        k = sum(a.skins and sorted(a.skins)[0][0] == hero for a in unusable)
        auto = self.app.settings.get('auto_move', True)
        t = [f'{n} mod(s) à mettre sur ton skin' + ('' if auto else ' (déplacement automatique désactivé)') if n
             else 'aucun mod à déplacer']
        if k:
            t.append(f'{k} recoloration(s) sans modèle 3D, impossible(s) à déplacer')
        return f'{self.app.hero_name(hero)} : ' + ', '.join(t)

    def move_now(self, o):
        self.move_failed.pop(o.key, None)
        self._start_move(o)

    def _auto_move(self):
        if not self.winfo_exists() or self.moving or self.app.updating or self.view != 'outfits' or getattr(self, '_auto_wait', False):
            return
        todo = [o for lst in self.outs.values() for o in lst if o.locked and o.key not in self.move_failed
                and not mr_manage.is_outdated(self.entries, o.wear)]
        if todo:
            self._start_move(todo[0], auto=True)

    def _start_move(self, o, auto=False):
        app = self.app
        if self.moving or app.game is None:
            return
        owned = [mr_manage.base_skin(o.hero)] + app.settings.get('owned_skins', {}).get(o.hero, [])
        self.moving.add(o.key)
        self.fill()
        name = self.outfit_name(o)
        app.status_var.set(f'Mise de « {name} » sur ton skin…')

        def worker():
            if mr_manage.game_running():
                res = (None, 'le jeu est ouvert')
            else:
                try:
                    res = (mr_manage.move_to_owned(app.retoc, app.paks_var.get(), app.game, o.wear, owned, log=app.write,
                                                   entries=self.entries), None)
                except Exception as ex:
                    res = (None, str(ex))

            def done():
                self.moving.discard(o.key)
                new, err = res
                if err == 'le jeu est ouvert' and auto:          # try again quietly once the game is closed
                    self._auto_wait = True
                    app.status_var.set('Des mods attendent d\'être mis sur ton skin : ferme le jeu')

                    def again():
                        self._auto_wait = False
                        self._auto_move()
                    self.after(60000, again)
                    if self.winfo_exists():
                        self.fill()
                    return
                if err:
                    self.move_failed[o.key] = err
                    app.status_var.set(f'« {name} » : pas déplacé ({err})')
                    if not auto:
                        messagebox.showwarning(APP_NAME, f'« {name} » n\'a pas pu être mis sur ton skin :\n{err}', parent=self)
                else:
                    labels = app.settings.setdefault('mod_labels', {})
                    if o.wear.base in labels and new not in labels:
                        labels[new] = labels[o.wear.base]
                    for k in ('outfit_names',):
                        d = app.settings.get(k, {})
                        if o.key in d:
                            d[new] = d[o.key]
                    for to in app.settings.get('links', {}).values():
                        if o.key in to and new not in to:
                            to.append(new)
                    if o.key in self.favs():
                        app.settings['fav_outfits'] = sorted(self.favs() | {new})
                    app.save_settings()
                    app.status_var.set(f'« {name} » est prêt sur ton skin : clique sur « Porter »')
                    self.changed = True
                if self.winfo_exists():
                    self.scan(force=True)
            app.ui(done)
        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------ tags
    PRESET_TAGS = ('NSFW', 'Favori du moment', 'Physique', 'Recolor', 'Cosplay', 'À tester')

    @staticmethod
    def _tkey(key):
        return key[4:] if key.startswith('mod:') else key

    # words in a mod's name that say it is adult content: such mods get the NSFW tag on their own
    NSFW_WORDS = re.compile(
        r'nsfw|nude|naked|topless|bottomless|skimpy|lewd|sexy|thicc|nipple|(?<![a-z])nip(?![a-z])|areola|pubic|heavybush'
        r'|lingerie|panty|panties|thong|horny|nympho|degenerate|moans|jiggle|exposed|sheer|bodyreshape|body.?reshape'
        r'|top.?heavy|bottom.?heavy|tease|sinful|hentai|ecchi|r18|18\+|bodywriting|wetskin|cumin|mommy|babe(?![a-z])'
        r'|remove.?his.?balls|seethrough|see.?through|bikini|underwear|oppai|busty|boob',
        re.I)

    def auto_nsfw(self, key):
        """True when the mod's file name or its label says it is adult content."""
        k = self._tkey(key)
        if not k or k.startswith('vanilla:'):
            return False
        try:
            label = self.app.mod_label(k)
        except Exception:
            label = ''
        return bool(self.NSFW_WORDS.search(k) or self.NSFW_WORDS.search(label or ''))

    def tags_of(self, key):
        tags = self.app.settings.get('tags', {})
        k = self._tkey(key)
        if k in tags:                           # tags the user set (an empty list = they removed the automatic one)
            return tags[k]
        return ['NSFW'] if self.auto_nsfw(key) else []

    def all_tags(self):
        used = {tg for lst in self.app.settings.get('tags', {}).values() for tg in lst}
        return sorted(used | {'NSFW'}, key=lambda x: (x != 'NSFW', x.lower()))

    @staticmethod
    def tag_colors(tg):
        if tg.upper() == 'NSFW':
            return 'white', '#8f1d2c'
        palette = [('#d6e4ff', '#22304f'), ('#ffe3c2', '#4a3418'), ('#d8f5e3', '#1b3d2a'), ('#f0dcff', '#3b2450'),
                   ('#ffd6e7', '#4d1f33'), ('#d9f3f7', '#183d44')]
        return palette[sum(map(ord, tg.lower())) % len(palette)]

    def blurred(self, key):
        return self.app.settings.get('blur_nsfw', False) and 'NSFW' in [x.upper() for x in self.tags_of(key)]

    def _tag_ok(self, key):
        tags = [x.upper() for x in self.tags_of(key)]
        if self.app.settings.get('hide_nsfw', False) and 'NSFW' in tags:
            return False
        return not self.tag_filter or self.tag_filter.upper() in tags

    def _tag_chip(self):
        on = bool(self.tag_filter)
        txt = f'🏷  {self.tag_filter}' if on else '🏷  Tags'
        if self.app.settings.get('hide_nsfw') and not on:
            txt += '  ·  NSFW masqué'
        lbl = tk.Label(self.chips, text=txt + '  ▾', bg=ACCENT if on else CARD, fg='white' if on else MUTED,
                       font=(FONT, 9, 'bold'), padx=12, pady=5, cursor='hand2')
        lbl.pack(side='left', padx=(6, 0))
        lbl.bind('<Button-1>', lambda e: self._tag_filter_menu(lbl))

    def _tag_filter_menu(self, w):
        m = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground='white', bd=0, font=(FONT, 10))
        m.add_command(label=('● ' if not self.tag_filter else '   ') + 'Tous les tags', command=lambda: self._set_tag_filter(None))
        for tg in self.all_tags():
            m.add_command(label=('● ' if self.tag_filter == tg else '   ') + tg, command=lambda tg=tg: self._set_tag_filter(tg))
        m.add_separator()
        s = self.app.settings
        m.add_command(label=('☑' if s.get('hide_nsfw') else '☐') + '  Masquer ce qui est NSFW',
                      command=lambda: self._toggle_setting('hide_nsfw'))
        m.add_command(label=('☑' if s.get('blur_nsfw') else '☐') + '  Flouter les images NSFW',
                      command=lambda: self._toggle_setting('blur_nsfw'))
        try:
            m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())
        finally:
            m.grab_release()

    def _set_tag_filter(self, tg):
        self.tag_filter = tg
        self.fill()

    def _toggle_setting(self, k):
        self.app.settings[k] = not self.app.settings.get(k, False)
        self.app.save_settings()
        self.fill()

    def tags_dialog(self, key):
        app = self.app
        tk_key = self._tkey(key)
        sel = list(self.tags_of(key))
        w = tk.Toplevel(self)
        w.title(f'{APP_NAME} — tags')
        w.configure(bg=BG)
        w.transient(self.winfo_toplevel())
        w.after(10, lambda: App._dark_titlebar(w))
        tk.Label(w, text='TAGS', bg=BG, fg=TEXT, font=(FONT_TITLE, 14)).pack(anchor='w', padx=20, pady=(16, 2))
        tk.Label(w, text='Clique pour ajouter ou retirer un tag. Les tags servent à filtrer (bouton 🏷 Tags).',
                 bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor='w', padx=20)
        box = tk.Frame(w, bg=BG)
        box.pack(fill='x', padx=20, pady=12)

        def draw():
            for c in box.winfo_children():
                c.destroy()
            names = list(dict.fromkeys(list(self.PRESET_TAGS) + self.all_tags() + sel))
            for i, tg in enumerate(names):
                on = tg in sel
                fg, bg = self.tag_colors(tg) if on else (MUTED, CARD)
                l = tk.Label(box, text=('✓ ' if on else '+ ') + tg, bg=bg, fg=fg, font=(FONT, 9, 'bold'), padx=10, pady=5,
                             cursor='hand2')
                l.grid(row=i // 4, column=i % 4, padx=3, pady=3, sticky='w')
                l.bind('<Button-1>', lambda e, tg=tg: (sel.remove(tg) if tg in sel else sel.append(tg), draw()))
        draw()
        row = tk.Frame(w, bg=BG)
        row.pack(fill='x', padx=20)
        var = tk.StringVar()
        ent = tk.Entry(row, textvariable=var, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat', font=(FONT, 10))
        ent.pack(side='left', fill='x', expand=True, ipady=6)

        def add(e=None):
            tg = var.get().strip()
            if tg and tg not in sel:
                sel.append(tg)
            var.set('')
            draw()
        ent.bind('<Return>', add)
        Button(row, '＋ Nouveau tag', add, primary=False, width=130, height=34, font_size=9, bg=BG).pack(side='left', padx=(8, 0))

        def save():
            tags = app.settings.setdefault('tags', {})
            if sel:
                tags[tk_key] = sel
            elif self.auto_nsfw(key):           # keep an empty list, or the automatic NSFW tag comes back
                tags[tk_key] = []
            else:
                tags.pop(tk_key, None)
            app.save_settings()
            w.destroy()
            self.fill()
        bar = tk.Frame(w, bg=BG)
        bar.pack(fill='x', padx=20, pady=16)
        Button(bar, 'Enregistrer', save, width=150, height=38, font_size=10, bg=BG).pack(side='right')
        Button(bar, 'Annuler', w.destroy, primary=False, width=110, height=38, font_size=10, bg=BG).pack(side='right', padx=8)
        ent.focus_set()

    # ------------------------------------------------------------ deleting
    def delete_item(self, e, o=None):
        """Delete a mod (and what only it needs) to the Recycle Bin, after asking."""
        es = self.entries
        gone = [e]
        name = self.outfit_name(o) if o is not None and not hasattr(o, 'entry') else self.app.mod_label(e.base)
        extra = []
        # versions moved by SkinShift that rely on this mod would stop working
        moved = [x for x in es.values() if x is not e and mr_manage.main_of(es, x) is e]
        # the original this moved version relies on, if nothing else uses it
        main = mr_manage.main_of(es, e)
        main_alone = main is not None and not any(x is not e and mr_manage.main_of(es, x) is main for x in es.values())
        addons = [a for a in es.values() if not a.mesh_skins and a.complete
                  and {m.base for m in mr_manage.addon_mains(es, a)} & ({e.base} | ({main.base} if main_alone else set()))]
        lines = [f'Supprimer « {name} » ?', '', 'Les fichiers vont dans la Corbeille : tu peux les récupérer.']
        if moved:
            lines += ['', f'{len(moved)} version(s) déplacée(s) par SkinShift ont besoin de ce mod et seront supprimées aussi :']
            lines += [f'  • {self.app.mod_label(x.base)}' for x in moved]
            gone += moved
        own = self.app.settings.get('owned_skins', {})
        if main_alone and any(h in own and mr_manage.owns(own, h, sk) for h, sk in main.mesh_skins):
            main_alone = False                   # it has its own card, on a skin the player has: it stays
            addons = [a for a in addons if e.base in {m.base for m in mr_manage.addon_mains(es, a)}]
        if main_alone:
            ans = messagebox.askyesnocancel(APP_NAME, f'Cette tenue a été déplacée depuis « {self.app.mod_label(main.base)} ».\n\n'
                                            'Supprimer aussi ce mod d\'origine ? (il ne sert qu\'à cette tenue)', parent=self)
            if ans is None:
                return
            if ans:
                gone.append(main)
                lines += ['', f'Avec son mod d\'origine : {self.app.mod_label(main.base)}']
        dead = {x.base for x in gone}                # tied by hand to another outfit: it stays
        links = self.app.settings.get('links', {})
        kept = lambda a: any(k not in dead and (k in es or k.startswith('vanilla:')) for k in links.get(a.base, []))
        extra = [a for a in addons if a not in gone and not kept(a)]
        if extra:
            lines += ['', 'Ses options seront supprimées aussi :'] + [f'  • {self.app.mod_label(a.base)}' for a in extra]
            gone += extra
        if not messagebox.askyesno(APP_NAME, '\n'.join(lines), icon='warning', parent=self):
            return
        if self._guard(lambda: mr_manage.delete_mods(es, gone)) is None:
            return
        s = self.app.settings
        keys = {x.base for x in gone}
        for k in ('mod_labels', 'outfit_names', 'tags'):
            for b in keys:
                s.get(k, {}).pop(b, None)
        s['fav_outfits'] = [f for f in s.get('fav_outfits', []) if f.removeprefix('mod:') not in keys]
        for k in ('links', 'links_on'):              # tied mods, and what they were tied to
            s[k] = {b: left for b, v in s.get(k, {}).items() if b not in keys and (left := [x for x in v if x not in keys])}
        for pk in s.get('packs', {}).values():
            pk[:] = [b for b in pk if b not in keys]
        self.app.save_settings()
        for b in keys:
            mr_thumbs.remove_user_picture(b)
            mr_thumbs.remove_user_picture('mod_' + b)
        mr_manage.find_conflicts(es)
        self.app.status_var.set(f'{len(gone)} mod(s) mis à la Corbeille')
        self.fill()

    # ------------------------------------------------------------ mod packs
    def packs(self):
        return self.app.settings.setdefault('packs', {})

    def packs_menu(self, w):
        m = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground='white', bd=0, font=(FONT, 10))
        n_on = sum(e.enabled and e.complete for e in self.entries.values())
        m.add_command(label='📥  Importer un modpack…  (archive .zip .7z .rar ou fichiers)', command=self.import_pack)
        m.add_command(label='📥  Importer un modpack depuis un dossier…', command=lambda: self.import_pack(folder=True))
        m.add_command(label=f'💾  Enregistrer les {n_on} mods actifs comme pack…', command=self.save_pack)
        packs = self.packs()
        live = self.app.settings.get('pack_on', {})
        if packs:
            m.add_separator()
        for name in sorted(packs, key=str.lower):
            have = [b for b in packs[name] if b in self.entries]
            sub = tk.Menu(m, tearoff=0, bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground='white', bd=0, font=(FONT, 10))
            if name in live:
                sub.add_command(label='⏸  Désactiver ce pack (remettre mes mods habituels)', command=lambda n=name: self.pack_off(n))
            else:
                sub.add_command(label='▶  Activer ce pack (garder mes autres mods)', command=lambda n=name: self.pack_on(n))
            sub.add_command(label='⏵  Activer seulement ce pack (et désactiver tout le reste)', command=lambda n=name: self.apply_pack(n))
            sub.add_command(label='✎  Renommer…', command=lambda n=name: self.rename_pack(n))
            sub.add_command(label='💾  Remplacer par les mods actifs', command=lambda n=name: self.save_pack(n))
            sub.add_command(label='🗑  Supprimer le pack', command=lambda n=name: self.delete_pack(n))
            miss = len(packs[name]) - len(have)
            m.add_cascade(label=('●  ' if name in live else '📦  ') + f'{name}   ({len(have)} mods' + (f', {miss} manquant(s)' if miss else '')
                          + (')   ACTIF' if name in live else ')'), menu=sub)
        try:
            m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())
        finally:
            m.grab_release()

    def save_pack(self, name=None):
        if name is None:
            name = simpledialog.askstring(APP_NAME, 'Nom du pack (par ex. « Soirée Jubilee ») :', parent=self)
            if not name or not name.strip():
                return
            name = name.strip()
            if name in self.packs() and not messagebox.askyesno(APP_NAME, f'Le pack « {name} » existe déjà. Le remplacer ?', parent=self):
                return
        self.packs()[name] = sorted(e.base for e in self.entries.values() if e.enabled and e.complete)
        self.app.save_settings()
        self.app.status_var.set(f'Pack « {name} » enregistré ({len(self.packs()[name])} mods)')

    def apply_pack(self, name):
        want = set(self.packs().get(name, []))
        missing = [b for b in want if b not in self.entries]

        def go():
            for e in self.entries.values():
                if e.complete and e.enabled != (e.base in want):
                    mr_manage.set_enabled(e, e.base in want)
            return True
        if not self._guard(go):
            mr_manage.find_conflicts(self.entries)
            return self.fill()
        mr_manage.find_conflicts(self.entries)
        self.fill()
        msg = f'Pack « {name} » activé.'
        if missing:
            msg += f' {len(missing)} mod(s) du pack ne sont plus dans ~mods.'
        self.app.status_var.set(msg)

    def pack_on(self, name):
        names = self.packs().get(name, [])
        res = self._guard(lambda: mr_manage.pack_on(self.entries, names))
        mr_manage.find_conflicts(self.entries)
        self.fill()
        if res is None:
            return
        self.app.settings.setdefault('pack_on', {})[name] = res
        self.app.save_settings()
        msg = f'Pack « {name} » activé.'
        if res['paused']:
            msg += f' {len(res["paused"])} de tes mods en pause (mêmes fichiers) : ils reviennent quand tu désactives le pack.'
        self.app.status_var.set(msg)

    def pack_off(self, name):
        state = self.app.settings.get('pack_on', {}).get(name)
        res = self._guard(lambda: mr_manage.pack_off(self.entries, self.packs().get(name, []), state))
        mr_manage.find_conflicts(self.entries)
        self.fill()
        if res is None:
            return
        self.app.settings.get('pack_on', {}).pop(name, None)
        self.app.save_settings()
        self.app.status_var.set(f'Pack « {name} » désactivé' + (f', {len(res)} de tes mods remis.' if res else '.'))

    def import_pack(self, folder=False):
        if folder:
            d = filedialog.askdirectory(parent=self, title='Dossier du modpack')
            paths = [d] if d else []
        else:
            paths = list(filedialog.askopenfilenames(parent=self, title='Modpack à importer',
                                                     filetypes=[('Modpack', '*.zip *.7z *.rar *.pak *.utoc *.ucas'), ('Tous', '*.*')]))
        if not paths:
            return
        guess = os.path.splitext(os.path.basename(paths[0].rstrip('/\\')))[0] if len(paths) == 1 else 'Modpack'
        name = simpledialog.askstring(APP_NAME, 'Nom du modpack :', initialvalue=guess, parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        if name in self.packs() and not messagebox.askyesno(APP_NAME, f'Le pack « {name} » existe déjà. Le remplacer ?', parent=self):
            return
        self.do_import(paths, pack=name)

    def rename_pack(self, name):
        new = simpledialog.askstring(APP_NAME, 'Nouveau nom du pack :', initialvalue=name, parent=self)
        if new and new.strip() and new.strip() != name:
            self.packs()[new.strip()] = self.packs().pop(name)
            live = self.app.settings.get('pack_on', {})
            if name in live:
                live[new.strip()] = live.pop(name)
            self.app.save_settings()

    def delete_pack(self, name):
        if messagebox.askyesno(APP_NAME, f'Supprimer le pack « {name} » ? (les fichiers des mods ne sont pas touchés)', parent=self):
            if name in self.app.settings.get('pack_on', {}):
                self.pack_off(name)
            self.packs().pop(name, None)
            self.app.save_settings()

    # ------------------------------------------------------------ import
    def import_menu(self, w):
        m = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground='white', bd=0, font=(FONT, 10))
        m.add_command(label='📦  Archives ou fichiers de mod…  (.zip .7z .rar .pak .utoc)', command=self.import_files)
        m.add_command(label='📁  Un dossier…', command=self.import_folder)
        try:
            m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())
        finally:
            m.grab_release()

    def import_files(self):
        fs = filedialog.askopenfilenames(parent=self, title='Mods à importer (plusieurs possibles)',
                                         filetypes=[('Mods et archives', '*.zip *.7z *.rar *.pak *.utoc *.ucas'), ('Tous', '*.*')])
        if fs:
            self.do_import(list(fs))

    def import_folder(self):
        d = filedialog.askdirectory(parent=self, title='Dossier contenant des mods')
        if d:
            self.do_import([d])

    def do_import(self, paths, pack=None):
        app = self.app
        app.status_var.set('Import des mods…')
        app.prog.configure(mode='indeterminate')
        app.prog.start(10)

        def worker():
            try:
                res = (mr_manage.import_mods(paths, self.mods_dir(), add_picture=mr_thumbs.add_user_picture), None)
            except Exception as ex:
                res = (None, str(ex))

            def done():
                app.prog.stop()
                app.prog.configure(mode='determinate', value=0)
                r, err = res
                if err:
                    app.status_var.set('Import impossible')
                    messagebox.showerror(APP_NAME, f'Import impossible :\n{err}', parent=self)
                    return
                installed, skipped, problems = r
                msg = f'{len(installed)} mod(s) importé(s), désactivés : choisis-les avec « Porter ».'
                if pack and (installed or skipped):
                    self.packs()[pack] = sorted(set(installed + skipped))
                    app.save_settings()
                    msg = (f'Modpack « {pack} » importé : {len(installed) + len(skipped)} mod(s), désactivés pour l\'instant.\n\n'
                           f'Pour le mettre : 📦 Packs › {pack} › Activer ce pack. Tes mods habituels qui touchent les mêmes '
                           f'fichiers sont mis en pause, et reviennent quand tu le désactives.')
                if skipped:
                    msg += f'\n{len(skipped)} déjà installé(s).'
                if not installed and not skipped and not problems:
                    msg = 'Aucun mod trouvé (il faut des fichiers .pak / .utoc / .ucas).'
                if problems:
                    msg += '\n\nProblèmes :\n' + '\n'.join(problems[:8])
                app.status_var.set(msg.split('\n')[0])
                if installed:
                    self.changed = True
                    self.scan(force=True)
                messagebox.showinfo(APP_NAME, msg, parent=self)
            app.ui(done)
        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------ your own names, pictures, favourites
    @staticmethod
    def pic_key(o):
        return re.sub(r'[^\w.-]', '_', o.key)

    @staticmethod
    def mod_ref(e):
        """A single mod file, handled like an outfit by the favourite / picture / rename helpers."""
        import types
        return types.SimpleNamespace(key='mod:' + e.base, picture_base=e.base, entry=e)

    def favs(self):
        return set(self.app.settings.get('fav_outfits', []))

    def toggle_fav(self, o):
        f = self.favs() ^ {o.key}
        self.app.settings['fav_outfits'] = sorted(f)
        self.app.save_settings()
        if self.only_fav or (self.view == 'files' and self.filter == 'fav'):
            return self.fill()
        on = o.key in f
        for iid, px in self.stars.get(o.key, []):
            self.list.canvas.itemconfigure(iid, image=icon_image(ICONS['★' if on else '☆'], px, GOLD if on else FAINT))
        self._chips()

    def _toggle_only_fav(self):
        self.only_fav = not self.only_fav
        self.fill()

    def rename_outfit(self, o):
        new = simpledialog.askstring(APP_NAME, 'Nom de cette tenue (vide = nom d\'origine) :',
                                     initialvalue=self.outfit_name(o), parent=self)
        if new is None:
            return
        names = self.app.settings.setdefault('outfit_names', {})
        if new.strip():
            names[o.key] = new.strip()
        else:
            names.pop(o.key, None)
        self.app.save_settings()
        self.refresh_names()

    def gallery(self, o):
        """Pictures of an outfit: the ones you added, then the automatic one."""
        out = list(mr_thumbs.user_pictures(self.pic_key(o)))
        base = o.picture_base
        if base:
            out += [p for p in mr_thumbs.user_pictures(base) if p not in out]
            auto = os.path.join(mr_thumbs.THUMBS, base + '.png')
            if os.path.exists(auto):
                out.append(auto)
        if not out and (getattr(o, 'wear', 1) is None or getattr(o, 'recolor', False)):
            sp = self.app.assets.skin_pic(o.skin)
            if sp:
                out.append(sp)
        return out

    def remove_shown_picture(self, o):
        g = self.gallery(o)
        if not g:
            return
        p = g[self.pic_idx.get(o.key, 0) % len(g)]
        if not os.path.basename(p).count('.user'):
            messagebox.showinfo(APP_NAME, 'C\'est l\'aperçu automatique : il ne se supprime pas.', parent=self)
            return
        mr_thumbs.remove_picture(p)
        self.pic_idx[o.key] = 0
        self.fill()

    def pick_picture(self, o):
        name = self.app.mod_label(o.entry.base) if getattr(o, 'entry', None) else self.outfit_name(o)
        fs = filedialog.askopenfilenames(parent=self, title=f'Images pour « {name} » (tu peux en choisir plusieurs)',
                                         filetypes=[('Images', '*.png *.jpg *.jpeg *.webp *.bmp'), ('Tous', '*.*')])
        added = 0
        for f in fs or ():
            try:
                Image.open(f).verify()
            except Exception:
                continue
            mr_thumbs.add_user_picture(self.pic_key(o), f)
            added += 1
        if fs and not added:
            messagebox.showerror(APP_NAME, 'Aucun de ces fichiers n\'est une image lisible.', parent=self)
        if added:
            self.pic_idx[o.key] = len(mr_thumbs.user_pictures(self.pic_key(o))) - 1     # show the new one
            self.fill()

    def paste_picture(self, o):
        from PIL import ImageGrab
        try:
            im = ImageGrab.grabclipboard()
        except Exception:
            im = None
        if isinstance(im, list) and im:                     # files copied in the Explorer
            for f in im:
                mr_thumbs.add_user_picture(self.pic_key(o), f)
            return self.fill()
        if not isinstance(im, Image.Image):
            messagebox.showinfo(APP_NAME, 'Pas d\'image dans le presse-papiers.\n\nAstuce : en jeu, Win + Maj + S pour capturer '
                                          'ta tenue, puis reviens ici et colle.', parent=self)
            return
        tmp = os.path.join(mr_thumbs.THUMBS, '_clip.png')
        os.makedirs(mr_thumbs.THUMBS, exist_ok=True)
        im.convert('RGB').save(tmp)
        mr_thumbs.add_user_picture(self.pic_key(o), tmp)
        self.pic_idx[o.key] = len(mr_thumbs.user_pictures(self.pic_key(o))) - 1
        os.remove(tmp)
        self.fill()

    def reset_picture(self, o):
        mr_thumbs.remove_user_picture(self.pic_key(o))
        self.fill()

    def _outfit_menu(self, o, event=None, widget=None):
        m = tk.Menu(self, tearoff=0, bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground='white', bd=0,
                    font=(FONT, 10))
        fav = o.key in self.favs()
        m.add_command(label='☆  Retirer des favoris' if fav else '★  Ajouter aux favoris', command=lambda: self.toggle_fav(o))
        e = getattr(o, 'entry', None)
        m.add_command(label='✎  Renommer…', command=lambda: self.rename(e) if e else self.rename_outfit(o))
        m.add_command(label='🏷  Tags…', command=lambda: self.tags_dialog(o.key))
        if o.wear is not None and not getattr(o, 'recolor', True):
            m.add_command(label='🎨  Créer une recoloration…', command=lambda: self.recolor_dialog(o))
        if o.wear is not None:
            m.add_separator()
            if mr_manage.worn(self.entries, o):
                m.add_command(label='✕  Retirer cette tenue', command=lambda: self.take_off(o))
            else:
                m.add_command(label='＋  Activer en plus (garder les autres actives)', command=lambda: self.wear_also(o))
        m.add_separator()
        m.add_command(label='🖼  Ajouter des images…', command=lambda: self.pick_picture(o))
        m.add_command(label='📋  Coller l\'image copiée (capture)', command=lambda: self.paste_picture(o))
        if mr_thumbs.user_picture(self.pic_key(o)):
            m.add_command(label='🗑  Supprimer l\'image affichée', command=lambda: self.remove_shown_picture(o))
            m.add_command(label='↺  Supprimer toutes mes images', command=lambda: self.reset_picture(o))
        if o.picture_base:
            m.add_separator()
            m.add_command(label='🔍  Voir le contenu du mod', command=lambda: self.app.open_explorer(o.picture_base))
        target = getattr(o, 'entry', None) or getattr(o, 'wear', None)
        if target is not None:
            m.add_separator()
            m.add_command(label='🗑  Supprimer (vers la Corbeille)…', command=lambda: self.delete_item(target, o))
        if event is not None:
            x, y = event.x_root, event.y_root
        else:
            x, y = widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height()
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def _guard(self, fn):
        try:
            res = fn()
        except mr_manage.ModLocked:
            self.running = True
            self._notice()
            messagebox.showwarning(APP_NAME, 'Le jeu est ouvert et bloque ces fichiers.\nFerme Marvel Rivals puis réessaie.', parent=self)
            return None
        except (core.RetargetError, OSError) as ex:
            messagebox.showerror(APP_NAME, str(ex), parent=self)
            return None
        self.changed = True
        self._sig = self._folder_sig()        # our own renames: no need to read everything again
        return res

    def wear_also(self, o):
        others = [x for x in self.outs.get(o.hero, []) if x is not o and x.wear is not None and x.skin == o.skin
                  and mr_manage.worn(self.entries, x)]
        if others and not messagebox.askyesno(
                APP_NAME, f'« {self.outfit_name(others[0])} » est déjà portée sur ce skin.\n\n'
                'Les deux seront actives : le jeu n\'affiche qu\'un seul modèle 3D par skin (celui du mod dont le nom '
                'vient en dernier) et les textures peuvent se mélanger. Pratique pour combiner des pièces, '
                'mais ça peut aussi donner un rendu bizarre.\n\nActiver quand même ?', parent=self):
            return
        if mr_manage.is_outdated(self.entries, o.wear) and not messagebox.askyesno(
                APP_NAME, 'Ce mod a été fait pour une version bien plus ancienne du jeu : il fait planter Marvel Rivals.'
                '\n\nL\'activer quand même ?', icon='warning', parent=self):
            return
        on = self._guard(lambda: self._with_links(lambda: mr_manage.wear_also(self.entries, o)))
        if on is not None:
            self.app.write(f'Mes mods : « {self.outfit_name(o)} » activée en plus ; activés : {", ".join(on) or "aucun"}')
        mr_manage.find_conflicts(self.entries)
        self.refresh_hero(o.hero)

    def take_off(self, o):
        off = self._guard(lambda: self._with_links(lambda: mr_manage.take_off(self.entries, o)))
        if off is not None:
            self.app.write(f'Mes mods : « {self.outfit_name(o)} » retirée ; désactivés : {", ".join(off) or "aucun"}')
        mr_manage.find_conflicts(self.entries)
        self.refresh_hero(o.hero)

    def wear(self, o):
        if o.wear is not None and mr_manage.is_outdated(self.entries, o.wear) and not messagebox.askyesno(
                APP_NAME, 'Ce mod a été fait pour une version bien plus ancienne du jeu (Unreal Engine 4) : '
                'ses modèles 3D font planter Marvel Rivals.\n\nLe porter quand même ?', icon='warning', parent=self):
            return
        off = self._guard(lambda: self._with_links(lambda: mr_manage.wear(self.entries, o)))
        if off is not None:
            self.app.write(f'Mes mods : tenue « {self.outfit_name(o)} » portée ; désactivés : {", ".join(off) or "aucun"}')
        mr_manage.find_conflicts(self.entries)
        self.refresh_hero(o.hero)

    def set_option(self, a, on, clash):
        def go():
            if on:
                for b in clash:
                    if b.enabled:
                        mr_manage.set_enabled(b, False)
            mr_manage.set_enabled(a, on)
        self._guard(go)
        mr_manage.find_conflicts(self.entries)
        for x in [a] + list(clash):
            for box, lbl, bp in self.opt_rows.get(x.base, []):
                self.list.canvas.itemconfigure(box, image=icon_image(ICONS['☑' if x.enabled else '☐'], bp,
                                                                     ACCENT if x.enabled else MUTED))
                self.list.canvas.itemconfigure(lbl, fill=TEXT if x.enabled else MUTED)

    def set_filter(self, k):
        self.filter = k
        self.fill()

    def mods_dir(self):
        return os.path.join(self.app.paks_var.get(), '~mods')

    def _notice(self):
        for c in self.notice.winfo_children():
            c.destroy()
        if self.running:
            color, text = ACCENT, ('Le jeu est ouvert : il bloque ses fichiers. Ferme Marvel Rivals pour activer ou '
                                   'désactiver des mods, puis clique sur « Actualiser ».')
        else:
            color, text = OK, ('Choisis une tenue avec « Porter », puis lance le jeu : les changements comptent au prochain lancement.')
        f = tk.Frame(self.notice, bg=CARD, highlightthickness=1, highlightbackground=color)
        f.pack(fill='x', pady=(10, 0))
        tk.Frame(f, bg=color, width=4).pack(side='left', fill='y')
        tk.Label(f, text=text, bg=CARD, fg=TEXT, font=(FONT, 9), justify='left', anchor='w',
                 wraplength=int(900 * self.app.scale)).pack(side='left', fill='x', expand=True, padx=12, pady=8)

    # ------------------------------------------------------------ data
    def _folder_sig(self):
        try:
            return tuple(sorted((x.name, x.stat().st_size, x.stat().st_mtime_ns) for x in os.scandir(self.mods_dir())))
        except OSError:
            return None

    def scan(self, force=False):
        """Read ~mods again, only if something changed there (or when asked with the Refresh button)."""
        if self.scanning:
            return
        sig = self._folder_sig()
        if not force and self.entries and sig == self._sig:
            return
        self._sig = sig
        self.scanning = True
        self.progress = (0, 0)
        if not self.entries:
            self._draw_reading()
        app = self.app

        def progress(done, total):
            self.progress = (done, total)
            if self.winfo_exists() and self.scanning and not self.entries:
                self._draw_reading()

        def worker():
            try:
                es = mr_manage.find(self.mods_dir())
                sc = mr_manage.Scanner(app.retoc, app.oodle_dll())
                last = 0.0
                for i, e in enumerate(es.values()):
                    if time.time() - last > 0.15:
                        last = time.time()
                        app.ui(lambda i=i: progress(i, len(es)))
                    sc.read(e)
                sc.save()
                mr_manage.find_conflicts(es)
                res = (es, mr_manage.game_running(), None)
            except Exception:
                res = ({}, False, traceback.format_exc())
            app.ui(lambda: self._scanned(*res))
        threading.Thread(target=worker, daemon=True).start()

    def _draw_reading(self):
        self._begin_draw()
        done, total = self.progress
        text = 'Lecture des mods…' + (f' {done} / {total}' if total else '')
        self.ink.text(max(200, self.list.canvas.winfo_width() / 2), 40, text, (FONT, 10), MUTED, anchor='n')
        self._end_draw(0, 80)

    def _scanned(self, es, running, err):
        self.scanning = False
        if not self.winfo_exists():
            return
        if err:
            app_err = err[-1200:]
            self.app.write('ERREUR (Mes mods) : ' + err)
            messagebox.showerror('Erreur', app_err, parent=self)
        self.entries, self.running = es, running
        self._notice()
        self.fill()

    # ------------------------------------------------------------ list
    def _match(self, e):
        if self.filter == 'on' and not e.enabled:
            return False
        if self.filter == 'off' and e.enabled:
            return False
        if self.filter == 'clash' and not e.conflicts:
            return False
        if self.filter == 'fav' and self.mod_ref(e).key not in self.favs():
            return False
        if not self._tag_ok(e.base):
            return False
        q = self.q_var.get().strip().lower()
        if q:
            hay = ' '.join([e.base, self.app.mod_label(e.base), self.app.hero_name(e.hero) if e.hero else '']
                           + [self.app.skin_label(s) for _, s in e.skins]).lower()
            return q in hay
        return True

    def fill(self):
        """Redraw the page once, even if several actions ask for it at the same moment."""
        if getattr(self, '_fill_pending', False):
            return
        self._fill_pending = True
        self.after_idle(self._fill_now)

    def _fill_now(self):
        self._fill_pending = False
        for e in list((getattr(self, 'entries', None) or {}).values()):
            try:
                mr_manage.sync_state(e)          # what is shown must be what is on disk
            except OSError:
                pass
        if not self.winfo_exists():
            return
        self.after_idle(self._fit_bar)
        if self.scanning and not self.entries:       # not read yet: do not say the folder is empty
            self._chips()
            return self._draw_reading()
        if self.view == 'outfits':
            return self.fill_outfits()
        if self.view == 'sounds':
            return self.fill_sounds()
        return self.fill_files()

    # ------------------------------------------------------------ sounds view
    def fill_sounds(self):
        keep = self._begin_draw()
        self._chips()
        ink, c = self.ink, self.list.canvas
        W = self._layout()[0]
        q = self.q_var.get().strip().lower()
        mods = [e for e in self.entries.values() if e.complete and e.audio
                and (not q or q in (self.app.mod_label(e.base) + ' ' + self.app.hero_name(e.hero)).lower())]
        groups = {}
        for e in mods:
            groups.setdefault(e.hero or 'zz', []).append(e)
        y = 0
        t = ink.text(0, 6, 'Chaque pack remplace des sons du jeu (voix d\'un héros, effets…). Un seul pack à la fois '
                     'par banque de sons : en activer un coupe les autres. Clique « Écouter » pour entendre ce qu\'il contient.',
                     (FONT, 9), MUTED, width=W)
        y = ink.bottom(t) + 10
        ink.button(0, y, 260, 36, '🎙  Créer mon pack de sons', lambda ev: self.open_sound_editor(), primary=True,
                   tip='Écoute les voix et les effets du jeu, remplace ceux que tu veux par tes propres sons')
        y += 44
        for k in sorted(groups, key=lambda h: '~' if h == 'zz' else self.app.hero_name(h).lower()):
            y += 14
            if k == 'zz':
                ink.text(0, y + 15, 'AUTRES SONS', (FONT_TITLE, 12), TEXT, anchor='w'); y += 30
            else:
                pic = self.app.img.get(self.app.assets.hero_pic(k), 30, 8, self.app.hero_name(k))
                ink.image(0, y, pic)
                ink.text(40, y + pic.height() / 2, self.app.hero_name(k).upper(), (FONT_TITLE, 12), TEXT, anchor='w')
                y += pic.height()
            y += 4
            for e in sorted(groups[k], key=lambda e: (not e.enabled, self.app.mod_label(e.base).lower())):
                y = self._draw_sound(e, y, W) + 6
        if not mods:
            y = ink.bottom(ink.text(W / 2, y + 40, 'Aucun pack audio dans ~mods.' if not q else 'Aucun pack audio ne correspond.',
                                    (FONT, 10), MUTED, anchor='n'))
        self._end_draw(keep, y)

    def _draw_sound(self, e, y, W):
        c, ink = self.list.canvas, self.ink
        rv = mr_manage.sound_rivals(self.entries, e)
        clash = e.enabled and any(o.enabled for o in rv)
        bg = ink.rect(0, y, W, y + 10, CARD, WARN if clash else CARD, 1)
        ink.bind([bg], menu=lambda ev: self._outfit_menu(self.mod_ref(e), ev))
        ic = ink.icon(16, y + 14, '🔊', _font_px(c, (FONT, 18)), ACCENT if e.enabled else FAINT)
        # right side: switch + listen
        rx = W - 10
        lab = 'Actif' if e.enabled else 'Off'
        rx -= 48 + ink.font((FONT, 10)).measure(lab)
        ink.switch(rx, y + 15, e.enabled, lab, lambda ev: self.toggle_sound(e))
        rx -= 10 + 120
        ink.button(rx, y + 10, 120, 32, '▶  Écouter', lambda ev: self.app.open_explorer(e.base),
                   tip='Ouvre le pack : liste des sons, lecture de chacun')
        mx, mw = 62, max(200, rx - 72)
        nl = ink.text(mx, y + 10, self.app.mod_label(e.base), (FONT_D, 11, 'bold'), TEXT if e.enabled else MUTED)
        ink.bind([nl], dbl=lambda ev: self.rename(e), tip='Double-clic : renommer')
        px = c.bbox(nl)[2] + 8
        langs = sorted({a['lang'] for a in e.audio if a['lang']})
        for txt, fg, bgc in ([(l.upper(), MUTED, '#262a36') for l in langs]
                             + [(tg.upper(), *self.tag_colors(tg)) for tg in self.tags_of(e.base)]
                             + ([] if e.enabled else [('DÉSACTIVÉ', MUTED, '#262a36')])):
            px = ink.pill(px, y + 13, txt, fg, bgc)[0] + 4
        cy = c.bbox(nl)[3] + 3
        what = []
        for a in e.audio:
            who = self.app.hero_name(a['hero']) if a['hero'] else ''
            sk = f' · skin {self.app.skin_label(a["skin"])}' if a['skin'] else ''
            what.append(f'{a["kind"]} de {who}{sk}' if who else 'sons isolés' if a['bank'].isdigit()
                        else f'{a["kind"]} ({a["bank"]})')
        line = 'Remplace : ' + ', '.join(dict.fromkeys(what))
        info = [f'{e.sounds} son(s) dans le pack' if e.sounds >= 0 else '', f'{e.size / 1e6:.1f} Mo']
        cy = ink.bottom(ink.text(mx, cy, line, (FONT, 9), TEXT if e.enabled else MUTED, width=mw)) + 2
        cy = ink.bottom(ink.text(mx, cy, '  ·  '.join(x for x in info if x), (FONT, 8), MUTED, width=mw)) + 2
        if rv:
            col = WARN if clash else FAINT
            txt = ('⚠  Conflit : ' if clash else 'Un seul à la fois avec : ') + ', '.join(self.app.mod_label(o.base) for o in rv)
            cy = ink.bottom(ink.text(mx, cy, txt, (FONT, 8, 'bold') if clash else (FONT, 8), col, width=mw)) + 2
        bottom = max(cy + 8, y + 52)
        c.coords(bg, 0, y, W, bottom)
        return bottom

    def open_sound_editor(self, hero=None):
        w = getattr(self, 'sound_editor', None)
        if w is not None and w.winfo_exists():
            w.deiconify()
            w.lift()
            return
        if not self.app.retoc or not os.path.isdir(self.app.paks_var.get()):
            messagebox.showinfo(APP_NAME, 'Le jeu n\'est pas encore chargé.', parent=self)
            return
        self.sound_editor = SoundEditor(self.app, self, hero)

    def toggle_sound(self, e):
        """On: this pack and none of the others replacing the same sounds. Off: just this one."""
        want = not e.enabled
        try:
            if want:
                for o in mr_manage.sound_rivals(self.entries, e):
                    if o.enabled:
                        mr_manage.set_enabled(o, False)
            mr_manage.set_enabled(e, want)
        except mr_manage.ModLocked:
            self.running = True
            self._notice()
            messagebox.showwarning(APP_NAME, 'Le jeu est ouvert et bloque ce fichier.\nFerme Marvel Rivals puis réessaie.', parent=self)
        except (core.RetargetError, OSError) as ex:
            messagebox.showerror(APP_NAME, str(ex), parent=self)
        else:
            self.changed = True
            self.app.write(f'Mes mods : {e.base} {"activé" if want else "désactivé"}')
        mr_manage.find_conflicts(self.entries)
        self.fill()

    def fill_files(self):
        keep = self._begin_draw()
        self._chips()
        ink = self.ink
        W = self._layout()[0]
        groups = {}
        for e in self.entries.values():
            if not self._match(e):
                continue
            key = 'zz_incomplete' if not e.complete else (e.hero or 'zz_other')
            groups.setdefault(key, []).append(e)

        def gname(k):
            return {'zz_incomplete': '~2', 'zz_other': '~1'}.get(k) or self.app.hero_name(k).lower()
        favs = self.favs()
        y = 0
        for k in sorted(groups, key=gname):
            # skins first, then the sound packs: the two were mixed together
            items = sorted(groups[k], key=lambda e: (e.kind == 'son', self.mod_ref(e).key not in favs, not e.enabled,
                                                     self.app.mod_label(e.base).lower()))
            y = self._draw_group_head(k, items, y + 14, W) + 4
            for e in items:
                y = self._draw_file(e, y, W) + 6
        if not groups:
            t = ink.text(W / 2, 40, 'Aucun mod ne correspond.' if self.entries else 'Aucun mod dans ~mods.', (FONT, 10),
                         MUTED, anchor='n')
            y = ink.bottom(t)
        self._end_draw(keep, y)

    def _draw_group_head(self, key, items, y, W):
        ink = self.ink
        if key == 'zz_incomplete':
            title, sub, pic = 'FICHIERS INCOMPLETS', 'il manque le .pak, le .utoc ou le .ucas : le jeu les ignore', None
        elif key == 'zz_other':
            title, sub, pic = 'AUTRES MODS', 'sons, interface, effets, plusieurs héros…', None
        else:
            title, sub = self.app.hero_name(key).upper(), ''
            pic = self.app.img.get(self.app.assets.hero_pic(key), 30, 8, self.app.hero_name(key))
        x, mid = 0, y + 15
        if pic:
            ink.image(0, y, pic)
            x, mid = 40, y + pic.height() / 2
        t = ink.text(x, mid, title, (FONT_TITLE, 12), TEXT, anchor='w')
        n_on = sum(e.enabled for e in items)
        ink.text(self.list.canvas.bbox(t)[2] + 10, mid, f'{n_on}/{len(items)} actif(s)' + (f'  ·  {sub}' if sub else ''),
                 (FONT, 9), MUTED, anchor='w')
        return y + (pic.height() if pic else 30)

    def _draw_file(self, e, y, W):
        """One mod card of the 'Tous les fichiers' view; returns its bottom."""
        c, ink, s = self.list.canvas, self.ink, self.app.scale
        model_clash = any(k[1] == 'model' for k in e.conflicts)
        border = ACCENT if model_clash else (WARN if e.conflicts else CARD)
        bg = ink.rect(0, y, W, y + 10, CARD, border, 1)
        dim = not e.enabled
        skins = sorted(e.mesh_skins or e.skins)
        if len(skins) == 1:
            path = self.app.assets.skin_pic(skins[0][1]) or self.app.assets.hero_pic(skins[0][0])
        elif e.hero:
            path = self.app.assets.hero_pic(e.hero)
        else:
            path = None
        ref = self.mod_ref(e)
        main = mr_manage.main_of(self.entries, e)
        path = (mr_thumbs.user_picture(self.pic_key(ref)) or mr_thumbs.cached(e.base)
                or (main and mr_thumbs.cached(main.base)) or path)
        label = self.app.mod_label(e.base)
        initials = ''.join(w[0] for w in label.split()[:2]) or '?'
        img = self.app.img.get(path, 48, 10, initials, dim=dim)
        pic = ink.image(10, y + 8, img)
        menu = lambda ev: self._outfit_menu(ref, ev)
        ink.bind([pic], dbl=lambda ev: self.pick_picture(ref), menu=menu,
                 tip='Double-clic : mettre ta propre image · clic droit : plus d\'options')
        ink.bind([bg], menu=menu)
        # right-hand controls, laid out from the right edge
        rx, ry = W - 10, y + 10
        dep = main
        rv = mr_manage.rivals(self.entries, e) if e.complete else []
        if e.complete:
            lab = 'Actif' if e.enabled else 'Off'
            sw = 48 + ink.font((FONT, 10)).measure(lab)
            rx -= sw
            ink.switch(rx, ry + 5, e.enabled, lab, lambda ev: self.toggle(e, types.SimpleNamespace(get=lambda: not e.enabled)))
            rx -= 10
            if (rv or dep) and not (e.enabled and (not dep or dep.enabled) and not any(o.enabled for o in rv)):
                rx -= 104
                ink.button(rx, ry, 104, 32, '★  Utiliser', lambda ev: self.use_only(e), primary=True,
                           tip='Active ce mod et désactive les autres versions du même modèle')
                rx -= 6
            rx -= 36
            ink.button(rx, ry, 36, 32, '🔍', lambda ev: self.app.open_explorer(e.base), fs=10, tip='Voir le contenu du mod')
            rx -= 6
            if e.kind == 'skin' and len(e.mesh_skins) == 1:
                rx -= 36
                ink.button(rx, ry, 36, 32, '⇄', lambda ev: self.move(e), fs=12, tip='Mettre ce mod sur un autre skin du héros')
                rx -= 6
        # middle: name row and details
        mx = 10 + img.width() + 12
        mw = max(200, rx - 10 - mx)
        my = y + 8
        fav = ref.key in self.favs()
        sp = _font_px(c, (FONT, 13))
        st = ink.icon(mx, my + 1, '★' if fav else '☆', sp, GOLD if fav else FAINT)
        ink.bind([st], click=lambda ev: self.toggle_fav(ref), tip='Favori')
        self.stars.setdefault(ref.key, []).append((st, sp))
        nl = ink.text(mx + sp + 8, my, label, (FONT_D, 11, 'bold'), TEXT if e.enabled else MUTED)
        ink.bind([nl], dbl=lambda ev: self.rename(e), tip='Double-clic : renommer')
        px = c.bbox(nl)[2] + 6
        pp = _font_px(c, (FONT, 10))
        pen = ink.icon(px, my + 3, '✎', pp, FAINT)
        ink.bind([pen], click=lambda ev: self.rename(e), tip='Renommer',
                 hover=lambda v: c.itemconfigure(pen, image=icon_image(ICONS['✎'], pp, TEXT if v else FAINT)))
        px += pp + 8
        pills = [(tg.upper(), *self.tag_colors(tg)) for tg in self.tags_of(e.base)]
        if re.search(r'_to_\d{7}_\d+_P$', e.base):
            pills.append(('CRÉÉ PAR SKINSHIFT', '#1a1200', GOLD))
        if mr_manage.is_outdated(self.entries, e):
            pills.append(('⚠ TROP VIEUX : FAIT PLANTER LE JEU', 'white', ACCENT))
        elif e.legacy:
            pills.append(('ANCIEN FORMAT .PAK', MUTED, '#262a36'))
        if not e.enabled and e.complete:
            pills.append(('DÉSACTIVÉ', MUTED, '#262a36'))
        line_b = c.bbox(nl)[3]
        for txt, fg, bgc in pills:
            px = ink.pill(px, my + 4, txt, fg, bgc)[0] + 4
        cy = max(line_b, my + sp) + 2
        lines = [(f'{self._describe(e)}  ·  {e.size / 1e6:.1f} Mo', (FONT, 9), MUTED)]
        if label != e.base:
            lines.append((e.base, (FONT, 7), FAINT))
        models = [self.app.mod_label(b) for b, sev, _ in e.conflicts if sev == 'model']
        files = [(self.app.mod_label(b), n) for b, sev, n in e.conflicts if sev == 'files']
        if models:
            lines.append(('⚠  Même modèle que : ' + ', '.join(models) + '  →  un seul s\'affichera en jeu. '
                          'Désactive-en un, ou déplace-le sur un autre skin (⇄).', (FONT, 9, 'bold'), ACCENT))
        if files:
            lines.append(('◆  Fichiers en commun avec : ' + ', '.join(f'{n} ({k})' for n, k in files)
                          + '  →  normal si c\'est un add-on du même mod, sinon l\'un écrase l\'autre.', (FONT, 8), WARN))
        if dep:
            lines.append((f's\'appuie sur : {self.app.mod_label(dep.base)}' + ('' if dep.enabled else '  (désactivé : « Utiliser » le réactive)'),
                          (FONT, 8), FAINT if dep.enabled else WARN))
        ams = mr_manage.addon_mains(self.entries, e) if e.complete else []
        if ams:
            lines.append(('add-on de : ' + ', '.join(self.app.mod_label(m.base) for m in ams), (FONT, 8), FAINT))
        if rv:
            lines.append(('Autres versions de ce modèle : ' + ', '.join(self.app.mod_label(o.base) for o in rv)
                          + '  (une seule à la fois)', (FONT, 8), FAINT))
        for txt, font, col in lines:
            cy = ink.bottom(ink.text(mx, cy, txt, font, col, width=mw)) + 2
        bottom = max(cy + 6, y + 8 + img.height() + 8, ry + 32 + 10)
        c.coords(bg, 0, y, W, bottom)
        return bottom

    def _describe(self, e):
        if e.error:
            return 'contenu illisible : ' + e.error
        if not e.complete:
            have = ', '.join(sorted(x.lstrip('.') for x in e.files))
            return f'fichiers présents : {have}'
        if e.kind in ('skin', 'retouche'):
            skins = sorted(e.mesh_skins if e.kind == 'skin' else e.skins)
            names = [self.app.skin_label(s) for _, s in skins]
            many = len({h for h, _ in skins}) > 1
            if many:
                names = [f'{self.app.hero_name(h)} · {self.app.skin_label(s)}' for h, s in skins]
            txt = ', '.join(names[:3]) + (f' +{len(names) - 3}' if len(names) > 3 else '')
            return ('remplace : ' if e.kind == 'skin' else 'retouche (textures, physique…) : ') + txt
        return KIND_TEXT.get(e.kind, e.kind)

    # ------------------------------------------------------------ actions
    def toggle(self, e, var):
        want = var.get()
        if want == e.enabled:
            return
        try:
            mr_manage.set_enabled(e, want)
        except mr_manage.ModLocked:
            self.running = True
            self._notice()
            messagebox.showwarning(APP_NAME, 'Le jeu est ouvert et bloque ce fichier.\nFerme Marvel Rivals puis réessaie.', parent=self)
        except (core.RetargetError, OSError) as ex:
            messagebox.showerror(APP_NAME, str(ex), parent=self)
        else:
            self.changed = True
            self.app.write(f'Mes mods : {e.base} {"activé" if want else "désactivé"}')
        mr_manage.find_conflicts(self.entries)
        self.after(1, self.fill)       # rebuild outside the variable's trace callback

    def use_only(self, e):
        try:
            off = mr_manage.use_only(self.entries, e)
        except mr_manage.ModLocked:
            self.running = True
            self._notice()
            messagebox.showwarning(APP_NAME, 'Le jeu est ouvert et bloque ces fichiers.\nFerme Marvel Rivals puis réessaie.', parent=self)
        except (core.RetargetError, OSError) as ex:
            messagebox.showerror(APP_NAME, str(ex), parent=self)
        else:
            self.changed = True
            self.app.write(f'Mes mods : {e.base} activé, désactivés : {", ".join(off) or "aucun"}')
        mr_manage.find_conflicts(self.entries)
        self.fill()

    def rename(self, e):
        cur = self.app.mod_label(e.base)
        new = simpledialog.askstring(APP_NAME, 'Nom affiché pour ce mod (le fichier n\'est pas renommé) :',
                                     initialvalue=cur, parent=self)
        if new is None:
            return
        labels = self.app.settings.setdefault('mod_labels', {})
        if new.strip() and new.strip() != pretty_mod_name(e.base):
            labels[e.base] = new.strip()
        else:
            labels.pop(e.base, None)
        self.app.save_settings()
        self.refresh_names()
        self.app.move_list_dirty = True        # the other page's list is redone when it is shown

    def move(self, e):
        if not e.enabled:
            messagebox.showinfo(APP_NAME, 'Active ce mod d\'abord (et ferme le jeu) pour le déplacer sur un autre skin.', parent=self)
            return
        m = self.app.mods.get(e.base)
        if m is None:
            messagebox.showinfo(APP_NAME, 'SkinShift ne l\'a pas encore chargé : clique sur ⟳ dans la fenêtre principale puis réessaie.', parent=self)
            return
        self.app.search_var.set('')
        self.app.hero_filter = None
        self.app.fill_mods()
        self.app.set_mod(m)
        self.app.show_page('move')

    def leave(self):
        """Leaving the page: the 'move a skin' list must see the mods switched on or off here."""
        if self.changed:
            self.changed = False
            self.app.mods_dirty = True


# ---------------------------------------------------------------- explorer window

class ImageViewer(tk.Toplevel):
    """A picture in large: wheel zooms around the pointer, drag moves it, ‹ › / arrow keys change picture."""

    def __init__(self, master, paths, index=0, title=''):
        super().__init__(master)
        self.paths, self.i, self.name = paths, index, title
        self.configure(bg=BG)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f'{int(sw * .7)}x{int(sh * .8)}+{int(sw * .15)}+{int(sh * .08)}')
        try:
            window_identity(self)
        except Exception:
            pass
        self.c = tk.Canvas(self, bg='#0a0b0e', highlightthickness=0, cursor='fleur')
        self.c.pack(fill='both', expand=True)
        self.bar = tk.Label(self, bg=BG, fg=MUTED, font=(FONT, 9), pady=6)
        self.bar.pack(fill='x')
        self.c.bind('<Configure>', lambda e: self.fit())
        self.c.bind('<MouseWheel>', self._wheel)
        self.c.bind('<ButtonPress-1>', lambda e: setattr(self, '_last', (e.x, e.y)))
        self.c.bind('<B1-Motion>', self._drag)
        self.c.bind('<Double-Button-1>', lambda e: self.fit())
        for k, d in (('<Left>', -1), ('<Right>', 1)):
            self.bind(k, lambda e, d=d: self.step(d))
        self.bind('<Escape>', lambda e: self.destroy())
        self.bind('<Key-0>', lambda e: self.fit())
        self.focus_force()
        self.load()

    def load(self):
        try:
            self.im = Image.open(self.paths[self.i]).convert('RGB')
        except Exception:
            self.im = Image.new('RGB', (400, 300), '#14161d')
        self.title(f'{APP_NAME} — {self.name}  ({self.i + 1} / {len(self.paths)})')
        self.after_idle(self.fit)

    def step(self, d):
        if len(self.paths) > 1:
            self.i = (self.i + d) % len(self.paths)
            self.load()

    def fit(self):
        w, h = max(50, self.c.winfo_width()), max(50, self.c.winfo_height())
        self.z = min(w / self.im.width, h / self.im.height)
        self.ox, self.oy = (w - self.im.width * self.z) / 2, (h - self.im.height * self.z) / 2
        self.draw()

    def draw(self):
        """Only the visible part is resampled, so zooming stays quick on big pictures."""
        w, h = self.c.winfo_width(), self.c.winfo_height()
        x0, y0 = max(0, -self.ox / self.z), max(0, -self.oy / self.z)
        x1, y1 = min(self.im.width, (w - self.ox) / self.z), min(self.im.height, (h - self.oy) / self.z)
        self.c.delete('all')
        if x1 > x0 and y1 > y0:
            crop = self.im.crop((int(x0), int(y0), int(x1) + 1, int(y1) + 1))
            size = (max(1, int(crop.width * self.z)), max(1, int(crop.height * self.z)))
            crop = crop.resize(size, Image.LANCZOS if self.z < 1 else Image.BILINEAR if self.z < 4 else Image.NEAREST)
            self.ph = ImageTk.PhotoImage(crop)
            self.c.create_image(self.ox + int(x0) * self.z, self.oy + int(y0) * self.z, image=self.ph, anchor='nw')
        nav = '  ·  ‹ › images' if len(self.paths) > 1 else ''
        self.bar.configure(text=f'{self.im.width}×{self.im.height}  ·  zoom {self.z * 100:.0f} %  ·  molette : zoom  ·  '
                                f'glisser : déplacer  ·  double-clic : ajuster{nav}  ·  Échap : fermer')

    def _wheel(self, e):
        f = 1.25 if e.delta > 0 else 0.8
        nz = max(0.05, min(16.0, self.z * f))
        f = nz / self.z
        self.ox, self.oy = e.x - (e.x - self.ox) * f, e.y - (e.y - self.oy) * f
        self.z = nz
        self.draw()

    def _drag(self, e):
        if not hasattr(self, '_last'):
            self._last = (e.x, e.y)
        self.ox += e.x - self._last[0]; self.oy += e.y - self._last[1]
        self._last = (e.x, e.y)
        self.draw()


class UiEditor(tk.Toplevel):
    """Make an interface pack: browse the game's interface pictures (portraits, icons, kill banners…), put your
    own pictures in their place, and SkinShift builds the mod in ~mods."""

    PAGE = 48
    THUMB = 104
    MODES = [('cover', 'Remplir (recadre)'), ('contain', 'Tout montrer'), ('stretch', 'Étirer')]
    IMG_TYPES = [('Images', '*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tga *.dds'), ('Tous', '*.*')]

    def __init__(self, app, hero=None):
        super().__init__(app)
        self.app = app
        s = app.scale
        self.title(f'{APP_NAME} — Créateur d\'interface')
        self.configure(bg=BG)
        self.geometry(f'{int(1320 * s)}x{int(860 * s)}')
        self.minsize(int(1160 * s), int(700 * s))
        ico = os.path.join(HERE, 'assets', 'logo.ico')
        if os.path.exists(ico):
            try:
                self.iconbitmap(ico)
            except tk.TclError:
                pass
        self.after(10, lambda: App._dark_titlebar(self))
        self.cache = os.path.join(mr_assets.CACHE, 'ui_game')
        os.makedirs(self.cache, exist_ok=True)
        try:
            self.meta = json.load(open(os.path.join(self.cache, 'meta.json'), encoding='utf-8'))
        except (OSError, ValueError):
            self.meta = {}                  # path -> [format, width, height]
        self.ix = None                      # mr_ui.UiIndex
        self.ex = None                      # mr_ui.Extractor
        self.items = []                     # paths shown (filtered)
        self.page = 0
        self.sel = None
        self.edits = {}                     # path -> dict(src, mode, name)
        self.pack = None
        self.photos = {}
        self.gen = 0
        self.busy = False
        self.hero = hero
        Explorer._style(self)
        self._build()
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.status('Lecture de la liste des images du jeu…')
        threading.Thread(target=self._load_index, daemon=True).start()

    # ------------------------------------------------------------ layout
    def _build(self):
        s = self.app.scale
        top = tk.Frame(self, bg='#12141c')
        top.pack(fill='x')
        tk.Label(top, image=self.app._logo(30), bg='#12141c').pack(side='left', padx=(18, 10), pady=10)
        tk.Label(top, text='CRÉATEUR D\'INTERFACE', bg='#12141c', fg=TEXT, font=(FONT_TITLE, 16)).pack(side='left')
        tk.Label(top, text='  remplace les portraits, icônes et images du jeu par les tiennes',
                 bg='#12141c', fg=MUTED, font=(FONT, 9)).pack(side='left')
        tk.Frame(self, bg=ACCENT, height=2).pack(fill='x')
        body = tk.Frame(self, bg=BG)
        body.pack(fill='both', expand=True, padx=16, pady=14)

        left = tk.Frame(body, bg=PANEL, width=int(320 * s))
        left.pack(side='left', fill='y')
        left.pack_propagate(False)

        def title(text, pad=(14, 6)):
            tk.Label(left, text=text, bg=PANEL, fg=TEXT, font=(FONT_TITLE, 12)).pack(anchor='w', padx=14, pady=pad)

        def entry(var, parent=left):
            b = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=LINE)
            tk.Entry(b, textvariable=var, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat',
                     font=(FONT, 10)).pack(fill='x', padx=8, ipady=4)
            return b
        title('MON PACK')
        self.pack_var = tk.StringVar()
        self.pack_cb = ttk.Combobox(left, textvariable=self.pack_var, state='readonly', style='Dark.TCombobox')
        self.pack_cb.pack(fill='x', padx=14)
        self.pack_cb.bind('<<ComboboxSelected>>', lambda e: self.open_pack())
        tk.Label(left, text='Nom du pack', bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(anchor='w', padx=14, pady=(8, 2))
        self.name_var = tk.StringVar(value='Mon interface')
        entry(self.name_var).pack(fill='x', padx=14)
        self.count_lbl = tk.Label(left, text='', bg=PANEL, fg=MUTED, font=(FONT, 9), anchor='w', justify='left',
                                  wraplength=int(290 * s))
        self.count_lbl.pack(fill='x', padx=14, pady=(8, 6))
        self.make_btn = Button(left, '💾  Créer le pack', self.make_pack, width=int(290 * s), height=40, font_size=10)
        self.make_btn.pack(padx=14)
        tk.Frame(left, bg=LINE, height=1).pack(fill='x', padx=14, pady=(14, 0))
        title('CHERCHER')
        self.hero_var = tk.StringVar()
        self.hero_cb = ttk.Combobox(left, textvariable=self.hero_var, state='readonly', style='Dark.TCombobox')
        self.hero_cb.pack(fill='x', padx=14)
        self.hero_cb.bind('<<ComboboxSelected>>', lambda e: self.refilter())
        self.q_var = tk.StringVar()
        self.q_var.trace_add('write', lambda *a: self._later_filter())
        entry(self.q_var).pack(fill='x', padx=14, pady=(6, 0))
        self.mine_var = tk.BooleanVar(value=False)
        tk.Checkbutton(left, text='Seulement mes images', variable=self.mine_var, command=self.refilter, bg=PANEL,
                       fg=MUTED, selectcolor=CARD, activebackground=PANEL, activeforeground=TEXT,
                       font=(FONT, 9)).pack(anchor='w', padx=10, pady=(4, 0))
        title('CATÉGORIES', pad=(10, 6))
        f, self.cat_tv = Explorer.tree(self, left, ('Catégorie', 'Images'), (210, 60), height=14)
        f.pack(fill='both', expand=True, padx=14, pady=(0, 14))
        self.cat_tv.bind('<<TreeviewSelect>>', lambda e: self.refilter())

        right = tk.Frame(body, bg=PANEL)
        right.pack(side='left', fill='both', expand=True, padx=(12, 0))
        hb = tk.Frame(right, bg=PANEL)
        hb.pack(fill='x', padx=16, pady=(12, 4))
        self.title_lbl = tk.Label(hb, text='', bg=PANEL, fg=TEXT, font=(FONT_TITLE, 15), anchor='w')
        self.title_lbl.pack(side='left')
        self.next_btn = Button(hb, '▶', lambda: self.go(1), primary=False, width=40, height=30, font_size=10)
        self.next_btn.pack(side='right')
        self.page_lbl = tk.Label(hb, text='', bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.page_lbl.pack(side='right', padx=8)
        self.prev_btn = Button(hb, '◀', lambda: self.go(-1), primary=False, width=40, height=30, font_size=10)
        self.prev_btn.pack(side='right')
        self.grid = Scrollable(right)
        self.grid.pack(fill='both', expand=True, padx=16)
        self.gc = self.grid.canvas
        self.gc.delete(self.grid.win)       # the thumbnails are drawn on the canvas itself: an embedded frame would hide them
        self.gc.bind('<Configure>', lambda e: self.draw_grid(), add='+')

        det = tk.Frame(right, bg=PANEL)
        det.pack(fill='x', padx=16, pady=(10, 14))
        self._blank = tk.PhotoImage(width=int(200 * s), height=int(200 * s))   # keeps the previews at a size in pixels
        self.prev_orig = tk.Label(det, bg='#101218', image=self._blank, compound='center', font=(FONT, 9), bd=0)
        self.prev_orig.pack(side='left')
        self.prev_mine = tk.Label(det, bg='#101218', image=self._blank, compound='center', font=(FONT, 9), bd=0)
        self.prev_mine.pack(side='left', padx=10)
        col = tk.Frame(det, bg=PANEL)
        col.pack(side='left', fill='both', expand=True)
        self.info_lbl = tk.Label(col, text='', bg=PANEL, fg=TEXT, font=(FONT, 10, 'bold'), anchor='w', justify='left',
                                 wraplength=int(420 * s))
        self.info_lbl.pack(fill='x')
        self.sub_lbl = tk.Label(col, text='', bg=PANEL, fg=MUTED, font=(FONT, 9), anchor='w', justify='left',
                                wraplength=int(420 * s))
        self.sub_lbl.pack(fill='x', pady=(2, 8))
        row = tk.Frame(col, bg=PANEL)
        row.pack(fill='x')
        self.rep_btn = Button(row, '📂  Mettre mon image…', self.replace, width=int(190 * s), height=34, font_size=9)
        self.rep_btn.pack(side='left')
        self.undo_btn = Button(row, '↺  Remettre l\'original', self.undo, primary=False, width=int(170 * s), height=34, font_size=9)
        self.undo_btn.pack(side='left', padx=6)
        self.exp_btn = Button(row, '💾  PNG', self.export, primary=False, width=int(80 * s), height=34, font_size=9)
        self.exp_btn.pack(side='left')
        mr = tk.Frame(col, bg=PANEL)
        mr.pack(fill='x', pady=(10, 0))
        tk.Label(mr, text='Si la forme diffère :', bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side='left')
        self.mode_var = tk.StringVar(value='cover')
        for k, t in self.MODES:
            tk.Radiobutton(mr, text=t, value=k, variable=self.mode_var, command=self.mode_changed, bg=PANEL, fg=TEXT,
                           selectcolor=CARD, activebackground=PANEL, activeforeground=TEXT,
                           font=(FONT, 9)).pack(side='left', padx=4)
        self.status_lbl = tk.Label(col, text='', bg=PANEL, fg=MUTED, font=(FONT, 9), anchor='w', justify='left',
                                   wraplength=int(440 * s))
        self.status_lbl.pack(fill='x', pady=(10, 0))
        self.show_detail()
        self.update_count()

    def status(self, text, color=MUTED):
        if self.winfo_exists():
            self.status_lbl.configure(text=text, fg=color)

    def close(self):
        self.gen += 1
        json.dump(self.meta, open(os.path.join(self.cache, 'meta.json'), 'w', encoding='utf-8'))
        if self.ex:
            self.ex.close()              # quick: hardlinks and a few small files
        self.destroy()

    # ------------------------------------------------------------ index and filters
    def _load_index(self):
        try:
            ix, err = mr_ui.UiIndex(self.app.retoc, self.app.paks_var.get()), None
        except Exception as ex:
            ix, err = None, str(ex)

        def done():
            if not self.winfo_exists():
                return
            if err:
                self.status(f'Impossible de lire les images du jeu : {err}', WARN)
                return
            self.ix = ix
            self.ex = mr_ui.Extractor(self.app.retoc, self.app.paks_var.get())
            ids = sorted({h for p in ix.paths for h in mr_ui.heroes_in(p)} & set(self.app.assets.heroes))
            self.heroes = [('Tous les héros', None)] + sorted(((self.app.hero_name(h), h) for h in ids),
                                                             key=lambda t: t[0].lower())
            self.hero_cb.configure(values=[n for n, _ in self.heroes])
            self.hero_var.set(self.app.hero_name(self.hero) if self.hero in ids else 'Tous les héros')
            tv = self.cat_tv
            for i, (label, _) in enumerate(mr_ui.GROUPS):
                tv.insert('', 'end', iid=str(i), values=(label, len(ix.groups.get(label, []))))
            self.fill_packs()
            tv.selection_set('0')
            self.status('Clique sur une image pour la voir, puis « Mettre mon image… ».')
        self.app.ui(done)

    def _later_filter(self):
        if getattr(self, '_fjob', None):
            self.after_cancel(self._fjob)
        self._fjob = self.after(300, self.refilter)

    def refilter(self):
        self._fjob = None
        if not self.ix:
            return
        sel = self.cat_tv.selection()
        group = mr_ui.GROUPS[int(sel[0])][0] if sel else None
        hero = next((h for n, h in self.heroes if n == self.hero_var.get()), None)
        q = self.q_var.get()
        if self.mine_var.get():
            self.items = sorted(self.edits)
        else:
            self.items = self.ix.find(None if q.strip() else group, hero, q)
        self.title_lbl.configure(text='Mes images' if self.mine_var.get() else
                                 (f'Recherche : {q.strip()}' if q.strip() else (group or 'Images')))
        self.page = 0
        self.show_page()

    def go(self, d):
        n = max(1, -(-len(self.items) // self.PAGE))
        self.page = max(0, min(n - 1, self.page + d))
        self.show_page()

    def page_items(self):
        return self.items[self.page * self.PAGE:(self.page + 1) * self.PAGE]

    # ------------------------------------------------------------ thumbnails
    def _thumb_file(self, path):
        return os.path.join(self.cache, hashlib.sha1(path.encode()).hexdigest()[:20] + '.png')

    def show_page(self):
        n = max(1, -(-len(self.items) // self.PAGE))
        self.page_lbl.configure(text=f'{len(self.items)} image(s) · page {self.page + 1}/{n}')
        self.prev_btn.set_enabled(self.page > 0)
        self.next_btn.set_enabled(self.page < n - 1)
        self.gc.yview_moveto(0)
        self.draw_grid()
        todo = [p for p in self.page_items() if not os.path.exists(self._thumb_file(p)) or p not in self.meta]
        if todo:
            self.gen += 1
            gen = self.gen
            threading.Thread(target=self._make_thumbs, args=(todo, gen), daemon=True).start()

    def _make_thumbs(self, paths, gen):
        try:
            got = self.ex.get(paths)
        except Exception as ex:
            self.app.ui(lambda m=str(ex): self.status(f'Images non lues : {m}', WARN))
            return
        for p in paths:
            if gen != self.gen:
                return
            f = got.get(p)
            if not f:
                self.meta[p] = ['?', 0, 0]
                continue
            try:
                fmt, w, h = mr_ui.info(f)
                im, _ = mr_explore.decode_texture(f, 512)
                im.thumbnail((160, 160))
                im.save(self._thumb_file(p))
                self.meta[p] = [fmt, w, h]
            except Exception:
                self.meta[p] = ['?', 0, 0]
        self.app.ui(lambda: gen == self.gen and self.winfo_exists() and self.draw_grid())

    def _photo(self, file, size, key=None):
        k = (key or file, size)
        if k in self.photos:
            return self.photos[k]
        if not file or not os.path.exists(file):
            return None
        im = Image.open(file).convert('RGBA')
        im.thumbnail((size, size))
        bg = Image.new('RGBA', (size, size), '#101218')
        bg.alpha_composite(im, ((size - im.width) // 2, (size - im.height) // 2))
        self.photos[k] = ph = ImageTk.PhotoImage(bg)
        return ph

    def draw_grid(self):
        c = self.gc
        c.delete('cell')
        s = self.app.scale
        T = int(self.THUMB * s)
        cw, chh = T + int(14 * s), T + int(34 * s)
        W = max(cw, c.winfo_width())
        cols = max(1, W // cw)
        items = self.page_items()
        for i, p in enumerate(items):
            x, y = (i % cols) * cw + 4, (i // cols) * chh + 4
            mine = p in self.edits
            border = OK if mine else (ACCENT if p == self.sel else LINE)
            c.create_rectangle(x, y, x + T + 4, y + T + 4, outline=border, width=2 if (mine or p == self.sel) else 1,
                               fill='#101218', tags=('cell', f'c{i}'))
            src = self.edits[p]['src'] if mine else self._thumb_file(p)
            ph = self._photo(src, T, key=('mine', src, self.edits[p]['mode']) if mine else None)
            if ph:
                c.create_image(x + 2, y + 2, image=ph, anchor='nw', tags=('cell', f'c{i}'))
            else:
                c.create_text(x + T / 2, y + T / 2, text='…', fill=FAINT, font=(FONT, 14), tags=('cell', f'c{i}'))
            name = p.rsplit('/', 1)[-1][:-7]
            c.create_text(x + T / 2 + 2, y + T + 16 * s, text=name[:18] + ('…' if len(name) > 18 else ''),
                          fill=OK if mine else MUTED, font=(FONT, 7), tags=('cell', f'c{i}'))
            c.tag_bind(f'c{i}', '<Button-1>', lambda e, p=p: self.select(p))
            c.tag_bind(f'c{i}', '<Double-1>', lambda e, p=p: (self.select(p), self.replace()))
        rows = -(-len(items) // cols)
        c.configure(scrollregion=(0, 0, W, max(c.winfo_height(), rows * chh + 8)))
        if not items and self.ix:
            c.create_text(W / 2, 60, text='Aucune image ici.', fill=FAINT, font=(FONT, 10), tags='cell')

    # ------------------------------------------------------------ one picture
    def select(self, p):
        self.sel = p
        self.draw_grid()
        self.show_detail()

    def show_detail(self):
        p = self.sel
        s = self.app.scale
        size = int(200 * s)
        e = self.edits.get(p) if p else None
        for b in (self.rep_btn, self.exp_btn):
            b.set_enabled(bool(p))
        self.undo_btn.set_enabled(bool(e))
        if not p:
            self.prev_orig.configure(image=self._blank, text='')
            self.prev_mine.configure(image=self._blank, text='')
            self.info_lbl.configure(text='Choisis une image dans la grille')
            self.sub_lbl.configure(text='Double-clic : mettre ton image directement.')
            return
        fmt, w, h = self.meta.get(p, ['?', 0, 0])
        self.info_lbl.configure(text=p.rsplit('/', 1)[-1][:-7])
        self.sub_lbl.configure(text=f'{w}×{h} · {fmt[3:] if fmt != "?" else "?"} · {mr_ui.group_of(p)}\n{p[len("Marvel/Content/"):]}')
        ph = self._photo(self._thumb_file(p), size)
        self.prev_orig.configure(image=ph or self._blank, text='' if ph else 'original…', fg=FAINT)
        self.prev_orig.image = ph
        if e:
            self.mode_var.set(e['mode'])
            try:
                im = mr_ui.fit(Image.open(e['src']), w or 256, h or 256, e['mode'])
                im.thumbnail((size, size))
                bg = Image.new('RGBA', (size, size), '#101218')
                bg.alpha_composite(im, ((size - im.width) // 2, (size - im.height) // 2))
                ph2 = ImageTk.PhotoImage(bg)
            except Exception:
                ph2 = None
            self.prev_mine.configure(image=ph2 or self._blank, text='' if ph2 else 'image illisible', fg=WARN)
            self.prev_mine.image = ph2
        else:
            self.prev_mine.configure(image=self._blank, text='ton image ici', fg=FAINT)
            self.prev_mine.image = None

    def replace(self):
        p = self.sel
        if not p:
            return
        fmt = self.meta.get(p, ['?'])[0]
        if fmt not in mr_ui.WRITABLE and fmt != '?':
            self.status(f'Cette image est en {fmt[3:]} : pas encore gérée.', WARN)
            return
        f = filedialog.askopenfilename(parent=self, title='Ton image', filetypes=self.IMG_TYPES)
        if not f:
            return
        try:
            Image.open(f).verify()
        except Exception:
            self.status('Ce fichier n\'est pas une image lisible.', WARN)
            return
        self.edits[p] = dict(src=f, mode=self.mode_var.get(), name=os.path.basename(f))
        self.status(f'Image mise : {os.path.basename(f)}. Elle sera mise à la taille de l\'originale.', OK)
        self.draw_grid()
        self.show_detail()
        self.update_count()

    def mode_changed(self):
        e = self.edits.get(self.sel)
        if e:
            e['mode'] = self.mode_var.get()
            self.draw_grid()
            self.show_detail()

    def undo(self):
        if self.sel in self.edits:
            del self.edits[self.sel]
            self.draw_grid()
            self.show_detail()
            self.update_count()
            self.status('Image d\'origine remise.')

    def export(self):
        p = self.sel
        if not p:
            return
        out = filedialog.asksaveasfilename(parent=self, defaultextension='.png', filetypes=[('PNG', '*.png')],
                                           initialfile=p.rsplit('/', 1)[-1][:-7] + '.png')
        if not out:
            return
        self.status('Export…')

        def job():
            try:
                f = self.ex.get([p]).get(p)
                im, _ = mr_explore.decode_texture(f, 8192)
                im.save(out)
                msg, col = f'Enregistré : {out}', OK
            except Exception as ex:
                msg, col = f'Export impossible : {ex}', WARN
            self.app.ui(lambda: self.status(msg, col))
        threading.Thread(target=job, daemon=True).start()

    # ------------------------------------------------------------ packs
    def mods_dir(self):
        return os.path.join(self.app.paks_var.get(), '~mods')

    def _own_packs(self):
        d = self.mods_dir()
        out = []
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else ():
            b, x = os.path.splitext(f)
            if b.startswith('SkinShift_UI_') and x.lower() == '.utoc':
                out.append(b)
        return out

    def fill_packs(self):
        self.packs = self._own_packs()
        self.pack_cb.configure(values=['➕ Nouveau pack'] + [self.app.mod_label(b) for b in self.packs])
        self.pack_cb.current(self.packs.index(self.pack) + 1 if self.pack in self.packs else 0)

    def open_pack(self):
        i = self.pack_cb.current()
        if self.edits and not messagebox.askyesno(APP_NAME, 'Tes images pas encore mises dans un pack seront oubliées. '
                                                  'Continuer ?', parent=self):
            self.fill_packs()
            return
        self.edits.clear()
        if i <= 0:
            self.pack = None
            self.name_var.set('Mon interface')
        else:
            self.pack = self.packs[i - 1]
            self.name_var.set(self.app.mod_label(self.pack))
            self.edits.update(mr_ui.load_project(mr_assets.CACHE, self.pack))
            if not self.edits:
                self.status('Les images de ce pack ne sont pas dans ton cache : il ne peut pas être modifié ici.', WARN)
        self.update_count()
        if self.edits:
            self.mine_var.set(True)
        self.refilter()
        self.show_detail()

    def update_count(self):
        self.count_lbl.configure(text=f'{len(self.edits)} image(s) remplacée(s).' if self.edits
                                 else 'Aucune image remplacée pour l\'instant.')
        self.make_btn.set_enabled(bool(self.edits) and not self.busy)

    def make_pack(self):
        if not self.edits or self.busy:
            return
        name = self.name_var.get().strip() or 'Mon interface'
        base = mr_ui.mod_base(name)
        if mr_manage.game_running():
            messagebox.showwarning(APP_NAME, 'Le jeu est ouvert.\nFerme Marvel Rivals, puis clique de nouveau sur '
                                   '« Créer le pack ».', parent=self)
            return
        if base in self._own_packs() and base != self.pack and not messagebox.askyesno(
                APP_NAME, f'Un pack « {self.app.mod_label(base)} » existe déjà. Le remplacer ?', parent=self):
            return
        self.busy = True
        self.update_count()
        edits = {p: dict(e) for p, e in self.edits.items()}
        self.status(f'Création du pack ({len(edits)} image(s))…')

        def job():
            try:
                got = self.ex.get(list(edits))
                miss = [p for p in edits if p not in got]
                if miss:
                    raise RuntimeError('images introuvables dans le jeu : ' + ', '.join(m.rsplit('/', 1)[-1] for m in miss[:3]))
                files = {p: mr_ui.patch(got[p], Image.open(e['src']), e['mode']) for p, e in edits.items()}
                out = mr_ui.build_mod(self.app.retoc, self.app.paks_var.get(), self.mods_dir(), name, files)
                mr_ui.save_project(mr_assets.CACHE, base, edits)
                res = (out, None)
            except Exception as ex:
                res = (None, str(ex))

            def done():
                self.busy = False
                out, err = res
                if not self.winfo_exists():
                    return
                self.update_count()
                if err:
                    self.status(f'Pack pas créé : {err}', WARN)
                    messagebox.showerror(APP_NAME, f'Le pack n\'a pas pu être créé :\n{err}', parent=self)
                    return
                self.app.settings.setdefault('mod_labels', {})[base] = name
                self.app.save_settings()
                self.pack = base
                self.edits = mr_ui.load_project(mr_assets.CACHE, base) or self.edits
                self.fill_packs()
                others = self._same_pictures(base, set(edits))
                msg = f'Pack « {name} » créé et activé ({len(edits)} image(s)). Lance le jeu pour le voir.'
                if others:
                    msg += '\nCes mods changent aussi certaines de ces images, le jeu n\'en gardera qu\'un : ' + ', '.join(others)
                self.status(msg, OK)
                self.app.write(f'Créateur d\'interface : {os.path.basename(out)}')
                m = self.app.manager
                if m is not None:
                    m.changed = True
                    m.scan(force=True)
            self.app.ui(done)
        threading.Thread(target=job, daemon=True).start()

    def _same_pictures(self, base, paths):
        m = self.app.manager
        if m is None:
            return []
        return [self.app.mod_label(o.base) for o in m.entries.values()
                if o.base != base and o.enabled and paths & set(o.paths)]


class SoundEditor(tk.Toplevel):
    """Make a sound pack: pick a sound bank of the game, listen to its sounds, swap some for your own files
    (cut, volume, fades), and SkinShift builds the pack in ~mods."""

    GAME_NAME = '🎮 Sons du jeu (combat, kills, menus)'
    AUDIO_TYPES = [('Sons', '*.wav *.mp3 *.ogg *.flac *.m4a *.aac *.opus *.wma *.webm *.mp4 *.mkv'), ('Tous', '*.*')]

    def __init__(self, app, manager, hero=None):
        super().__init__(app)
        self.app, self.manager = app, manager
        s = app.scale
        self.title(f'{APP_NAME} — Éditeur de sons')
        self.configure(bg=BG)
        self.geometry(f'{int(1280 * s)}x{int(820 * s)}')
        self.minsize(int(1160 * s), int(660 * s))
        ico = os.path.join(HERE, 'assets', 'logo.ico')
        if os.path.exists(ico):
            try:
                self.iconbitmap(ico)
            except tk.TclError:
                pass
        self.after(10, lambda: App._dark_titlebar(self))
        self.work = os.path.join(mr_assets.CACHE, 'sound_editor')
        self.ga = None                # mr_sound.GameAudio
        self.heroes = []              # [(name, id)]
        self.hero = hero
        self.bank_list = []           # banks of the hero
        self.bank = None              # the bank shown
        self.bk = None                # its mr_sound.Bank
        self.banks = {}               # bank path -> mr_sound.Bank (game)
        self.base = {}                # bank path -> mr_sound.Bank of the pack we start from (instead of the game's)
        self.extra = {}               # its other files (streamed sounds), carried into the new pack
        self.in_base = {}             # bank path -> source ids the starting pack already changes
        self.from_pack = None         # a pack made by someone else we start from
        self.edits = {}               # (bank path, source id) -> dict(audio, src, start, end, gain, fin, fout)
        self.pack = None              # base of the pack being edited, None for a new one
        self.sid = None               # the sound selected
        self.sort = ('n', False)
        self.busy = False
        self._redraw_job = None
        Explorer._style(self)
        self._build()
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.status('Lecture des sons du jeu…')
        threading.Thread(target=self._load_game, daemon=True).start()

    # ------------------------------------------------------------ layout
    def _build(self):
        s = self.app.scale
        top = tk.Frame(self, bg='#12141c')
        top.pack(fill='x')
        tk.Label(top, image=self.app._logo(30), bg='#12141c').pack(side='left', padx=(18, 10), pady=10)
        tk.Label(top, text='ÉDITEUR DE SONS', bg='#12141c', fg=TEXT, font=(FONT_TITLE, 16)).pack(side='left')
        tk.Label(top, text='  remplace des voix et des effets du jeu par tes propres sons',
                 bg='#12141c', fg=MUTED, font=(FONT, 9)).pack(side='left')
        tk.Frame(self, bg=ACCENT, height=2).pack(fill='x')

        body = tk.Frame(self, bg=BG)
        body.pack(fill='both', expand=True, padx=16, pady=14)
        left = tk.Frame(body, bg=PANEL, width=int(330 * s))
        left.pack(side='left', fill='y')
        left.pack_propagate(False)

        def title(parent, text, pad=(14, 6)):
            tk.Label(parent, text=text, bg=PANEL, fg=TEXT, font=(FONT_TITLE, 12)).pack(anchor='w', padx=14, pady=pad)

        title(left, 'MON PACK')
        self.pack_var = tk.StringVar()
        self.pack_cb = ttk.Combobox(left, textvariable=self.pack_var, state='readonly', style='Dark.TCombobox')
        self.pack_cb.pack(fill='x', padx=14)
        self.pack_cb.bind('<<ComboboxSelected>>', lambda e: self.open_pack())
        tk.Label(left, text='Nom du pack', bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(anchor='w', padx=14, pady=(8, 2))
        self.name_var = tk.StringVar(value='Mon pack de sons')
        nb = tk.Frame(left, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        nb.pack(fill='x', padx=14)
        tk.Entry(nb, textvariable=self.name_var, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat',
                 font=(FONT, 10)).pack(fill='x', padx=8, ipady=5)
        self.count_lbl = tk.Label(left, text='', bg=PANEL, fg=MUTED, font=(FONT, 9), anchor='w', justify='left',
                                  wraplength=int(290 * s))
        self.count_lbl.pack(fill='x', padx=14, pady=(8, 6))
        self.make_btn = Button(left, '💾  Créer le pack', self.make_pack, width=int(300 * s), height=40, font_size=10)
        self.make_btn.pack(padx=14)
        tk.Label(left, text='Le pack va dans ~mods et s\'active tout seul. Les autres packs qui changent les mêmes '
                 'sons sont coupés.', bg=PANEL, fg=FAINT, font=(FONT, 8), anchor='w', justify='left',
                 wraplength=int(290 * s)).pack(fill='x', padx=14, pady=(6, 0))

        tk.Frame(left, bg=LINE, height=1).pack(fill='x', padx=14, pady=(14, 0))
        title(left, 'HÉROS')
        self.hero_var = tk.StringVar()
        self.hero_cb = ttk.Combobox(left, textvariable=self.hero_var, state='readonly', style='Dark.TCombobox')
        self.hero_cb.pack(fill='x', padx=14)
        self.hero_cb.bind('<<ComboboxSelected>>', lambda e: self.pick_hero())
        title(left, 'BANQUES DE SONS', pad=(12, 6))
        f, self.bank_tv = Explorer.tree(self, left, ('Banque', 'Modifs'), (230, 60), height=12)
        f.pack(fill='both', expand=True, padx=14, pady=(0, 14))
        self.bank_tv.bind('<<TreeviewSelect>>', lambda e: self.pick_bank())

        right = tk.Frame(body, bg=PANEL)
        right.pack(side='left', fill='both', expand=True, padx=(12, 0))
        hb = tk.Frame(right, bg=PANEL)
        hb.pack(fill='x', padx=16, pady=(14, 6))
        self.title_lbl = tk.Label(hb, text='Choisis un héros puis une banque à gauche', bg=PANEL, fg=TEXT,
                                  font=(FONT_TITLE, 15), anchor='w')
        self.title_lbl.pack(fill='x')
        self.sub_lbl = tk.Label(hb, text='', bg=PANEL, fg=MUTED, font=(FONT, 9), anchor='w')
        self.sub_lbl.pack(fill='x')

        fb = tk.Frame(right, bg=PANEL)
        fb.pack(fill='x', padx=16, pady=(2, 6))
        sb = tk.Frame(fb, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        sb.pack(side='left')
        tk.Label(sb, text='⌕', bg=CARD, fg=MUTED, font=(FONT, 12)).pack(side='left', padx=(8, 4))
        self.q_var = tk.StringVar()
        self.q_var.trace_add('write', lambda *a: self.fill_sounds())
        tk.Entry(sb, textvariable=self.q_var, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat', width=18,
                 font=(FONT, 10)).pack(side='left', ipady=4, padx=(0, 8))
        self.mine_var = tk.BooleanVar(value=False)
        tk.Checkbutton(fb, text='Seulement mes sons', variable=self.mine_var, command=self.fill_sounds, bg=PANEL,
                       fg=MUTED, selectcolor=CARD, activebackground=PANEL, activeforeground=TEXT,
                       font=(FONT, 9)).pack(side='left', padx=12)

        f2, self.tv = Explorer.tree(self, right, ('N°', 'ID Wwise', 'Durée', 'Mon son'), (60, 130, 80, 300), height=12)
        f2.pack(fill='both', expand=True, padx=16)
        for c, k in (('N°', 'n'), ('Durée', 'dur'), ('Mon son', 'mine')):
            self.tv.heading(c, command=lambda k=k: self.sort_by(k))
        self.tv.bind('<<TreeviewSelect>>', lambda e: self.pick_sound())
        self.tv.bind('<Double-1>', lambda e: self.play_original())
        self.tv.tag_configure('mine', foreground=OK)
        self.tv.tag_configure('base', foreground=GOLD)

        ed = tk.Frame(right, bg=PANEL)
        ed.pack(fill='x', padx=16, pady=(10, 14))
        bar = tk.Frame(ed, bg=PANEL)
        bar.pack(fill='x')
        B = lambda t, c, p=False, w=130: Button(bar, t, c, primary=p, width=int(w * s), height=34, font_size=9)
        B('▶  Original', self.play_original, w=110).pack(side='left')
        self.mine_btn = B('▶  Mon son', self.play_mine, w=110)
        self.mine_btn.pack(side='left', padx=6)
        B('■  Stop', self.stop, w=76).pack(side='left')
        B('📂  Remplacer par un fichier…', self.replace, p=True, w=220).pack(side='left', padx=6)
        self.undo_btn = B('↺  Remettre l\'original', self.undo, w=160)
        self.undo_btn.pack(side='left')
        B('💾  WAV', self.export, w=80).pack(side='left', padx=6)

        self.wave = tk.Canvas(ed, height=int(110 * s), bg='#101218', highlightthickness=0, bd=0)
        self.wave.pack(fill='x', pady=(10, 6))
        self.wave.bind('<Configure>', lambda e: self.draw_wave())
        self.wave.bind('<Button-1>', lambda e: self.wave_click(e, 'start'))
        self.wave.bind('<Button-3>', lambda e: self.wave_click(e, 'end'))

        row = tk.Frame(ed, bg=PANEL)
        row.pack(fill='x')
        self.vars = {}

        def field(label, key, width=6):
            tk.Label(row, text=label, bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side='left', padx=(0, 4))
            v = tk.StringVar()
            v.trace_add('write', lambda *a: self.changed(key))
            box = tk.Frame(row, bg=CARD, highlightthickness=1, highlightbackground=LINE)
            box.pack(side='left', padx=(0, 14))
            e = tk.Entry(box, textvariable=v, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat', width=width,
                         font=(FONT, 10), justify='center')
            e.pack(ipady=3)
            self.vars[key] = (v, e)
        field('Début (s)', 'start')
        field('Fin (s)', 'end')
        field('Fondu début (s)', 'fin', 5)
        field('Fondu fin (s)', 'fout', 5)
        tk.Label(row, text='Volume', bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side='left', padx=(0, 4))
        self.gain = tk.Scale(row, from_=10, to=300, orient='horizontal', length=int(200 * s), showvalue=True,
                             resolution=5, bg=PANEL, fg=TEXT, troughcolor=CARD, highlightthickness=0, bd=0,
                             activebackground=ACCENT, sliderrelief='flat', font=(FONT, 8),
                             command=lambda v: self.changed('gain'))
        self.gain.pack(side='left')
        tk.Label(row, text='%', bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side='left')
        self.status_lbl = tk.Label(ed, text='', bg=PANEL, fg=MUTED, font=(FONT, 9), anchor='w', justify='left')
        self.status_lbl.pack(fill='x', pady=(8, 0))
        self._loading = False
        self.show_edit()

    def status(self, text, color=MUTED):
        if self.winfo_exists():
            self.status_lbl.configure(text=text, fg=color)

    def close(self):
        self.stop()
        if self.ga:
            self.ga.close()
        self.destroy()

    # ------------------------------------------------------------ game, heroes, banks
    def _load_game(self):
        try:
            ga = mr_sound.GameAudio(self.app.paks_var.get(), self.app.oodle_dll())
            err = None
        except Exception as ex:
            ga, err = None, str(ex)

        def done():
            if not self.winfo_exists():
                return
            if err:
                self.status(f'Impossible de lire les sons du jeu : {err}', WARN)
                return
            self.ga = ga
            ids = sorted({b['skin'][:4] for b in ga.banks()})
            self.heroes = [(self.GAME_NAME, mr_sound.GAME)] + sorted(((self.app.hero_name(h), h) for h in ids),
                                                                  key=lambda t: t[0].lower())
            self.hero_cb.configure(values=[n for n, _ in self.heroes])
            self.fill_packs()
            pick = self.hero if (self.hero in ids or self.hero == mr_sound.GAME) else (self.heroes[1][1] if ids else None)
            if pick:
                self.hero_var.set(self.hero_title(pick))
                self.pick_hero()
            self.status('Double-clique sur un son pour l\'écouter, puis « Remplacer par un fichier… » pour mettre le tien.')
        self.app.ui(done)

    def hero_title(self, h):
        return self.GAME_NAME if h == mr_sound.GAME else self.app.hero_name(h)

    def pick_hero(self):
        name = self.hero_var.get()
        self.hero = next((h for n, h in self.heroes if n == name), None)
        self.bank_list = self.ga.banks(self.hero) if (self.ga and self.hero) else []
        self.fill_banks()
        if self.bank_list:
            first = next((i for i, b in enumerate(self.bank_list) if b['kind'] == 'vo' and b['lang'] == 'English(US)'), 0)
            self.bank_tv.selection_set(str(first))
            self.bank_tv.see(str(first))

    def fill_banks(self):
        tv = self.bank_tv
        keep = tv.selection()
        tv.delete(*tv.get_children())
        for i, b in enumerate(self.bank_list):
            n = sum(1 for (p, _) in self.edits if p == b['path'])
            tv.insert('', 'end', iid=str(i), values=(mr_sound.bank_label(b, self.app.skin_label),
                                                     n or ('pack' if b['path'] in self.base else '')),
                      tags=('mine',) if n else ('base',) if b['path'] in self.base else ())
        tv.tag_configure('mine', foreground=OK)
        tv.tag_configure('base', foreground=GOLD)
        if keep and tv.exists(keep[0]):
            tv.selection_set(keep[0])

    def game_bank(self, path):
        if path not in self.banks:
            self.banks[path] = mr_sound.Bank(self.ga.read(path))
        return self.banks[path]

    def start_bank(self, path):
        return self.base.get(path) or self.game_bank(path)

    def pick_bank(self):
        sel = self.bank_tv.selection()
        if not sel:
            return
        b = self.bank_list[int(sel[0])]
        if self.bank is b:
            return
        self.stop()
        self.bank, self.bk, self.sid = b, None, None
        who = 'Sons du jeu' if self.hero == mr_sound.GAME else self.app.hero_name(self.hero)
        self.title_lbl.configure(text=f'{who} — {mr_sound.bank_label(b, self.app.skin_label)}')
        self.sub_lbl.configure(text='Lecture de la banque…')
        self.tv.delete(*self.tv.get_children())
        self.show_edit()

        def job():
            try:
                bk, err = self.start_bank(b['path']), None
            except Exception as ex:
                bk, err = None, str(ex)

            def done():
                if not self.winfo_exists() or self.bank is not b:
                    return
                if err:
                    self.sub_lbl.configure(text=f'Lecture impossible : {err}')
                    return
                self.bk = bk
                self.fill_sounds()
            self.app.ui(done)
        threading.Thread(target=job, daemon=True).start()

    # ------------------------------------------------------------ sounds of a bank
    def _orig_wem(self, sid):
        w = self.bk.wem(sid)
        if self.bk.stream.get(sid):
            mine = next((d for p, d in self.extra.items() if p.lower().endswith(f'/{sid}.wem')), None)
            w = mine or self.ga.full_media(sid, self.bank['lang']) or w
        return w

    def fill_sounds(self):
        if not self.bk:
            return
        tv, bp = self.tv, self.bank['path']
        tv.delete(*tv.get_children())
        q = self.q_var.get().strip()
        rows = []
        for n, sid in enumerate(self.bk.sounds(), 1):
            e = self.edits.get((bp, sid))
            if self.mine_var.get() and not e and sid not in self.in_base.get(bp, ()):
                continue
            if q and q not in str(sid) and q != str(n):
                continue
            rows.append((n, sid, mr_sound.wem_seconds(self.bk.wem(sid)), e))
        k, rev = self.sort
        key = {'n': lambda r: r[0], 'dur': lambda r: r[2], 'mine': lambda r: (r[3] is None, r[0])}[k]
        rows.sort(key=key, reverse=rev)
        for n, sid, dur, e in rows:
            tv.insert('', 'end', iid=str(sid), values=(n, sid, f'{dur:.1f} s' if dur else '—', self._mine_text(e, sid)),
                      tags=('mine',) if e else ('base',) if sid in self.in_base.get(bp, ()) else ())
        total = len(self.bk.sounds())
        mine = sum(1 for (p, _) in self.edits if p == bp)
        self.sub_lbl.configure(text=f'{total} sons · {mine} remplacé(s) · double-clique pour écouter · '
                                    f'clic sur « N° » ou « Durée » pour trier')
        if self.sid is not None and tv.exists(str(self.sid)):
            tv.selection_set(str(self.sid))
            tv.see(str(self.sid))
        self.update_count()

    def _mine_text(self, e, sid=None):
        if not e:
            return 'déjà changé dans le pack de départ' if sid in self.in_base.get(self.bank['path'], ()) else ''
        return f'{e["src"]} · {self.kept(e):.1f} s'

    @staticmethod
    def kept(e):
        full = e['audio'].seconds
        return max(0.0, min(full, e['end'] or full) - min(full, e['start']))

    def sort_by(self, k):
        self.sort = (k, not self.sort[1] if self.sort[0] == k else k != 'n')
        self.fill_sounds()

    def pick_sound(self):
        sel = self.tv.selection()
        if not sel:
            return
        self.sid = int(sel[0])
        self.show_edit()

    def cur(self):
        return self.edits.get((self.bank['path'], self.sid)) if (self.bank and self.sid is not None) else None

    def show_edit(self):
        e = self.cur()
        self._loading = True
        for k, (v, w) in self.vars.items():
            val = e[k] if e else 0
            v.set('' if not val else f'{val:g}')
            w.configure(state='normal' if e else 'disabled', disabledbackground=CARD)
        self.gain.set(e['gain'] if e else 100)
        self.gain.configure(state='normal' if e else 'disabled')
        self._loading = False
        self.mine_btn.set_enabled(bool(e))
        self.undo_btn.set_enabled(bool(e))
        self.draw_wave()

    # ------------------------------------------------------------ editing
    def changed(self, key):
        e = self.cur()
        if self._loading or not e:
            return
        if key == 'gain':
            e['gain'] = int(float(self.gain.get()))
        else:
            txt = self.vars[key][0].get().strip().replace(',', '.')
            try:
                e[key] = max(0.0, float(txt)) if txt else 0.0
            except ValueError:
                return
        if self._redraw_job:
            self.after_cancel(self._redraw_job)
        self._redraw_job = self.after(250, self._after_change)

    def _after_change(self):
        self._redraw_job = None
        self.draw_wave()
        e = self.cur()
        if e and self.tv.exists(str(self.sid)):
            vals = list(self.tv.item(str(self.sid), 'values'))
            vals[3] = self._mine_text(e)
            self.tv.item(str(self.sid), values=vals)

    @staticmethod
    def render(e):
        a = e['audio'].cut(e['start'], e['end'])
        return a.gain(e['gain'] / 100).fade(e['fin'], e['fout'])

    def replace(self):
        if not self.bk or self.sid is None:
            self.status('Choisis d\'abord le son du jeu à remplacer dans la liste.', WARN)
            return
        p = filedialog.askopenfilename(parent=self, title='Ton son', filetypes=self.AUDIO_TYPES)
        if not p:
            return
        key = (self.bank['path'], self.sid)
        self.status(f'Lecture de {os.path.basename(p)}…')

        def job():
            try:
                res = (mr_sound.load_audio(p, self.work), None)
            except Exception as ex:
                res = (None, str(ex))

            def done():
                if not self.winfo_exists():
                    return
                a, err = res
                if err:
                    self.status(err, WARN)
                    return
                if a.seconds < 0.05:
                    self.status('Ce fichier ne contient presque pas de son.', WARN)
                    return
                self.edits[key] = dict(audio=a, src=os.path.basename(p), start=0.0, end=0.0, gain=100, fin=0.0, fout=0.0)
                orig = mr_sound.wem_seconds(self.bk.wem(key[1])) if self.bk else 0
                self.status(f'Son remplacé : {os.path.basename(p)} ({a.seconds:.1f} s, original {orig:.1f} s). '
                            'Clique « ▶ Mon son » pour écouter. Pour couper : clic gauche sur l\'onde pour le début, '
                            'clic droit pour la fin.', OK)
                self.fill_banks()
                self.fill_sounds()
                self.show_edit()
            self.app.ui(done)
        threading.Thread(target=job, daemon=True).start()

    def undo(self):
        e = self.cur()
        if not e:
            return
        self.stop()
        del self.edits[(self.bank['path'], self.sid)]
        self.fill_banks()
        self.fill_sounds()
        self.show_edit()
        self.status('Le son d\'origine est remis.')

    def wave_click(self, ev, which):
        e = self.cur()
        if not e:
            return
        W = max(1, self.wave.winfo_width())
        t = round(max(0.0, min(1.0, ev.x / W)) * e['audio'].seconds, 2)
        if which == 'end' and t <= e['start']:
            return
        if which == 'start' and e['end'] and t >= e['end']:
            return
        self.vars[which][0].set(f'{t:g}')

    def draw_wave(self):
        c = self.wave
        c.delete('all')
        W, H = max(10, c.winfo_width()), max(10, c.winfo_height())
        e = self.cur()
        if not e:
            msg = ('Choisis un son dans la liste, écoute-le, puis « Remplacer par un fichier… ».' if self.bk
                   else 'Choisis une banque de sons à gauche.')
            c.create_text(W / 2, H / 2, text=msg, fill=FAINT, font=(FONT, 10))
            return
        if e.get('_pk', (0,))[0] != W:
            e['_pk'] = (W, e['audio'].peaks(W // 2), e['audio'].peak_level())
        g = e['gain'] / 100
        peaks = [(max(-32768, lo * g), min(32767, hi * g)) for lo, hi in e['_pk'][1]]
        mid = H / 2
        dur = e['audio'].seconds or 1
        x0 = e['start'] / dur * W
        x1 = (e['end'] / dur * W) if e['end'] else W
        for i, (lo, hi) in enumerate(peaks):
            x = i * 2
            inside = x0 <= x <= x1
            col = ACCENT if inside else '#3a3f4f'
            if inside and (hi >= 32700 or lo <= -32700):
                col = WARN
            c.create_line(x, mid - hi / 32768 * (mid - 6), x, mid - lo / 32768 * (mid - 6) + 1, fill=col)
        c.create_line(x0, 0, x0, H, fill=TEXT)
        c.create_line(x1 - 1, 0, x1 - 1, H, fill=TEXT)
        clip = ' · trop fort : ça sature (en orange)' if e['_pk'][2] * g >= 0.995 else ''
        c.create_text(8, 8, anchor='nw', text=f'{e["src"]} · gardé {self.kept(e):.2f} s sur {dur:.2f} s{clip}',
                      fill=TEXT, font=(FONT, 8))
        c.create_text(W - 8, H - 6, anchor='se', text='clic gauche = début · clic droit = fin', fill=FAINT, font=(FONT, 8))

    # ------------------------------------------------------------ playback
    def _play(self, path):
        import winsound
        self.stop()
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)

    def stop(self):
        try:
            import winsound
            winsound.PlaySound(None, 0)
        except Exception:
            pass

    def _orig_wav(self, sid):
        d = os.path.join(self.work, os.path.splitext(os.path.basename(self.bank['path']))[0] + '_' + (self.bank['lang'] or 'x'))
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, f'{sid}.wav')
        if not os.path.exists(p):
            mr_explore.wem_to_wav(self._orig_wem(sid), p)
        return p

    def play_original(self):
        if not self.bk or self.sid is None:
            return
        try:
            p = self._orig_wav(self.sid)
        except Exception as ex:
            self.status(f'Lecture impossible : {ex}', WARN)
            return
        self.status(f'▶ Son d\'origine {self.sid} ({mr_explore.wav_duration(p):.1f} s)')
        self._play(p)

    def play_mine(self):
        e = self.cur()
        if not e:
            return
        os.makedirs(self.work, exist_ok=True)
        self.stop()
        p = self.render(e).wav(os.path.join(self.work, 'mine.wav'))
        self.status(f'▶ Ton son ({mr_explore.wav_duration(p):.1f} s)')
        self._play(p)

    def export(self):
        if not self.bk or self.sid is None:
            return
        e = self.cur()
        try:
            src = None if e else self._orig_wav(self.sid)
        except Exception as ex:
            messagebox.showerror(APP_NAME, str(ex), parent=self)
            return
        p = filedialog.asksaveasfilename(parent=self, defaultextension='.wav', filetypes=[('WAV', '*.wav')],
                                         initialfile=f'{self.sid}{"_mien" if e else ""}.wav')
        if not p:
            return
        if e:
            self.render(e).wav(p)
        else:
            shutil.copyfile(src, p)

    # ------------------------------------------------------------ packs
    def _own_packs(self):
        """[(kind, base, file)]: packs made here first ('own'), then the other installed sound packs ('other')."""
        own, other = [], []
        mods = self.manager.mods_dir()
        for f in sorted(os.listdir(mods)) if os.path.isdir(mods) else ():
            b, x = os.path.splitext(f)
            if b.startswith('SkinShift_Son_') and x.lower() in ('.pak',) + mr_manage.OFF_EXTS:
                own.append(('own', b, os.path.join(mods, f)))
        for e in sorted(self.manager.entries.values(), key=lambda e: self.app.mod_label(e.base).lower()):
            if (e.audio and e.complete and e.legacy and not e.mesh_skins and not e.base.startswith('SkinShift_Son_')
                    and (e.files.get('.pak') or next((e.files[x] for x in mr_manage.OFF_EXTS if x in e.files), None))):
                other.append(('other', e.base, e.files.get('.pak') or next(e.files[x] for x in mr_manage.OFF_EXTS if x in e.files)))
        return own + other

    def _pack_title(self, kind, base):
        return self.app.mod_label(base) if kind == 'own' else f'Partir de : {self.app.mod_label(base)}'

    def fill_packs(self):
        self.packs = self._own_packs()
        names = ['➕ Nouveau pack (sons du jeu)'] + [self._pack_title(k, b) for k, b, _ in self.packs]
        self.pack_cb.configure(values=names)
        cur = next((i + 1 for i, (k, b, _) in enumerate(self.packs) if b in (self.pack, self.from_pack)), 0)
        self.pack_cb.current(cur)

    def _reset_pack(self):
        self.edits.clear()
        self.base.clear()
        self.extra.clear()
        self.in_base.clear()
        self.pack = self.from_pack = None
        self.bank = self.bk = None

    def open_pack(self):
        i = self.pack_cb.current()
        if self.edits and not messagebox.askyesno(APP_NAME, 'Tes changements pas encore mis dans un pack seront oubliés. '
                                                  'Continuer ?', parent=self):
            self.fill_packs()
            return
        self.stop()
        self._reset_pack()
        if i <= 0:
            self.name_var.set('Mon pack de sons')
            self.after_pack()
            return
        kind, base, path = self.packs[i - 1]
        if kind == 'own':
            self.pack = base
            self.name_var.set(self.app.mod_label(base))
        else:
            self.from_pack = base
            self.name_var.set(self.app.mod_label(base) + ' perso')
        self.status('Lecture du pack…')

        def job():
            banks, extra, changed, err = {}, {}, {}, None
            try:
                pk = mr_pak.Pak(path, self.app.oodle_dll())
                try:
                    for e in pk.entries:
                        lo = e.lower()
                        if lo.endswith('.bnk') and lo in self.ga.where:
                            real = self.ga.where[lo][1]
                            banks[real] = mine = mr_sound.Bank(pk.read(e))
                            game = self.game_bank(real)
                            changed[real] = {sid for sid in mine.sounds() if mine.wem(sid) != game.wem(sid)}
                        elif lo.endswith('.wem') or lo.endswith('.bnk'):
                            extra[e] = pk.read(e)
                finally:
                    pk.close()
            except Exception as ex:
                err = str(ex)

            def done():
                if not self.winfo_exists():
                    return
                if err:
                    self.status(f'Pack illisible : {err}', WARN)
                    return
                self.base.update(banks)
                self.extra.update(extra)
                self.in_base.update(changed)
                self.after_pack()
                n = sum(len(v) for v in changed.values())
                self.status(f'Pack ouvert : {n} son(s) déjà changé(s) (en jaune dans la liste). Remplace ceux que tu veux, '
                            'le reste du pack est gardé tel quel.', OK)
            self.app.ui(done)
        threading.Thread(target=job, daemon=True).start()

    def after_pack(self):
        self.fill_banks()
        first = next(iter(self.base), None)
        sel = next((i for i, b in enumerate(self.bank_list) if b['path'] == first), None) if first else None
        if first and sel is None:                  # the pack is for another hero: show that hero
            b = next((x for x in self.ga.banks() + self.ga.banks(mr_sound.GAME) if x['path'] == first), None)
            if b:
                self.hero_var.set(self.hero_title(b['skin'][:4] or mr_sound.GAME))
                self.pick_hero()
                sel = next((i for i, x in enumerate(self.bank_list) if x['path'] == first), None)
        if sel is None and self.bank_list:
            sel = next((i for i, b in enumerate(self.bank_list) if b['kind'] == 'vo' and b['lang'] == 'English(US)'), 0)
        if sel is not None:
            self.bank_tv.selection_remove(*self.bank_tv.selection())
            self.bank_tv.selection_set(str(sel))
            self.bank_tv.see(str(sel))
        self.show_edit()
        self.update_count()

    def update_count(self):
        nb = len({p for p, _ in self.edits})
        t = (f'{len(self.edits)} son(s) remplacé(s) dans {nb} banque(s).' if self.edits
             else 'Aucun son remplacé pour l\'instant.')
        if self.base:
            n = sum(len(v) for v in self.in_base.values())
            t += f'\nPack de départ : {self.app.mod_label(self.pack or self.from_pack)} ({n} son(s) déjà changé(s), gardés).'
        self.count_lbl.configure(text=t)
        self.make_btn.set_enabled(bool(self.edits) and not self.busy)

    def make_pack(self):
        if not self.edits or self.busy:
            return
        name = self.name_var.get().strip() or 'Mon pack de sons'
        base = mr_sound.mod_base(name)
        if mr_manage.game_running():
            messagebox.showwarning(APP_NAME, 'Le jeu est ouvert.\nFerme Marvel Rivals, puis clique de nouveau sur '
                                   '« Créer le pack ».', parent=self)
            return
        if base in {b for k, b, _ in self._own_packs() if k == 'own'} and base != self.pack and not messagebox.askyesno(
                APP_NAME, f'Un pack « {self.app.mod_label(base)} » existe déjà. Le remplacer ?', parent=self):
            return
        self.stop()
        self.busy = True
        self.update_count()
        self.status('Création du pack…')
        edits, start, extra = dict(self.edits), dict(self.base), dict(self.extra)
        mods = self.manager.mods_dir()

        def job():
            try:
                by_bank = {}
                for (path, sid), e in edits.items():
                    by_bank.setdefault(path, {})[sid] = self.render(e).wem()
                files = dict(extra)
                files.update({p: b.data for p, b in start.items()})          # the starting pack's banks, as they are
                files.update({p: self.start_bank(p).rebuild(r) for p, r in by_bank.items()})
                out = mr_sound.build_mod(mods, name, files)
                for x in mr_manage.OFF_EXTS:          # an older, switched-off copy of the same pack
                    old = os.path.join(mods, base + x)
                    if os.path.exists(old):
                        os.remove(old)
                res = (out, [p for p in files if p.lower().endswith('.bnk')], None)
            except Exception as ex:
                res = (None, None, str(ex))

            def done():
                self.busy = False
                out, paths, err = res
                if not self.winfo_exists():
                    return
                self.update_count()
                if err:
                    self.status(f'Pack pas créé : {err}', WARN)
                    messagebox.showerror(APP_NAME, f'Le pack n\'a pas pu être créé :\n{err}', parent=self)
                    return
                self.app.settings.setdefault('mod_labels', {})[base] = name
                self.app.save_settings()
                off, both = self._switch_off_rivals(base, paths)
                self.pack = base
                self.fill_packs()
                self.manager.changed = True
                self.manager.scan(force=True)
                msg = f'Pack « {name} » créé et activé ({len(edits)} son(s) remplacé(s)). Lance le jeu pour l\'entendre.'
                if off:
                    msg += '\nCoupé(s) car ils changent les mêmes sons : ' + ', '.join(off)
                if both:
                    msg += '\nCes tenues changent aussi ces sons, le jeu n\'en gardera qu\'un : ' + ', '.join(both)
                self.status(msg, OK)
                self.app.write(f'Éditeur de sons : {os.path.basename(out)}')
            self.app.ui(done)
        threading.Thread(target=job, daemon=True).start()

    def _switch_off_rivals(self, base, paths):
        """Switch off the other sound packs on the same banks; outfits that also change them are only named."""
        mine = {(a['bank'].lower(), a['lang']) for a in mr_manage.audio_parts(paths)}
        off, both = [], []
        for o in list(self.manager.entries.values()):
            if o.base == base or not o.enabled or not o.audio:
                continue
            if mine & {(a['bank'].lower(), a['lang']) for a in o.audio}:
                if o.mesh_skins:
                    both.append(self.app.mod_label(o.base))
                    continue
                try:
                    mr_manage.set_enabled(o, False)
                    off.append(self.app.mod_label(o.base))
                except (mr_manage.ModLocked, core.RetargetError, OSError):
                    pass
        return off, both

class Explorer(tk.Toplevel):
    """Look inside any mod in ~mods: 3D models, textures, UI images, sounds, materials and data files."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        s = app.scale
        self.title(f'{APP_NAME} — Explorateur de mods')
        self.configure(bg=BG)
        self.geometry(f'{int(1180 * s)}x{int(780 * s)}')
        self.minsize(int(900 * s), int(600 * s))
        ico = os.path.join(HERE, 'assets', 'logo.ico')
        if os.path.exists(ico):
            try:
                self.iconbitmap(ico)
            except tk.TclError:
                pass
        self.after(10, lambda: App._dark_titlebar(self))
        self.contents = {}          # base -> mr_explore.Contents
        self.loading = set()
        self.base = None
        self.kind = None
        self.rows = {}
        self.photos = []            # keep PhotoImages alive
        self.mesh = None            # (pts, tris)
        self.view = dict(yaw=1.5708, pitch=0.12, zoom=1.0)
        self.render_busy = False
        self.render_again = False
        self.gen = 0                # bumps when the tab changes: stale background work is ignored
        self._style()
        self._build()
        self.fill_mods()
        self.protocol('WM_DELETE_WINDOW', self.close)

    # ------------------------------------------------------------ layout
    def _style(self):
        st = ttk.Style(self)
        st.configure('Dark.Treeview', background=CARD, fieldbackground=CARD, foreground=TEXT, bordercolor=PANEL,
                     rowheight=int(24 * self.app.scale), font=(FONT, 9))
        st.map('Dark.Treeview', background=[('selected', ACCENT_DIM)], foreground=[('selected', TEXT)])
        st.configure('Dark.Treeview.Heading', background=PANEL, foreground=MUTED, bordercolor=PANEL,
                     relief='flat', font=(FONT, 8, 'bold'))
        st.map('Dark.Treeview.Heading', background=[('active', CARD_HOVER)])

    def _build(self):
        s = self.app.scale
        top = tk.Frame(self, bg='#12141c')
        top.pack(fill='x')
        tk.Label(top, image=self.app._logo(30), bg='#12141c').pack(side='left', padx=(18, 10), pady=10)
        tk.Label(top, text='EXPLORATEUR', bg='#12141c', fg=TEXT, font=(FONT_TITLE, 16)).pack(side='left')
        tk.Label(top, text='  voir ce que contient un mod : modèles 3D, textures, interface, sons, fichiers',
                 bg='#12141c', fg=MUTED, font=(FONT, 9)).pack(side='left')
        tk.Frame(self, bg=ACCENT, height=2).pack(fill='x')

        body = tk.Frame(self, bg=BG)
        body.pack(fill='both', expand=True, padx=16, pady=14)
        left = tk.Frame(body, bg=PANEL, width=int(300 * s))
        left.pack(side='left', fill='y')
        left.pack_propagate(False)
        tk.Label(left, text='MODS INSTALLÉS', bg=PANEL, fg=TEXT, font=(FONT_TITLE, 12)).pack(anchor='w', padx=14, pady=(14, 8))
        self.q_var = tk.StringVar()
        self.q_var.trace_add('write', lambda *a: self.fill_mods())
        sb = tk.Frame(left, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        sb.pack(fill='x', padx=14, pady=(0, 8))
        tk.Label(sb, text='⌕', bg=CARD, fg=MUTED, font=(FONT, 12)).pack(side='left', padx=(8, 4))
        tk.Entry(sb, textvariable=self.q_var, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat',
                 font=(FONT, 10)).pack(side='left', fill='x', expand=True, ipady=5)
        self.mod_list = Scrollable(left)
        self.mod_list.pack(fill='both', expand=True, padx=(14, 2), pady=(0, 12))

        right = tk.Frame(body, bg=PANEL)
        right.pack(side='left', fill='both', expand=True, padx=(12, 0))
        hb = tk.Frame(right, bg=PANEL)
        hb.pack(fill='x', padx=16, pady=(14, 6))
        self.title_lbl = tk.Label(hb, text='Choisis un mod à gauche', bg=PANEL, fg=TEXT, font=(FONT_TITLE, 15), anchor='w')
        self.title_lbl.pack(fill='x')
        self.sub_lbl = tk.Label(hb, text='', bg=PANEL, fg=MUTED, font=(FONT, 9), anchor='w')
        self.sub_lbl.pack(fill='x')
        self.tabs = tk.Frame(right, bg=PANEL)
        self.tabs.pack(fill='x', padx=16, pady=(4, 8))
        self.page = tk.Frame(right, bg=PANEL)
        self.page.pack(fill='both', expand=True, padx=16, pady=(0, 14))

    def close(self):
        self.stop_sound()
        for c in self.contents.values():
            c.close()
        self.destroy()

    # ------------------------------------------------------------ mods list
    def fill_mods(self):
        lst = self.mod_list
        lst.clear()
        self.rows.clear()
        mods = mr_explore.list_mods(os.path.join(self.app.paks_var.get(), '~mods'))
        self.all_mods = mods
        q = self.q_var.get().strip().lower()
        for base in sorted(mods, key=lambda b: pretty_mod_name(b).lower()):
            if q and q not in base.lower() and q not in self.app.mod_label(base).lower():
                continue
            info = self.app.mods.get(base)
            card = Card(lst.inner, on_click=lambda c, b=base: self.open_mod(b))
            card.pack(fill='x', pady=3, padx=(0, 6))
            if info:
                pic = self.app.img.get(self.app.assets.hero_pic(info.hero), 38, 10, self.app.hero_name(info.hero))
                sub = f'{self.app.hero_name(info.hero)} · skin'
            else:
                fs = mods[base]
                big = 'utoc' not in fs
                pic = self.app.img.get(None, 38, 10, ''.join(w[0] for w in self.app.mod_label(base).split()[:2]) or '?')
                sub = 'ancien format .pak' if big else 'mod'
            tk.Label(card, image=pic, bg=CARD).pack(side='left', padx=8, pady=6)
            t = tk.Frame(card, bg=CARD)
            t.pack(side='left', fill='x', expand=True)
            tk.Label(t, text=self.app.mod_label(base), bg=CARD, fg=TEXT, font=(FONT_D, 10, 'bold'), anchor='w').pack(fill='x')
            size = sum(os.path.getsize(f) for f in mods[base].values()) / 1e6
            tk.Label(t, text=f'{sub} · {size:.1f} Mo', bg=CARD, fg=MUTED, font=(FONT, 8), anchor='w').pack(fill='x')
            card.finish()
            self.rows[base] = card
            if base == self.base:
                card.set_selected(True)

    def open_mod(self, base):
        if base not in getattr(self, 'all_mods', {}):
            self.fill_mods()
        if base not in self.all_mods:
            return
        self.base = base
        for b, c in self.rows.items():
            c.set_selected(b == base)
        self.title_lbl.configure(text=self.app.mod_label(base))
        self.gen += 1
        self.clear_page()
        for w in self.tabs.winfo_children():
            w.destroy()
        if base in self.contents:
            self.show_contents()
            return
        self.sub_lbl.configure(text='Lecture du mod… (quelques secondes)')
        tk.Label(self.page, text='⏳  Extraction du contenu…', bg=PANEL, fg=MUTED, font=(FONT, 11)).pack(pady=60)
        if base in self.loading:
            return
        self.loading.add(base)
        files = self.all_mods[base]
        paks, oodle, retoc = self.app.paks_var.get(), self.app.oodle_dll(), self.app.retoc

        def job():
            try:
                c = mr_explore.Contents(retoc, paks, files, oodle, log=self.app.write).load()
                err = None
            except Exception as e:
                c, err = None, str(e)

            def done():
                self.loading.discard(base)
                if not self.winfo_exists():
                    return
                if c:
                    self.contents[base] = c
                if self.base == base:
                    if err:
                        self.clear_page()
                        self.sub_lbl.configure(text='Erreur : ' + err[:200])
                    else:
                        self.show_contents()
            self.app.ui(done)
        threading.Thread(target=job, daemon=True).start()

    # ------------------------------------------------------------ tabs
    def show_contents(self):
        c = self.contents[self.base]
        counts = {k: len(c.by_kind(k)) for k, _ in mr_explore.KINDS}
        total = sum(counts.values())
        size = sum(i.size for i in c.items) / 1e6
        self.sub_lbl.configure(text=f'{total} fichier(s) · {size:.1f} Mo une fois extraits')
        for w in self.tabs.winfo_children():
            w.destroy()
        self.tab_btns = {}
        first = None
        for k, label in mr_explore.KINDS + [('all', 'Tous les fichiers')]:
            n = total if k == 'all' else counts[k]
            if not n:
                continue
            first = first or k
            b = tk.Label(self.tabs, text=f'{label}  {n}', bg=CARD, fg=MUTED, font=(FONT_D, 9, 'bold'),
                         padx=12, pady=6, cursor='hand2')
            b.pack(side='left', padx=(0, 6))
            b.bind('<Button-1>', lambda e, k=k: self.show_kind(k))
            self.tab_btns[k] = b
        if not first:
            self.clear_page()
            tk.Label(self.page, text='Rien de lisible dans ce mod.', bg=PANEL, fg=MUTED, font=(FONT, 11)).pack(pady=60)
            return
        self.show_kind(self.kind if self.kind in self.tab_btns else first)

    def show_kind(self, kind):
        self.kind = kind
        self.gen += 1
        for k, b in self.tab_btns.items():
            b.configure(bg=ACCENT if k == kind else CARD, fg='white' if k == kind else MUTED)
        self.clear_page()
        c = self.contents[self.base]
        items = c.items if kind == 'all' else c.by_kind(kind)
        if kind == 'mesh':
            self.page_mesh(items)
        elif kind in ('texture', 'ui'):
            self.page_textures(items)
        elif kind == 'audio':
            self.page_audio(items)
        else:
            self.page_files(items)

    def clear_page(self):
        self.stop_sound()
        for w in self.page.winfo_children():
            w.destroy()
        self.photos = []

    def tree(self, parent, cols, widths, height=10):
        f = tk.Frame(parent, bg=PANEL)
        tv = ttk.Treeview(f, columns=cols, show='headings', style='Dark.Treeview', height=height, selectmode='browse')
        for c, w in zip(cols, widths):
            tv.heading(c, text=c)
            tv.column(c, width=int(w * self.app.scale), stretch=(w == widths[0]), anchor='w')
        sb = ttk.Scrollbar(f, orient='vertical', command=tv.yview, style='Dark.Vertical.TScrollbar')
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')
        return f, tv

    # ------------------------------------------------------------ 3D
    def page_mesh(self, items):
        s = self.app.scale
        side = tk.Frame(self.page, bg=PANEL, width=int(240 * s))
        side.pack(side='left', fill='y')
        side.pack_propagate(False)
        f, tv = self.tree(side, ('Modèle',), (220,))
        f.pack(fill='both', expand=True)
        for i, it in enumerate(items):
            tv.insert('', 'end', iid=str(i), values=(it.name[:-7] if it.name.endswith('.uasset') else it.name,))
        ctr = tk.Frame(side, bg=PANEL)
        ctr.pack(fill='x', pady=(10, 0))
        for txt, fn in (('⟲', lambda: self.turn(-0.5236)), ('⟳', lambda: self.turn(0.5236)),
                        ('▲', lambda: self.tilt(-0.2)), ('▼', lambda: self.tilt(0.2)),
                        ('＋', lambda: self.zoom(1.25)), ('－', lambda: self.zoom(0.8))):
            Button(ctr, txt, fn, primary=False, width=int(36 * s), height=int(32 * s), font_size=11).pack(side='left', padx=2)
        Button(side, 'Vue de face', self.reset_view, primary=False, height=int(32 * s), font_size=9).pack(fill='x', pady=(8, 0))
        self.tex_btn = Button(side, '🎨  Textures : oui', self.toggle_textures, primary=False, height=int(32 * s), font_size=9)
        self.tex_btn.pack(fill='x', pady=(6, 0))
        Button(side, '💾  Enregistrer l\'image', self.save_render, primary=False, height=int(32 * s), font_size=9).pack(fill='x', pady=(6, 0))
        tk.Label(side, text='Astuce : fais glisser le modèle\navec la souris pour le tourner.', bg=PANEL, fg=FAINT,
                 font=(FONT, 8), justify='left').pack(anchor='w', pady=(10, 0))
        view = tk.Frame(self.page, bg='#14161d')
        view.pack(side='left', fill='both', expand=True, padx=(12, 0))
        self.mesh_info = tk.Label(view, text='', bg='#14161d', fg=MUTED, font=(FONT, 9))
        self.mesh_info.pack(anchor='w', padx=6, pady=4)
        self.mesh_lbl = tk.Label(view, bg='#14161d', cursor='fleur')
        self.mesh_lbl.pack(fill='both', expand=True)
        self.mesh_lbl.bind('<ButtonPress-1>', self._drag_start)
        self.mesh_lbl.bind('<ButtonRelease-1>', self._drag_end)
        self.mesh_lbl.bind('<MouseWheel>', lambda e: self.zoom(1.15 if e.delta > 0 else 0.87))
        self.mesh_lbl.bind('<Configure>', lambda e: self.mesh and self.render())
        tv.bind('<<TreeviewSelect>>', lambda e: self.load_mesh(items[int(tv.selection()[0])]))
        if items:
            tv.selection_set('0')

    def toggle_textures(self):
        self.show_tex = not getattr(self, 'show_tex', True)
        self.tex_btn.set_text('🎨  Textures : ' + ('oui' if self.show_tex else 'non'))
        self.render()

    def load_mesh(self, item):
        self.mesh = None
        self.mesh_colors = None
        self.mesh_info.configure(text='Lecture du modèle…')
        self.mesh_lbl.configure(image='')
        gen = self.gen

        def job():
            try:
                pts, tris, info = mr_explore.mesh_geometry(item.file)
                res = (pts, tris, info, None)
            except Exception as e:
                res = (None, None, None, str(e))

            def done():
                if gen != self.gen or not self.winfo_exists():
                    return
                pts, tris, info, err = res
                if err:
                    self.mesh_info.configure(text=f'Aperçu impossible : {err}')
                    return
                self.mesh = (pts, tris)
                self.mesh_info.configure(text=f'{item.name[:-7]}  ·  {info}  ·  chargement des textures…')
                self.render()
            self.app.ui(done)
            if res[3]:
                return
            # second pass: colours from the materials (may extract textures from the game)
            try:
                tp, tt, tc, _ = mr_explore.textured_model(contents, item.file, log=self.app.write)
                tres = (tp, tt, tc)
            except Exception:
                tres = None

            def done2():
                if gen != self.gen or not self.winfo_exists():
                    return
                if tres and tres[2] is not None:
                    self.mesh = (tres[0], tres[1]); self.mesh_colors = tres[2]
                    self.mesh_info.configure(text=f'{item.name[:-7]}  ·  {res[2]}  ·  textures du jeu et du mod')
                else:
                    self.mesh_info.configure(text=f'{item.name[:-7]}  ·  {res[2]}  ·  textures indisponibles')
                self.render()
            self.app.ui(done2)
        contents = self.contents[self.base]
        threading.Thread(target=job, daemon=True).start()

    def render(self):
        if not self.mesh:
            return
        if self.render_busy:
            self.render_again = True
            return
        self.render_busy = True
        w, h = max(self.mesh_lbl.winfo_width(), 200), max(self.mesh_lbl.winfo_height(), 200)
        size = min(w, h)
        pts, tris = self.mesh
        colors = self.mesh_colors if getattr(self, 'show_tex', True) else None
        v = dict(self.view)
        gen = self.gen

        def job():
            try:
                im = mr_explore.render_mesh(pts, tris, v['yaw'], v['pitch'], size, v['zoom'], bg=(20, 22, 29), colors=colors)
            except Exception:
                im = None

            def done():
                self.render_busy = False
                if gen == self.gen and im is not None and self.winfo_exists():
                    self.last_render = im
                    ph = ImageTk.PhotoImage(im)
                    self.photos = [ph]
                    self.mesh_lbl.configure(image=ph)
                if self.render_again:
                    self.render_again = False
                    self.render()
            self.app.ui(done)
        threading.Thread(target=job, daemon=True).start()

    def turn(self, a):
        self.view['yaw'] += a; self.render()

    def tilt(self, a):
        self.view['pitch'] = max(-1.4, min(1.4, self.view['pitch'] + a)); self.render()

    def zoom(self, f):
        self.view['zoom'] = max(0.3, min(6.0, self.view['zoom'] * f)); self.render()

    def reset_view(self):
        self.view = dict(yaw=1.5708, pitch=0.12, zoom=1.0); self.render()

    def _drag_start(self, e):
        self._drag = (e.x, e.y)

    def _drag_end(self, e):
        x0, y0 = getattr(self, '_drag', (e.x, e.y))
        dx, dy = e.x - x0, e.y - y0
        if abs(dx) + abs(dy) > 3:
            self.view['yaw'] += dx * 0.012
            self.view['pitch'] = max(-1.4, min(1.4, self.view['pitch'] + dy * 0.008))
            self.render()

    def save_render(self):
        im = getattr(self, 'last_render', None)
        if im is None:
            return
        p = filedialog.asksaveasfilename(parent=self, defaultextension='.png', filetypes=[('PNG', '*.png')],
                                         initialfile=f'{pretty_mod_name(self.base)}.png')
        if p:
            im.save(p)

    # ------------------------------------------------------------ textures
    def page_textures(self, items):
        grid = Scrollable(self.page)
        grid.pack(fill='both', expand=True)
        cols = max(1, (self.page.winfo_width() or int(800 * self.app.scale)) // int(170 * self.app.scale))
        cells = []
        for n, it in enumerate(items):
            cell = tk.Frame(grid.inner, bg=CARD, cursor='hand2')
            cell.grid(row=n // cols, column=n % cols, padx=5, pady=5, sticky='n')
            img = tk.Label(cell, bg='#101218', width=int(150 * self.app.scale), height=int(150 * self.app.scale),
                           text='…', fg=FAINT)
            img.pack(padx=6, pady=(6, 2))
            nm = it.name[:-7] if it.name.endswith('.uasset') else it.name
            tk.Label(cell, text=nm[:22] + ('…' if len(nm) > 22 else ''), bg=CARD, fg=TEXT, font=(FONT, 8)).pack()
            info = tk.Label(cell, text='', bg=CARD, fg=FAINT, font=(FONT, 7))
            info.pack(pady=(0, 6))
            for w in (cell, img, info):
                w.bind('<Button-1>', lambda e, it=it: self.big_texture(it))
            Tooltip(img, it.path)
            cells.append((it, img, info))
        gen = self.gen
        size = int(150 * self.app.scale)

        def job():
            for it, img, info in cells:
                if gen != self.gen:
                    return
                try:
                    im, txt = mr_explore.decode_texture(it.file, 512)
                    im.thumbnail((size, size))
                    bg = Image.new('RGBA', (size, size), (16, 18, 24, 255))
                    # checkerboard behind transparent textures
                    d = ImageDraw.Draw(bg)
                    for yy in range(0, size, 12):
                        for xx in range(0, size, 12):
                            if (xx + yy) // 12 % 2:
                                d.rectangle((xx, yy, xx + 11, yy + 11), fill=(26, 28, 36, 255))
                    bg.alpha_composite(im, ((size - im.width) // 2, (size - im.height) // 2))
                    res = (bg, txt.split(' · ')[0] + ' · ' + txt.split(' · ')[1])
                except Exception as e:
                    res = (None, 'illisible')

                def done(img=img, info=info, res=res):
                    if gen != self.gen or not img.winfo_exists():
                        return
                    if res[0] is not None:
                        ph = ImageTk.PhotoImage(res[0])
                        self.photos.append(ph)
                        img.configure(image=ph, text='', width=size, height=size)
                    else:
                        img.configure(text='✕')
                    info.configure(text=res[1])
                self.app.ui(done)
        threading.Thread(target=job, daemon=True).start()

    def big_texture(self, it):
        try:
            im, txt = mr_explore.decode_texture(it.file, 4096)
        except Exception as e:
            messagebox.showerror(APP_NAME, f'Texture illisible : {e}', parent=self)
            return
        w = tk.Toplevel(self)
        w.title(it.name)
        w.configure(bg=BG)
        App._dark_titlebar(w)
        top = tk.Frame(w, bg=BG)
        top.pack(fill='x', padx=12, pady=8)
        tk.Label(top, text=it.name[:-7] if it.name.endswith('.uasset') else it.name, bg=BG, fg=TEXT,
                 font=(FONT_TITLE, 13)).pack(side='left')
        tk.Label(top, text='   ' + txt, bg=BG, fg=MUTED, font=(FONT, 9)).pack(side='left')

        def save():
            p = filedialog.asksaveasfilename(parent=w, defaultextension='.png', filetypes=[('PNG', '*.png')],
                                             initialfile=os.path.splitext(it.name)[0] + '.png')
            if p:
                im.save(p)
        Button(top, '💾  Enregistrer en PNG', save, primary=False, width=170, height=32, font_size=9, bg=BG).pack(side='right')
        view = im.copy()
        maxs = int(min(w.winfo_screenwidth() * 0.8, w.winfo_screenheight() * 0.75))
        view.thumbnail((maxs, maxs))
        ph = ImageTk.PhotoImage(view)
        lbl = tk.Label(w, image=ph, bg='#101218')
        lbl.image = ph
        lbl.pack(padx=12, pady=(0, 12))
        tk.Label(w, text=it.path, bg=BG, fg=FAINT, font=(FONT, 8)).pack(pady=(0, 8))

    # ------------------------------------------------------------ audio
    def page_audio(self, items):
        s = self.app.scale
        top = tk.Frame(self.page, bg=PANEL)
        top.pack(fill='x')
        f1, files = self.tree(top, ('Fichier', 'Taille'), (420, 90), height=4)
        f1.pack(fill='x')
        bar = tk.Frame(self.page, bg=PANEL)
        bar.pack(fill='x', pady=8)
        Button(bar, '▶  Écouter', self.play_selected, width=120, height=34, font_size=10).pack(side='left')
        Button(bar, '■  Stop', self.stop_sound, primary=False, width=90, height=34, font_size=10).pack(side='left', padx=6)
        Button(bar, '💾  Exporter en WAV', self.export_sound, primary=False, width=170, height=34, font_size=9).pack(side='left')
        self.audio_status = tk.Label(bar, text='Double-clique sur un son pour l\'écouter.', bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.audio_status.pack(side='left', padx=12)
        f2, self.sounds_tv = self.tree(self.page, ('Son', 'ID Wwise', 'Taille', 'Durée'), (200, 140, 90, 80), height=14)
        f2.pack(fill='both', expand=True)
        self.sounds_tv.bind('<Double-1>', lambda e: self.play_selected())
        self.audio_items = items
        for n, it in enumerate(items):
            files.insert('', 'end', iid=str(n), values=(it.path, f'{it.size / 1e6:.1f} Mo'))
        files.bind('<<TreeviewSelect>>', lambda e: self.load_bank(items[int(files.selection()[0])]))
        if items:
            files.selection_set('0')

    def load_bank(self, it):
        tv = self.sounds_tv
        tv.delete(*tv.get_children())
        self.sound_src = {}
        if not it.file:
            self.audio_status.configure(text='Fichier non extrait.')
            return
        data = open(it.file, 'rb').read()
        if it.path.lower().endswith('.wem'):
            sounds = [(0, (0, len(data)))]
        else:
            sounds = mr_explore.bank_sounds(data)
        self.bank_data = data
        for n, (wid, (o, sz)) in enumerate(sounds, 1):
            iid = f'{n}'
            self.sound_src[iid] = (wid, o, sz)
            tv.insert('', 'end', iid=iid, values=(f'Son {n}', wid, f'{sz / 1024:.0f} Ko', ''))
        self.audio_status.configure(text=f'{len(sounds)} son(s) dans ce fichier. Double-clique pour écouter.'
                                    if sounds else 'Aucun son intégré (banque d\'événements seulement).')

    def _wav(self, iid):
        wid, o, sz = self.sound_src[iid]
        d = os.path.join(self.contents[self.base].dir, 'wav')
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, f'{wid}_{o}.wav')
        if not os.path.exists(p):
            mr_explore.wem_to_wav(self.bank_data[o:o + sz], p)
        return p

    def play_selected(self):
        sel = self.sounds_tv.selection() if hasattr(self, 'sounds_tv') else ()
        if not sel:
            return
        iid = sel[0]
        try:
            p = self._wav(iid)
        except Exception as e:
            self.audio_status.configure(text=f'Lecture impossible : {e}')
            return
        dur = mr_explore.wav_duration(p)
        vals = list(self.sounds_tv.item(iid, 'values'))
        vals[3] = f'{dur:.1f} s'
        self.sounds_tv.item(iid, values=vals)
        self.audio_status.configure(text=f'▶ {vals[0]} ({dur:.1f} s)')
        import winsound
        winsound.PlaySound(p, winsound.SND_FILENAME | winsound.SND_ASYNC)

    def stop_sound(self):
        try:
            import winsound
            winsound.PlaySound(None, 0)
        except Exception:
            pass

    def export_sound(self):
        sel = self.sounds_tv.selection() if hasattr(self, 'sounds_tv') else ()
        if not sel:
            return
        try:
            src = self._wav(sel[0])
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self)
            return
        p = filedialog.asksaveasfilename(parent=self, defaultextension='.wav', filetypes=[('WAV', '*.wav')],
                                         initialfile=f'{pretty_mod_name(self.base)}_{self.sound_src[sel[0]][0]}.wav')
        if p:
            import shutil
            shutil.copyfile(src, p)

    # ------------------------------------------------------------ files / data / materials
    def page_files(self, items):
        pw = tk.PanedWindow(self.page, orient='vertical', bg=PANEL, sashwidth=6, bd=0)
        pw.pack(fill='both', expand=True)
        f, tv = self.tree(pw, ('Fichier', 'Type', 'Taille'), (420, 170, 80), height=10)
        pw.add(f, minsize=120)
        txt = tk.Text(pw, bg='#101218', fg=TEXT, insertbackground=TEXT, relief='flat', font=('Consolas', 9),
                      padx=10, pady=8, wrap='none', highlightthickness=0)
        pw.add(txt, minsize=120)
        names = dict(mr_explore.KINDS)
        for n, it in enumerate(items):
            kind = it.cls or names.get(it.kind, it.kind)
            tv.insert('', 'end', iid=str(n), values=(it.path, kind, f'{it.size / 1024:.0f} Ko'))

        def show(e=None):
            sel = tv.selection()
            if not sel:
                return
            it = items[int(sel[0])]
            try:
                content = mr_explore.text_preview(it)
            except Exception as ex:
                content = f'Aperçu impossible : {ex}'
            txt.configure(state='normal')
            txt.delete('1.0', 'end')
            txt.insert('1.0', f'{it.path}\n\n{content}')
            txt.configure(state='disabled')
        tv.bind('<<TreeviewSelect>>', show)
        if items:
            tv.selection_set('0')


def _already_open() -> bool:
    """Only one SkinShift at a time (two would overwrite each other's settings and rename the same files):
    if one is already open, bring it to the front."""
    try:
        k = ctypes.windll.kernel32
        _already_open.mutex = k.CreateMutexW(None, False, 'Local\\SkinShift.single-instance')
        if k.GetLastError() != 183:          # ERROR_ALREADY_EXISTS
            return False
        u = ctypes.windll.user32
        hwnd = u.FindWindowW(None, APP_NAME)
        if hwnd:
            u.ShowWindow(hwnd, 9)            # SW_RESTORE
            u.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


APP_ID = 'Flaimeur.SkinShift'


def window_identity(win):
    """Give a window SkinShift's taskbar identity and logo (otherwise Windows shows Python's icon)."""
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        ico = os.path.join(HERE, 'assets', 'logo.ico')
        u = ctypes.windll.user32
        u.LoadImageW.restype = ctypes.c_void_p
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        for which, size in ((1, 48), (0, 16)):           # ICON_BIG, ICON_SMALL
            hicon = u.LoadImageW(None, ico, 1, size, size, 0x10)
            if hicon:
                u.SendMessageW(hwnd, 0x0080, which, hicon)
        import pythoncom
        from win32com.propsys import propsys, pscon
        store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
        exe = _launcher() or os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
        for key, val in ((pscon.PKEY_AppUserModel_ID, APP_ID),
                         (pscon.PKEY_AppUserModel_RelaunchIconResource, ico + ',0'),
                         (pscon.PKEY_AppUserModel_RelaunchCommand, f'"{exe}" "{os.path.abspath(__file__)}"'),
                         (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, APP_NAME)):
            store.SetValue(key, propsys.PROPVARIANTType(val, pythoncom.VT_LPWSTR))
        store.Commit()
    except Exception:
        pass


def _own_taskbar_identity():
    """Windows groups a window under the program that runs it: without this SkinShift shows up as Python,
    with Python's icon, in the taskbar. The taskbar takes the icon from a Start menu shortcut carrying the same
    app id, so keep one there (and give the same id to a SkinShift shortcut on the desktop)."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        return
    if getattr(sys, 'frozen', False):        # the packaged exe has its own name and icon
        return
    try:
        _shortcuts()
    except Exception:
        pass


LAUNCHER_DIR = os.path.join(HERE, 'runtime')


def _launcher():
    """runtime\\SkinShift.exe: Python's pythonw.exe copied under SkinShift's name, with SkinShift's logo in place
    of Python's. Docks that take a window's icon from the program running it (Seelen UI…) then show the logo.
    A python3XX._pth file beside it points to the installed Python's libraries. Built once, from a normal start."""
    exe = os.path.join(LAUNCHER_DIR, 'SkinShift.exe')
    ico = os.path.join(HERE, 'assets', 'logo.ico')
    stamp = f'{sys.version}|{os.path.getmtime(ico) if os.path.exists(ico) else 0}'
    mark = os.path.join(LAUNCHER_DIR, 'built.txt')
    if os.path.normcase(os.path.dirname(sys.executable)) == os.path.normcase(LAUNCHER_DIR):
        return exe                                      # running from it already
    try:
        if os.path.exists(exe) and open(mark, encoding='utf-8').read() == stamp:
            return exe
    except OSError:
        pass
    base = os.path.dirname(sys.executable)
    dll = f'python{sys.version_info[0]}{sys.version_info[1]}'
    src = os.path.join(base, 'pythonw.exe')
    if not os.path.exists(src) or not os.path.exists(os.path.join(base, dll + '.dll')) or not os.path.exists(ico):
        return None
    try:
        import shutil
        import struct
        import win32api
        os.makedirs(LAUNCHER_DIR, exist_ok=True)
        for f in (dll + '.dll', 'python3.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'python.exe'):
            if os.path.exists(os.path.join(base, f)):
                shutil.copy2(os.path.join(base, f), os.path.join(LAUNCHER_DIR, f))
        lib = os.path.join(base, 'Lib')
        open(os.path.join(LAUNCHER_DIR, dll + '._pth'), 'w', encoding='utf-8').write('\n'.join(
            [os.path.join(base, dll + '.zip'), os.path.join(base, 'DLLs'), lib, base,
             os.path.join(lib, 'site-packages'), 'import site', '']))
        tmp = exe + '.new'
        shutil.copy2(src, tmp)
        d = open(ico, 'rb').read()
        n = struct.unpack_from('<H', d, 4)[0]
        ents = [struct.unpack_from('<BBBBHHII', d, 6 + 16 * i) for i in range(n)]
        h = win32api.LoadLibraryEx(tmp, 0, 2)          # as a data file
        try:
            old = [(t_, r, l) for t_ in (14, 3) for r in win32api.EnumResourceNames(h, t_)
                   for l in win32api.EnumResourceLanguages(h, t_, r)]
        finally:
            win32api.FreeLibrary(h)
        lang = next((l for t_, r, l in old if t_ == 14), 0)
        u = win32api.BeginUpdateResource(tmp, False)
        for t_, r, l in old:                           # drop Python's icons
            win32api.UpdateResource(u, t_, r, None, l)
        grp = struct.pack('<HHH', 0, 1, n)
        for k, (w, hh, c, res, planes, bits, size, off) in enumerate(ents, 1):
            win32api.UpdateResource(u, 3, k, d[off:off + size], lang)
            grp += struct.pack('<BBBBHHIH', w, hh, c, res, planes, bits, size, k)
        win32api.UpdateResource(u, 14, 1, grp, lang)
        win32api.EndUpdateResource(u, False)
        os.replace(tmp, exe)
        open(mark, 'w', encoding='utf-8').write(stamp)
        return exe
    except Exception:
        return exe if os.path.exists(exe) else None


def _shortcuts():
    import pythoncom
    from win32com.propsys import propsys, pscon
    from win32com.shell import shell
    exe = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
    exe = _launcher() or (exe if os.path.exists(exe) else sys.executable)
    script = os.path.abspath(__file__)
    ico = os.path.join(HERE, 'assets', 'logo.ico')
    start = os.path.join(os.environ.get('APPDATA', ''), r'Microsoft\Windows\Start Menu\Programs', 'SkinShift.lnk')
    desk = os.path.join(os.path.expanduser('~'), 'Desktop', 'SkinShift.lnk')
    for path, create in ((start, True), (desk, False)):
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        pf = link.QueryInterface(pythoncom.IID_IPersistFile)
        if os.path.exists(path):
            pf.Load(path, 2)                          # STGM_READWRITE
            store = link.QueryInterface(propsys.IID_IPropertyStore)
            ours = str(store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue() or '') == APP_ID
            if not ours and script.lower() not in (link.GetArguments() or '').lower():
                continue                                  # someone else's shortcut: leave it alone
            if ours and os.path.normcase(link.GetPath(0)[0]) == os.path.normcase(exe):
                continue                                  # already up to date
            link.SetPath(exe)                             # now runs the launcher with SkinShift's logo
            link.SetArguments(f'"{script}"')
        elif not create:
            continue
        else:
            link.SetPath(exe)
            link.SetArguments(f'"{script}"')
            link.SetWorkingDirectory(HERE)
            link.SetDescription('SkinShift: mods de skins Marvel Rivals')
            if os.path.exists(ico):
                link.SetIconLocation(ico, 0)
        store = link.QueryInterface(propsys.IID_IPropertyStore)
        store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID, pythoncom.VT_LPWSTR))
        store.Commit()
        pf.Save(path, True)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--thumb']:         # packaged exe, started by itself to render one picture
        mr_thumbs.render_job()
        sys.exit()
    if sys.argv[1:2] == ['--apply-update'] and len(sys.argv) == 4:       # new version, started by the old one
        mr_update.apply_update(sys.argv[2], int(sys.argv[3]))
        sys.exit()
    _own_taskbar_identity()
    if not _already_open():
        mr_update.clean_up()
        mr_thumbs.drop_old_renders()
        App().mainloop()
