"""Shared runtime platform and GUI dependency guards for BootForge tests."""

from __future__ import annotations

import os


def is_posix() -> bool:
    """Return True only on POSIX hosts (Linux/macOS)."""
    return os.name == "posix"


def has_pyqt6_gui() -> bool:
    """Return True only when PyQt6 QtCore, QtGui, and QtWidgets all load cleanly (catches missing libEGL/X11)."""
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets  # noqa: F401

        return True
    except Exception:
        return False


def has_gtk4_adw() -> bool:
    """Return True only when PyGObject + GTK 4.0 + Adw 1 typelibs all load cleanly."""
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, GLib, Gtk  # noqa: F401

        return True
    except Exception:
        return False
