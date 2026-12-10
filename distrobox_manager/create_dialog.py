# SPDX-License-Identifier: GPL-3.0-or-later
"""The "New container" dialog and its distribution picker."""

from __future__ import annotations

import os
import shlex
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import backend, images  # noqa: E402
from .widgets import EnvEditor, VolumeEditor, icon_button  # noqa: E402


class ImagePicker(Adw.NavigationPage):
    def __init__(self, image_list: list[str], from_upstream: bool, on_pick):
        super().__init__(title="Choose a Distribution")
        self._on_pick = on_pick
        self._rows: list[tuple[Gtk.Widget, str, Adw.ExpanderRow]] = []
        self._expanders: list[Adw.ExpanderRow] = []

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        search = Gtk.SearchEntry(placeholder_text="Search distributions and images")
        search.connect("search-changed", self._filter)
        view.add_top_bar(Adw.Clamp(child=search, maximum_size=560, margin_bottom=6,
                                   margin_start=12, margin_end=12))
        if not from_upstream:
            view.add_top_bar(Adw.Banner(
                title="Could not load distrobox's compatibility list; showing a short built-in list",
                revealed=True))

        page = Adw.PreferencesPage()

        custom = Adw.PreferencesGroup(
            title="Custom image",
            description="Any OCI image reference, e.g. ghcr.io/owner/image:tag")
        entry = Adw.EntryRow(title="Image reference", show_apply_button=True)
        entry.connect("apply", lambda row: row.get_text().strip()
                      and self._on_pick(row.get_text().strip()))
        custom.add(entry)

        self._recommended = Adw.PreferencesGroup(title="Recommended")
        for label, image in images.recommended(image_list):
            self._recommended.add(self._image_row(label, image))

        everything = Adw.PreferencesGroup(
            title="All distributions",
            description=f"{len(image_list)} images known to work with distrobox")
        for family, members in images.grouped(image_list):
            expander = Adw.ExpanderRow(
                title=family,
                subtitle=f"{len(members)} image{'s' if len(members) != 1 else ''}")
            for image in members:
                row = self._image_row(images.short_title(image), image)
                expander.add_row(row)
                self._rows.append((row, f"{family} {image}".lower(), expander))
            self._expanders.append(expander)
            everything.add(expander)

        page.add(self._recommended)
        page.add(everything)
        page.add(custom)
        view.set_content(page)
        self.set_child(view)

    def _image_row(self, title: str, image: str) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, subtitle=image, activatable=True, use_markup=False)
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        row.connect("activated", lambda *_: self._on_pick(image))
        return row

    def _filter(self, entry: Gtk.SearchEntry):
        words = entry.get_text().lower().split()
        matched: set[Adw.ExpanderRow] = set()
        for row, haystack, expander in self._rows:
            visible = all(word in haystack for word in words)
            row.set_visible(visible)
            if visible:
                matched.add(expander)
        for expander in self._expanders:
            expander.set_visible(expander in matched)
            expander.set_expanded(bool(words) and expander in matched)
        self._recommended.set_visible(not words)


class CreateDialog(Adw.Dialog):
    """Collects a backend.CreateSpec. Pass clone_from to clone a container."""

    def __init__(self, settings: backend.Settings, existing_names: set[str], on_create,
                 clone_from: backend.Container | None = None):
        super().__init__(title="Clone Container" if clone_from else "New Container",
                         content_width=660, content_height=820)
        self._settings = settings
        self._existing = existing_names
        self._on_create = on_create
        self._clone = clone_from
        self._image = "" if clone_from else "docker.io/library/ubuntu:24.04"
        self._image_list: list[str] | None = None
        self._from_upstream = True
        self._name_touched = False
        self._home_touched = False
        self._syncing = False
        self._arch_note = ""

        self._nav = Adw.NavigationView()
        self.set_child(self._nav)

        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        header.pack_start(cancel)
        self._create = Gtk.Button(label="Clone" if clone_from else "Create")
        self._create.add_css_class("suggested-action")
        self._create.connect("clicked", self._submit)
        header.pack_end(self._create)
        view.add_top_bar(header)

        page = Adw.PreferencesPage()
        view.set_content(page)
        self._nav.add(Adw.NavigationPage(title=self.get_title(), child=view))

        # ---- identity
        identity = Adw.PreferencesGroup(title="Identity")
        self._display = Adw.EntryRow(title="Friendly name")
        self._name = Adw.EntryRow(title="Container name")
        self._hostname = Adw.EntryRow(title="Hostname (optional)")
        self._display.connect("changed", self._display_changed)
        self._name.connect("changed", self._name_changed)
        self._hostname.connect("changed", self._refresh)
        for row in (self._display, self._name, self._hostname):
            identity.add(row)
        page.add(identity)

        # ---- distribution
        source = Adw.PreferencesGroup(title="Source" if clone_from else "Distribution")
        self._image_row = Adw.ActionRow(use_markup=False)
        if clone_from:
            self._image_row.set_title(f"Clone of “{clone_from.name}”")
            self._image_row.set_subtitle(clone_from.image)
        else:
            self._image_row.set_activatable(True)
            self._image_row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            self._image_row.connect("activated", self._open_picker)
        source.add(self._image_row)
        page.add(source)

        # ---- home
        home = Adw.PreferencesGroup(
            title="Home directory",
            description="An isolated container gets its own $HOME in a separate folder, so its "
                        "dotfiles and data never mix with yours. Distrobox still mounts your "
                        "host home at its usual path, so your files stay reachable.")
        self._isolated = Adw.SwitchRow(
            title="Isolated home", subtitle="Standalone instance with its own home directory",
            active=True)
        self._isolated.connect("notify::active", self._refresh)
        self._home = Adw.EntryRow(title="Home directory path")
        browse = icon_button("folder-open-symbolic", "Choose folder")
        browse.connect("clicked", self._browse_home)
        self._home.add_suffix(browse)
        self._home.connect("changed", self._home_changed)
        home.add(self._isolated)
        home.add(self._home)
        page.add(home)

        # ---- volumes
        self._volumes = VolumeEditor(
            "Volumes", "Extra host folders to mount inside the container (--volume)",
            on_changed=self._refresh)
        page.add(self._volumes)

        # ---- integration
        integration = Adw.PreferencesGroup(title="Hardware and integration")
        nvidia_found = backend.has_nvidia()
        self._nvidia = Adw.SwitchRow(
            title="NVIDIA GPU",
            subtitle=("Integrate the host's NVIDIA drivers (--nvidia)" if nvidia_found else
                      "No NVIDIA driver detected on this host (--nvidia)"),
            active=False)
        self._init = Adw.SwitchRow(
            title="Init system", subtitle="Run systemd or another init inside (--init)")
        self._entry = Adw.SwitchRow(
            title="Add to app menu", subtitle="Create a launcher for this container", active=True)
        self._pull = Adw.SwitchRow(
            title="Always pull image", subtitle="Fetch the newest image even if cached (--pull)")
        self._root = Adw.SwitchRow(
            title="Rootful container",
            subtitle="Run the container manager as root (--root); created in a terminal")
        for row in (self._nvidia, self._init, self._entry, self._pull, self._root):
            row.connect("notify::active", self._refresh)
            integration.add(row)
        page.add(integration)

        # ---- environment
        self._env = EnvEditor(
            "Environment variables",
            "Set permanently inside the container. Per-launch variables can be added later "
            "from the container's page.",
            on_changed=self._refresh)
        page.add(self._env)

        # ---- packages & hooks
        setup = Adw.PreferencesGroup(title="Packages and hooks")
        self._packages = Adw.EntryRow(title="Additional packages (space separated)")
        self._pre_hooks = Adw.EntryRow(title="Pre-init hooks (shell commands)")
        self._hooks = Adw.EntryRow(title="Init hooks (shell commands)")
        for row in (self._packages, self._pre_hooks, self._hooks):
            row.connect("changed", self._refresh)
            setup.add(row)
        page.add(setup)

        # ---- isolation
        isolation = Adw.PreferencesGroup(title="Isolation")
        unshare = Adw.ExpanderRow(title="Unshare from host",
                                  subtitle="Stop sharing selected namespaces with the host")
        self._unshare = {}
        for key, title, subtitle in (
            ("unshare_all", "Everything", "--unshare-all"),
            ("unshare_netns", "Network", "--unshare-netns"),
            ("unshare_ipc", "IPC", "--unshare-ipc"),
            ("unshare_process", "Processes", "--unshare-process"),
            ("unshare_devsys", "Devices and sysfs", "--unshare-devsys"),
            ("unshare_groups", "Additional groups", "--unshare-groups"),
        ):
            row = Adw.SwitchRow(title=title, subtitle=subtitle)
            row.connect("notify::active", self._refresh)
            unshare.add_row(row)
            self._unshare[key] = row
        isolation.add(unshare)
        page.add(isolation)

        # ---- advanced
        advanced = Adw.PreferencesGroup(title="Advanced")
        self._platform = Adw.EntryRow(title="Platform, e.g. linux/amd64 (optional)")
        self._flags = Adw.EntryRow(title="Additional container manager flags")
        for row in (self._platform, self._flags):
            row.connect("changed", self._refresh)
            advanced.add(row)
        preview = Adw.ExpanderRow(title="Command preview")
        self._preview = Gtk.Label(xalign=0, wrap=True, selectable=True, margin_top=10,
                                  margin_bottom=10, margin_start=12, margin_end=12)
        self._preview.add_css_class("monospace")
        preview.add_row(Adw.PreferencesRow(child=self._preview, activatable=False))
        advanced.add(preview)
        page.add(advanced)

        finish = Adw.PreferencesGroup()
        self._open_after = Adw.SwitchRow(
            title="Open terminal when finished",
            subtitle="The first start sets the container up and can take a few minutes",
            active=True)
        finish.add(self._open_after)
        page.add(finish)

        if clone_from:
            self._display.set_text(f"{clone_from.name} copy")
        self._set_image(self._image)
        self._refresh()
        if not clone_from:
            threading.Thread(target=self._load_images, daemon=True).start()

    # ------------------------------------------------------------ image handling

    def _load_images(self):
        image_list, upstream = images.compatible_images()
        GLib.idle_add(self._images_loaded, image_list, upstream)

    def _images_loaded(self, image_list, upstream):
        self._image_list, self._from_upstream = image_list, upstream
        return False

    def _open_picker(self, *_):
        image_list = self._image_list or list(images.FALLBACK)
        upstream = self._from_upstream and self._image_list is not None
        self._nav.push(ImagePicker(image_list, upstream, self._picked))

    def _picked(self, image: str):
        self._nav.pop()
        self._set_image(image)
        self._refresh()

    def _set_image(self, image: str):
        if self._clone:
            return
        self._image = image
        self._arch_note = "Checking architecture support…"
        self._update_image_row()
        threading.Thread(target=self._check_arch, args=(image,), daemon=True).start()

    def _check_arch(self, image: str):
        archs = backend.image_architectures(image)
        GLib.idle_add(self._arch_checked, image, archs)

    def _arch_checked(self, image: str, archs: set):
        if image != self._image:
            return False
        host = backend.host_arch()
        if not archs:
            self._arch_note = ""
        elif host in archs:
            self._arch_note = f"✓ Published for {host}"
        else:
            self._arch_note = (f"⚠ Not published for {host} (only {', '.join(sorted(archs))}); "
                               "it needs emulation to run here")
        self._update_image_row()
        return False

    def _update_image_row(self):
        self._image_row.set_title(f"{images.family_of(self._image)} — "
                                  f"{images.short_title(self._image)}")
        subtitle = self._image
        if self._arch_note:
            subtitle += "\n" + self._arch_note
        self._image_row.set_subtitle(subtitle)

    # ------------------------------------------------------------------ syncing

    def _display_changed(self, *_):
        if not self._name_touched:
            self._syncing = True
            self._name.set_text(backend.slugify(self._display.get_text()))
            self._syncing = False
        self._refresh()

    def _name_changed(self, *_):
        if not self._syncing:
            self._name_touched = bool(self._name.get_text())
        if not self._home_touched:
            self._syncing = True
            name = self._name.get_text().strip()
            self._home.set_text(self._settings.home_for(name) if name else "")
            self._syncing = False
        self._refresh()

    def _home_changed(self, *_):
        if not self._syncing:
            self._home_touched = bool(self._home.get_text())
        self._refresh()

    def _browse_home(self, *_):
        dialog = Gtk.FileDialog(title="Choose the container's home directory")
        dialog.select_folder(self.get_root(), None, self._home_chosen)

    def _home_chosen(self, dialog, result):
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder and folder.get_path():
            self._home.set_text(folder.get_path())

    # --------------------------------------------------------------- validation

    def spec(self) -> backend.CreateSpec:
        return backend.CreateSpec(
            name=self._name.get_text().strip(),
            image=self._image,
            display_name=self._display.get_text().strip(),
            hostname=self._hostname.get_text().strip(),
            home=self._home.get_text().strip() if self._isolated.get_active() else "",
            clone=self._clone.name if self._clone else "",
            nvidia=self._nvidia.get_active(),
            init=self._init.get_active(),
            root=self._root.get_active(),
            pull=self._pull.get_active(),
            no_entry=not self._entry.get_active(),
            platform=self._platform.get_text().strip(),
            env=self._env.get_pairs(),
            volumes=self._volumes.get_items(),
            packages=self._packages.get_text(),
            init_hooks=self._hooks.get_text(),
            pre_init_hooks=self._pre_hooks.get_text(),
            additional_flags=self._flags.get_text(),
            **{key: row.get_active() for key, row in self._unshare.items()},
        )

    def _refresh(self, *_):
        spec = self.spec()
        self._home.set_visible(self._isolated.get_active())

        name_ok = bool(backend.NAME_RE.match(spec.name)) and spec.name not in self._existing
        host_ok = not spec.hostname or bool(backend.HOSTNAME_RE.match(spec.hostname))
        home_ok = not self._isolated.get_active() or (
            bool(spec.home) and os.path.isabs(os.path.expanduser(spec.home)))
        for row, ok in ((self._name, name_ok or not spec.name), (self._hostname, host_ok),
                        (self._home, home_ok)):
            if ok:
                row.remove_css_class("error")
            else:
                row.add_css_class("error")
        if spec.name in self._existing:
            self._name.set_title("Container name (already in use)")
        else:
            self._name.set_title("Container name")

        valid = (name_ok and host_ok and home_ok and not self._env.has_invalid()
                 and not self._volumes.has_invalid()
                 and bool(spec.image or spec.clone))
        self._create.set_sensitive(valid)
        self._preview.set_label(shlex.join(backend.create_argv(spec)) if spec.name else "—")

    def _submit(self, *_):
        spec = self.spec()
        open_after = self._open_after.get_active()
        self.close()
        self._on_create(spec, open_after)
