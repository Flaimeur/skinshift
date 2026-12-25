"""SkinShift (ex MR Skin Retarget) — move a Marvel Rivals skin mod onto another skin of the same hero."""
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mr_core as core  # noqa: E402
import mr_assets  # noqa: E402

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
FAINT = '#5d6273'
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
    s = re.sub(r'_\d+_P$', '', base)
    s = re.sub(r'_to_\d{7}$', '', s)
    s = re.sub(r'[_\-]+', ' ', s).strip()
    s = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', s)
    s = ' '.join(w[:1].upper() + w[1:] if w.islower() else w for w in s.split())
    return s or base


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
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.bar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview, style='Dark.Vertical.TScrollbar')
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor='nw')
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.pack(side='left', fill='both', expand=True)
        self.bar.pack(side='right', fill='y')
        self.inner.bind('<Configure>', lambda e: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>', lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.bind_all('<MouseWheel>', self._wheel, add='+')

    def _wheel(self, e):
        w = self.winfo_containing(e.x_root, e.y_root)
        while w is not None:
            if w is self:
                if self.canvas.yview() != (0.0, 1.0):
                    self.canvas.yview_scroll(int(-e.delta / 120), 'units')
                return
            w = w.master

    def clear(self):
        for c in self.inner.winfo_children():
            c.destroy()
        self.canvas.yview_moveto(0)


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
        self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=(FONT, self.fs, 'bold'))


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
        self.after(10, self._dark_titlebar)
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
        self.search_var.trace_add('write', lambda *a: self.fill_mods())
        self._styles()
        self._build()
        self.after(80, self._poll)
        self.after(150, self.init_env)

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
        Button(hin, '⟳', lambda: self.reload_game(), primary=False, width=40, height=34, font_size=12, bg=HEAD).pack(side='right', padx=6)
        self.warn_chip = tk.Label(hin, text='', bg='#2b2310', fg=GOLD, font=(FONT_D, 9, 'bold'), padx=10, pady=6, cursor='hand2')
        self.warn_chip.bind('<Button-1>', lambda e: self.show_incomplete())
        st = tk.Frame(hin, bg='#1b1e28', highlightthickness=1, highlightbackground=LINE)
        st.pack(side='right', padx=14)
        self.status_dot = tk.Canvas(st, width=10, height=10, bg='#1b1e28', highlightthickness=0)
        self.status_dot.pack(side='left', padx=(10, 6), pady=8)
        tk.Label(st, textvariable=self.status_var, bg='#1b1e28', fg=TEXT, font=(FONT, 9)).pack(side='left', padx=(0, 12))
        self.prog = ttk.Progressbar(self, mode='determinate', value=0, style='Red.Horizontal.TProgressbar')
        self.prog.pack(fill='x')
        self.set_dot(WARN)

        self.banner = tk.Frame(self, bg=BG)
        self.banner.pack(fill='x', padx=24)

        # body
        body = tk.Frame(self, bg=BG)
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
        sb = tk.Frame(left, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        sb.pack(fill='x', padx=16, pady=(0, 10))
        tk.Label(sb, text='⌕', bg=CARD, fg=MUTED, font=(FONT, 12)).pack(side='left', padx=(10, 4))
        e = tk.Entry(sb, textvariable=self.search_var, bg=CARD, fg=TEXT, insertbackground=TEXT, relief='flat', font=(FONT, 10))
        e.pack(side='left', fill='x', expand=True, ipady=6)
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
        foot = tk.Frame(self, bg=PANEL)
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

        logbar = tk.Frame(self, bg=BG)
        logbar.pack(fill='x', padx=24, pady=(0, 4))
        self.log_toggle = tk.Label(logbar, text='▸ Journal', bg=BG, fg=FAINT, font=(FONT, 9), cursor='hand2')
        self.log_toggle.pack(side='left')
        self.log_toggle.bind('<Button-1>', lambda e: self.toggle_log())
        self.log = tk.Text(self, height=9, bg=PANEL, fg=MUTED, insertbackground=TEXT, relief='flat', font=('Consolas', 9),
                           state='disabled', padx=12, pady=8, highlightthickness=0)
        self.log_shown = False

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

    def reload_game(self, rebuild_assets=False):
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
            game = core.GameIndex(self.retoc, paks)
            mods_dir = os.path.join(paks, '~mods')
            found = []
            if os.path.isdir(mods_dir):
                for f in sorted(os.listdir(mods_dir)):
                    if f.endswith('.utoc'):
                        try:
                            found.append(core.scan_mod(self.retoc, os.path.join(mods_dir, f)))
                        except core.RetargetError:
                            pass
            return game, found, core.incomplete_mods(mods_dir)

        def done(res):
            self.game, found, self.incomplete = res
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
                self.warn_chip.pack(side='right', padx=6, before=self.warn_chip.master.winfo_children()[-1])
            else:
                self.warn_chip.pack_forget()
            if keep and keep in self.mods:
                self.set_mod(self.mods[keep])
            elif not self.mod and found:
                self.set_mod(found[0])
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
    def fill_mods(self):
        lst = self.mod_list
        lst.clear()
        self.mod_cards.clear()
        q = self.search_var.get().strip().lower()
        self._fill_hero_chips()
        shown = 0
        for base, m in sorted(self.mods.items(), key=lambda kv: (self.hero_name(kv[1].hero), kv[0].lower())):
            hay = f'{base} {pretty_mod_name(base)} {self.hero_name(m.hero)} {self.skin_label(m.skin)}'.lower()
            if q and q not in hay:
                continue
            if self.hero_filter and m.hero != self.hero_filter:
                continue
            shown += 1
            card = Card(lst.inner, on_click=lambda c, m=m: self.set_mod(m))
            card.pack(fill='x', pady=4, padx=(0, 8))
            pic = self.img.get(self.assets.hero_pic(m.hero), 56, 12, self.hero_name(m.hero))
            tk.Label(card, image=pic, bg=CARD).pack(side='left', padx=10, pady=10)
            spic = self.img.get(self.assets.skin_pic(m.skin), 34, 8, m.skin[-3:])
            tk.Label(card, image=spic, bg=CARD).pack(side='right', padx=10)
            txt = tk.Frame(card, bg=CARD)
            txt.pack(side='left', fill='x', expand=True, pady=8)
            tk.Label(txt, text=pretty_mod_name(base), bg=CARD, fg=TEXT, font=(FONT_D, 11, 'bold'), anchor='w').pack(fill='x')
            if pretty_mod_name(base).lower() != self.hero_name(m.hero).lower():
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
            w.pack(side='left', padx=(0, 6))
            w.bind('<Button-1>', lambda e: self._set_hero_filter(hero))
        chip(None)
        for h in heroes:
            chip(h)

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
        self._check = tk.Label(card, text='✓', bg=ACCENT, fg='white', font=(FONT_TITLE, 10), width=2)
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

    def _restore_run_text(self):
        if self.busy:
            self.after(200, self._restore_run_text)
        else:
            self.run_btn.set_text('Créer le mod')


if __name__ == '__main__':
    App().mainloop()
