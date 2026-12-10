# SPDX-License-Identifier: GPL-3.0-or-later
"""Application object, preferences and about dialogs."""

from __future__ import annotations

import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, ISSUES, VERSION, WEBSITE, backend  # noqa: E402
from .window import MainWindow  # noqa: E402

CSS = """
.dbx-badge {
  padding: 2px 8px;
  border-radius: 99px;
  background-color: alpha(currentColor, 0.1);
}
"""


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, window: MainWindow):
        super().__init__(title="Preferences")
        self._window = window
        settings = window.settings
        page = Adw.PreferencesPage()
        self.add(page)

        terminal = Adw.PreferencesGroup(title="Terminal")
        self._ids = ["auto"] + [tid for tid, _ in backend.detect_terminals()] + ["custom"]
        labels = (["Automatic"] + [label for _, label in backend.detect_terminals()]
                  + ["Custom command"])
        self._combo = Adw.ComboRow(title="Terminal emulator",
                                   subtitle="Used to open containers",
                                   model=Gtk.StringList.new(labels))
        current = settings["terminal"]
        self._combo.set_selected(self._ids.index(current) if current in self._ids else 0)
        self._custom = Adw.EntryRow(title="Custom command, e.g. myterm --title {title} -e",
                                    text=settings["custom_terminal"])
        self._combo.connect("notify::selected", self._terminal_changed)
        self._custom.connect("changed", lambda row: settings.__setitem__(
            "custom_terminal", row.get_text()))
        terminal.add(self._combo)
        terminal.add(self._custom)
        page.add(terminal)

        storage = Adw.PreferencesGroup(
            title="Isolated homes",
            description="New standalone containers get a folder named after them in here.")
        base = Adw.EntryRow(title="Base folder", text=settings["home_base"])
        base.connect("changed", lambda row: row.get_text().strip() and settings.__setitem__(
            "home_base", row.get_text().strip()))
        storage.add(base)
        page.add(storage)

        root = Adw.PreferencesGroup(title="Rootful containers")
        show_root = Adw.SwitchRow(
            title="Show rootful containers",
            subtitle="Asks for your password when the list is refreshed manually",
            active=settings["show_root"])
        show_root.connect("notify::active", self._root_changed)
        root.add(show_root)
        page.add(root)
        self._terminal_changed()

    def _terminal_changed(self, *_):
        choice = self._ids[self._combo.get_selected()]
        self._window.settings["terminal"] = choice
        self._custom.set_visible(choice == "custom")

    def _root_changed(self, row, _pspec):
        self._window.settings["show_root"] = row.get_active()
        self._window.refresh(with_root=True)


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        for name, callback, accels in (
            ("preferences", self._preferences, ["<Ctrl>comma"]),
            ("about", self._about, []),
            ("quit", lambda *_: self.quit(), ["<Ctrl>q"]),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            self.set_accels_for_action(f"app.{name}", accels)

    def do_startup(self):
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS) if hasattr(provider, "load_from_string") \
            else provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        icons = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "data", "icons")
        if os.path.isdir(icons):
            Gtk.IconTheme.get_for_display(display).add_search_path(icons)
        Gtk.Window.set_default_icon_name(APP_ID)

    def do_activate(self):
        window = self.props.active_window or MainWindow(self)
        window.present()

    def _preferences(self, *_):
        if self.props.active_window:
            PreferencesDialog(self.props.active_window).present(self.props.active_window)

    def _about(self, *_):
        about = Adw.AboutDialog(
            application_name=APP_NAME, application_icon=APP_ID, version=VERSION,
            comments="A graphical frontend for Distrobox",
            website=WEBSITE, issue_url=ISSUES,
            license_type=Gtk.License.GPL_3_0,
            debug_info=(f"distrobox {backend.distrobox_version() or 'not found'}\n"
                        f"container manager: {backend.container_manager() or 'not found'}\n"
                        f"architecture: {backend.host_arch()}"))
        about.add_link("Distrobox", "https://distrobox.it")
        about.present(self.props.active_window)


def main() -> int:
    return Application().run(sys.argv)
