"""W_Manager on Linux without Omarchy: the tray icon (`w-manager tray`) and the
settings window (`w-manager settings`).

The tray icon is a StatusNotifierItem with a com.canonical.dbusmenu menu, the
protocol Waybar, the KDE/Quickshell trays and most Wayland bars show. Both use
PyGObject (Arch: python-gobject, gtk4). On Omarchy the bar widget does all of
this instead.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

import w_manager as core  # noqa: E402

# ---------------------------------------------------------------- icon

ACCENT = (0xA7, 0xC0, 0x80)
FOREGROUND = (0xD3, 0xC6, 0xAA)
BACKGROUND = (0x2B, 0x31, 0x39)


def render_icon(size: int) -> bytes:
    """The app icon (dark tile, one tall zone, two stacked zones) as ARGB32 in
    network byte order, the format StatusNotifierItem pixmaps use. Drawn with
    3x3 supersampling so it needs no image files or libraries."""
    ss = 3
    out = bytearray()

    def in_rrect(px, py, x0, y0, x1, y1, r):
        if px < x0 or px > x1 or py < y0 or py > y1:
            return False
        cx = min(max(px, x0 + r), x1 - r)
        cy = min(max(py, y0 + r), y1 - r)
        return (px - cx) ** 2 + (py - cy) ** 2 <= r * r

    def stroke(px, py, box, width, r):
        x0, y0, x1, y1 = box
        return in_rrect(px, py, x0, y0, x1, y1, r) and not in_rrect(px, py, x0 + width, y0 + width,
                                                                       x1 - width, y1 - width, max(0.0, r - width))

    s = 256.0
    tile = (8, 8, 248, 248)
    left = (34, 50, 130, 206)
    top = (134, 50, 222, 126)
    bottom = (134, 130, 222, 206)
    for y in range(size):
        for x in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(ss):
                for sx in range(ss):
                    px = (x + (sx + 0.5) / ss) * s / size
                    py = (y + (sy + 0.5) / ss) * s / size
                    color, alpha = None, 0.0
                    if in_rrect(px, py, *tile, 48):
                        color, alpha = BACKGROUND, 1.0
                        if stroke(px, py, left, 12, 14):
                            color = ACCENT
                        elif in_rrect(px, py, *left, 14):
                            color = tuple(int(b + (a - b) * 0.28) for a, b in zip(ACCENT, BACKGROUND))
                        elif stroke(px, py, top, 12, 14) or stroke(px, py, bottom, 12, 14):
                            color = FOREGROUND
                    if color:
                        acc[0] += alpha
                        acc[1] += color[0] * alpha
                        acc[2] += color[1] * alpha
                        acc[3] += color[2] * alpha
            n = ss * ss
            a = acc[0] / n
            if a > 0:
                out += bytes((round(a * 255), round(acc[1] / acc[0]), round(acc[2] / acc[0]), round(acc[3] / acc[0])))
            else:
                out += b"\0\0\0\0"
    return bytes(out)


# ---------------------------------------------------------------- tray icon

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus"><arg name="status" type="s"/></signal>
  </interface>
</node>
"""

MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" name="parentId" direction="in"/>
      <arg type="i" name="recursionDepth" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="u" name="revision" direction="out"/>
      <arg type="(ia{sv}av)" name="layout" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="a(ia{sv})" name="properties" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="name" direction="in"/>
      <arg type="v" name="value" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="eventId" direction="in"/>
      <arg type="v" name="data" direction="in"/>
      <arg type="u" name="timestamp" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" name="events" direction="in"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" name="id" direction="in"/>
      <arg type="b" name="needUpdate" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="ai" name="updatesNeeded" direction="out"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg type="a(ia{sv})" name="updatedProps"/>
      <arg type="a(ia{sas})" name="removedProps"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg type="u" name="revision"/>
      <arg type="i" name="parent"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg type="i" name="id"/>
      <arg type="u" name="timestamp"/>
    </signal>
  </interface>
</node>
"""

ID_SETTINGS, ID_SEP1, ID_LAYOUTS, ID_NEXT, ID_ARRANGE, ID_SEP2, ID_UPDATES, ID_QUIT, ID_KEYS = range(1, 10)
ID_LAYOUT_BASE = 100


def open_settings(page: str = "") -> None:
    core.spawn_detached(core.self_command("settings", "--gtk", *([page] if page else [])))


class Tray:
    def __init__(self):
        self.loop = GLib.MainLoop()
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.revision = 1
        self.snapshot = None
        self.items = {}
        self.pixmaps = [(n, n, render_icon(n)) for n in (22, 32, 48)]
        self._refresh(emit=False)

        sni = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        menu = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self.bus.register_object("/StatusNotifierItem", sni, self._sni_call, self._sni_get, None)
        self.bus.register_object("/MenuBar", menu, self._menu_call, self._menu_get, None)
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        Gio.bus_own_name_on_connection(self.bus, self.name, Gio.BusNameOwnerFlags.NONE, None, None)
        # Register now and again whenever a tray host (re)starts.
        Gio.bus_watch_name_on_connection(self.bus, "org.kde.StatusNotifierWatcher", Gio.BusNameWatcherFlags.NONE,
                                         lambda *a: self._register(), None)
        GLib.timeout_add_seconds(2, self._poll)

    def run(self):
        self.loop.run()

    def _register(self):
        self.bus.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher",
                      "RegisterStatusNotifierItem", GLib.Variant("(s)", (self.name,)), None,
                      Gio.DBusCallFlags.NONE, -1, None, None, None)

    # -- state
    def _refresh(self, emit=True):
        cfg, st = core.load_config(), core.load_state()
        active = core.active_layout(cfg, st)
        snapshot = (active["id"], tuple((l["id"], l["name"]) for l in cfg["layouts"]))
        if snapshot == self.snapshot:
            return
        self.snapshot = snapshot
        self.layouts = cfg["layouts"][:50]
        self.active = active
        self.revision += 1
        if emit:
            self.bus.emit_signal(None, "/MenuBar", "com.canonical.dbusmenu", "LayoutUpdated",
                                 GLib.Variant("(ui)", (self.revision, 0)))
            self.bus.emit_signal(None, "/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewToolTip", None)

    def _poll(self):
        try:
            self._refresh()
        except Exception as e:  # a half-written file; try again next time
            print(f"w-manager: tray: {e}", file=sys.stderr)
        return True

    # -- StatusNotifierItem
    def _sni_get(self, conn, sender, path, iface, prop):
        tip = ("", self.pixmaps, "W_Manager", f"Layout: {self.active['name']}")
        values = {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", "w-manager"),
            "Title": GLib.Variant("s", "W_Manager"),
            "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0),
            "IconName": GLib.Variant("s", ""),
            "IconPixmap": GLib.Variant("a(iiay)", self.pixmaps),
            "OverlayIconName": GLib.Variant("s", ""),
            "AttentionIconName": GLib.Variant("s", ""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", tip),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", "/MenuBar"),
        }
        return values.get(prop)

    def _sni_call(self, conn, sender, path, iface, method, params, invocation):
        if method in ("Activate", "SecondaryActivate"):
            open_settings()
        elif method == "Scroll":
            delta = params.unpack()[0]
            self._run(["layout", "next" if delta > 0 else "prev"])
        invocation.return_value(None)

    # -- dbusmenu
    def _menu_get(self, conn, sender, path, iface, prop):
        return {"Version": GLib.Variant("u", 3), "TextDirection": GLib.Variant("s", "ltr"),
                "Status": GLib.Variant("s", "normal"), "IconThemePath": GLib.Variant("as", [])}.get(prop)

    def _props(self, item_id):
        if item_id == 0:
            return {"children-display": GLib.Variant("s", "submenu")}
        if item_id in (ID_SEP1, ID_SEP2):
            return {"type": GLib.Variant("s", "separator")}
        if item_id == ID_LAYOUTS:
            return {"label": GLib.Variant("s", f"Layout: {self.active['name']}"),
                    "children-display": GLib.Variant("s", "submenu")}
        if item_id >= ID_LAYOUT_BASE:
            lay = self.layouts[item_id - ID_LAYOUT_BASE]
            return {"label": GLib.Variant("s", lay["name"].replace("_", "__")),
                    "toggle-type": GLib.Variant("s", "radio"),
                    "toggle-state": GLib.Variant("i", 1 if lay["id"] == self.active["id"] else 0)}
        labels = {ID_SETTINGS: "Settings…", ID_KEYS: "Key binds…", ID_NEXT: "Next layout", ID_ARRANGE: "Arrange windows",
                  ID_UPDATES: "Check for updates…", ID_QUIT: "Quit tray icon"}
        return {"label": GLib.Variant("s", labels[item_id])}

    def _children(self, item_id):
        if item_id == 0:
            return [ID_SETTINGS, ID_KEYS, ID_SEP1, ID_LAYOUTS, ID_NEXT, ID_ARRANGE, ID_SEP2, ID_UPDATES, ID_QUIT]
        if item_id == ID_LAYOUTS:
            return [ID_LAYOUT_BASE + i for i in range(len(self.layouts))]
        return []

    def _valid(self, item_id):
        return item_id in (0, ID_SETTINGS, ID_KEYS, ID_SEP1, ID_LAYOUTS, ID_NEXT, ID_ARRANGE, ID_SEP2, ID_UPDATES,
                           ID_QUIT) or ID_LAYOUT_BASE <= item_id < ID_LAYOUT_BASE + len(self.layouts)

    def _node(self, item_id, depth):
        kids = []
        if depth != 0:
            kids = [GLib.Variant("(ia{sv}av)", self._node(k, depth - 1)) for k in self._children(item_id)]
        return (item_id, self._props(item_id), kids)

    def _menu_call(self, conn, sender, path, iface, method, params, invocation):
        args = params.unpack()
        if method == "GetLayout":
            parent, depth = args[0], args[1]
            if not self._valid(parent):
                parent = 0
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self.revision, self._node(parent, depth))))
        elif method == "GetGroupProperties":
            ids = [i for i in args[0] if self._valid(i)] or [0] + self._children(0)
            invocation.return_value(GLib.Variant("(a(ia{sv}))", ([(i, self._props(i)) for i in ids],)))
        elif method == "GetProperty":
            value = self._props(args[0]).get(args[1]) if self._valid(args[0]) else None
            invocation.return_value(GLib.Variant("(v)", (value or GLib.Variant("s", ""),)))
        elif method == "Event":
            if args[1] == "clicked":
                GLib.idle_add(self._clicked, args[0])
            invocation.return_value(None)
        elif method == "EventGroup":
            for item_id, event, _data, _ts in args[0]:
                if event == "clicked":
                    GLib.idle_add(self._clicked, item_id)
            invocation.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            self._poll()
            invocation.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            self._poll()
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            invocation.return_value(None)

    def _clicked(self, item_id):
        if item_id == ID_SETTINGS:
            open_settings()
        elif item_id == ID_UPDATES:
            open_settings("updates")
        elif item_id == ID_KEYS:
            open_settings("keys")
        elif item_id == ID_NEXT:
            self._run(["layout", "next"])
        elif item_id == ID_ARRANGE:
            self._run(["arrange"])
        elif item_id == ID_QUIT:
            self.loop.quit()
        elif self._valid(item_id) and item_id >= ID_LAYOUT_BASE:
            self._run(["layout", "set", self.layouts[item_id - ID_LAYOUT_BASE]["id"]])
        return False

    def _run(self, args):
        try:
            core.run_action(args)
        except SystemExit as e:
            print(e, file=sys.stderr)
        self._poll()


def run_tray():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    # One tray icon per session.
    reply = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                          "RequestName", GLib.Variant("(su)", (core.APP_ID + ".Tray", 4)),  # DO_NOT_QUEUE
                          GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, -1, None)
    if reply.unpack()[0] not in (1, 4):  # PRIMARY_OWNER / ALREADY_OWNER
        print("w-manager: the tray icon is already running", file=sys.stderr)
        return
    Tray().run()


# ---------------------------------------------------------------- settings window


def keys_from_conf():
    """(keys, action) pairs from ~/.config/hypr/w-manager.conf, as bound."""
    path = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "hypr",
                        "w-manager.conf")
    pairs = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\s*bind[a-z]*\s*=\s*([^,]*),\s*([^,]+),\s*([^,]+),?\s*(.*)$", line)
                if not m:
                    continue
                mods, key, dispatcher, arg = (x.strip() for x in m.groups())
                key = {"left": "←", "right": "→", "up": "↑", "down": "↓"}.get(key, key)
                key = re.sub(r"code:1([0-8])", lambda c: str(int(c.group(1)) + 1), key)
                combo = " + ".join([p.capitalize() for p in mods.split()] + [key.upper() if len(key) == 1 else key])
                action = arg.replace("$wm ", "") if dispatcher == "exec" else dispatcher
                pairs.append((combo, action))
    except OSError:
        pass
    return pairs, path


def run_settings():
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    page = next((a for a in sys.argv[2:] if a in ("layouts", "auto", "monitors", "general", "keys", "updates")), "layouts")

    class Settings(Gtk.Application):
        def __init__(self):
            super().__init__(application_id=core.APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
            self.window = None

        def do_activate(self):
            if not self.window:
                self.window = self.build()
            self.window.present()

        # ---- window
        def build(self):
            win = Gtk.ApplicationWindow(application=self, title="W_Manager settings")
            # Compact enough for a 1280x720 screen; every page scrolls.
            win.set_default_size(580, 480)
            self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
            header = Gtk.HeaderBar()
            header.set_title_widget(Gtk.StackSwitcher(stack=self.stack))
            keys_btn = Gtk.Button(icon_name="input-keyboard-symbolic", tooltip_text="Key binds")
            keys_btn.connect("clicked", lambda b: self.stack.set_visible_child_name("keys"))
            header.pack_end(keys_btn)
            win.set_titlebar(header)
            for name, title, build in (("layouts", "Layouts", self.layouts_page),
                                       ("auto", "Auto arrange", self.auto_page),
                                       ("monitors", "Monitors", self.monitors_page),
                                       ("general", "General", self.general_page),
                                       ("keys", "Keys", self.keys_page),
                                       ("updates", "Updates", self.updates_page)):
                scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                              margin_start=12, margin_end=12)
                build(box)
                scroller.set_child(box)
                self.stack.add_titled(scroller, name, title)
            self.stack.set_visible_child_name(page)
            win.set_child(self.stack)
            if page == "updates":
                GLib.idle_add(self.check_updates)
            css = Gtk.CssProvider()
            css.load_from_string(".dim { opacity: 0.6; } .error { color: #e06c75; } .title-1 { font-size: 1.3em; font-weight: bold; }")
            Gtk.StyleContext.add_provider_for_display(win.get_display(), css,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            return win

        @staticmethod
        def label(text, *classes, wrap=False, xalign=0.0):
            l = Gtk.Label(label=text, xalign=xalign, wrap=wrap)
            for c in classes:
                l.add_css_class(c)
            return l

        def run_cli(self, args, error_label=None):
            try:
                core.run_action(args)
                return True
            except SystemExit as e:
                if error_label:
                    error_label.set_text(str(e.code or ""))
                return False

        # ---- layouts
        def layouts_page(self, box):
            self.lay_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            self.lay_list.add_css_class("boxed-list")
            self.lay_list.connect("row-activated", self.on_layout_row)
            frame = Gtk.Frame()
            frame.set_child(self.lay_list)
            box.append(frame)

            row = Gtk.Box(spacing=8)
            arrange = Gtk.Button(label="Arrange windows now")
            arrange.connect("clicked", lambda b: self.run_cli(["arrange"]))
            restore = Gtk.Button(label="Normal size",
                                 tooltip_text="Every window of the workspace back to its normal size (Alt+R does one)")
            restore.connect("clicked", lambda b: self.restore_all())
            row.append(arrange)
            row.append(restore)
            box.append(row)

            box.append(self.label("New layout", "title-1"))
            row = Gtk.Box(spacing=8)
            self.new_name = Gtk.Entry(placeholder_text="Name", width_chars=14)
            self.new_spec = Gtk.Entry(placeholder_text="cols 60 40", hexpand=True)
            add = Gtk.Button(label="Add")
            add.add_css_class("suggested-action")
            add.connect("clicked", self.on_add)
            self.new_spec.connect("activate", self.on_add)
            for w in (self.new_name, self.new_spec, add):
                row.append(w)
            box.append(row)
            box.append(self.label("cols 60 40 · rows 50 50 · grid 3x2 · main 60 3 · main-right 65 2", "dim"))
            self.lay_error = self.label("", "error", wrap=True)
            box.append(self.lay_error)
            self.fill_layouts()

        def fill_layouts(self):
            while (child := self.lay_list.get_first_child()) is not None:
                self.lay_list.remove(child)
            cfg, st = core.load_config(), core.load_state()
            active = core.active_layout(cfg, st)["id"]
            for lay in cfg["layouts"]:
                row = Gtk.ListBoxRow(activatable=True)
                row.layout_id = lay["id"]
                h = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=10, margin_end=10)
                area = Gtk.DrawingArea(content_width=72, content_height=44)
                area.set_draw_func(self.draw_zones, (lay["zones"], lay["id"] == active))
                h.append(area)
                v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
                v.append(self.label(lay["name"]))
                v.append(self.label(lay.get("spec") or f"{len(lay['zones'])} zones", "dim"))
                h.append(v)
                if lay["id"] == active:
                    h.append(Gtk.Image(icon_name="object-select-symbolic"))
                delete = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                                    tooltip_text="Remove layout")
                delete.add_css_class("flat")
                delete.set_sensitive(len(cfg["layouts"]) > 1)
                delete.connect("clicked", self.on_remove, lay["id"])
                h.append(delete)
                row.set_child(h)
                self.lay_list.append(row)

        def draw_zones(self, area, cr, width, height, data):
            zones, active = data
            fg = area.get_color()
            accent = (0xA7 / 255, 0xC0 / 255, 0x80 / 255)
            stroke = accent if active else (fg.red, fg.green, fg.blue)
            for x, y, w, h in zones:
                rx, ry = x * width + 2, y * height + 2
                rw, rh = max(1, w * width - 4), max(1, h * height - 4)
                cr.rectangle(rx, ry, rw, rh)
                cr.set_source_rgba(*accent, 0.22 if active else 0.0)
                cr.fill_preserve()
                cr.set_source_rgba(*stroke, 1.0)
                cr.set_line_width(1.5)
                cr.stroke()

        def on_layout_row(self, listbox, row):
            if self.run_cli(["layout", "set", row.layout_id], self.lay_error):
                self.fill_layouts()

        def on_remove(self, button, lid):
            if self.run_cli(["layout", "remove", lid], self.lay_error):
                self.fill_layouts()

        def on_add(self, *_):
            name, spec = self.new_name.get_text().strip(), self.new_spec.get_text().strip()
            if not name or not spec:
                self.lay_error.set_text("Give the layout a name and a spec.")
                return
            try:
                core.parse_spec(spec)
            except (ValueError, IndexError) as e:
                self.lay_error.set_text(str(e))
                return
            self.lay_error.set_text("")
            if self.run_cli(["layout", "add", name, spec], self.lay_error):
                self.new_name.set_text("")
                self.new_spec.set_text("")
                self.fill_layouts()

        # ---- monitors
        def monitors_page(self, box):
            self.mon_box = box
            self.mon_pick = ""
            self.mon_left = 0
            self.mon_tick = None
            self.load_monitors()

        def load_monitors(self):
            import wm_monitors as mon
            try:
                self.mon_state = mon.state()
                self.mon_drafts = mon.drafts(self.mon_state)
                self.mon_error = ""
            except (mon.MonitorError, SystemExit) as e:
                self.mon_state, self.mon_drafts, self.mon_error = None, [], str(e)
            pend = self.mon_state and self.mon_state["pending"]
            self.mon_left = pend["left"] if pend else 0
            if self.mon_left and not self.mon_tick:
                self.mon_tick = GLib.timeout_add_seconds(1, self.monitor_tick)
            self.fill_monitors()
            return False

        def monitor_tick(self):
            self.mon_left -= 1
            if self.mon_left <= 0:
                self.mon_tick = None
                GLib.timeout_add(1200, self.load_monitors)
                return False
            if hasattr(self, "mon_question"):
                self.mon_question.set_text(f"Keep these settings? The old ones come back in {self.mon_left} s.")
            return True

        def fill_monitors(self):
            import wm_monitors as mon
            box = self.mon_box
            while (child := box.get_first_child()) is not None:
                box.remove(child)
            error = self.label(self.mon_error, "error", wrap=True)
            st, ds = self.mon_state, self.mon_drafts
            if not st or not ds:
                box.append(self.label("No monitors found.", "dim"))
                box.append(error)
                return
            feats = st["features"]
            d = next((x for x in ds if x["name"] == self.mon_pick), None) or \
                next((x for x in ds if x["enabled"]), ds[0])
            self.mon_pick = d["name"]
            redraw = lambda *a: GLib.idle_add(self.fill_monitors)

            def dropdown(items, current, on_pick):
                dd = Gtk.DropDown(model=Gtk.StringList.new([t for _, t in items]), hexpand=True)
                values = [v for v, _ in items]
                dd.set_selected(values.index(current) if current in values else 0)

                def picked(w, p):
                    v = values[w.get_selected()]
                    if v != current:
                        on_pick(v)
                        redraw()

                dd.connect("notify::selected", picked)
                return dd

            # Which monitor
            pick = Gtk.Box(spacing=0)
            pick.add_css_class("linked")
            first = None
            for x in ds:
                b = Gtk.ToggleButton(label=x["name"] + ("" if x["enabled"] else " (off)"),
                                     active=x is d, group=first, tooltip_text=x["label"])
                first = first or b
                b.connect("toggled", lambda b, n=x["name"]: b.get_active() and n != self.mon_pick
                          and (setattr(self, "mon_pick", n), redraw()))
                pick.append(b)
            box.append(pick)
            box.append(self.label(d["label"], "dim"))

            grid = Gtk.Grid(column_spacing=12, row_spacing=6)
            row = 0

            def add(text, widget):
                nonlocal row
                grid.attach(self.label(text), 0, row, 1, 1)
                grid.attach(widget, 1, row, 1, 1)
                row += 1

            if feats["enable"] == "all" or (feats["enable"] == "internal" and d["internal"]):
                sw = Gtk.Switch(active=d["enabled"], halign=Gtk.Align.START)
                sw.connect("notify::active", lambda s, p: (d.__setitem__("enabled", s.get_active()), redraw()))
                add("On", sw)
            if d["enabled"]:
                sizes = [(f'{m["width"]}x{m["height"]}', f'{m["width"]} × {m["height"]}') for m in d["modes"]]
                add("Resolution", dropdown(sizes, f'{d["width"]}x{d["height"]}',
                                           lambda v: mon.set_size(d, *map(int, v.split("x")))))
                add("Refresh rate", dropdown([(r, f"{r:g} Hz") for r in mon.rates_for(d)], d["refresh"],
                                             lambda v: d.__setitem__("refresh", v)))
                if feats["scale"]:
                    scales = list(mon.SCALES)
                    near = next((x for x in scales if abs(x - d["scale"]) < 0.002), None)
                    if near is None:
                        scales.insert(0, d["scale"])
                        near = d["scale"]
                    add("Scale", dropdown([(x, f"{round(x * 100)} %") for x in scales], near,
                                          lambda v: d.__setitem__("scale", v)))
                add("Rotation", dropdown(mon.ROTATIONS, d["transform"], lambda v: d.__setitem__("transform", v)))
                add("Position", dropdown(mon.pos_options(ds, d), d["pos"],
                                         lambda v: (d.__setitem__("pos", v), d.__setitem__("offset", 0))))
                if d["pos"] == "xy":
                    xy = Gtk.Box(spacing=8)
                    for key in ("x", "y"):
                        spin = Gtk.SpinButton.new_with_range(-20000, 20000, 10)
                        spin.set_value(d[key])
                        spin.connect("value-changed", lambda s, k=key: d.__setitem__(k, int(s.get_value())))
                        xy.append(self.label(key.upper()))
                        xy.append(spin)
                    add("", xy)
                if feats["primary"]:
                    chk = Gtk.CheckButton(label="Main monitor", active=d["primary"])

                    def primary(c):
                        for o in ds:
                            o["primary"] = False
                        d["primary"] = c.get_active()

                    chk.connect("toggled", primary)
                    add("", chk)
            box.append(grid)

            if self.mon_left > 0:
                bar = Gtk.Box(spacing=8)
                self.mon_question = self.label(f"Keep these settings? The old ones come back in {self.mon_left} s.",
                                               wrap=True)
                self.mon_question.set_hexpand(True)
                keep = Gtk.Button(label="Keep")
                keep.add_css_class("suggested-action")
                back = Gtk.Button(label="Go back")

                def answer(keep_it):
                    if keep_it:
                        mon.keep()
                    else:
                        try:
                            mon.revert()
                        except mon.MonitorError as e:
                            self.mon_error = str(e)
                    if self.mon_tick:
                        GLib.source_remove(self.mon_tick)
                        self.mon_tick = None
                    GLib.timeout_add(700, self.load_monitors)

                keep.connect("clicked", lambda b: answer(True))
                back.connect("clicked", lambda b: answer(False))
                for w in (self.mon_question, keep, back):
                    bar.append(w)
                box.append(bar)
            else:
                buttons = Gtk.Box(spacing=8)
                apply = Gtk.Button(label="Apply")
                apply.add_css_class("suggested-action")
                undo = Gtk.Button(label="Undo edits")

                def do_apply(b):
                    try:
                        mon.apply(mon.to_changes(ds, feats))
                        self.mon_error = ""
                    except mon.MonitorError as e:
                        self.mon_error = str(e)
                    GLib.timeout_add(700, self.load_monitors)

                apply.connect("clicked", do_apply)
                undo.connect("clicked", lambda b: self.load_monitors())
                buttons.append(apply)
                buttons.append(undo)
                box.append(buttons)
            box.append(error)
            box.append(self.label(mon.store_text(st["store"]), "dim", wrap=True))

        # ---- auto arrange
        def auto_page(self, box):
            self.auto_box = box
            self.fill_auto()

        def fill_auto(self):
            box = self.auto_box
            while (child := box.get_first_child()) is not None:
                box.remove(child)
            cfg = core.load_config()
            auto = cfg["auto"]
            error = self.label("", "error", wrap=True)

            def apply(args):
                if self.run_cli(["auto", *args], error):
                    GLib.idle_add(self.fill_auto)

            def switch_row(text, help_text, active, args_for):
                r = Gtk.Box(spacing=10)
                v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
                v.append(self.label(text))
                v.append(self.label(help_text, "dim", wrap=True))
                r.append(v)
                sw = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
                sw.connect("notify::active", lambda s, p: apply(args_for(s.get_active())))
                r.append(sw)
                box.append(r)

            switch_row("Arrange windows as they open",
                       "A new window goes into the next zone, starting from the left of the screen.",
                       auto["enabled"], lambda on: ["on" if on else "off"])
            if not auto["enabled"]:
                box.append(error)
                return

            mode = Gtk.Box(spacing=0)
            mode.add_css_class("linked")
            by_count = Gtk.ToggleButton(label="By window count", active=auto["mode"] == "count")
            by_active = Gtk.ToggleButton(label="Active layout (Alt+L)", group=by_count,
                                         active=auto["mode"] == "active")
            by_count.connect("toggled", lambda b: b.get_active() and auto["mode"] != "count" and apply(["mode", "count"]))
            by_active.connect("toggled", lambda b: b.get_active() and auto["mode"] != "active" and apply(["mode", "active"]))
            mode.append(by_count)
            mode.append(by_active)
            box.append(mode)

            if auto["mode"] == "count":
                options = [(l["id"], l["name"]) for l in cfg["layouts"]] + [("full", "Maximized")]
                names = Gtk.StringList.new([name for _, name in options])
                grid = Gtk.Grid(column_spacing=12, row_spacing=6)
                steps = list(auto["steps"])
                for i, lid in enumerate(steps):
                    n = i + 1
                    text = f"{n}+ windows" if i == len(steps) - 1 else f"{n} window" + ("s" if n > 1 else "")
                    grid.attach(self.label(text), 0, i, 1, 1)
                    dd = Gtk.DropDown(model=names, hexpand=True)
                    ids = [x for x, _ in options]
                    dd.set_selected(ids.index(lid) if lid in ids else 0)

                    def changed(d, p, i=i, ids=ids):
                        new = list(steps)
                        new[i] = ids[d.get_selected()]
                        if new != steps:
                            apply(["steps", *new])

                    dd.connect("notify::selected", changed)
                    grid.attach(dd, 1, i, 1, 1)
                box.append(grid)
                row = Gtk.Box(spacing=8)
                add = Gtk.Button(label="Add a row", sensitive=len(steps) < core.MAX_STEPS)
                add.connect("clicked", lambda b: apply(["steps", *steps, steps[-1]]))
                rem = Gtk.Button(label="Remove last row", sensitive=len(steps) > 1)
                rem.connect("clicked", lambda b: apply(["steps", *steps[:-1]]))
                row.append(add)
                row.append(rem)
                box.append(row)
                box.append(self.label("The layout for each number of windows; the last row is used for more "
                                      "windows. Maximized = one window over the whole screen.", "dim", wrap=True))
            else:
                box.append(self.label("Always the active layout; windows past the last zone start again at "
                                      "zone 1.", "dim", wrap=True))

            switch_row("Rearrange when a window closes", "The other windows fill the gap it leaves.",
                       auto["on_close"], lambda on: ["on-close", "on" if on else "off"])

            box.append(self.label("Apps to leave alone (window class, comma separated)"))
            row = Gtk.Box(spacing=8)
            exclude = Gtk.Entry(text=", ".join(auto["exclude"]), hexpand=True, placeholder_text="e.g. gimp, steam")
            save = Gtk.Button(label="Save")

            def save_exclude(*_):
                apply(["exclude", *[x.strip() for x in exclude.get_text().split(",") if x.strip()]])

            exclude.connect("activate", save_exclude)
            save.connect("clicked", save_exclude)
            row.append(exclude)
            row.append(save)
            box.append(row)
            box.append(self.label("Dialogs and windows that open floating are never moved. "
                                  "`hyprctl clients` shows the class of each window.", "dim", wrap=True))
            box.append(error)

        # ---- general
        def general_page(self, box):
            cfg = core.load_config()
            gap = cfg.get("gap", "auto")
            row = Gtk.Box(spacing=10)
            row.append(self.label("Gap between zones (px)", xalign=0))
            self.gap = Gtk.SpinButton.new_with_range(0, 200, 1)
            self.gap.set_value(gap if isinstance(gap, (int, float)) else 10)
            self.gap_auto = Gtk.CheckButton(label="Same as Hyprland's gaps_out",
                                            active=not isinstance(gap, (int, float)))
            self.gap.set_sensitive(not self.gap_auto.get_active())
            self.gap.connect("value-changed", self.save_gap)
            self.gap_auto.connect("toggled", self.save_gap)
            row.append(self.gap)
            row.append(self.gap_auto)
            box.append(row)

            for text, active, handler in (
                ("Show a notification when the layout changes", bool(cfg.get("notify", True)),
                 lambda s, p: core.set_option("notify", s.get_active())),
                ("Show the tray icon when Hyprland starts", bool(cfg.get("tray", True)),
                 lambda s, p: core.set_option("tray", s.get_active())),
            ):
                r = Gtk.Box(spacing=10)
                r.append(self.label(text, xalign=0))
                r.get_first_child().set_hexpand(True)
                sw = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
                sw.connect("notify::active", handler)
                r.append(sw)
                box.append(r)

            box.append(Gtk.Separator())
            box.append(self.label(f"Layouts file: {core.config_path()}", "dim", wrap=True))
            open_btn = Gtk.Button(label="Open layouts file", halign=Gtk.Align.START)
            open_btn.connect("clicked", lambda b: self.open_path(core.config_path()))
            box.append(open_btn)

        def save_gap(self, *_):
            auto = self.gap_auto.get_active()
            self.gap.set_sensitive(not auto)
            core.set_option("gap", "auto" if auto else int(self.gap.get_value()))

        @staticmethod
        def open_path(path):
            Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None)

        def restore_all(self):
            # Every window of the workspace this window is on.
            self.run_cli(["restore", "all"])

        # ---- keys
        def keys_page(self, box):
            pairs, path = keys_from_conf()
            if not pairs:
                box.append(self.label(f"No keys found in {path}. Run linux/install.sh to add them.", wrap=True))
                return
            grid = Gtk.Grid(column_spacing=24, row_spacing=6)
            for i, (combo, action) in enumerate(pairs):
                k = self.label(combo)
                k.add_css_class("monospace")
                grid.attach(k, 0, i, 1, 1)
                grid.attach(self.label(action, "dim"), 1, i, 1, 1)
            box.append(grid)
            box.append(Gtk.Separator())
            box.append(self.label(f"The keys are Hyprland binds in {path}. Edit that file, then reload Hyprland. "
                                  "It is replaced on update, so put lasting changes in hyprland.conf.", "dim",
                                  wrap=True))
            row = Gtk.Box(spacing=8)
            open_btn = Gtk.Button(label="Open keys file")
            open_btn.connect("clicked", lambda b: self.open_path(path))
            reload_btn = Gtk.Button(label="Reload Hyprland")
            reload_btn.connect("clicked", lambda b: subprocess.run(["hyprctl", "reload"], capture_output=True))
            row.append(open_btn)
            row.append(reload_btn)
            box.append(row)

        # ---- updates
        def updates_page(self, box):
            box.append(self.label(f"Installed version: {core.VERSION}", "title-1"))
            self.upd_status = self.label(f"Updates come from the releases of github.com/{core.REPO}.", wrap=True)
            box.append(self.upd_status)
            row = Gtk.Box(spacing=8)
            self.check_btn = Gtk.Button(label="Check for updates")
            self.check_btn.connect("clicked", lambda b: self.check_updates())
            self.update_btn = Gtk.Button(label="Update now", sensitive=False)
            self.update_btn.add_css_class("suggested-action")
            self.update_btn.connect("clicked", lambda b: self.install_update())
            row.append(self.check_btn)
            row.append(self.update_btn)
            box.append(row)
            self.notes = self.label("", "dim", wrap=True)
            self.notes.set_selectable(True)
            box.append(self.notes)

            box.append(Gtk.Separator())
            box.append(self.label("GitHub token (the repository is private)", "title-1"))
            trow = Gtk.Box(spacing=8)
            self.token = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True)
            save = Gtk.Button(label="Save")
            save.connect("clicked", lambda b: self.save_token(False))
            clear = Gtk.Button(label="Clear")
            clear.connect("clicked", lambda b: self.save_token(True))
            for w in (self.token, save, clear):
                trow.append(w)
            box.append(trow)
            self.token_status = self.label(self.token_text(), "dim", wrap=True)
            box.append(self.token_status)
            self.update_info = None

        @staticmethod
        def token_text():
            return {"saved": "A token is saved.", "env": "Using W_MANAGER_GITHUB_TOKEN.",
                    "gh": "Using the GitHub CLI login (gh)."}.get(
                core.token_source(),
                "No token. Log in with `gh auth login`, or create a fine-grained token with read access to "
                "Contents of eudunitrwe/w-manager and save it here.")

        def save_token(self, clear):
            try:
                core.token_set("" if clear else self.token.get_text())
                self.token.set_text("")
                self.token_status.set_text(self.token_text())
            except ValueError as e:
                self.token_status.set_text(str(e))

        def in_thread(self, work, done):
            def runner():
                try:
                    result, error = work(), None
                except core.UpdateError as e:
                    result, error = None, str(e)
                except Exception as e:
                    result, error = None, f"{type(e).__name__}: {e}"
                GLib.idle_add(done, result, error)
            threading.Thread(target=runner, daemon=True).start()

        def check_updates(self):
            self.check_btn.set_sensitive(False)
            self.upd_status.set_text("Checking…")

            def done(info, error):
                self.check_btn.set_sensitive(True)
                if error:
                    self.upd_status.set_text(error)
                    return False
                self.update_info = info
                if info["newer"]:
                    self.upd_status.set_text(f"Version {info['latest']} is available.")
                    self.update_btn.set_sensitive(True)
                else:
                    self.upd_status.set_text(f"Up to date ({info['latest']} is the latest).")
                self.notes.set_text(info["notes"])
                return False

            self.in_thread(core.update_check, done)
            return False

        def install_update(self):
            self.update_btn.set_sensitive(False)
            self.check_btn.set_sensitive(False)
            self.upd_status.set_text("Updating…")

            def done(msg, error):
                self.check_btn.set_sensitive(True)
                if error:
                    self.upd_status.set_text(error)
                else:
                    self.upd_status.set_text(f"W_Manager {msg}. Close and reopen this window to use it.")
                return False

            self.in_thread(lambda: core.update_install(self.update_info), done)

    Settings().run([sys.argv[0]])
