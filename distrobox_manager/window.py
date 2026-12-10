# SPDX-License-Identifier: GPL-3.0-or-later
"""Main window: container list and every container operation."""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Pango  # noqa: E402

from . import APP_NAME, backend  # noqa: E402
from .create_dialog import CreateDialog  # noqa: E402
from .details import DetailsPage  # noqa: E402
from .widgets import TaskDialog, icon_button  # noqa: E402

REFRESH_SECONDS = 6


def badge(text: str) -> Gtk.Label:
    label = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    label.add_css_class("caption")
    label.add_css_class("dbx-badge")
    return label


class ContainerRow(Adw.ActionRow):
    def __init__(self, window, container: backend.Container):
        super().__init__(activatable=True, use_markup=False,
                         title=window.display_name(container))
        self.container = c = container
        parts = [c.name] if window.display_name(c) != c.name else []
        parts += [c.image, c.status_text]
        self.set_subtitle(" · ".join(p for p in parts if p))
        self.set_subtitle_lines(1)

        dot = Gtk.Image(icon_name="media-record-symbolic",
                        tooltip_text="Running" if c.running else "Stopped")
        dot.add_css_class("success" if c.running else "dim-label")
        self.add_prefix(dot)

        for on, text in ((c.isolated, "Isolated"), (c.nvidia, "NVIDIA"), (c.root, "Root")):
            if on:
                self.add_suffix(badge(text))
        terminal = icon_button("utilities-terminal-symbolic", "Open terminal")
        terminal.connect("clicked", lambda *_: window.open_terminal(c))
        self.add_suffix(terminal)
        if c.running:
            power = icon_button("media-playback-stop-symbolic", "Stop")
            power.connect("clicked", lambda *_: window.stop(c))
        else:
            power = icon_button("media-playback-start-symbolic", "Start")
            power.connect("clicked", lambda *_: window.start(c))
        self.add_suffix(power)
        self.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        self.connect("activated", lambda *_: window.show_details(c))


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME, default_width=880, default_height=700)
        self.settings = backend.Settings()
        self.meta = backend.MetaStore()
        self.containers: list[backend.Container] = []
        self._root_cache: list[backend.Container] = []
        self._refreshing = False
        self._signature = None
        self._details: DetailsPage | None = None

        self._toasts = Adw.ToastOverlay()
        self.set_content(self._toasts)
        self._nav = Adw.NavigationView()
        self._nav.connect("popped", self._on_popped)
        self._toasts.set_child(self._nav)

        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        new = Gtk.Button(tooltip_text="New container (Ctrl+N)", action_name="win.new")
        new.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label="New"))
        header.pack_start(new)
        menu = Gio.Menu()
        menu.append("Refresh", "win.refresh")
        menu.append("Preferences", "app.preferences")
        menu.append(f"About {APP_NAME}", "app.about")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       tooltip_text="Main menu"))
        refresh = icon_button("view-refresh-symbolic", "Refresh (Ctrl+R)")
        refresh.set_action_name("win.refresh")
        header.pack_end(refresh)
        view.add_top_bar(header)

        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        view.set_content(self._stack)

        spinner = Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                              width_request=32, height_request=32)
        self._stack.add_named(spinner, "loading")

        empty = Adw.StatusPage(icon_name="utilities-terminal-symbolic", title="No Containers Yet",
                               description="Create a container to run another Linux "
                                           "distribution alongside this one.")
        create = Gtk.Button(label="Create Container", halign=Gtk.Align.CENTER,
                            action_name="win.new")
        create.add_css_class("pill")
        create.add_css_class("suggested-action")
        empty.set_child(create)
        self._stack.add_named(empty, "empty")

        self._problem = Adw.StatusPage(icon_name="dialog-warning-symbolic")
        retry = Gtk.Button(label="Try Again", halign=Gtk.Align.CENTER, action_name="win.refresh")
        retry.add_css_class("pill")
        self._problem.set_child(retry)
        self._stack.add_named(self._problem, "problem")

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        self._list.add_css_class("boxed-list")
        clamp = Adw.Clamp(child=self._list, maximum_size=820, margin_top=24, margin_bottom=24,
                          margin_start=12, margin_end=12)
        self._stack.add_named(Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER),
                              "list")

        self._nav.add(Adw.NavigationPage(title=APP_NAME, child=view))

        for name, callback, accels in (
            ("new", self.new_container, ["<Ctrl>n"]),
            ("refresh", lambda *_: self.refresh(with_root=True), ["<Ctrl>r", "F5"]),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            app.set_accels_for_action(f"win.{name}", accels)

        self.refresh(with_root=True)
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._tick)

    # ----------------------------------------------------------------- helpers

    def toast(self, text: str):
        self._toasts.add_toast(Adw.Toast(title=text, timeout=4))

    def display_name(self, c: backend.Container) -> str:
        return self.meta.get(c.name).get("display_name") or c.label_name or c.name

    def _run_async(self, argv, done, env=None, timeout=300):
        """Run argv off the main thread; done(ok, output) is called on it."""
        def work():
            try:
                proc = backend.run(argv, timeout=timeout, env=env)
                ok, output = proc.returncode == 0, (proc.stderr or proc.stdout)
            except Exception as exc:  # noqa: BLE001 - reported to the user
                ok, output = False, str(exc)
            GLib.idle_add(lambda: done(ok, backend.ANSI_RE.sub("", output).strip()) and False)
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _last_line(output: str, fallback: str) -> str:
        lines = [line for line in output.splitlines() if line.strip()]
        return lines[-1] if lines else fallback

    def _in_terminal(self, title: str, argv: list[str], hold: str = "on-error") -> bool:
        try:
            backend.launch_in_terminal(self.settings, title, argv, hold=hold)
            return True
        except backend.BackendError as exc:
            self.toast(str(exc))
            return False

    # ----------------------------------------------------------------- refresh

    def _tick(self):
        if self.is_active() or self._signature is None:
            self.refresh()
        return True

    def refresh(self, with_root: bool = False):
        if self._refreshing:
            return
        self._refreshing = True
        want_root = bool(self.settings["show_root"]) and with_root

        def work():
            try:
                found, error = backend.list_containers(include_root=want_root), None
            except backend.BackendError as exc:
                found, error = [], str(exc)
            except Exception as exc:  # noqa: BLE001
                found, error = [], f"Unexpected error: {exc}"
            GLib.idle_add(self._refreshed, found, error, want_root)

        threading.Thread(target=work, daemon=True).start()

    def _refreshed(self, found, error, had_root):
        self._refreshing = False
        if error:
            self._signature = None
            if not backend.have_distrobox():
                self._problem.set_title("Distrobox Is Not Installed")
                self._problem.set_description(
                    "Install it with:  sudo apt install distrobox\n"
                    "You also need podman or docker.")
            else:
                self._problem.set_title("Could Not List Containers")
                self._problem.set_description(error)
            self._stack.set_visible_child_name("problem")
            return False
        if had_root:
            self._root_cache = [c for c in found if c.root]
        elif self.settings["show_root"]:
            found = found + self._root_cache
        else:
            self._root_cache = []
        self.containers = found
        self.rebuild_list()
        return False

    def rebuild_list(self, force: bool = False):
        signature = [(c.signature(), self.display_name(c), c.nvidia) for c in self.containers]
        if signature == self._signature and not force:
            return
        self._signature = signature
        self._list.remove_all()
        for c in self.containers:
            self._list.append(ContainerRow(self, c))
        self._stack.set_visible_child_name("list" if self.containers else "empty")
        if self._details:
            current = next((c for c in self.containers
                            if c.name == self._details.container.name
                            and c.root == self._details.container.root), None)
            if current:
                self._details.update(current)
            else:
                self._nav.pop()

    def _on_popped(self, _nav, page):
        if page is self._details:
            self._details = None

    # -------------------------------------------------------------- operations

    def show_details(self, c: backend.Container):
        self._details = DetailsPage(self, c)
        self._nav.push(self._details)

    def open_terminal(self, c: backend.Container):
        meta = self.meta.get(c.name)
        try:
            argv = backend.enter_argv(
                c.name, root=c.root, env=meta.get("launch_env", []),
                no_workdir=meta.get("no_workdir", True),
                clean_path=meta.get("clean_path", False), command=meta.get("command", ""))
        except ValueError as exc:
            self.toast(f"Invalid custom command: {exc}")
            return
        if self._in_terminal(self.display_name(c), argv):
            GLib.timeout_add_seconds(2, lambda: self.refresh() and False)

    def start(self, c: backend.Container):
        if c.root:
            self.open_terminal(c)
            return
        self.toast(f"Starting {self.display_name(c)}…")

        def work():
            try:
                proc = backend.start_container(c.name)
                ok, output = proc.returncode == 0, proc.stderr
            except Exception as exc:  # noqa: BLE001
                ok, output = False, str(exc)
            GLib.idle_add(done, ok, output)

        def done(ok, output):
            if not ok:
                self.toast(self._last_line(output, "Could not start the container"))
            self.refresh()
            return False

        threading.Thread(target=work, daemon=True).start()

    def stop(self, c: backend.Container):
        argv = backend.stop_argv(c.name, root=c.root)
        if c.root:
            self._in_terminal(f"Stop {c.name}", argv, hold="always")
            return
        self.toast(f"Stopping {self.display_name(c)}…")

        def done(ok, output):
            if not ok:
                self.toast(self._last_line(output, "Could not stop the container"))
            self.refresh()

        self._run_async(argv, done)

    def upgrade(self, c: backend.Container):
        argv = backend.upgrade_argv(c.name, root=c.root)
        if c.root:
            self._in_terminal(f"Upgrade {c.name}", argv, hold="always")
            return
        TaskDialog(f"Upgrading {self.display_name(c)}", argv,
                   on_done=lambda ok: self.refresh()).present(self)

    def generate_entry(self, c: backend.Container):
        argv = ["distrobox", "generate-entry"] + (["--root"] if c.root else []) + [c.name]
        self._run_async(argv, lambda ok, out: self.toast(
            "App menu entry created" if ok else self._last_line(out, "Could not create entry")),
            env=backend.root_env() if c.root else None)

    def new_container(self, *_):
        names = {c.name for c in self.containers}
        CreateDialog(self.settings, names, self._create).present(self)

    def clone(self, c: backend.Container):
        if c.running:
            self.toast("Stop the container before cloning it")
            return
        names = {x.name for x in self.containers}
        CreateDialog(self.settings, names, self._create, clone_from=c).present(self)

    def _create(self, spec: backend.CreateSpec, open_after: bool):
        argv = backend.create_argv(spec)
        new = backend.Container(name=spec.name, root=spec.root)

        def remember():
            self.meta.update(spec.name, display_name=spec.display_name,
                             create_env=[list(pair) for pair in spec.env])

        if spec.root:
            # sudo needs a terminal to ask for the password.
            if self._in_terminal(f"Create {spec.name}", argv, hold="always"):
                remember()
                self.toast("Creating in a terminal. Enable “Show rootful containers” in "
                           "Preferences to list it.")
            return

        def done(ok):
            if ok:
                remember()
                self.toast(f"Created {spec.display_name or spec.name}")
                if open_after:
                    self.open_terminal(new)
            self.refresh()

        TaskDialog(f"Creating {spec.display_name or spec.name}", argv, on_done=done,
                   close_on_success=open_after).present(self)

    def delete(self, c: backend.Container):
        name = self.display_name(c)
        dialog = Adw.AlertDialog(
            heading=f"Delete “{name}”?",
            body="The container and everything installed inside it will be permanently removed.")
        check = None
        if c.isolated:
            check = Gtk.CheckButton(active=False)
            label = Gtk.Label(label=f"Also delete its home directory\n{c.home}", xalign=0,
                              wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
            check.set_child(label)
            dialog.set_extra_child(check)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response):
            if response != "delete":
                return
            remove_home = bool(check and check.get_active())
            argv = backend.rm_argv(c.name, root=c.root)
            if c.root:
                if self._in_terminal(f"Delete {c.name}", argv, hold="always"):
                    self.meta.remove(c.name)
                return

            def done(ok, output):
                if not ok:
                    self.toast(self._last_line(output, "Could not delete the container"))
                else:
                    self.meta.remove(c.name)
                    message = f"Deleted {name}"
                    if remove_home:
                        try:
                            backend.remove_home(c.home)
                        except (OSError, backend.BackendError) as exc:
                            message = f"Container deleted, but its home was kept: {exc}"
                    self.toast(message)
                self.refresh()

            self._run_async(argv, done)

        dialog.connect("response", on_response)
        dialog.present(self)
