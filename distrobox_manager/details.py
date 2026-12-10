# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-container page: identity, launch environment, apps and maintenance."""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import backend  # noqa: E402
from .widgets import EnvEditor, icon_button  # noqa: E402


def property_row(title: str, value: str = "") -> Adw.ActionRow:
    row = Adw.ActionRow(title=title, subtitle=value, use_markup=False, subtitle_selectable=True)
    row.add_css_class("property")
    return row


def action_row(title: str, subtitle: str, icon: str, callback) -> Adw.ActionRow:
    row = Adw.ActionRow(title=title, subtitle=subtitle, activatable=True)
    row.add_prefix(Gtk.Image(icon_name=icon))
    row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
    row.connect("activated", lambda *_: callback())
    return row


class DetailsPage(Adw.NavigationPage):
    def __init__(self, window, container: backend.Container):
        super().__init__(title=window.display_name(container))
        self.window = window
        self.container = container
        meta = window.meta.get(container.name)

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage()
        view.set_content(page)
        self.set_child(view)

        # ---- primary actions
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        terminal = Gtk.Button()
        terminal.set_child(Adw.ButtonContent(icon_name="utilities-terminal-symbolic",
                                             label="Open Terminal"))
        terminal.add_css_class("pill")
        terminal.add_css_class("suggested-action")
        terminal.connect("clicked", lambda *_: window.open_terminal(self.container))
        self._power = Gtk.Button()
        self._power.add_css_class("pill")
        self._power.connect("clicked", self._toggle_power)
        buttons.append(terminal)
        buttons.append(self._power)
        top = Adw.PreferencesGroup()
        top.add(buttons)
        page.add(top)

        # ---- identity
        identity = Adw.PreferencesGroup(title="Identity")
        self._display = Adw.EntryRow(title="Friendly name", show_apply_button=True,
                                     text=window.display_name(container))
        self._display.connect("apply", self._rename)
        self._status = property_row("Status")
        self._hostname = property_row("Hostname")
        self._image = property_row("Image")
        self._created = property_row("Created")
        identity.add(self._display)
        identity.add(property_row("Container name", container.name))
        for row in (self._hostname, self._status, self._image, self._created):
            identity.add(row)
        page.add(identity)

        # ---- storage and features
        storage = Adw.PreferencesGroup(title="Storage and features")
        self._home = property_row("Home directory")
        self._open_home = icon_button("folder-open-symbolic", "Open in file manager")
        self._open_home.connect("clicked", self._show_home)
        self._home.add_suffix(self._open_home)
        self._features = property_row("Features")
        storage.add(self._home)
        storage.add(self._features)
        page.add(storage)

        # ---- launch environment
        self._env = EnvEditor(
            "Launch environment",
            "Variables passed every time a terminal is opened from this app.",
            on_changed=self._save_launch)
        self._env.set_pairs(meta.get("launch_env", []))
        page.add(self._env)

        launch = Adw.PreferencesGroup(title="Launch options")
        self._no_workdir = Adw.SwitchRow(
            title="Start in container home",
            subtitle="Instead of the host's current directory (--no-workdir)",
            active=meta.get("no_workdir", True))
        self._clean_path = Adw.SwitchRow(
            title="Clean PATH", subtitle="Reset PATH to the standard FHS value (--clean-path)",
            active=meta.get("clean_path", False))
        self._command = Adw.EntryRow(title="Custom command (default: login shell)",
                                     text=meta.get("command", ""), show_apply_button=True)
        self._no_workdir.connect("notify::active", self._save_launch)
        self._clean_path.connect("notify::active", self._save_launch)
        self._command.connect("apply", self._save_launch)
        for row in (self._no_workdir, self._clean_path, self._command):
            launch.add(row)
        page.add(launch)

        created_env = meta.get("create_env") or []
        if created_env:
            baked = Adw.PreferencesGroup(
                title="Container environment",
                description="Set when the container was created; fixed for its lifetime.")
            for key, value in created_env:
                baked.add(property_row(key, value))
            page.add(baked)

        # ---- maintenance
        maintenance = Adw.PreferencesGroup(title="Maintenance")
        if not container.root:
            maintenance.add(action_row(
                "Export applications", "Show apps from this container in the host app menu",
                "view-app-grid-symbolic",
                lambda: AppsDialog(window, self.container).present(window)))
        maintenance.add(action_row(
            "Upgrade packages", "Run the distribution's package upgrade",
            "software-update-available-symbolic", lambda: window.upgrade(self.container)))
        maintenance.add(action_row(
            "Clone", "Create a copy of this container (it must be stopped)",
            "edit-copy-symbolic", lambda: window.clone(self.container)))
        maintenance.add(action_row(
            "Create app menu entry", "Add or refresh this container's launcher",
            "list-add-symbolic", lambda: window.generate_entry(self.container)))
        page.add(maintenance)

        danger = Adw.PreferencesGroup()
        delete = Gtk.Button(label="Delete Container…", halign=Gtk.Align.CENTER)
        delete.add_css_class("pill")
        delete.add_css_class("destructive-action")
        delete.connect("clicked", lambda *_: window.delete(self.container))
        danger.add(delete)
        page.add(danger)

        self.update(container)

    def update(self, container: backend.Container):
        self.container = c = container
        self._status.set_subtitle(c.status_text or ("Running" if c.running else "Stopped"))
        self._hostname.set_subtitle(c.hostname or "—")
        self._image.set_subtitle(c.image or "—")
        self._created.set_subtitle(c.created or "—")
        if c.root and not c.env:
            self._home.set_subtitle("Unknown (rootful container)")
        else:
            self._home.set_subtitle(c.home if c.isolated else "Shared with the host home")
        self._open_home.set_visible(c.isolated)
        features = [name for on, name in ((c.isolated, "Isolated home"), (c.nvidia, "NVIDIA"),
                                          (c.init, "Init system"), (c.root, "Rootful")) if on]
        self._features.set_subtitle(", ".join(features) or "None")
        self._power.set_child(Adw.ButtonContent(
            icon_name="media-playback-stop-symbolic" if c.running
            else "media-playback-start-symbolic",
            label="Stop" if c.running else "Start"))

    def _toggle_power(self, *_):
        if self.container.running:
            self.window.stop(self.container)
        else:
            self.window.start(self.container)

    def _rename(self, *_):
        text = self._display.get_text().strip()
        self.window.meta.update(self.container.name, display_name=text)
        self.set_title(self.window.display_name(self.container))
        self.window.rebuild_list()

    def _save_launch(self, *_):
        self.window.meta.update(
            self.container.name,
            launch_env=[list(pair) for pair in self._env.get_pairs()],
            no_workdir=self._no_workdir.get_active(),
            clean_path=self._clean_path.get_active(),
            command=self._command.get_text().strip())

    def _show_home(self, *_):
        uri = GLib.filename_to_uri(self.container.home, None)
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except GLib.Error as exc:
            self.window.toast(exc.message)


class AppsDialog(Adw.Dialog):
    """Export desktop applications or binaries from a container to the host."""

    def __init__(self, window, container: backend.Container):
        super().__init__(title=f"Applications in {window.display_name(container)}",
                         content_width=560, content_height=620)
        self.window = window
        self.container = container
        self._toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self._stack = Gtk.Stack()
        view.set_content(self._stack)
        self._toasts.set_child(view)
        self.set_child(self._toasts)

        loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        spinner = Gtk.Spinner(spinning=True, width_request=32, height_request=32)
        loading.append(spinner)
        loading.append(Gtk.Label(label="Looking for applications…\n"
                                       "The container is started if needed.",
                                 justify=Gtk.Justification.CENTER))
        self._stack.add_named(loading, "loading")

        self._page = Adw.PreferencesPage()
        self._stack.add_named(self._page, "list")
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        try:
            apps, error = backend.list_apps(self.container.name), ""
        except Exception as exc:  # noqa: BLE001 - shown to the user
            apps, error = [], str(exc)
        GLib.idle_add(self._loaded, apps, error)

    def _loaded(self, apps, error):
        group = Adw.PreferencesGroup(
            title="Desktop applications",
            description=error or (None if apps else
                                  "No graphical applications are installed in this container."))
        for app in apps:
            row = Adw.ActionRow(title=app["name"], subtitle=app["id"], use_markup=False)
            button = Gtk.Button(valign=Gtk.Align.CENTER)
            self._style(button, app["exported"])
            button.connect("clicked", self._toggle_app, app)
            row.add_suffix(button)
            group.add(row)
        self._page.add(group)

        binaries = Adw.PreferencesGroup(
            title="Command-line program",
            description="Export a binary to ~/.local/bin so it can be run from the host.")
        entry = Adw.EntryRow(title="Absolute path inside the container, e.g. /usr/bin/htop",
                             show_apply_button=True)
        entry.connect("apply", self._export_bin)
        binaries.add(entry)
        self._page.add(binaries)
        self._stack.set_visible_child_name("list")
        self.window.refresh()
        return False

    @staticmethod
    def _style(button: Gtk.Button, exported: bool):
        button.set_label("Remove" if exported else "Export")
        if exported:
            button.remove_css_class("suggested-action")
        else:
            button.add_css_class("suggested-action")

    def _run(self, argv, done):
        def work():
            try:
                proc = backend.run(argv, timeout=300)
                ok, output = proc.returncode == 0, proc.stderr or proc.stdout
            except Exception as exc:  # noqa: BLE001
                ok, output = False, str(exc)
            GLib.idle_add(done, ok, backend.ANSI_RE.sub("", output).strip())
        threading.Thread(target=work, daemon=True).start()

    def _toggle_app(self, button, app):
        button.set_sensitive(False)
        removing = app["exported"]

        def done(ok, output):
            button.set_sensitive(True)
            if ok:
                app["exported"] = not removing
                self._style(button, app["exported"])
                self._toast(f"{app['name']} {'removed from' if removing else 'added to'} "
                            "the app menu")
            else:
                self._toast(output.splitlines()[-1] if output else "Export failed")
            return False

        self._run(backend.export_app_argv(self.container.name, app["path"], delete=removing), done)

    def _export_bin(self, entry):
        path = entry.get_text().strip()
        if not path.startswith("/"):
            self._toast("Enter an absolute path")
            return

        def done(ok, output):
            self._toast(f"Exported {path} to ~/.local/bin" if ok
                        else (output.splitlines()[-1] if output else "Export failed"))
            return False

        self._run(backend.export_bin_argv(self.container.name, path), done)

    def _toast(self, text: str):
        self._toasts.add_toast(Adw.Toast(title=text))
