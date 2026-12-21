"""W_Manager on Windows: the tray icon (part of `w-manager daemon`) and the
settings window (`w-manager settings`, tkinter, its own process).

Win32 through ctypes, tkinter from the standard library; nothing to install
besides Python.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from ctypes import wintypes

import w_manager as core

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_NULL = 0x0000
WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
NIN_SELECT = 0x0400
NIN_KEYSELECT = 0x0401
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_SHOWTIP = 0x1, 0x2, 0x4, 0x80
MF_STRING, MF_SEPARATOR, MF_CHECKED, MF_POPUP, MF_GRAYED = 0x0, 0x800, 0x8, 0x10, 0x1
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80

CMD_SETTINGS, CMD_NEXT, CMD_ARRANGE, CMD_UPDATES, CMD_QUIT, CMD_KEYS = 1, 2, 3, 4, 5, 6
CMD_LAYOUT_BASE = 100


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT]
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wintypes.HWND, wintypes.LPVOID]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


def icon_file() -> str:
    """icon.ico next to the program (installed) or in windows/ (repository)."""
    for path in (os.path.join(core.app_dir(), "icon.ico"),
                 os.path.join(os.path.dirname(core.app_dir()), "windows", "icon.ico")):
        if os.path.exists(path):
            return path
    return ""


def open_settings(page: str = "") -> None:
    core.spawn_detached(core.self_command("settings", *([page] if page else [])))


# ---------------------------------------------------------------- tray icon


class Tray:
    """Notification-area icon owned by the daemon thread. Left click opens the
    settings, right click a menu with the layouts."""

    def __init__(self, on_quit):
        self.on_quit = on_quit
        self.tip = "W_Manager"
        self._proc = WNDPROC(self._wndproc)  # keep a reference: it is a C callback
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "W_Manager_Tray"
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0, "W_Manager_Tray", "W_Manager", 0, 0, 0, 0, 0,
                                           None, None, hinst, None)
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        path = icon_file()
        self.hicon = user32.LoadImageW(None, path, 1, 0, 0, 0x10 | 0x40) if path else None  # LR_LOADFROMFILE|DEFAULTSIZE
        if not self.hicon:
            self.hicon = user32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
        self._add()

    def _data(self, flags):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = self.tip[:127]
        return nid

    def _add(self):
        nid = self._data(NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP)
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        nid.uVersion = 4  # NOTIFYICON_VERSION_4
        shell32.Shell_NotifyIconW(NIM_SETVERSION, ctypes.byref(nid))

    def set_tip(self, text: str):
        self.tip = f"W_Manager — {text}"
        nid = self._data(NIF_TIP | NIF_SHOWTIP)
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def remove(self):
        nid = self._data(0)
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        user32.DestroyWindow(self.hwnd)

    def _menu(self):
        cfg, st = core.load_config(), core.load_state()
        active = core.active_layout(cfg, st)["id"]
        menu = user32.CreatePopupMenu()
        sub = user32.CreatePopupMenu()
        for i, lay in enumerate(cfg["layouts"][:50]):
            user32.AppendMenuW(sub, MF_STRING | (MF_CHECKED if lay["id"] == active else 0),
                               CMD_LAYOUT_BASE + i, lay["name"])
        user32.AppendMenuW(menu, MF_STRING, CMD_SETTINGS, "Settings…")
        user32.AppendMenuW(menu, MF_STRING, CMD_KEYS, "Key binds…")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_POPUP, sub, "Layout")
        user32.AppendMenuW(menu, MF_STRING, CMD_NEXT, "Next layout\tAlt+L")
        user32.AppendMenuW(menu, MF_STRING, CMD_ARRANGE, "Arrange windows\tAlt+A")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, CMD_UPDATES, "Check for updates…")
        user32.AppendMenuW(menu, MF_STRING, CMD_QUIT, "Quit W_Manager")
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)  # or the menu does not close on an outside click
        cmd = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0,
                                    self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)
        self._command(cmd, cfg)

    def _command(self, cmd, cfg):
        try:
            if cmd == CMD_SETTINGS:
                open_settings()
            elif cmd == CMD_UPDATES:
                open_settings("updates")
            elif cmd == CMD_KEYS:
                open_settings("keys")
            elif cmd == CMD_NEXT:
                core.run_action(["layout", "next"])
            elif cmd == CMD_ARRANGE:
                core.run_action(["arrange"])
            elif cmd == CMD_QUIT:
                self.on_quit()
            elif cmd >= CMD_LAYOUT_BASE:
                i = cmd - CMD_LAYOUT_BASE
                if i < len(cfg["layouts"]):
                    core.run_action(["layout", "set", cfg["layouts"][i]["id"]])
        except Exception as e:  # keep the daemon alive
            core.log(f"w-manager: tray: {e}")

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            event = lparam & 0xFFFF
            if event in (WM_LBUTTONUP, NIN_SELECT, NIN_KEYSELECT):
                open_settings()
            elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._menu()
            return 0
        if msg == self.taskbar_created:  # Explorer restarted: the icon is gone
            self._add()
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


# ---------------------------------------------------------------- settings window

def run_settings(page: str = "") -> None:
    if len(sys.argv) > 2 and sys.argv[2] in ("updates", "layouts", "auto", "monitors", "general", "keys"):
        page = sys.argv[2]
    # One settings window: a second start brings the first to the front.
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    mutex = kernel32.CreateMutexW(None, False, "Local\\W_Manager-settings")
    if ctypes.get_last_error() == 183:
        hwnd = user32.FindWindowW(None, "W_Manager settings")
        if hwnd:
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
        return
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass
    SettingsWindow(page).run()
    kernel32.CloseHandle(mutex)


class SettingsWindow:
    KEY_LABELS = [
        ("left", "Zone to the left"), ("right", "Zone to the right"), ("up", "Zone above / maximize"),
        ("down", "Zone below / restore"), ("fullscreen", "Full screen on / off"), ("close", "Close window"),
        ("restore", "Back to normal size"), ("minimize", "Minimize"), ("unminimize", "Bring back minimized"), ("next-layout", "Next layout"),
        ("prev-layout", "Previous layout"), ("arrange", "Arrange windows"),
        ("monitor-left", "Monitor to the left"), ("monitor-right", "Monitor to the right"),
        ("focus-left", "Focus window to the left"), ("focus-right", "Focus window to the right"),
        ("focus-up", "Focus window above"), ("focus-down", "Focus window below"),
        ("focus-next", "Focus next window"), ("focus-prev", "Focus previous window"), ("zones", "Zone N (modifiers + 1..9)"),
    ]

    def __init__(self, page: str):
        import tkinter as tk
        from tkinter import ttk

        self.tk, self.ttk = tk, ttk
        self.root = tk.Tk()
        self.root.title("W_Manager settings")
        # Compact enough for a 1366x768 (or 1280x720) screen; every page scrolls.
        self.root.minsize(480, 340)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{min(600, sw - 40)}x{min(560, sh - 90)}")
        path = icon_file()
        if path:
            try:
                self.root.iconbitmap(path)
            except tk.TclError:
                pass
        style = ttk.Style(self.root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        top = ttk.Frame(self.root)
        top.pack(fill="x", padx=8, pady=(6, 0))
        ttk.Label(top, text=f"W_Manager {core.VERSION}").pack(side="left")
        ttk.Button(top, text="⌨ Key binds", command=lambda: self.nb.select(self.pages["keys"])).pack(side="right")
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        self.pages = {}
        self.scrollers = {}
        self.root.bind_all("<MouseWheel>", self._wheel)
        for name, title, build in (("layouts", "Layouts", self._layouts_page),
                                   ("auto", "Auto arrange", self._auto_page),
                                   ("monitors", "Monitors", self._monitors_page),
                                   ("general", "General", self._general_page),
                                   ("keys", "Keys", self._keys_page),
                                   ("updates", "Updates", self._updates_page)):
            outer, frame = self._scrollable(self.nb)
            self.nb.add(outer, text=title)
            self.pages[name] = outer
            build(frame)
        if page in self.pages:
            self.nb.select(self.pages[page])
        if page == "updates":
            self.root.after(200, self.check_updates)

    def run(self):
        self.root.mainloop()

    def _scrollable(self, parent):
        """A page that scrolls when it is taller than the window: (page, inner frame)."""
        tk, ttk = self.tk, self.ttk
        outer = ttk.Frame(parent)
        canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0)
        bar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, padding=10)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        try:
            canvas.configure(background=ttk.Style(self.root).lookup("TFrame", "background") or canvas["background"])
        except tk.TclError:
            pass
        canvas.pack(side="left", fill="both", expand=True)

        def fit(_e=None):
            canvas.configure(scrollregion=(0, 0, inner.winfo_reqwidth(), inner.winfo_reqheight()))
            # The page fills the window; it only gets taller than it.
            canvas.itemconfigure(win, width=canvas.winfo_width(),
                                 height=max(canvas.winfo_height(), inner.winfo_reqheight()))
            if inner.winfo_reqheight() > canvas.winfo_height() + 1:
                if not bar.winfo_ismapped():
                    bar.pack(side="right", fill="y", before=canvas)
            elif bar.winfo_ismapped():
                bar.pack_forget()
                canvas.yview_moveto(0)

        inner.bind("<Configure>", fit)
        canvas.bind("<Configure>", fit)

        self.scrollers[str(outer)] = (canvas, bar)
        return outer, inner

    def _wheel(self, e):
        """Mouse wheel anywhere on a page scrolls it (lists and text boxes scroll themselves)."""
        cls = getattr(e.widget, "winfo_class", lambda: "")()
        if cls in ("Listbox", "Text", "TCombobox", "TSpinbox"):
            return
        canvas, bar = self.scrollers.get(str(self.nb.select()), (None, None))
        if canvas is not None and bar.winfo_ismapped():
            canvas.yview_scroll(int(-e.delta / 120) or (-1 if e.delta > 0 else 1), "units")

    # -- layouts
    def _layouts_page(self, f):
        tk, ttk = self.tk, self.ttk
        f.columnconfigure(0, weight=1)
        f.rowconfigure(0, weight=1)
        self.lay_list = tk.Listbox(f, activestyle="none", exportselection=False, height=7)
        self.lay_list.grid(row=0, column=0, sticky="nsew")
        self.lay_list.bind("<<ListboxSelect>>", lambda e: self._draw_preview())
        self.lay_list.bind("<Double-Button-1>", lambda e: self._activate())
        self.preview = tk.Canvas(f, width=170, height=100, highlightthickness=0, background="#2b3139")
        self.preview.grid(row=0, column=1, sticky="n", padx=(12, 0))
        btns = ttk.Frame(f)
        btns.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(btns, text="Use this layout", command=self._activate).pack(side="left")
        ttk.Button(btns, text="Remove", command=self._remove).pack(side="left", padx=6)
        ttk.Button(btns, text="Arrange windows now", command=lambda: self._run(["arrange"])).pack(side="left")
        ttk.Button(btns, text="Normal size", command=self._restore_all).pack(side="left", padx=6)
        add = ttk.LabelFrame(f, text="New layout", padding=8)
        add.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        add.columnconfigure(3, weight=1)
        ttk.Label(add, text="Name").grid(row=0, column=0, sticky="w")
        self.new_name = ttk.Entry(add, width=18)
        self.new_name.grid(row=0, column=1, padx=(4, 12))
        ttk.Label(add, text="Spec").grid(row=0, column=2, sticky="w")
        self.new_spec = ttk.Entry(add)
        self.new_spec.insert(0, "cols 60 40")
        self.new_spec.grid(row=0, column=3, sticky="ew", padx=(4, 8))
        ttk.Button(add, text="Add", command=self._add).grid(row=0, column=4)
        ttk.Label(add, text="cols 60 40 · rows 50 50 · grid 3x2 · main 60 3 · main-right 65 2",
                  foreground="#777").grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))
        self.lay_error = ttk.Label(f, text="", foreground="#c0392b")
        self.lay_error.grid(row=3, column=0, columnspan=2, sticky="w")
        self._load_layouts()

    def _load_layouts(self, select=None):
        cfg, st = core.load_config(), core.load_state()
        self.layouts = cfg["layouts"]
        active = core.active_layout(cfg, st)["id"]
        self.lay_list.delete(0, "end")
        for i, lay in enumerate(self.layouts):
            mark = "●  " if lay["id"] == active else "    "
            self.lay_list.insert("end", f"{mark}{lay['name']}   ({lay.get('spec') or str(len(lay['zones'])) + ' zones'})")
            if (select or active) == lay["id"]:
                self.lay_list.selection_set(i)
                self.lay_list.see(i)
        self._draw_preview()

    def _selected(self):
        sel = self.lay_list.curselection()
        return self.layouts[sel[0]] if sel else None

    def _draw_preview(self):
        c = self.preview
        c.delete("all")
        lay = self._selected()
        if not lay:
            return
        w, h, pad = 200, 120, 6
        for x, y, zw, zh in lay["zones"]:
            c.create_rectangle(pad + x * (w - 2 * pad) + 2, pad + y * (h - 2 * pad) + 2,
                               pad + (x + zw) * (w - 2 * pad) - 2, pad + (y + zh) * (h - 2 * pad) - 2,
                               outline="#a7c080", width=2, fill="#3a4536")

    def _activate(self):
        lay = self._selected()
        if lay:
            self._run(["layout", "set", lay["id"]])
            self._load_layouts(lay["id"])

    def _remove(self):
        lay = self._selected()
        if lay and len(self.layouts) > 1:
            self._run(["layout", "remove", lay["id"]])
            self._load_layouts()

    def _add(self):
        name, spec = self.new_name.get().strip(), self.new_spec.get().strip()
        if not name or not spec:
            self.lay_error.config(text="Give the layout a name and a spec.")
            return
        try:
            core.parse_spec(spec)
        except (ValueError, IndexError) as e:
            self.lay_error.config(text=str(e))
            return
        self.lay_error.config(text="")
        self._run(["layout", "add", name, spec])
        self.new_name.delete(0, "end")
        self._load_layouts(core.slugify(name))

    def _run(self, args):
        try:
            core.run_action(args)
        except SystemExit as e:
            self.lay_error.config(text=str(e.code or ""))

    # -- auto arrange
    def _auto_page(self, f):
        self.auto_frame = f
        self._fill_auto()

    def _auto_cli(self, args):
        try:
            core.run_action(["auto", *args])
        except SystemExit as e:
            self.auto_error.config(text=str(e.code or ""))
            return
        self.root.after(10, self._fill_auto)

    def _fill_auto(self):
        tk, ttk, f = self.tk, self.ttk, self.auto_frame
        for child in f.winfo_children():
            child.destroy()
        cfg = core.load_config()
        auto = cfg["auto"]
        self.auto_on = tk.BooleanVar(value=auto["enabled"])
        ttk.Checkbutton(f, text="Arrange windows as they open (from the left of the screen)",
                        variable=self.auto_on,
                        command=lambda: self._auto_cli(["on" if self.auto_on.get() else "off"])).pack(anchor="w")
        self.auto_error = ttk.Label(f, text="", foreground="#c0392b")
        if not auto["enabled"]:
            self.auto_error.pack(anchor="w", pady=(10, 0))
            return
        self.auto_mode = tk.StringVar(value=auto["mode"])
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=(8, 6))
        ttk.Radiobutton(row, text="By window count", value="count", variable=self.auto_mode,
                        command=lambda: self._auto_cli(["mode", "count"])).pack(side="left")
        ttk.Radiobutton(row, text="Always the active layout", value="active", variable=self.auto_mode,
                        command=lambda: self._auto_cli(["mode", "active"])).pack(side="left", padx=12)
        if auto["mode"] == "count":
            options = [(l["id"], l["name"]) for l in cfg["layouts"]] + [("full", "Maximized")]
            ids, names = [x for x, _ in options], [n for _, n in options]
            steps = list(auto["steps"])
            grid = ttk.Frame(f)
            grid.pack(anchor="w")
            for i, lid in enumerate(steps):
                n = i + 1
                text = f"{n}+ windows" if i == len(steps) - 1 else f"{n} window" + ("s" if n > 1 else "")
                ttk.Label(grid, text=text).grid(row=i, column=0, sticky="w", pady=2)
                box = ttk.Combobox(grid, values=names, state="readonly", width=24)
                box.current(ids.index(lid) if lid in ids else 0)

                def changed(event, i=i, box=box):
                    new = list(steps)
                    new[i] = ids[box.current()]
                    if new != steps:
                        self._auto_cli(["steps", *new])

                box.bind("<<ComboboxSelected>>", changed)
                box.grid(row=i, column=1, sticky="w", padx=8, pady=2)
            row = ttk.Frame(f)
            row.pack(anchor="w", pady=(6, 0))
            add = ttk.Button(row, text="Add a row", command=lambda: self._auto_cli(["steps", *steps, steps[-1]]))
            add.pack(side="left")
            rem = ttk.Button(row, text="Remove last row", command=lambda: self._auto_cli(["steps", *steps[:-1]]))
            rem.pack(side="left", padx=6)
            if len(steps) >= core.MAX_STEPS:
                add.state(["disabled"])
            if len(steps) <= 1:
                rem.state(["disabled"])
            ttk.Label(f, text="The last row is used for more windows. Maximized = one window over the whole screen.",
                      foreground="#777").pack(anchor="w", pady=(6, 0))
        else:
            ttk.Label(f, text="Windows past the last zone start again at zone 1.",
                      foreground="#777").pack(anchor="w")
        self.auto_close = tk.BooleanVar(value=auto["on_close"])
        ttk.Checkbutton(f, text="Rearrange when a window closes", variable=self.auto_close,
                        command=lambda: self._auto_cli(["on-close", "on" if self.auto_close.get() else "off"])
                        ).pack(anchor="w", pady=(8, 0))
        ttk.Label(f, text="Programs to leave alone (e.g. steam.exe, comma separated)").pack(anchor="w", pady=(8, 0))
        row = ttk.Frame(f)
        row.pack(anchor="w", fill="x")
        entry = ttk.Entry(row, width=40)
        entry.insert(0, ", ".join(auto["exclude"]))
        entry.pack(side="left")

        def save_exclude(*_):
            self._auto_cli(["exclude", *[x.strip() for x in entry.get().split(",") if x.strip()]])

        entry.bind("<Return>", save_exclude)
        ttk.Button(row, text="Save", command=save_exclude).pack(side="left", padx=6)
        self.auto_error.pack(anchor="w", pady=(10, 0))

    # -- general
    # -- monitors
    def _monitors_page(self, f):
        self.mon_frame = f
        self.mon_pick = ""
        self.mon_left = 0
        self.mon_tick = None
        self.mon_error = ""
        self._load_monitors()

    def _load_monitors(self):
        import wm_monitors as mon
        try:
            self.mon_state = mon.state()
            self.mon_drafts = mon.drafts(self.mon_state)
        except (mon.MonitorError, SystemExit, OSError) as e:
            self.mon_state, self.mon_drafts, self.mon_error = None, [], str(e)
        pend = self.mon_state and self.mon_state["pending"]
        self.mon_left = pend["left"] if pend else 0
        if self.mon_left and not self.mon_tick:
            self.mon_tick = self.root.after(1000, self._monitor_tick)
        self._fill_monitors()

    def _monitor_tick(self):
        self.mon_left -= 1
        if self.mon_left <= 0:
            self.mon_tick = None
            self.root.after(1200, self._load_monitors)
            return
        if getattr(self, "mon_question", None) is not None:
            try:
                self.mon_question.config(text=f"Keep these settings? The old ones come back in {self.mon_left} s.")
            except self.tk.TclError:
                pass
        self.mon_tick = self.root.after(1000, self._monitor_tick)

    def _fill_monitors(self):
        import wm_monitors as mon
        tk, ttk = self.tk, self.ttk
        f = self.mon_frame
        for child in f.winfo_children():
            child.destroy()
        self.mon_question = None
        st, ds = self.mon_state, self.mon_drafts
        if not st or not ds:
            ttk.Label(f, text="No monitors found.").pack(anchor="w")
            ttk.Label(f, text=self.mon_error, foreground="#c0392b", wraplength=520).pack(anchor="w")
            return
        feats = st["features"]
        d = next((x for x in ds if x["name"] == self.mon_pick), None) or \
            next((x for x in ds if x["enabled"]), ds[0])
        self.mon_pick = d["name"]
        redraw = lambda: self.root.after_idle(self._fill_monitors)

        # A small map of the monitors that are on; a click picks one.
        canvas = tk.Canvas(f, height=130, highlightthickness=0)
        canvas.pack(fill="x", pady=(0, 6))
        boxes = []
        for m in st["monitors"]:
            if m["enabled"]:
                w, h = mon.logical_size(m)
                boxes.append((m["name"], m["x"], m["y"], w, h))

        def draw(_e=None):
            canvas.delete("all")
            if not boxes:
                return
            cw = max(canvas.winfo_width(), 200)
            x0, y0 = min(b[1] for b in boxes), min(b[2] for b in boxes)
            bw = max(b[1] + b[3] for b in boxes) - x0
            bh = max(b[2] + b[4] for b in boxes) - y0
            k = min((cw - 10) / max(bw, 1), 120 / max(bh, 1))
            ox, oy = (cw - bw * k) / 2, (130 - bh * k) / 2
            for name, x, y, w, h in boxes:
                picked = name == d["name"]
                tag = "m_" + str(len(canvas.find_all()))
                canvas.create_rectangle(ox + (x - x0) * k + 1, oy + (y - y0) * k + 1, ox + (x - x0 + w) * k - 1,
                                        oy + (y - y0 + h) * k - 1, fill="#cfe3ff" if picked else "#eeeeee",
                                        outline="#0a64d6" if picked else "#888888", width=2 if picked else 1, tags=tag)
                canvas.create_text(ox + (x - x0 + w / 2) * k, oy + (y - y0 + h / 2) * k, tags=tag,
                                   text=name.replace("\\", "").replace(".", ""))
                canvas.tag_bind(tag, "<Button-1>", lambda e, n=name: (setattr(self, "mon_pick", n), redraw()))

        canvas.bind("<Configure>", draw)

        pick = ttk.Frame(f)
        pick.pack(anchor="w")
        self.mon_var = tk.StringVar(value=d["name"])
        for x in ds:
            text = x["label"] + ("" if x["enabled"] else " (off)")
            ttk.Radiobutton(pick, text=text, value=x["name"], variable=self.mon_var,
                            command=lambda n=x["name"]: (setattr(self, "mon_pick", n), redraw())).pack(anchor="w")

        grid = ttk.Frame(f)
        grid.pack(fill="x", pady=8)
        grid.columnconfigure(1, weight=1)
        row = [0]

        def add(text, widget):
            ttk.Label(grid, text=text).grid(row=row[0], column=0, sticky="w", padx=(0, 10), pady=3)
            widget.grid(row=row[0], column=1, sticky="we", pady=3)
            row[0] += 1

        def combo(items, current, on_pick):
            values = [v for v, _ in items]
            box = ttk.Combobox(grid, state="readonly", values=[t for _, t in items])
            box.current(values.index(current) if current in values else 0)

            def picked(_e):
                v = values[box.current()]
                if v != current:
                    on_pick(v)
                    redraw()

            box.bind("<<ComboboxSelected>>", picked)
            return box

        if feats["enable"] == "all":
            on = tk.BooleanVar(value=d["enabled"])
            add("On", ttk.Checkbutton(grid, variable=on,
                                      command=lambda: (d.__setitem__("enabled", on.get()), redraw())))
        if d["enabled"]:
            sizes = [(f'{m["width"]}x{m["height"]}', f'{m["width"]} × {m["height"]}') for m in d["modes"]]
            add("Resolution", combo(sizes, f'{d["width"]}x{d["height"]}',
                                    lambda v: mon.set_size(d, *map(int, v.split("x")))))
            add("Refresh rate", combo([(r, f"{r:g} Hz") for r in mon.rates_for(d)], d["refresh"],
                                      lambda v: d.__setitem__("refresh", v)))
            add("Rotation", combo(mon.ROTATIONS, d["transform"], lambda v: d.__setitem__("transform", v)))
            add("Position", combo(mon.pos_options(ds, d), d["pos"],
                                  lambda v: (d.__setitem__("pos", v), d.__setitem__("offset", 0))))
            if d["pos"] == "xy":
                xy = ttk.Frame(grid)
                for key in ("x", "y"):
                    var = tk.IntVar(value=d[key])
                    ttk.Label(xy, text=key.upper()).pack(side="left", padx=(0, 4))
                    spin = ttk.Spinbox(xy, from_=-20000, to=20000, increment=10, width=8, textvariable=var)
                    spin.pack(side="left", padx=(0, 10))

                    def store(*_a, key=key, var=var):
                        try:
                            d[key] = int(var.get())
                        except (ValueError, tk.TclError):
                            pass

                    var.trace_add("write", store)
                add("", xy)
            if feats["primary"]:
                prim = tk.BooleanVar(value=d["primary"])

                def primary():
                    for o in ds:
                        o["primary"] = False
                    d["primary"] = prim.get()

                add("Main monitor", ttk.Checkbutton(grid, variable=prim, command=primary))

        if self.mon_left > 0:
            bar = ttk.Frame(f)
            bar.pack(fill="x", pady=(4, 0))
            self.mon_question = ttk.Label(bar, text=f"Keep these settings? The old ones come back in {self.mon_left} s.")
            self.mon_question.pack(side="left")

            def answer(keep_it):
                if keep_it:
                    mon.keep()
                else:
                    try:
                        mon.revert()
                    except mon.MonitorError as e:
                        self.mon_error = str(e)
                if self.mon_tick:
                    self.root.after_cancel(self.mon_tick)
                    self.mon_tick = None
                self.root.after(700, self._load_monitors)

            ttk.Button(bar, text="Go back", command=lambda: answer(False)).pack(side="right")
            ttk.Button(bar, text="Keep", command=lambda: answer(True)).pack(side="right", padx=6)
        else:
            buttons = ttk.Frame(f)
            buttons.pack(anchor="w", pady=(4, 0))

            def do_apply():
                self.mon_error = ""
                try:
                    mon.apply(mon.to_changes(ds, feats))
                except mon.MonitorError as e:
                    self.mon_error = str(e)
                self.root.after(700, self._load_monitors)

            ttk.Button(buttons, text="Apply", command=do_apply).pack(side="left")
            ttk.Button(buttons, text="Undo edits", command=self._load_monitors).pack(side="left", padx=6)
        if self.mon_error:
            ttk.Label(f, text=self.mon_error, foreground="#c0392b", wraplength=520).pack(anchor="w", pady=(6, 0))
        ttk.Label(f, text=mon.store_text(st["store"]), wraplength=520).pack(anchor="w", pady=(8, 0))

    def _general_page(self, f):
        tk, ttk = self.tk, self.ttk
        cfg = core.load_config()
        gap = cfg.get("gap", "auto")
        self.gap_auto = tk.BooleanVar(value=not isinstance(gap, (int, float)))
        self.gap_value = tk.IntVar(value=int(gap) if isinstance(gap, (int, float)) else 8)
        row = ttk.Frame(f)
        row.pack(anchor="w")
        ttk.Label(row, text="Gap between zones (px)").pack(side="left")
        self.gap_spin = ttk.Spinbox(row, from_=0, to=200, width=6, textvariable=self.gap_value,
                                    command=self._save_gap)
        self.gap_spin.pack(side="left", padx=8)
        self.gap_spin.bind("<FocusOut>", lambda e: self._save_gap())
        ttk.Checkbutton(row, text="Default (8)", variable=self.gap_auto, command=self._save_gap).pack(side="left")
        self.autostart = tk.BooleanVar(value=core.autostart_get())
        ttk.Checkbutton(f, text="Start W_Manager with Windows", variable=self.autostart,
                        command=lambda: core.autostart_set(self.autostart.get())).pack(anchor="w", pady=(14, 0))
        ttk.Separator(f).pack(fill="x", pady=10)
        ttk.Label(f, text=f"Layouts file: {core.config_path()}").pack(anchor="w")
        row2 = ttk.Frame(f)
        row2.pack(anchor="w", pady=(8, 0))
        ttk.Button(row2, text="Open layouts file", command=lambda: os.startfile(core.config_path())).pack(side="left")
        ttk.Button(row2, text="Open log", command=self._open_log).pack(side="left", padx=6)
        self._gap_state()

    def _gap_state(self):
        self.gap_spin.state(["disabled"] if self.gap_auto.get() else ["!disabled"])

    def _save_gap(self):
        self._gap_state()
        try:
            core.set_option("gap", "auto" if self.gap_auto.get() else int(self.gap_value.get()))
        except (ValueError, self.tk.TclError):
            pass

    def _open_log(self):
        path = os.path.join(core.state_dir(), "daemon.log")
        if os.path.exists(path):
            os.startfile(path)

    def _restore_all(self):
        """Every window on the monitor of the window behind this one back to its normal size."""
        self.root.iconify()  # so the active window is the one the user was in
        self.root.after(250, lambda: (self._run(["restore", "all"]), self.root.deiconify()))

    # -- keys
    def _keys_page(self, f):
        ttk = self.ttk
        keys = core.load_config()["keys"]
        f.columnconfigure(1, weight=1)
        self.key_entries = {}
        for row, (name, label) in enumerate(self.KEY_LABELS):
            ttk.Label(f, text=label).grid(row=row, column=0, sticky="w", pady=2)
            e = ttk.Entry(f, width=22)
            e.insert(0, keys.get(name, ""))
            e.grid(row=row, column=1, sticky="w", padx=8, pady=2)
            self.key_entries[name] = e
        n = len(self.KEY_LABELS)
        ttk.Label(f, text="Like alt+left, ctrl+alt+f, win+shift+q. Empty turns a key off.",
                  foreground="#777").grid(row=n, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(f, text="Save and apply", command=self._save_keys).grid(row=n + 1, column=0, sticky="w",
                                                                         pady=(10, 0))
        self.key_status = ttk.Label(f, text="")
        self.key_status.grid(row=n + 1, column=1, sticky="w", pady=(10, 0))

    def _save_keys(self):
        try:
            for name, entry in self.key_entries.items():
                core.set_key(name, entry.get())
        except ValueError as e:
            self.key_status.config(text=str(e), foreground="#c0392b")
            return
        # Hotkeys are registered at start, so restart the daemon.
        core.stop_daemon()
        time.sleep(0.6)
        core.spawn_detached(core.self_command("daemon"))
        self.key_status.config(text="Saved, keys active.", foreground="#2e7d32")

    # -- updates
    def _updates_page(self, f):
        tk, ttk = self.tk, self.ttk
        ttk.Label(f, text=f"Installed version: {core.VERSION}", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.upd_status = ttk.Label(f, text="Updates come from the releases of github.com/" + core.REPO + ".",
                                    wraplength=500, justify="left")
        self.upd_status.pack(anchor="w", pady=(8, 0))
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=(10, 0))
        self.check_btn = ttk.Button(row, text="Check for updates", command=self.check_updates)
        self.check_btn.pack(side="left")
        self.update_btn = ttk.Button(row, text="Update now", command=self.install_update, state="disabled")
        self.update_btn.pack(side="left", padx=6)
        self.notes = tk.Text(f, height=6, wrap="word", relief="flat", background=self.root.cget("background"))
        self.notes.pack(fill="both", expand=True, pady=(10, 0))
        self.notes.configure(state="disabled")
        box = ttk.LabelFrame(f, text="GitHub token (optional)", padding=8)
        box.pack(fill="x", pady=(10, 0))
        self.token = ttk.Entry(box, show="•", width=40)
        self.token.pack(side="left", fill="x", expand=True)
        ttk.Button(box, text="Save", command=self._save_token).pack(side="left", padx=6)
        ttk.Button(box, text="Clear", command=lambda: self._save_token(clear=True)).pack(side="left")
        self.token_status = ttk.Label(f, text=self._token_text())
        self.token_status.pack(anchor="w", pady=(4, 0))
        self.update_info = None

    def _token_text(self):
        return {"saved": "A token is saved.", "env": "Using W_MANAGER_GITHUB_TOKEN.",
                "gh": "Using the GitHub CLI login."}.get(core.token_source(),
                                                          "No token, and none is needed: a token only raises "
                                                          "GitHub's limit of 60 checks an hour.")

    def _save_token(self, clear=False):
        try:
            core.token_set("" if clear else self.token.get())
            self.token.delete(0, "end")
            self.token_status.config(text=self._token_text())
        except ValueError as e:
            self.token_status.config(text=str(e))

    def _in_thread(self, work, done):
        def runner():
            try:
                result, error = work(), None
            except core.UpdateError as e:
                result, error = None, str(e)
            except Exception as e:  # network, disk
                result, error = None, f"{type(e).__name__}: {e}"
            self.root.after(0, lambda: done(result, error))
        threading.Thread(target=runner, daemon=True).start()

    def check_updates(self):
        self.check_btn.state(["disabled"])
        self.upd_status.config(text="Checking…")

        def done(info, error):
            self.check_btn.state(["!disabled"])
            if error:
                self.upd_status.config(text=error)
                return
            self.update_info = info
            if info["newer"]:
                self.upd_status.config(text=f"Version {info['latest']} is available.")
                self.update_btn.state(["!disabled"])
            else:
                self.upd_status.config(text=f"Up to date ({info['latest']} is the latest).")
            self.notes.configure(state="normal")
            self.notes.delete("1.0", "end")
            self.notes.insert("1.0", info["notes"])
            self.notes.configure(state="disabled")

        self._in_thread(core.update_check, done)

    def install_update(self):
        self.update_btn.state(["disabled"])
        self.check_btn.state(["disabled"])
        self.upd_status.config(text="Downloading…")

        def done(msg, error):
            if error:
                self.upd_status.config(text=error)
                self.check_btn.state(["!disabled"])
                return
            # The installer stops W_Manager, replaces it and starts the new one.
            self.upd_status.config(text=f"W_Manager is {msg}; this window closes.")
            self.root.after(1500, self.root.destroy)

        self._in_thread(lambda: core.update_install(self.update_info), done)
