"""Main BootForge native GTK4 / Libadwaita window & AdwApplication."""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Dict, List, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from engine.disk_utils import check_system_dependencies, list_block_devices
from engine.i18n import (
    get_current_language,
    set_current_language,
    subscribe_language_changed,
    t,
)
from bootforge_ui import __app_id__, __version__
from bootforge_ui.backend import ActiveProcessController, PROJECT_ROOT, run_async
from bootforge_ui.theme import (
    format_bytes,
    format_speed,
    install_css,
    load_prefs,
    make_icon_button,
    save_prefs,
    set_button_text,
)
from bootforge_ui.views_catalog import CatalogView
from bootforge_ui.views_direct import DirectFlashView
from bootforge_ui.views_toolbox import ToolboxView
from bootforge_ui.views_ventoy import MultiBootView
from bootforge_ui.widgets import PreflightDialog, UpdatesDialog
from engine.updater import UpdateCheckResult, check_for_update


class BootForgeWindow(Adw.ApplicationWindow):
    """Native GNOME/Libadwaita USB creator supporting Simple and Advanced modes."""

    def __init__(self, app: Adw.Application, initial_iso: str = "") -> None:
        super().__init__(application=app)
        self.set_title("BootForge")
        self.set_default_size(1240, 810)
        self.set_size_request(860, 620)

        self._proc = ActiveProcessController()
        self._devices: List[Dict[str, Any]] = []
        self._visible_devices: List[Dict[str, Any]] = []
        self._selected_device_path = ""
        self._show_locked = False
        self._deps: Optional[Dict[str, Any]] = None
        self._log_count = 0
        self._max_log_lines = 1500
        self._dropdown_updating = False
        self._mode_updating = False
        self._latest_update_result: Optional[UpdateCheckResult] = None
        self._hotplug_timer_id = 0
        self._refresh_gen = 0
        self._refresh_in_flight = False
        self._refresh_pending = False
        self._deferred_hotplug_refresh = False
        self._job_copy_warnings = 0
        self._allow_close_now = False

        prefs = load_prefs()
        self._simple_mode = prefs.get("mode", "simple") != "advanced"

        self._style_mgr = Adw.StyleManager.get_default()
        self._style_mgr.set_color_scheme(Adw.ColorScheme.DEFAULT)

        self._register_window_actions()

        toolbar_view = Adw.ToolbarView()

        # ================= HEADER BAR =================
        header = Adw.HeaderBar()

        brand_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        icon_file = PROJECT_ROOT / "assets" / "icon.png"
        if icon_file.is_file():
            img = Gtk.Image.new_from_file(str(icon_file))
            img.set_pixel_size(22)
        else:
            img = Gtk.Image.new_from_icon_name("drive-removable-media-symbolic")
            img.set_pixel_size(20)
        brand_box.append(img)

        brand_lbl = Gtk.Label(label="BootForge")
        brand_lbl.add_css_class("heading")
        brand_box.append(brand_lbl)
        header.pack_start(brand_box)

        self._btn_update_pill = Gtk.Button(label="")
        self._btn_update_pill.add_css_class("bf-update-pill")
        self._btn_update_pill.set_visible(False)
        self._btn_update_pill.connect("clicked", self._open_updates)
        header.pack_start(self._btn_update_pill)

        self._switcher = Adw.ViewSwitcher()
        self._switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(self._switcher)

        # Primary GNOME app menu
        self._app_menu = Gio.Menu()
        self._app_menu.append(t("menu_theme"), "win.toggle-theme")
        self._app_menu.append(t("menu_preflight"), "win.preflight")
        self._app_menu.append(t("menu_logs"), "win.toggle-logs")
        self._app_menu.append(t("menu_lang"), "win.toggle-lang")
        self._app_menu.append(t("menu_updates"), "win.updates")
        self._app_menu.append(t("menu_about"), "win.about")

        menu_btn = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            tooltip_text="Menu",
            menu_model=self._app_menu,
        )

        cur_lang = get_current_language()
        self._btn_lang = Gtk.Button(label="FR" if cur_lang == "fr" else "EN")
        self._btn_lang.add_css_class("bf-mono")
        self._btn_lang.set_tooltip_text(t("app_lang_tip"))
        self._btn_lang.connect("clicked", lambda *_: self._toggle_language())

        self._btn_console = Gtk.ToggleButton(
            icon_name="utilities-terminal-symbolic",
            tooltip_text=f"{t('app_console_tip')} (Ctrl+L)",
        )
        self._btn_console.connect("toggled", self._on_console_toggled)

        # Linked Simple / Avancé mode selector
        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        mode_box.add_css_class("linked")
        self._btn_simple = Gtk.ToggleButton(label=t("mode_simple"))
        self._btn_simple.set_tooltip_text(t("mode_simple_tip"))
        self._btn_advanced = Gtk.ToggleButton(label=t("mode_advanced"))
        self._btn_advanced.set_group(self._btn_simple)
        self._btn_advanced.set_tooltip_text(t("mode_advanced_tip"))

        self._btn_simple.connect("toggled", self._on_mode_toggled)
        mode_box.append(self._btn_simple)
        mode_box.append(self._btn_advanced)

        header.pack_end(menu_btn)
        header.pack_end(self._btn_lang)
        header.pack_end(self._btn_console)
        header.pack_end(mode_box)
        toolbar_view.add_top_bar(header)

        # ================= PERSISTENT TARGET USB BAR =================
        dev_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        dev_bar.add_css_class("bf-device-bar")

        usb_ic = Gtk.Image.new_from_icon_name("drive-removable-media-symbolic")
        usb_ic.set_pixel_size(18)
        dev_bar.append(usb_ic)

        self._usb_lbl = Gtk.Label(label=t("app_device_label"))
        self._usb_lbl.add_css_class("heading")
        dev_bar.append(self._usb_lbl)

        self._dev_dropdown = Gtk.DropDown()
        self._dev_dropdown.set_hexpand(True)
        self._dev_dropdown.connect("notify::selected", self._on_device_selected)
        dev_bar.append(self._dev_dropdown)

        self._dev_meta_lbl = Gtk.Label(label="")
        self._dev_meta_lbl.add_css_class("bf-status-pill")
        self._dev_meta_lbl.add_css_class("bf-pill-neutral")
        self._dev_meta_lbl.add_css_class("bf-mono")
        self._dev_meta_lbl.set_visible(False)
        dev_bar.append(self._dev_meta_lbl)

        self._chk_locked = Gtk.CheckButton(label=f"{t('app_system_disks')} (0)")
        self._chk_locked.set_tooltip_text(t("app_locked_tip"))
        self._chk_locked.connect("toggled", self._on_toggle_locked)
        dev_bar.append(self._chk_locked)

        self._btn_refresh_dev = make_icon_button(t("app_refresh"), "view-refresh-symbolic")
        self._btn_refresh_dev.set_tooltip_text(f"{t('app_refresh')} (Ctrl+R)")
        self._btn_refresh_dev.connect("clicked", lambda *_: self.refresh_devices())
        dev_bar.append(self._btn_refresh_dev)

        # ================= MAIN STACK + TOAST OVERLAY =================
        main_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        main_vbox.append(dev_bar)

        self._toast_overlay = Adw.ToastOverlay()
        self._toast_overlay.set_vexpand(True)

        self._stack = Adw.ViewStack()
        self._switcher.set_stack(self._stack)

        self._view_direct = DirectFlashView(
            get_device=self.get_selected_device,
            is_busy=self._proc.is_busy,
            on_start_job=self.start_engine_job,
            on_log=self.append_log,
            on_toast=self.show_toast,
            on_layout_changed=lambda: None,
        )
        self._page_direct = self._stack.add_titled(self._view_direct, "direct", t("nav_direct_simple"))
        self._page_direct.set_icon_name("media-optical-symbolic")

        self._view_ventoy = MultiBootView(
            get_device=self.get_selected_device,
            is_busy=self._proc.is_busy,
            on_start_job=self.start_engine_job,
            on_log=self.append_log,
            on_toast=self.show_toast,
        )
        self._page_ventoy = self._stack.add_titled(self._view_ventoy, "ventoy", t("nav_ventoy_simple"))
        self._page_ventoy.set_icon_name("drive-multidisk-symbolic")

        self._view_toolbox = ToolboxView(
            get_device=self.get_selected_device,
            proc_ctrl=self._proc,
            on_start_job=self.start_engine_job,
            on_telemetry=self.handle_telemetry,
            on_log=self.append_log,
            on_toast=self.show_toast,
            on_busy_change=self._on_busy_changed,
        )
        self._page_toolbox = self._stack.add_titled(self._view_toolbox, "toolbox", t("nav_toolbox_simple"))
        self._page_toolbox.set_icon_name("applications-system-symbolic")

        self._view_catalog = CatalogView(
            proc_ctrl=self._proc,
            on_telemetry=self.handle_telemetry,
            on_log=self.append_log,
            on_toast=self.show_toast,
            on_busy_change=self._on_busy_changed,
            on_use_in_direct=self._jump_to_direct_with_iso,
            on_use_in_ventoy=self._jump_to_ventoy_with_iso,
        )
        self._page_catalog = self._stack.add_titled(self._view_catalog, "catalog", t("nav_catalog_simple"))
        self._page_catalog.set_icon_name("folder-download-symbolic")

        self._toast_overlay.set_child(self._stack)
        main_vbox.append(self._toast_overlay)

        # ================= COLLAPSIBLE LOG CONSOLE =================
        self._console_revealer = Gtk.Revealer()
        self._console_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self._console_revealer.set_reveal_child(False)

        term_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        term_wrap.add_css_class("bf-terminal-wrap")

        term_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        term_bar.set_margin_top(6)
        term_bar.set_margin_bottom(6)
        term_bar.set_margin_start(14)
        term_bar.set_margin_end(14)
        self._tlbl = Gtk.Label(label=t("bar_journal_title"))
        self._tlbl.add_css_class("caption")
        self._tlbl.add_css_class("bf-mono")
        self._tlbl.set_hexpand(True)
        self._tlbl.set_xalign(0)
        term_bar.append(self._tlbl)

        self._btn_copy_log = Gtk.Button(label=t("bar_journal_copy"))
        self._btn_copy_log.add_css_class("flat")
        self._btn_copy_log.connect("clicked", self._copy_logs)
        self._btn_clr_log = Gtk.Button(label=t("bar_journal_clear"))
        self._btn_clr_log.add_css_class("flat")
        self._btn_clr_log.connect("clicked", self._clear_logs)
        term_bar.append(self._btn_copy_log)
        term_bar.append(self._btn_clr_log)
        term_wrap.append(term_bar)

        term_scroll = Gtk.ScrolledWindow()
        term_scroll.set_min_content_height(150)
        term_scroll.set_max_content_height(190)
        self._log_view = Gtk.TextView(editable=False, cursor_visible=False)
        self._log_view.set_monospace(True)
        self._log_view.add_css_class("bf-terminal-view")
        self._log_view.set_top_margin(6)
        self._log_view.set_bottom_margin(8)
        self._log_view.set_left_margin(14)
        self._log_view.set_right_margin(14)
        term_scroll.set_child(self._log_view)
        term_wrap.append(term_scroll)

        self._console_revealer.set_child(term_wrap)
        main_vbox.append(self._console_revealer)

        # ================= BOTTOM STATUS & PROGRESS BAR =================
        status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        status_bar.add_css_class("bf-statusbar")

        self._status_dot = Gtk.Box()
        self._status_dot.add_css_class("bf-status-dot")
        self._status_dot.add_css_class("bf-dot-ok")
        self._status_dot.set_valign(Gtk.Align.CENTER)
        status_bar.append(self._status_dot)

        self._status_badge = Gtk.Label(label=t("status_badge_ready"))
        self._status_badge.add_css_class("bf-status-pill")
        self._status_badge.add_css_class("bf-pill-ok")
        self._status_badge.add_css_class("bf-mono")
        self._status_badge.set_visible(False)
        status_bar.append(self._status_badge)

        self._status_msg = Gtk.Label(label=t("status_ready"), xalign=0)
        self._status_msg.set_ellipsize(Pango.EllipsizeMode.END)
        self._status_msg.set_hexpand(True)
        status_bar.append(self._status_msg)

        self._speed_lbl = Gtk.Label(label="")
        self._speed_lbl.add_css_class("caption")
        self._speed_lbl.add_css_class("bf-mono")
        self._speed_lbl.add_css_class("accent")
        self._speed_lbl.set_visible(False)
        status_bar.append(self._speed_lbl)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_size_request(190, -1)
        self._progress_bar.set_valign(Gtk.Align.CENTER)
        self._progress_bar.set_fraction(0.0)
        status_bar.append(self._progress_bar)

        self._pct_lbl = Gtk.Label(label="0 %")
        self._pct_lbl.add_css_class("caption")
        self._pct_lbl.add_css_class("bf-mono")
        status_bar.append(self._pct_lbl)

        self._btn_cancel = make_icon_button(t("bar_btn_cancel"), "process-stop-symbolic", ("destructive-action",))
        self._btn_cancel.set_visible(False)
        self._btn_cancel.connect("clicked", self._cancel_active)
        status_bar.append(self._btn_cancel)

        self._btn_log_count = Gtk.Button(label=t("bar_journal_btn", count=0))
        self._btn_log_count.add_css_class("flat")
        self._btn_log_count.add_css_class("bf-mono")
        self._btn_log_count.connect("clicked", lambda *_: self._btn_console.set_active(not self._btn_console.get_active()))
        status_bar.append(self._btn_log_count)

        main_vbox.append(status_bar)

        toolbar_view.set_content(main_vbox)
        self.set_content(toolbar_view)

        # Keyboard shortcuts & safe close guard
        self._install_shortcuts()
        self.connect("close-request", self._on_close_request)

        # Live USB hotplug auto-refresh (debounced)
        self._install_hotplug_monitor()

        # Language listener
        subscribe_language_changed(self._on_language_changed)

        # Apply saved or default mode
        self.set_simple_mode(self._simple_mode, persist=False)

        # Initial load
        self.refresh_devices()
        self.refresh_deps()
        if prefs.get("auto_check_updates", True) and os.environ.get("BOOTFORGE_NO_STARTUP_UPDATE") != "1":
            GLib.timeout_add_seconds(3, self._schedule_startup_update_check)
        if initial_iso and os.path.isfile(initial_iso):
            self._view_direct.load_iso_external(initial_iso)

    def _install_hotplug_monitor(self) -> None:
        try:
            self._vol_monitor = Gio.VolumeMonitor.get()
            for sig in ("drive-connected", "drive-disconnected", "volume-added", "volume-removed"):
                self._vol_monitor.connect(sig, self._on_hotplug_event)
        except Exception:
            self._vol_monitor = None

    def _on_hotplug_event(self, *_args: Any) -> None:
        if self._proc.is_busy():
            self._deferred_hotplug_refresh = True
            return
        if self._hotplug_timer_id:
            GLib.source_remove(self._hotplug_timer_id)
        self._hotplug_timer_id = GLib.timeout_add(650, self._fire_hotplug_refresh)

    def _fire_hotplug_refresh(self) -> bool:
        self._hotplug_timer_id = 0
        self.refresh_devices(silent=True)
        return False

    def _install_shortcuts(self) -> None:
        shortcuts = [
            ("<Ctrl>r", "win.refresh-devices"),
            ("<Ctrl>l", "win.toggle-logs"),
            ("<Ctrl>o", "win.open-iso"),
            ("<Ctrl><Shift>m", "win.toggle-mode"),
            ("<Ctrl>u", "win.updates"),
            ("<Ctrl>1", "win.tab-direct"),
            ("<Ctrl>2", "win.tab-ventoy"),
            ("<Ctrl>3", "win.tab-toolbox"),
            ("<Ctrl>4", "win.tab-catalog"),
        ]
        ctrl = Gtk.ShortcutController()
        ctrl.set_scope(Gtk.ShortcutScope.LOCAL)
        for accel, action_name in shortcuts:
            trigger = Gtk.ShortcutTrigger.parse_string(accel)
            action = Gtk.NamedAction.new(action_name)
            if trigger and action:
                ctrl.add_shortcut(Gtk.Shortcut.new(trigger, action))
        self.add_controller(ctrl)

    def _on_close_request(self, *_args: Any) -> bool:
        if self._allow_close_now or not self._proc.is_busy():
            return False

        dlg = Adw.AlertDialog(
            heading=t("close_guard_title"),
            body=t("close_guard_body"),
        )
        dlg.add_response("stay", t("close_guard_stay"))
        dlg.add_response("quit", t("close_guard_quit"))
        dlg.set_response_appearance("quit", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("stay")
        dlg.set_close_response("stay")

        def _on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp == "quit":
                stopped = self._proc.cancel_and_wait(grace_sec=1.5, kill_wait_sec=2.0, thread_timeout_sec=6.0)
                if stopped:
                    self._allow_close_now = True
                    self.close()
                else:
                    self.show_toast(t("app_job_busy"))

        dlg.connect("response", _on_resp)
        dlg.present(self)
        return True

    def _register_window_actions(self) -> None:
        def _add(name: str, cb: Any) -> None:
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)

        _add("toggle-theme", self._cycle_theme)
        _add("preflight", self._open_preflight)
        _add("toggle-logs", lambda *_: self._btn_console.set_active(not self._btn_console.get_active()))
        _add("toggle-lang", lambda *_: self._toggle_language())
        _add("updates", self._open_updates)
        _add("about", self._open_about)
        _add("refresh-devices", lambda *_: self.refresh_devices())
        _add("open-iso", self._open_iso_action)
        _add("toggle-mode", lambda *_: self.set_simple_mode(not self._simple_mode, persist=True))
        _add("tab-direct", lambda *_: self._stack.set_visible_child_name("direct"))
        _add("tab-ventoy", lambda *_: self._stack.set_visible_child_name("ventoy"))
        _add("tab-toolbox", lambda *_: self._stack.set_visible_child_name("toolbox"))
        _add("tab-catalog", lambda *_: self._stack.set_visible_child_name("catalog"))

    def _open_iso_action(self, *_args: Any) -> None:
        self._stack.set_visible_child_name("direct")
        self._view_direct._pick_iso_file()

    def _on_language_changed(self, lang: str) -> None:
        GLib.idle_add(self.apply_language)

    def _toggle_language(self) -> None:
        new_lang = "en" if get_current_language() == "fr" else "fr"
        set_current_language(new_lang, persist=True)
        self.apply_language()

    def apply_language(self) -> None:
        lang = get_current_language()
        self._btn_lang.set_label("FR" if lang == "fr" else "EN")
        self._btn_lang.set_tooltip_text(t("app_lang_tip"))
        self._btn_console.set_tooltip_text(f"{t('app_console_tip')} (Ctrl+L)")
        set_button_text(self._btn_refresh_dev, t("app_refresh"))
        self._btn_refresh_dev.set_tooltip_text(f"{t('app_refresh')} (Ctrl+R)")
        set_button_text(self._btn_cancel, t("bar_btn_cancel"))
        self._tlbl.set_label(t("bar_journal_title"))
        self._btn_copy_log.set_label(t("bar_journal_copy"))
        self._btn_clr_log.set_label(t("bar_journal_clear"))
        self._btn_log_count.set_label(t("bar_journal_btn", count=self._log_count))
        if self._latest_update_result and self._latest_update_result.status == "available" and self._latest_update_result.verified:
            self._btn_update_pill.set_label(t("update_badge_ready", ver=self._latest_update_result.latest_version))
        if not self._proc.is_busy():
            self._status_badge.set_label(t("status_badge_ready"))
            self._status_msg.set_label(t("status_ready"))

        # Re-populate app menu with updated labels
        self._app_menu.remove_all()
        self._app_menu.append(t("menu_theme"), "win.toggle-theme")
        self._app_menu.append(t("menu_preflight"), "win.preflight")
        self._app_menu.append(t("menu_logs"), "win.toggle-logs")
        self._app_menu.append(t("menu_lang"), "win.toggle-lang")
        self._app_menu.append(t("menu_updates"), "win.updates")
        self._app_menu.append(t("menu_about"), "win.about")

        if hasattr(self._view_direct, "apply_language"):
            self._view_direct.apply_language()
        if hasattr(self._view_ventoy, "apply_language"):
            self._view_ventoy.apply_language()
        if hasattr(self._view_toolbox, "apply_language"):
            self._view_toolbox.apply_language()
        if hasattr(self._view_catalog, "apply_language"):
            self._view_catalog.apply_language()

        self.set_simple_mode(self._simple_mode, persist=False)

    def _on_mode_toggled(self, *_args: Any) -> None:
        if self._mode_updating:
            return
        self.set_simple_mode(self._btn_simple.get_active(), persist=True)

    def set_simple_mode(self, simple: bool, persist: bool = True) -> None:
        self._simple_mode = simple
        self._mode_updating = True
        try:
            self._btn_simple.set_active(simple)
            self._btn_advanced.set_active(not simple)
        finally:
            self._mode_updating = False

        if persist:
            save_prefs({"mode": "simple" if simple else "advanced"})

        if simple:
            self._page_direct.set_title(t("nav_direct_simple"))
            self._page_ventoy.set_title(t("nav_ventoy_simple"))
            self._page_toolbox.set_title(t("nav_toolbox_simple"))
            self._page_catalog.set_title(t("nav_catalog_simple"))

            self._usb_lbl.set_label(t("app_device_label"))
            self._chk_locked.set_visible(False)
            if self._show_locked:
                self._show_locked = False
                self._chk_locked.set_active(False)

            self._btn_console.set_visible(False)
            self._status_badge.set_visible(False)
            self._btn_log_count.set_visible(False)
            self._progress_bar.set_visible(self._proc.is_busy())
            self._pct_lbl.set_visible(self._proc.is_busy())
        else:
            self._page_direct.set_title(t("nav_direct_adv"))
            self._page_ventoy.set_title(t("nav_ventoy_adv"))
            self._page_toolbox.set_title(t("nav_toolbox_adv"))
            self._page_catalog.set_title(t("nav_catalog_adv"))

            self._usb_lbl.set_label(t("app_device_target"))
            self._chk_locked.set_visible(True)

            self._btn_console.set_visible(True)
            self._status_badge.set_visible(self._proc.is_busy())
            self._btn_log_count.set_visible(True)
            self._progress_bar.set_visible(True)
            self._pct_lbl.set_visible(True)

        self._btn_simple.set_label(t("mode_simple"))
        self._btn_simple.set_tooltip_text(t("mode_simple_tip"))
        self._btn_advanced.set_label(t("mode_advanced"))
        self._btn_advanced.set_tooltip_text(t("mode_advanced_tip"))
        self._chk_locked.set_tooltip_text(t("app_locked_tip"))

        self._view_direct.set_simple_mode(simple)
        self._view_ventoy.set_simple_mode(simple)
        self._view_toolbox.set_simple_mode(simple)
        self._view_catalog.set_simple_mode(simple)
        self._rebuild_device_dropdown()

    def _on_console_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._console_revealer.set_reveal_child(btn.get_active())

    def _cycle_theme(self, *_args: Any) -> None:
        if self._style_mgr.get_dark():
            self._style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        else:
            self._style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        if not self._simple_mode:
            self._view_direct.refresh_partition_map()
            self._view_ventoy.refresh_partition_map()

    def _open_about(self, *_args: Any) -> None:
        dlg = Adw.AboutDialog(
            application_name="BootForge",
            application_icon="bootforge",
            version=__version__,
            developer_name="NiceMank",
            license_type=Gtk.License.GPL_3_0,
            website="https://github.com/NiceMank/BootForge",
            issue_url="https://github.com/NiceMank/BootForge/issues",
            comments=t("dialog_about_desc"),
        )
        dlg.present(self)

    def _schedule_startup_update_check(self) -> bool:
        def _on_res(res: UpdateCheckResult) -> None:
            self._latest_update_result = res
            skipped = load_prefs().get("skipped_version", "")
            if res.status == "available" and res.verified and res.latest_version != skipped:
                self._btn_update_pill.set_label(t("update_badge_ready", ver=res.latest_version))
                self._btn_update_pill.set_visible(True)
                self.show_toast(t("update_status_available", ver=res.latest_version, asset=res.asset_name))

        run_async(check_for_update, _on_res, lambda _err: None)
        return False

    def _sync_update_pill(self, res: Optional[UpdateCheckResult]) -> None:
        self._latest_update_result = res
        skipped = load_prefs().get("skipped_version", "")
        if res and res.status == "available" and res.verified and res.latest_version != skipped:
            self._btn_update_pill.set_label(t("update_badge_ready", ver=res.latest_version))
            self._btn_update_pill.set_visible(True)
        else:
            self._btn_update_pill.set_visible(False)

    def _open_updates(self, *_args: Any) -> None:
        UpdatesDialog(
            is_busy_fn=self._proc.is_busy,
            on_toast=self.show_toast,
            initial_result=self._latest_update_result,
            controller=self._proc,
            on_result_changed=self._sync_update_pill,
            on_busy_change=self._on_busy_changed,
        ).present(self)

    def refresh_devices(self, silent: bool = False) -> None:
        if self._proc.is_busy():
            self._deferred_hotplug_refresh = True
            return
        if getattr(self, "_refresh_in_flight", False):
            self._refresh_pending = True
            return
        self._refresh_in_flight = True
        self._refresh_gen += 1
        req_gen = self._refresh_gen
        if not silent:
            self._btn_refresh_dev.set_sensitive(False)
        prev_paths = {d["path"] for d in self._devices}

        def _finish() -> None:
            self._refresh_in_flight = False
            if getattr(self, "_refresh_pending", False):
                self._refresh_pending = False
                BootForgeWindow.refresh_devices(self, silent=True)

        def _ok(devs: List[Dict[str, Any]]) -> None:
            if req_gen != self._refresh_gen:
                _finish()
                return
            self._btn_refresh_dev.set_sensitive(True)
            new_paths = {d["path"] for d in devs}
            self._devices = devs
            self._rebuild_device_dropdown()
            if silent and prev_paths != new_paths:
                self.show_toast(t("app_hotplug_changed"))
            _finish()

        def _err(msg: str) -> None:
            if req_gen != self._refresh_gen:
                _finish()
                return
            self._btn_refresh_dev.set_sensitive(True)
            self.append_log("error", t("log_disk_read_error", err=msg))
            _finish()

        run_async(list_block_devices, _ok, _err)

    def refresh_deps(self) -> None:
        def _ok(deps: Dict[str, Any]) -> None:
            self._deps = deps
            if not deps.get("core_ready"):
                self.show_toast(t("app_missing_tools_toast"))

        def _err(msg: str) -> None:
            self.append_log("error", t("err_check_deps", err=msg))

        run_async(check_system_dependencies, _ok, _err)

    def _open_preflight(self, *_args: Any) -> None:
        PreflightDialog(self._deps, self.refresh_deps).present(self)

    def _on_toggle_locked(self, chk: Gtk.CheckButton) -> None:
        self._show_locked = chk.get_active()
        self._rebuild_device_dropdown()

    def _rebuild_device_dropdown(self) -> None:
        had_selection = self._selected_device_path
        removed_notice = False
        locked_count = sum(1 for d in self._devices if d.get("is_system_disk"))
        self._chk_locked.set_label(f"{t('app_system_disks')} ({locked_count})")

        visible = (
            list(self._devices)
            if (self._show_locked and not self._simple_mode)
            else [d for d in self._devices if not d.get("is_system_disk")]
        )
        self._visible_devices = visible

        labels: List[str] = []
        if not visible:
            labels.append(t("app_no_device"))
            if had_selection:
                removed_notice = True
        else:
            match_idx = next((i for i, d in enumerate(visible) if d["path"] == had_selection), None) if had_selection else None
            if had_selection and match_idx is None:
                # Target disappeared: NEVER silently switch to another disk!
                labels.append(t("app_select_device_placeholder"))
                self._visible_devices = [{}] + visible
                removed_notice = True
            for d in visible:
                if self._simple_mode:
                    vtoy_tag = " (Multi-OS)" if d.get("ventoy_detected") else ""
                    labels.append(f"{d['model']} — {format_bytes(d['size_bytes'])}{vtoy_tag}")
                else:
                    lock_tag = f" [{t('app_system_disk_tag')}]" if d.get("is_system_disk") else ""
                    vtoy_tag = " · Ventoy" if d.get("ventoy_detected") else ""
                    usb_tag = f" · USB {d['usb_speed_mbps']} Mb/s" if d.get("usb_speed_mbps") else ""
                    labels.append(
                        f"{d['model']} — {format_bytes(d['size_bytes'])} ({d['path']}){usb_tag}{vtoy_tag}{lock_tag}"
                    )

        self._dropdown_updating = True
        try:
            self._dev_dropdown.set_model(Gtk.StringList.new(labels))
            idx = 0
            if visible:
                if removed_notice:
                    idx = 0
                    self._selected_device_path = ""
                else:
                    match_idx = next((i for i, d in enumerate(visible) if d["path"] == had_selection), None)
                    if match_idx is not None:
                        idx = match_idx
                    else:
                        safe_idx = next((i for i, d in enumerate(visible) if not d.get("is_system_disk")), 0)
                        idx = safe_idx
                        self._selected_device_path = visible[idx]["path"]
            else:
                self._selected_device_path = ""
            self._dev_dropdown.set_selected(idx)
        finally:
            self._dropdown_updating = False

        if removed_notice:
            self.show_toast(t("device_removed_notice"))
        self._sync_selected_device_ui()

    def _on_device_selected(self, dropdown: Gtk.DropDown, _pspec: Any) -> None:
        if self._dropdown_updating:
            return
        idx = dropdown.get_selected()
        if 0 <= idx < len(self._visible_devices):
            self._selected_device_path = self._visible_devices[idx].get("path", "")
        else:
            self._selected_device_path = ""
        self._sync_selected_device_ui()

    def get_selected_device(self) -> Optional[Dict[str, Any]]:
        if not self._selected_device_path:
            return None
        return next((d for d in self._devices if d["path"] == self._selected_device_path), None)

    def _sync_selected_device_ui(self) -> None:
        dev = self.get_selected_device()
        if not dev or self._simple_mode:
            self._dev_meta_lbl.set_visible(False)
        else:
            for cls in ("bf-pill-neutral", "bf-pill-err", "bf-pill-cyan"):
                self._dev_meta_lbl.remove_css_class(cls)
            if dev.get("is_system_disk"):
                self._dev_meta_lbl.set_label(t("app_system_disk_tag"))
                self._dev_meta_lbl.add_css_class("bf-pill-err")
            else:
                meta = []
                if dev.get("vid_pid"):
                    meta.append(dev["vid_pid"])
                if dev.get("pttype"):
                    meta.append(str(dev["pttype"]).upper())
                if dev.get("ventoy_detected"):
                    meta.append("VTOYEFI")
                self._dev_meta_lbl.set_label(" · ".join(meta) or t("app_usb_removable_tag"))
                self._dev_meta_lbl.add_css_class("bf-pill-cyan")
            self._dev_meta_lbl.set_visible(True)

        if not self._simple_mode:
            self._view_direct.refresh_partition_map()
        self._view_direct.sync_sensitivity()
        self._view_ventoy.on_device_changed()
        self._view_toolbox.sync_sensitivity()

    def _sync_all_views(self) -> None:
        self._view_direct.sync_sensitivity()
        self._view_ventoy.sync_sensitivity()
        self._view_toolbox.sync_sensitivity()
        self._view_catalog.sync_sensitivity()

    def _on_busy_changed(self, busy: bool) -> None:
        self._btn_cancel.set_visible(busy)
        if self._simple_mode:
            self._progress_bar.set_visible(busy)
            self._pct_lbl.set_visible(busy)
        self._status_badge.set_visible(busy and not self._simple_mode)
        if not busy and self._deferred_hotplug_refresh:
            self._deferred_hotplug_refresh = False
            self.refresh_devices(silent=True)
        self._sync_all_views()

    def start_engine_job(self, job: Dict[str, Any], dry_run: bool) -> bool:
        if self._proc.is_busy():
            self.show_toast(t("app_job_busy"))
            return False

        self._job_copy_warnings = 0
        done_fired = False

        def _done(ok: bool, exit_code: int) -> None:
            nonlocal done_fired
            done_fired = True
            self._btn_cancel.set_visible(False)
            self._speed_lbl.set_visible(False)
            if ok:
                self._progress_bar.set_fraction(1.0)
                self._pct_lbl.set_label("100 %")
                if self._job_copy_warnings > 0:
                    warn_msg = t("status_done_with_warnings_toast", count=self._job_copy_warnings)
                    self._set_status_badge(t("status_badge_done_warn"), "bf-pill-warn", show_pill=(not self._simple_mode))
                    self._status_msg.set_label(warn_msg)
                    self.show_toast(warn_msg)
                else:
                    self._set_status_badge(t("status_badge_done"), "bf-pill-ok", show_pill=(not self._simple_mode))
                    self.show_toast(t("status_sim_done_toast") if dry_run else t("status_op_done_toast"))
            else:
                self._set_status_badge(t("status_badge_error"), "bf-pill-err", show_pill=(not self._simple_mode))
                if self._simple_mode:
                    self._progress_bar.set_visible(False)
                    self._pct_lbl.set_visible(False)
                self.show_toast(
                    t("status_op_failed_simple")
                    if self._simple_mode
                    else t("status_op_failed_adv", code=exit_code)
                )
            if self._deferred_hotplug_refresh:
                self._deferred_hotplug_refresh = False
            self.refresh_devices(silent=True)
            self._sync_all_views()

        started = self._proc.run_engine_job(job, dry_run, self.handle_telemetry, _done)
        if not started:
            self.show_toast(t("app_job_busy"))
            self._sync_all_views()
            return False

        if not done_fired:
            self._progress_bar.set_visible(True)
            self._pct_lbl.set_visible(True)
            self._progress_bar.set_fraction(0.02)
            self._pct_lbl.set_label("2 %")
            self._set_status_badge(
                t("status_badge_sim") if dry_run else t("status_badge_running"),
                "bf-pill-warn" if dry_run else "bf-pill-cyan",
                show_pill=(not self._simple_mode),
            )
            self._status_msg.set_label(
                t("status_verifying_plan")
                if dry_run
                else (t("status_auth_required") if self._simple_mode else t("status_running_action", action=job.get("action")))
            )
            self._btn_cancel.set_sensitive(True)
            self._btn_cancel.set_visible(True)
            self._sync_all_views()
        return True

    def _cancel_active(self, *_args: Any) -> None:
        self._proc.cancel()
        self.append_log("warn", t("ui_cancelling_requested"))
        self._set_status_badge(t("status_badge_cancelling"), "bf-pill-warn", show_pill=(not self._simple_mode))
        self._status_msg.set_label(t("status_badge_cancelling"))
        self._btn_cancel.set_sensitive(False)

    def _set_status_badge(self, text: str, cls: str, show_pill: bool = True) -> None:
        self._status_badge.set_label(text)
        self._status_badge.set_visible(show_pill)
        for c in ("bf-pill-ok", "bf-pill-warn", "bf-pill-err", "bf-pill-cyan"):
            self._status_badge.remove_css_class(c)
        self._status_badge.add_css_class(cls)

        for dc in ("bf-dot-ok", "bf-dot-busy", "bf-dot-warn", "bf-dot-err"):
            self._status_dot.remove_css_class(dc)
        if cls == "bf-pill-err":
            self._status_dot.add_css_class("bf-dot-err")
        elif cls == "bf-pill-warn":
            self._status_dot.add_css_class("bf-dot-warn")
        elif cls == "bf-pill-cyan":
            self._status_dot.add_css_class("bf-dot-busy")
        else:
            self._status_dot.add_css_class("bf-dot-ok")

    def handle_telemetry(self, ev: Dict[str, Any]) -> None:
        etype = ev.get("type")
        if etype == "progress":
            self._progress_bar.set_visible(True)
            self._pct_lbl.set_visible(True)
            pct = float(ev.get("percent") or 0.0)
            self._progress_bar.set_fraction(max(0.0, min(1.0, pct / 100.0)))
            self._pct_lbl.set_label(f"{pct:.0f} %" if self._simple_mode else f"{pct:.1f}%")
            if ev.get("message"):
                self._status_msg.set_label(str(ev["message"]))
            spd = ev.get("speed_bps")
            if spd and not self._simple_mode:
                self._speed_lbl.set_label(format_speed(float(spd)))
                self._speed_lbl.set_visible(True)
            else:
                self._speed_lbl.set_visible(False)
            stage = str(ev.get("stage") or "")
            if stage == "done":
                if self._job_copy_warnings > 0:
                    self._set_status_badge(t("status_badge_done_warn"), "bf-pill-warn", show_pill=(not self._simple_mode))
                else:
                    self._set_status_badge(t("status_badge_done"), "bf-pill-ok", show_pill=(not self._simple_mode))
            else:
                self._set_status_badge(stage.upper()[:10] or t("status_badge_running"), "bf-pill-cyan", show_pill=(not self._simple_mode))
        elif etype == "copy_warning":
            skipped = list(ev.get("skipped") or [])
            cnt = int(ev.get("count") or len(skipped) or 1)
            self._job_copy_warnings += cnt
            preview = ", ".join(str(x) for x in skipped[:5])
            if len(skipped) > 5:
                preview += ", ..."
            self.append_log("warn", t("status_copy_warning_log", count=cnt, items=preview or "—"))
            self._set_status_badge(t("status_badge_done_warn"), "bf-pill-warn", show_pill=(not self._simple_mode))
        elif etype == "log":
            self.append_log(str(ev.get("level") or "info"), str(ev.get("message") or ""))
        elif etype == "error":
            msg = str(ev.get("message") or t("err_engine_generic"))
            self.append_log("error", msg)
            self._status_msg.set_label(msg)
            self._set_status_badge(t("status_badge_error"), "bf-pill-err", show_pill=(not self._simple_mode))
            self.show_toast(msg)
        elif etype == "benchmark_result":
            mbps = float(ev.get("read_mbps") or 0.0)
            self._view_toolbox.set_benchmark_result(mbps)
            self.append_log("info", t("log_usb_speed_mbps", mbps=mbps))
        elif etype == "dry_run_plan":
            self.append_log("info", t("log_dry_run_ok", mode=ev.get("mode"), device=ev.get("device")))

    def append_log(self, level: str, message: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] [{level.upper():7s}] {message}\n"
        buf = self._log_view.get_buffer()
        buf.insert(buf.get_end_iter(), line)
        self._log_count += 1
        # Cap buffer height so long badblocks / copy runs keep the UI silky smooth
        line_count = buf.get_line_count()
        if line_count > self._max_log_lines:
            drop_end = buf.get_iter_at_line(line_count - self._max_log_lines)[1]
            buf.delete(buf.get_start_iter(), drop_end)
        self._btn_log_count.set_label(t("bar_journal_btn", count=self._log_count))
        mark = buf.create_mark(None, buf.get_end_iter(), False)
        self._log_view.scroll_mark_onscreen(mark)
        buf.delete_mark(mark)

    def _copy_logs(self, *_args: Any) -> None:
        buf = self._log_view.get_buffer()
        txt = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        if txt:
            disp = Gdk.Display.get_default()
            if disp:
                disp.get_clipboard().set(txt)
            self.show_toast(t("ui_077"))

    def _clear_logs(self, *_args: Any) -> None:
        self._log_view.get_buffer().set_text("")
        self._log_count = 0
        self._btn_log_count.set_label(t("bar_journal_btn", count=0))

    def show_toast(self, message: str) -> None:
        toast = Adw.Toast(title=message, timeout=4)
        self._toast_overlay.add_toast(toast)

    def _jump_to_direct_with_iso(self, path: str) -> None:
        self._view_direct.load_iso_external(path)
        self._stack.set_visible_child_name("direct")

    def _jump_to_ventoy_with_iso(self, path: str) -> None:
        self._view_ventoy.add_iso_external(path)
        self._stack.set_visible_child_name("ventoy")


class BootForgeApplication(Adw.Application):
    """Main Libadwaita application supporting direct launch and opening .iso/.img arguments."""

    def __init__(self) -> None:
        super().__init__(
            application_id=__app_id__,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        GLib.set_prgname("bootforge")
        GLib.set_application_name("BootForge")
        self._initial_iso = ""

    def do_activate(self) -> None:
        install_css()
        Gtk.Window.set_default_icon_name("bootforge")
        win = self.get_active_window()
        if not win:
            win = BootForgeWindow(self, initial_iso=self._initial_iso)
        win.present()

    def do_open(self, files: List[Gio.File], _n_files: int, _hint: str) -> None:
        if files and files[0].get_path():
            self._initial_iso = files[0].get_path() or ""
        self.do_activate()
        win = self.get_active_window()
        if isinstance(win, BootForgeWindow) and self._initial_iso:
            win._jump_to_direct_with_iso(self._initial_iso)


def main(argv: Optional[List[str]] = None) -> int:
    app = BootForgeApplication()
    return app.run(argv if argv is not None else sys.argv)
