"""The resident process: one GTK window per file, driven over D-Bus.

It starts with the first file and exits when the last window is closed.
"""

import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2  # noqa: E402

try:
    gi.require_version("GdkX11", "3.0")
    from gi.repository import GdkX11  # noqa: E402
except (ValueError, ImportError):
    GdkX11 = None

from . import ipc  # noqa: E402
from .page import page  # noqa: E402
from .render import render, window_title  # noqa: E402

MARKDOWN_SUFFIXES = {".md", ".markdown", ".mdown", ".mkd", ".mdwn"}


def read_document(path):
    """Return (rendered, error message)."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as error:
        return None, f"cannot read {path.name}: {error.strerror}"
    return render(text), None


def is_x11(display):
    return GdkX11 is not None and isinstance(display, GdkX11.X11Display)


def root_cardinal(name):
    """Read a numeric root window property, such as the current workspace."""
    from Xlib import X, display

    connection = display.Display()
    try:
        prop = connection.screen().root.get_full_property(
            connection.intern_atom(name), X.AnyPropertyType
        )
        return int(prop.value[0]) if prop else None
    finally:
        connection.close()


class Viewer(Gtk.Window):
    def __init__(self, app, path):
        super().__init__()
        self.app = app
        self.path = path
        self.pending = []  # callbacks waiting for the first render
        self.loaded = False
        self.reload_source = None

        self.set_default_size(900, 1000)
        self.set_icon_name("text-x-generic")

        settings = WebKit2.Settings()
        # Scripts written in a document never run; ours (scroll, reload) do.
        settings.set_enable_javascript_markup(False)
        settings.set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.NEVER)
        settings.set_enable_page_cache(False)
        self.web = WebKit2.WebView(web_context=app.context, settings=settings)
        self.web.connect("load-changed", self.on_load_changed)
        self.web.connect("decide-policy", self.on_decide_policy)
        self.web.connect("web-process-terminated", self.on_web_process_terminated)

        self.search = Gtk.SearchEntry()
        self.search.connect("search-changed", self.on_search_changed)
        self.search.connect("activate", lambda _: self.web.get_find_controller().search_next())
        self.search.connect("stop-search", lambda _: self.close_search())
        self.search_bar = Gtk.SearchBar()
        self.search_bar.add(self.search)
        self.search_bar.connect_entry(self.search)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(self.search_bar, False, False, 0)
        box.pack_start(self.web, True, True, 0)
        self.add(box)
        box.show_all()

        self.connect("key-press-event", self.on_key)
        self.connect("destroy", self.on_destroy)

        # Watches the path, so a file replaced by rename is still followed.
        self.monitor = Gio.File.new_for_path(str(path)).monitor_file(
            Gio.FileMonitorFlags.WATCH_MOVES, None
        )
        self.monitor.connect("changed", self.on_file_changed)
        self.load()

    # -- content

    def load(self):
        rendered, error = read_document(self.path)
        if error:
            body, heading = f"<p>{GLib.markup_escape_text(error)}</p>", None
        else:
            body, heading = rendered.body, rendered.heading
        title = window_title(self.path.name, heading)
        self.set_title(title)
        self.loaded = False
        self.web.load_html(page(title, body), self.base_uri())

    def refresh(self):
        """Swap the content in place, which keeps the scroll position."""
        self.reload_source = None
        rendered, error = read_document(self.path)
        if error:
            return False  # deleted or being rewritten: keep what is on screen
        if not self.loaded:
            self.load()
            return False
        title = window_title(self.path.name, rendered.heading)
        self.set_title(title)
        self.run_script(
            f"document.title = {json.dumps(title)};"
            f"document.querySelector('main').innerHTML = {json.dumps(rendered.body)};"
        )
        return False

    def base_uri(self):
        return Gio.File.new_for_path(str(self.path)).get_uri()

    def run_script(self, script):
        self.web.run_javascript(script, None, None, None)

    def scroll_to(self, anchor):
        self.run_script(
            f"const e = document.getElementById({json.dumps(anchor)});"
            "if (e) e.scrollIntoView(); else window.scrollTo(0, 0);"
        )

    def when_ready(self, callback):
        if self.loaded:
            callback()
        else:
            self.pending.append(callback)

    # -- signals

    def on_load_changed(self, _web, event):
        if event == WebKit2.LoadEvent.FINISHED:
            self.loaded = True
            pending, self.pending = self.pending, []
            for callback in pending:
                callback()

    def on_file_changed(self, *_args):
        if self.reload_source:
            GLib.source_remove(self.reload_source)
        self.reload_source = GLib.timeout_add(200, self.refresh)

    def on_web_process_terminated(self, *_args):
        print(f"web process died, reloading {self.path}", file=sys.stderr, flush=True)
        GLib.timeout_add(500, lambda: self.load() or False)

    def on_decide_policy(self, _web, decision, kind):
        if kind == WebKit2.PolicyDecisionType.RESPONSE:
            return False
        action = decision.get_navigation_action()
        uri = action.get_request().get_uri()
        clicked = action.get_navigation_type() == WebKit2.NavigationType.LINK_CLICKED
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION and not clicked:
            # Our own load_html. Anything else (a meta refresh, say) is refused.
            if uri == self.base_uri():
                return False
            decision.ignore()
            return True
        decision.ignore()
        self.follow(uri)
        return True

    def follow(self, uri):
        target, _, anchor = uri.partition("#")
        anchor = unquote(anchor)
        if target == self.base_uri():
            self.scroll_to(anchor)
            return
        scheme = GLib.uri_parse_scheme(uri)
        if scheme in ("http", "https", "mailto"):
            self.show_uri(uri)
        elif scheme == "file":
            local = Gio.File.new_for_uri(target.partition("?")[0]).get_path()
            if local:
                self.open_local(Path(local), anchor)

    def open_local(self, path, anchor):
        if not path.exists():
            self.complain(f"File not found:\n{path}")
        elif path.is_file() and path.suffix.lower() in MARKDOWN_SUFFIXES:
            viewer, _ = self.app.open(path.resolve(), None)
            if anchor:
                viewer.when_ready(lambda: viewer.scroll_to(anchor))
        elif path.is_file() and (os.access(path, os.X_OK) or path.suffix == ".desktop"):
            self.complain(f"Not opening an executable file from a link:\n{path}")
        else:
            self.show_uri(path.as_uri())

    def show_uri(self, uri):
        try:
            Gtk.show_uri_on_window(self, uri, Gtk.get_current_event_time())
        except GLib.Error as error:
            self.complain(error.message)

    def complain(self, message):
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.CLOSE,
            text=message,
        )
        dialog.connect("response", lambda d, _: d.destroy())
        dialog.show()

    # -- keyboard

    def on_key(self, _window, event):
        key = Gdk.keyval_name(Gdk.keyval_to_lower(event.keyval))
        if key == "Escape" and self.search_bar.get_search_mode():
            self.close_search()
            return True
        if not event.state & Gdk.ModifierType.CONTROL_MASK:
            return False
        zoom = self.web.get_zoom_level()
        if key in ("w", "q"):
            self.close()
        elif key in ("plus", "equal", "KP_Add"):
            self.web.set_zoom_level(min(zoom * 1.1, 4.0))
        elif key in ("minus", "KP_Subtract"):
            self.web.set_zoom_level(max(zoom / 1.1, 0.4))
        elif key in ("0", "KP_0"):
            self.web.set_zoom_level(1.0)
        elif key == "r":
            self.load()
        elif key == "p":
            WebKit2.PrintOperation(web_view=self.web).run_dialog(self)
        elif key == "f":
            self.search_bar.set_search_mode(True)
            self.search.grab_focus()
        else:
            return False
        return True

    def on_search_changed(self, entry):
        finder = self.web.get_find_controller()
        text = entry.get_text()
        if text:
            options = WebKit2.FindOptions.CASE_INSENSITIVE | WebKit2.FindOptions.WRAP_AROUND
            finder.search(text, options, 1000)
        else:
            finder.search_finish()

    def close_search(self):
        self.web.get_find_controller().search_finish()
        self.search_bar.set_search_mode(False)
        self.web.grab_focus()

    def on_destroy(self, _window):
        self.monitor.cancel()
        if self.reload_source:
            GLib.source_remove(self.reload_source)
        self.app.forget(self)


class App:
    def __init__(self):
        self.viewers = {}  # resolved path -> Viewer
        self.context = WebKit2.WebContext.new_ephemeral()
        self.context.set_cache_model(WebKit2.CacheModel.DOCUMENT_VIEWER)

    def open(self, path, workspace):
        """Show a file. Return (viewer, whether it was already open).

        workspace is a zero-based index, or None for the current one.
        """
        viewer = self.viewers.get(path)
        raised = viewer is not None
        if not raised:
            viewer = self.viewers[path] = Viewer(self, path)
        self.place(viewer, workspace)
        return viewer, raised

    def place(self, viewer, workspace):
        if not is_x11(viewer.get_display()):
            viewer.present()
            return
        viewer.realize()
        window = viewer.get_window()
        current = root_cardinal("_NET_CURRENT_DESKTOP")
        wanted = current if workspace is None else workspace
        elsewhere = wanted is not None and wanted != current
        # A window sent to another workspace must not drag the user there.
        viewer.set_focus_on_map(not elsewhere)
        if wanted is not None:
            window.move_to_desktop(wanted)
            if not viewer.get_mapped():
                # Mutter ignores the request made before the window is mapped.
                self.move_when_mapped(viewer, wanted)
        if elsewhere:
            viewer.show()
        else:
            viewer.present_with_time(GdkX11.x11_get_server_time(window))

    def move_when_mapped(self, viewer, workspace):
        def moved(widget, _event):
            widget.disconnect(handler)
            widget.get_window().move_to_desktop(workspace)
            return False

        handler = viewer.connect("map-event", moved)

    def forget(self, viewer):
        self.viewers.pop(viewer.path, None)
        if not self.viewers:
            Gtk.main_quit()

    # -- D-Bus

    def on_method_call(self, _bus, _sender, _path, _interface, method, parameters, invocation):
        try:
            if method == "Open":
                self.handle_open(invocation, *parameters.unpack())
            else:
                titles = [(str(p), v.get_title()) for p, v in self.viewers.items()]
                invocation.return_value(GLib.Variant("(a(ss))", (titles,)))
        except Exception as error:  # report it to the caller, keep the other windows
            invocation.return_dbus_error(f"{ipc.NAME}.Error", str(error))

    def handle_open(self, invocation, filename, workspace):
        """workspace is one-based; 0 means the current one."""
        index = None
        if workspace:
            if not is_x11(Gdk.Display.get_default()):
                raise ValueError("--workspace needs an X11 session")
            count = root_cardinal("_NET_NUMBER_OF_DESKTOPS") or 0
            if workspace > count:
                raise ValueError(f"workspace {workspace} does not exist (there are {count})")
            index = workspace - 1
        viewer, raised = self.open(Path(filename), index)
        # Answer once the document is on screen, so the caller can trust it.
        viewer.when_ready(
            lambda: invocation.return_value(
                GLib.Variant("(bs)", (raised, viewer.get_title()))
            )
        )


def follow_system_theme():
    """GTK 3, and so WebKit, ignores GNOME's dark preference. Apply it."""
    gtk = Gtk.Settings.get_default()
    forced = os.environ.get("MDVIEW_THEME")
    if forced in ("dark", "light"):
        gtk.set_property("gtk-application-prefer-dark-theme", forced == "dark")
        if forced == "light":
            name = gtk.get_property("gtk-theme-name")
            gtk.set_property("gtk-theme-name", name.removesuffix("-dark"))
        return None
    source = Gio.SettingsSchemaSource.get_default()
    schema = source and source.lookup("org.gnome.desktop.interface", True)
    if not schema or not schema.has_key("color-scheme"):
        return None
    desktop = Gio.Settings.new("org.gnome.desktop.interface")

    def apply(*_args):
        dark = desktop.get_string("color-scheme") == "prefer-dark"
        gtk.set_property("gtk-application-prefer-dark-theme", dark)

    desktop.connect("changed::color-scheme", apply)
    apply()
    return desktop  # the caller keeps it alive


def serve():
    GLib.set_prgname("mdview")
    GLib.set_application_name("mdview")
    if not Gtk.init_check(sys.argv)[0]:
        print("mdview: no display", file=sys.stderr)
        return 1
    app = App()
    theme = follow_system_theme()  # noqa: F841
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    interface = Gio.DBusNodeInfo.new_for_xml(ipc.INTERFACE).interfaces[0]
    bus.register_object(ipc.PATH, interface, app.on_method_call, None, None)
    # The name is taken last: once a client sees it, calls can be answered.
    Gio.bus_own_name_on_connection(
        bus,
        ipc.NAME,
        Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
        None,
        lambda *_: Gtk.main_quit(),  # another server got there first
    )
    # Do not linger if the client that started us never asks for a file.
    GLib.timeout_add_seconds(30, lambda: (app.viewers or Gtk.main_quit()) and False)
    Gtk.main()
    return 0
