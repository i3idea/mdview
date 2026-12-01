"""The source pane: Markdown highlighting, undo, line wrapping."""

import gi

gi.require_version("GtkSource", "4")
from gi.repository import Gtk, GtkSource, Pango  # noqa: E402

_SCHEMES = {True: ("Yaru-dark", "oblivion", "cobalt"), False: ("Yaru", "classic", "tango")}


class Editor(Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__()
        self.buffer = GtkSource.Buffer()
        self.buffer.set_language(GtkSource.LanguageManager.get_default().get_language("markdown"))
        self.view = GtkSource.View.new_with_buffer(self.buffer)
        self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.view.set_show_line_numbers(True)
        self.view.set_auto_indent(True)
        self.view.set_monospace(True)
        for side in ("left", "right"):
            getattr(self.view, f"set_{side}_margin")(8)
        self.view.modify_font(Pango.FontDescription("Monospace 11"))
        self.add(self.view)

        settings = Gtk.Settings.get_default()
        self._theme_handler = settings.connect(
            "notify::gtk-application-prefer-dark-theme", self._apply_scheme
        )
        self.connect("destroy", lambda _: settings.disconnect(self._theme_handler))
        self._apply_scheme()

    def _apply_scheme(self, *_args):
        settings = Gtk.Settings.get_default()
        dark = settings.get_property("gtk-application-prefer-dark-theme")
        manager = GtkSource.StyleSchemeManager.get_default()
        for name in _SCHEMES[dark]:
            scheme = manager.get_scheme(name)
            if scheme:
                self.buffer.set_style_scheme(scheme)
                return

    @property
    def text(self):
        return self.buffer.get_text(*self.buffer.get_bounds(), True)

    def set_text(self, text):
        """Replace the content with what the file holds; this cannot be undone."""
        if text == self.text:
            return
        offset = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_offset()
        self.buffer.begin_not_undoable_action()
        self.buffer.set_text(text)
        self.buffer.end_not_undoable_action()
        self.buffer.place_cursor(self.buffer.get_iter_at_offset(offset))

    def scroll_fraction(self):
        adjustment = self.get_vadjustment()
        room = adjustment.get_upper() - adjustment.get_page_size()
        return adjustment.get_value() / room if room > 0 else 0.0
