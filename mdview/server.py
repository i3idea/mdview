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
from .document import Conflict, Document  # noqa: E402
from .editor import Editor  # noqa: E402
from .page import page  # noqa: E402
from .render import render, window_title  # noqa: E402

MARKDOWN_SUFFIXES = {".md", ".markdown", ".mdown", ".mkd", ".mdwn"}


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
        self.preview_source = None
        self.document = Document(path)
        self.editor = None  # created the first time it is asked for
        self.narrow_width = None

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

        self.notice_label = Gtk.Label(xalign=0, wrap=True)
        self.notice = Gtk.InfoBar(message_type=Gtk.MessageType.WARNING)
        self.notice.get_content_area().add(self.notice_label)
        self.load_button = self.notice.add_button("Load the file from disk", Gtk.ResponseType.REJECT)
        self.notice.add_button("Dismiss", Gtk.ResponseType.CLOSE)
        self.notice.connect("response", self.on_notice_response)

        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.paned.pack2(self.web, True, False)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(self.notice, False, False, 0)
        box.pack_start(self.search_bar, False, False, 0)
        box.pack_start(self.paned, True, True, 0)
        self.add(box)
        box.show_all()
        self.notice.hide()
        self.build_header()

        self.connect("key-press-event", self.on_key)
        self.connect("destroy", self.on_destroy)
        self.connect("delete-event", self.on_delete)

        # Watches the path, so a file replaced by rename is still followed.
        self.monitor = Gio.File.new_for_path(str(path)).monitor_file(
            Gio.FileMonitorFlags.WATCH_MOVES, None
        )
        self.monitor.connect("changed", self.on_file_changed)
        self.load()

    def build_header(self):
        header = Gtk.HeaderBar(show_close_button=True)

        def button(widget, icon, tip, side):
            widget.add(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
            widget.set_tooltip_text(tip)
            side(widget)
            return widget

        self.edit_button = button(
            Gtk.ToggleButton(), "document-edit-symbolic", "Edit (Ctrl+E)", header.pack_start
        )
        self.edit_button.connect("toggled", lambda b: self.show_editor(b.get_active()))
        self.save_button = button(
            Gtk.Button(), "document-save-symbolic", "Save (Ctrl+S)", header.pack_start
        )
        self.save_button.connect("clicked", lambda _: self.save())
        self.save_button.set_sensitive(False)
        reload_button = button(
            Gtk.Button(), "view-refresh-symbolic", "Reload from disk (Ctrl+R)", header.pack_start
        )
        reload_button.connect("clicked", lambda _: self.reload())
        header.show_all()
        self.header = header
        self.set_titlebar(header)

    # -- content

    def dirty(self):
        return self.editor is not None and self.editor.text != self.document.text

    def source(self):
        """What the preview shows: the editor, once there is one, else the file."""
        return self.editor.text if self.editor else self.document.text

    def read(self):
        """Take the file from disk. Return an error message if that fails."""
        try:
            self.document.load()
        except OSError as error:
            return f"cannot read {self.path.name}: {error.strerror}"
        if self.editor:
            self.editor.set_text(self.document.text)
            self.editor.view.set_editable(self.document.editable)
        self.notice.hide()
        return None

    def compose(self):
        """Render the current source and put its title on the window."""
        rendered = render(self.source())
        title = window_title(self.path.name, rendered.heading)
        dirty = self.dirty()
        if dirty:
            title = f"● {title}"
        self.set_title(title)
        self.header.set_title(title)
        self.save_button.set_sensitive(dirty)
        return title, rendered.body

    def load(self, error=None, first=True):
        """Load the page from scratch."""
        if first:
            error = self.read()
        title, body = self.compose()
        if error:
            body = f"<p>{GLib.markup_escape_text(error)}</p>"
        self.loaded = False
        self.web.load_html(page(title, body), self.base_uri())

    def update_preview(self):
        """Swap the content in place, which keeps the scroll position."""
        self.preview_source = None
        if not self.loaded:
            self.load(first=False)
            return False
        title, body = self.compose()
        self.run_script(
            f"document.title = {json.dumps(title)};"
            f"document.querySelector('main').innerHTML = {json.dumps(body)};"
        )
        return False

    def refresh(self):
        """The file changed on disk."""
        self.reload_source = None
        if not self.document.changed_on_disk():
            return False  # our own save, or deleted: keep what is on screen
        if self.dirty():
            self.warn("The file changed on disk. Your edits are not saved.", can_load=True)
        elif not self.read():
            self.update_preview()
        return False

    def reload(self):
        if self.dirty() and not self.confirm(
            "Discard your edits and reload the file?", "Discard and reload"
        ):
            return
        self.load()

    def warn(self, message, can_load=False):
        self.notice_label.set_text(message)
        self.load_button.set_visible(can_load)
        self.notice.show()
        self.notice.get_content_area().show_all()

    def on_notice_response(self, _bar, response):
        if response == Gtk.ResponseType.REJECT:
            self.load()
        else:
            self.notice.hide()

    # -- editing

    def show_editor(self, visible):
        if self.edit_button.get_active() != visible:
            self.edit_button.set_active(visible)  # comes back here through "toggled"
            return
        if visible:
            if not self.editor:
                self.create_editor()
            width, height = self.get_size()
            self.narrow_width = width
            wide = max(width, min(width * 2, self.screen_width()))
            self.resize(wide, height)
            self.editor.show_all()
            self.paned.set_position(wide // 2)
            self.editor.view.grab_focus()
            if not self.document.editable:
                self.warn("This file is not valid UTF-8: it is shown but cannot be edited.")
        elif self.editor:
            self.editor.hide()
            if self.narrow_width:
                self.resize(self.narrow_width, self.get_size()[1])
            self.web.grab_focus()

    def create_editor(self):
        self.editor = Editor()
        self.editor.set_text(self.document.text)
        self.editor.view.set_editable(self.document.editable)
        self.editor.buffer.connect("changed", self.on_text_changed)
        self.editor.get_vadjustment().connect("value-changed", self.on_editor_scrolled)
        self.paned.pack1(self.editor, True, False)

    def screen_width(self):
        display = self.get_display()
        window = self.get_window()
        monitor = window and display.get_monitor_at_window(window) or display.get_monitor(0)
        return monitor.get_workarea().width

    def on_text_changed(self, _buffer):
        if self.preview_source:
            GLib.source_remove(self.preview_source)
        self.preview_source = GLib.timeout_add(250, self.update_preview)
        self.save_button.set_sensitive(self.dirty())

    def on_editor_scrolled(self, _adjustment):
        fraction = self.editor.scroll_fraction()
        self.run_script(
            "window.scrollTo(0, (document.documentElement.scrollHeight - window.innerHeight)"
            f" * {fraction:.4f});"
        )

    def save(self):
        """Write the edits. Return whether nothing is left unsaved."""
        if not self.dirty():
            return True
        text = self.editor.text
        try:
            try:
                self.document.save(text)
            except Conflict:
                if not self.confirm(
                    "The file changed on disk since you opened it.\nOverwrite it with your version?",
                    "Overwrite",
                ):
                    return False
                self.document.save(text, force=True)
        except (OSError, ValueError) as error:
            self.complain(f"Not saved: {getattr(error, 'strerror', None) or error}")
            return False
        self.notice.hide()
        self.update_preview()
        return True

    def ask(self, message, buttons, safe):
        """Ask a question. A stray Space or Enter chooses the safe answer."""
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION, text=message
        )
        for label, response in buttons:
            dialog.add_button(label, response)
        dialog.set_default_response(safe)
        dialog.get_widget_for_response(safe).grab_focus()
        response = dialog.run()
        dialog.destroy()
        return response

    def confirm(self, message, action):
        buttons = (("Cancel", Gtk.ResponseType.CANCEL), (action, Gtk.ResponseType.ACCEPT))
        return self.ask(message, buttons, Gtk.ResponseType.CANCEL) == Gtk.ResponseType.ACCEPT

    def on_delete(self, *_args):
        """Return True to keep the window open."""
        if not self.dirty():
            return False
        response = self.ask(
            f"Save the changes to {self.path.name}?",
            (
                ("Close without saving", Gtk.ResponseType.REJECT),
                ("Cancel", Gtk.ResponseType.CANCEL),
                ("Save", Gtk.ResponseType.ACCEPT),
            ),
            Gtk.ResponseType.CANCEL,
        )
        if response == Gtk.ResponseType.ACCEPT:
            return not self.save()
        return response != Gtk.ResponseType.REJECT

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
            self.reload()
        elif key == "e":
            self.show_editor(not self.edit_button.get_active())
        elif key == "s":
            self.save()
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
        for source in (self.reload_source, self.preview_source):
            if source:
                GLib.source_remove(source)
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
            if method == "Edit":
                self.handle_edit(invocation, *parameters.unpack())
            elif method == "Open":
                self.handle_open(invocation, *parameters.unpack())
            else:
                titles = [(str(p), v.get_title()) for p, v in self.viewers.items()]
                invocation.return_value(GLib.Variant("(a(ss))", (titles,)))
        except Exception as error:  # report it to the caller, keep the other windows
            invocation.return_dbus_error(f"{ipc.NAME}.Error", str(error))

    def handle_edit(self, invocation, filename):
        viewer = self.viewers.get(Path(filename))
        if not viewer:
            raise ValueError(f"not open: {filename}")
        viewer.show_editor(True)
        invocation.return_value(None)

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
