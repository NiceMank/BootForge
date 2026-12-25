"""Official OS download catalog native GTK4/Libadwaita view."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")

from gi.repository import Adw, Gio, Gtk, Pango

from bootforge_ui.backend import ActiveProcessController, default_downloads_dir
from engine.catalog import get_localized_catalog, inspect_local_catalog_file
from engine.i18n import get_current_language, t
from bootforge_ui.theme import esc, make_icon_button, set_button_text


_OS_MONOGRAM = {
    "ubuntu": "Ub",
    "mint": "Lm",
    "debian": "Db",
    "rescue": "Sr",
    "gparted": "Gp",
    "kali": "Kl",
}


class CatalogView(Gtk.ScrolledWindow):
    """Official HTTPS OS catalog adapting between Simple and Advanced modes."""

    def __init__(
        self,
        proc_ctrl: ActiveProcessController,
        on_telemetry: Callable[[Dict[str, Any]], None],
        on_log: Callable[[str, str], None],
        on_toast: Callable[[str], None],
        on_busy_change: Callable[[bool], None],
        on_use_in_direct: Callable[[str], None],
        on_use_in_ventoy: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self._proc = proc_ctrl
        self._on_telemetry = on_telemetry
        self._on_log = on_log
        self._on_toast = on_toast
        self._on_busy_change = on_busy_change
        self._on_use_in_direct = on_use_in_direct
        self._on_use_in_ventoy = on_use_in_ventoy

        self._simple_mode = True
        self._dest_dir = str(default_downloads_dir())
        self._active_category_idx = 0
        self._search_query = ""
        self._downloaded_paths: Dict[str, str] = {}
        self._downloaded_status: Dict[str, str] = {}
        self._dl_buttons: List[Gtk.Button] = []
        self._cat_buttons: List[Gtk.ToggleButton] = []

        self._clamp = Adw.Clamp(
            maximum_size=900,
            margin_top=16,
            margin_bottom=18,
            margin_start=18,
            margin_end=18,
        )
        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)

        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        self._linked = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._linked.add_css_class("linked")
        top_bar.append(self._linked)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        top_bar.append(spacer)

        self._dest_lbl = Gtk.Label(label=t("catalog_folder_lbl", path=self._dest_dir))
        self._dest_lbl.add_css_class("caption")
        self._dest_lbl.add_css_class("dim-label")
        self._dest_lbl.set_ellipsize(Pango.EllipsizeMode.START)
        self._dest_lbl.set_max_width_chars(30)
        top_bar.append(self._dest_lbl)

        self._btn_open_dir = Gtk.Button(icon_name="folder-symbolic", tooltip_text=t("catalog_open_folder"))
        self._btn_open_dir.connect("clicked", self._open_dest_folder)
        top_bar.append(self._btn_open_dir)

        self._folder_btn = make_icon_button(t("catalog_folder_btn"), "folder-open-symbolic")
        self._folder_btn.connect("clicked", self._pick_dest_folder)
        top_bar.append(self._folder_btn)

        root_box.append(top_bar)

        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text(t("catalog_search_ph"))
        self._search_entry.connect("search-changed", self._on_search_changed)
        root_box.append(self._search_entry)

        self._group = Adw.PreferencesGroup()
        root_box.append(self._group)

        self._clamp.set_child(root_box)
        self.set_child(self._clamp)
        self._scan_existing_downloads()
        self.set_simple_mode(True)

    def _scan_existing_downloads(self) -> None:
        self._downloaded_status.clear()
        for item in get_localized_catalog(get_current_language()):
            found, status = inspect_local_catalog_file(item, self._dest_dir)
            if found:
                self._downloaded_paths[item["id"]] = found
                self._downloaded_status[item["id"]] = status

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_query = entry.get_text().strip().lower()
        self._rebuild_rows()

    def apply_language(self) -> None:
        """Update localized text and reload catalog items."""
        self._dest_lbl.set_label(t("catalog_folder_lbl", path=self._dest_dir))
        set_button_text(self._folder_btn, t("catalog_folder_btn"))
        self._btn_open_dir.set_tooltip_text(t("catalog_open_folder"))
        self._search_entry.set_placeholder_text(t("catalog_search_ph"))
        self._rebuild_category_buttons()
        self._rebuild_rows()

    def set_simple_mode(self, simple: bool) -> None:
        self._simple_mode = simple
        self._clamp.set_maximum_size(900 if simple else 1120)
        self._active_category_idx = 0
        self._rebuild_category_buttons()
        self._rebuild_rows()

    def _get_category_labels(self) -> List[str]:
        if self._simple_mode:
            return [
                t("catalog_cat_all_simple"),
                t("catalog_cat_current_simple"),
                t("catalog_cat_rescue_simple"),
                t("catalog_cat_security_simple"),
            ]
        return [
            t("catalog_cat_all_adv"),
            t("catalog_cat_desktop_adv"),
            t("catalog_cat_security_adv"),
            t("catalog_cat_rescue_adv"),
        ]

    def _rebuild_category_buttons(self) -> None:
        while child := self._linked.get_first_child():
            self._linked.remove(child)
        self._cat_buttons.clear()

        cats = self._get_category_labels()
        first_btn: Gtk.ToggleButton | None = None
        for idx, cat in enumerate(cats):
            btn = Gtk.ToggleButton(label=cat)
            if idx == 0:
                first_btn = btn
                btn.set_active(True)
            else:
                btn.set_group(first_btn)
            btn.connect("toggled", lambda b, i=idx: self._on_category_toggled(b, i))
            self._linked.append(btn)
            self._cat_buttons.append(btn)

    def _on_category_toggled(self, btn: Gtk.ToggleButton, index: int) -> None:
        if btn.get_active():
            self._active_category_idx = index
            self._rebuild_rows()

    def _open_dest_folder(self, *_args: Any) -> None:
        try:
            Gio.AppInfo.launch_default_for_uri(Path(self._dest_dir).as_uri(), None)
        except Exception as exc:
            self._on_toast(str(exc))

    def _pick_dest_folder(self, *_args: Any) -> None:
        dlg = Gtk.FileDialog(title=t("catalog_dest_folder"))
        win = self.get_root()
        assert isinstance(win, Gtk.Window)

        def _done(source: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                f = source.select_folder_finish(res)
                if f and f.get_path():
                    self._dest_dir = f.get_path() or self._dest_dir
                    self._dest_lbl.set_label(t("catalog_folder_lbl", path=self._dest_dir))
                    self._downloaded_paths.clear()
                    self._scan_existing_downloads()
                    self._rebuild_rows()
            except Exception:
                pass

        dlg.select_folder(win, None, _done)

    def _open_checksum_uri(self, uri: str) -> None:
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except Exception as exc:
            self._on_toast(str(exc))

    def _rebuild_rows(self) -> None:
        parent = self._group.get_parent()
        assert isinstance(parent, Gtk.Box)
        parent.remove(self._group)

        title = t("catalog_title")
        desc = t("catalog_desc")
        cat_key = "simple_category" if self._simple_mode else "category"

        self._group = Adw.PreferencesGroup(title=esc(title), description=esc(desc))
        self._dl_buttons.clear()

        cur_lang = get_current_language()
        all_catalog = get_localized_catalog(cur_lang)
        cat_labels = self._get_category_labels()
        target_cat = cat_labels[self._active_category_idx] if self._active_category_idx < len(cat_labels) else cat_labels[0]

        items = [
            it
            for it in all_catalog
            if (self._active_category_idx == 0 or it.get(cat_key) == target_cat)
            and (
                not self._search_query
                or self._search_query in f"{it['name']} {it['version']} {it['description']} {it['category']}".lower()
            )
        ]

        if not items:
            empty = Adw.StatusPage(
                icon_name="system-search-symbolic",
                title=t("catalog_empty_search"),
            )
            empty.add_css_class("compact")
            self._group.add(empty)
            parent.append(self._group)
            return

        for item in items:
            if self._simple_mode:
                row_title = f"{item['name']} {item['version']}" if item["version"] not in item["name"] else item["name"]
                row_sub = f"{item['simple_description']} · {item['size_hint']}"
            else:
                row_title = f"{item['name']} · {item['version']}"
                row_sub = f"{item['description']} ({item['architecture']} · {item['size_hint']} · {item['persistence_hint']})"

            row = Adw.ActionRow(use_markup=False, title=row_title, subtitle=row_sub)

            icon_key = item.get("icon_key", "default")
            badge_ic = Gtk.Label(label=_OS_MONOGRAM.get(icon_key, "OS"))
            badge_ic.add_css_class("bf-os-badge")
            badge_ic.add_css_class(f"bf-os-{icon_key}" if icon_key in _OS_MONOGRAM else "bf-os-default")
            badge_ic.set_valign(Gtk.Align.CENTER)
            row.add_prefix(badge_ic)

            if not self._simple_mode:
                badge = Gtk.Label(label=item["category"])
                badge.add_css_class("bf-status-pill")
                badge.add_css_class("bf-pill-cyan")
                badge.set_valign(Gtk.Align.CENTER)
                row.add_suffix(badge)

                sha_btn = Gtk.Button(label=t("catalog_btn_checksum"))
                sha_btn.set_valign(Gtk.Align.CENTER)
                sha_btn.connect("clicked", lambda _b, u=item["checksum_page"]: self._open_checksum_uri(u))
                row.add_suffix(sha_btn)

            saved_path = self._downloaded_paths.get(item["id"])
            if saved_path and os.path.isfile(saved_path):
                is_ver = self._downloaded_status.get(item["id"]) == "verified"
                dl_pill = Gtk.Label(
                    label=t("catalog_downloaded_badge") if is_ver else t("catalog_present_unverified_badge")
                )
                dl_pill.add_css_class("bf-status-pill")
                dl_pill.add_css_class("bf-pill-ok" if is_ver else "bf-pill-warn")
                dl_pill.set_valign(Gtk.Align.CENTER)
                row.add_suffix(dl_pill)

                btn_use = Gtk.Button(label=t("catalog_btn_use_simple") if self._simple_mode else t("catalog_btn_use_adv"))
                btn_use.set_valign(Gtk.Align.CENTER)
                btn_use.connect("clicked", lambda _b, p=saved_path: self._on_use_in_direct(p))
                btn_vtoy = Gtk.Button(label=t("catalog_btn_ventoy_simple") if self._simple_mode else t("catalog_btn_ventoy_adv"))
                btn_vtoy.add_css_class("suggested-action")
                btn_vtoy.set_valign(Gtk.Align.CENTER)
                btn_vtoy.connect("clicked", lambda _b, p=saved_path: self._on_use_in_ventoy(p))
                row.add_suffix(btn_use)
                row.add_suffix(btn_vtoy)
            else:
                dl_btn = make_icon_button(
                    t("catalog_btn_dl_simple") if self._simple_mode else t("catalog_btn_dl_adv"),
                    "folder-download-symbolic",
                    ("suggested-action",),
                )
                dl_btn.set_valign(Gtk.Align.CENTER)
                dl_btn.set_sensitive(not self._proc.is_busy())
                dl_btn.connect("clicked", lambda _b, it=item: self._start_download(it))
                row.add_suffix(dl_btn)
                self._dl_buttons.append(dl_btn)

            self._group.add(row)

        parent.append(self._group)

    def sync_sensitivity(self) -> None:
        busy = self._proc.is_busy()
        for b in self._dl_buttons:
            b.set_sensitive(not busy)

    def _start_download(self, item: Dict[str, str]) -> None:
        if self._proc.is_busy():
            self._on_toast(t("app_job_busy"))
            return

        done_fired = False

        def _done(ok: bool, path_or_err: str) -> None:
            nonlocal done_fired
            done_fired = True
            self._on_busy_change(False)
            self.sync_sensitivity()
            if ok:
                self._downloaded_paths[item["id"]] = path_or_err
                if hasattr(self, "_downloaded_status"):
                    self._downloaded_status[item["id"]] = "verified" if item.get("sha256") else "present_unverified"
                self._rebuild_rows()
                self._on_toast(t("catalog_dl_done_toast", name=Path(path_or_err).name))
            else:
                self._on_toast(t("catalog_dl_err_toast", err=path_or_err))

        started = self._proc.run_catalog_download(item, self._dest_dir, self._on_telemetry, _done)
        if not started:
            self._on_toast(t("app_job_busy"))
            self.sync_sensitivity()
            return
        self._on_log("info", f"Téléchargement officiel : {item['url']}")
        if not done_fired:
            self._on_busy_change(True)
            self.sync_sensitivity()
