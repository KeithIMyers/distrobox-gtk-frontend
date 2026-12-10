# SPDX-License-Identifier: GPL-3.0-or-later
"""Reusable widgets: key/value editor, volume editor, task runner dialog."""

from __future__ import annotations

import os
import signal
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango  # noqa: E402

from . import backend  # noqa: E402


def icon_button(icon: str, tooltip: str, *classes: str) -> Gtk.Button:
    button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    for css in classes or ("flat",):
        button.add_css_class(css)
    return button


class EnvEditor(Adw.PreferencesGroup):
    """Editable list of KEY=value pairs."""

    def __init__(self, title: str, description: str = "", on_changed=None):
        super().__init__(title=title, description=description)
        self._on_changed = on_changed
        self._rows: list[tuple[Adw.PreferencesRow, Gtk.Entry, Gtk.Entry]] = []
        add = Gtk.Button(valign=Gtk.Align.CENTER)
        add.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label="Add"))
        add.add_css_class("flat")
        add.connect("clicked", lambda *_: self.add_pair("", "", focus=True))
        self.set_header_suffix(add)
        self._placeholder = Adw.ActionRow(title="No variables set")
        self._placeholder.add_css_class("dim-label")
        self.add(self._placeholder)

    def add_pair(self, key: str, value: str, focus: bool = False):
        row = Adw.PreferencesRow(activatable=False)
        box = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=6)
        key_entry = Gtk.Entry(text=key, placeholder_text="NAME", width_chars=16)
        key_entry.add_css_class("monospace")
        value_entry = Gtk.Entry(text=value, placeholder_text="value", hexpand=True)
        value_entry.add_css_class("monospace")
        remove = icon_button("user-trash-symbolic", "Remove variable")
        box.append(key_entry)
        box.append(Gtk.Label(label="="))
        box.append(value_entry)
        box.append(remove)
        row.set_child(box)
        entry = (row, key_entry, value_entry)
        self._rows.append(entry)
        self.add(row)
        self._placeholder.set_visible(False)
        key_entry.connect("changed", self._changed)
        value_entry.connect("changed", self._changed)
        remove.connect("clicked", lambda *_: self._remove(entry))
        if focus:
            key_entry.grab_focus()

    def _remove(self, entry):
        self._rows.remove(entry)
        self.remove(entry[0])
        self._placeholder.set_visible(not self._rows)
        self._changed()

    def _changed(self, *_):
        for _, key_entry, _value in self._rows:
            key = key_entry.get_text().strip()
            if key and not backend.ENV_KEY_RE.match(key):
                key_entry.add_css_class("error")
            else:
                key_entry.remove_css_class("error")
        if self._on_changed:
            self._on_changed()

    def set_pairs(self, pairs):
        for entry in list(self._rows):
            self._rows.remove(entry)
            self.remove(entry[0])
        for key, value in pairs:
            self.add_pair(key, value)
        self._placeholder.set_visible(not self._rows)

    def get_pairs(self) -> list[tuple[str, str]]:
        """Valid pairs only; newlines are not representable and are dropped."""
        pairs = []
        for _, key_entry, value_entry in self._rows:
            key = key_entry.get_text().strip()
            if backend.ENV_KEY_RE.match(key):
                pairs.append((key, value_entry.get_text().replace("\n", " ")))
        return pairs

    def has_invalid(self) -> bool:
        return any(k.get_text().strip() and not backend.ENV_KEY_RE.match(k.get_text().strip())
                   for _, k, _v in self._rows)


class VolumeEditor(Adw.PreferencesGroup):
    """Editable list of host folder -> container path mounts."""

    def __init__(self, title: str, description: str, on_changed=None):
        super().__init__(title=title, description=description)
        self._on_changed = on_changed
        self._rows: list[tuple] = []
        add = Gtk.Button(valign=Gtk.Align.CENTER)
        add.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label="Add"))
        add.add_css_class("flat")
        add.connect("clicked", lambda *_: self.add_volume())
        self.set_header_suffix(add)
        self._placeholder = Adw.ActionRow(title="No extra volumes")
        self._placeholder.add_css_class("dim-label")
        self.add(self._placeholder)

    def add_volume(self, host: str = "", target: str = "", read_only: bool = False):
        row = Adw.PreferencesRow(activatable=False)
        box = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=6)
        host_entry = Gtk.Entry(text=host, placeholder_text="Host folder", hexpand=True)
        target_entry = Gtk.Entry(text=target, placeholder_text="Path in container (same if empty)",
                                 hexpand=True)
        for entry in (host_entry, target_entry):
            entry.add_css_class("monospace")
            entry.connect("changed", self._changed)
        browse = icon_button("folder-open-symbolic", "Choose host folder")
        browse.connect("clicked", self._browse, host_entry)
        read_only_toggle = Gtk.ToggleButton(label="Read-only", active=read_only,
                                            valign=Gtk.Align.CENTER,
                                            tooltip_text="Mount without write access")
        read_only_toggle.add_css_class("flat")
        read_only_toggle.connect("toggled", self._changed)
        remove = icon_button("user-trash-symbolic", "Remove volume")
        for widget in (host_entry, browse, Gtk.Label(label="→"), target_entry,
                       read_only_toggle, remove):
            box.append(widget)
        row.set_child(box)
        item = (row, host_entry, target_entry, read_only_toggle)
        self._rows.append(item)
        self.add(row)
        self._placeholder.set_visible(False)
        remove.connect("clicked", lambda *_: self._remove(item))
        host_entry.grab_focus()

    def _browse(self, _button, entry: Gtk.Entry):
        def chosen(dialog, result):
            try:
                folder = dialog.select_folder_finish(result)
            except GLib.Error:
                return
            if folder and folder.get_path():
                entry.set_text(folder.get_path())

        Gtk.FileDialog(title="Choose a folder to mount").select_folder(
            self.get_root(), None, chosen)

    def _remove(self, item):
        self._rows.remove(item)
        self.remove(item[0])
        self._placeholder.set_visible(not self._rows)
        self._changed()

    def _changed(self, *_):
        for _row, host_entry, target_entry, _ro in self._rows:
            host = host_entry.get_text().strip()
            target = target_entry.get_text().strip()
            self._mark(host_entry, not host or host.startswith(("/", "~")))
            self._mark(target_entry, not target or target.startswith("/"))
        if self._on_changed:
            self._on_changed()

    @staticmethod
    def _mark(entry: Gtk.Entry, ok: bool):
        if ok:
            entry.remove_css_class("error")
        else:
            entry.add_css_class("error")

    def has_invalid(self) -> bool:
        return any(entry.has_css_class("error")
                   for _row, host, target, _ro in self._rows for entry in (host, target))

    def get_items(self) -> list[str]:
        """Volumes as distrobox expects them: /host:/container:rw|ro."""
        items = []
        for _row, host_entry, target_entry, read_only in self._rows:
            host = os.path.expanduser(host_entry.get_text().strip())
            if not host:
                continue
            target = target_entry.get_text().strip() or host
            items.append(f"{host}:{target}:{'ro' if read_only.get_active() else 'rw'}")
        return items


class TaskDialog(Adw.Dialog):
    """Runs a command, streaming its output, and reports success or failure."""

    def __init__(self, title: str, argv: list[str], on_done=None, env=None,
                 close_on_success: bool = False):
        super().__init__(title=title, content_width=640, content_height=420)
        self._argv = argv
        self._env = env
        self._on_done = on_done
        self._close_on_success = close_on_success
        self._proc: subprocess.Popen | None = None
        self._finished = False

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=6, margin_bottom=18, margin_start=18, margin_end=18)

        status = Gtk.Box(spacing=10)
        self._spinner = Gtk.Spinner(spinning=True)
        self._status_icon = Gtk.Image(visible=False)
        self._status = Gtk.Label(label="Working…", xalign=0, hexpand=True,
                                 ellipsize=Pango.EllipsizeMode.END)
        self._status.add_css_class("heading")
        status.append(self._spinner)
        status.append(self._status_icon)
        status.append(self._status)
        box.append(status)

        self._buffer = Gtk.TextBuffer()
        text = Gtk.TextView(buffer=self._buffer, editable=False, cursor_visible=False,
                            monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            top_margin=8, bottom_margin=8, left_margin=10, right_margin=10)
        self._text = text
        scroller = Gtk.ScrolledWindow(vexpand=True, child=text)
        scroller.add_css_class("card")
        scroller.set_overflow(Gtk.Overflow.HIDDEN)
        box.append(scroller)

        self._button = Gtk.Button(label="Cancel", halign=Gtk.Align.END)
        self._button.connect("clicked", self._on_button)
        box.append(self._button)

        view.set_content(box)
        self.set_child(view)
        self.connect("closed", lambda *_: self._kill())

        self._append("$ " + backend.shlex.join(argv) + "\n\n")
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            self._proc = subprocess.Popen(
                self._argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1, env=self._env,
                start_new_session=True, errors="replace")
            for line in self._proc.stdout:
                GLib.idle_add(self._append, backend.ANSI_RE.sub("", line).replace("\r", "\n"))
            code = self._proc.wait()
        except OSError as exc:
            GLib.idle_add(self._append, f"{exc}\n")
            code = 127
        GLib.idle_add(self._done, code)

    def _append(self, text: str):
        self._buffer.insert(self._buffer.get_end_iter(), text)
        mark = self._buffer.create_mark(None, self._buffer.get_end_iter(), False)
        self._text.scroll_mark_onscreen(mark)
        self._buffer.delete_mark(mark)
        return False

    def _done(self, code: int):
        self._finished = True
        ok = code == 0
        self._spinner.set_visible(False)
        self._status_icon.set_visible(True)
        self._status_icon.set_from_icon_name(
            "emblem-ok-symbolic" if ok else "dialog-error-symbolic")
        self._status_icon.add_css_class("success" if ok else "error")
        self._status.set_label("Finished" if ok else f"Failed (exit status {code})")
        self._button.set_label("Close")
        if ok:
            self._button.add_css_class("suggested-action")
        if self._on_done:
            self._on_done(ok)
        if ok and self._close_on_success:
            self.close()
        return False

    def _kill(self):
        if self._proc and self._proc.poll() is None:
            try:
                os.killpg(self._proc.pid, signal.SIGTERM)
            except OSError:
                pass

    def _on_button(self, *_):
        if self._finished:
            self.close()
        else:
            self._kill()
