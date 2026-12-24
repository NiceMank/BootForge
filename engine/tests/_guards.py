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


def has_cryptography() -> bool:
    """Return True only when the optional cryptography package (Ed25519) loads cleanly."""
    try:
        from cryptography.hazmat.primitives import serialization  # noqa: F401
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: F401

        return True
    except Exception:
        return False


def symlink_or_skip(test_case: object, src: object, dst: object) -> None:
    """Create a symlink or skip the test cleanly when host privileges disallow symlinks (e.g. Windows CI)."""
    try:
        os.symlink(src, dst)  # type: ignore[arg-type]
    except (OSError, NotImplementedError) as exc:
        skip_fn = getattr(test_case, "skipTest", None)
        if callable(skip_fn):
            skip_fn(f"os.symlink indisponible dans cet environnement : {exc}")
        raise
