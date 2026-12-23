import os
import tempfile
import unittest

from engine.i18n import (
    DEFAULT_LANGUAGE,
    SUPPORTED_LANGUAGES,
    format_bytes_i18n,
    format_speed_i18n,
    get_current_language,
    init_language,
    set_current_language,
    subscribe_language_changed,
    t,
    unsubscribe_language_changed,
)


class BootForgeI18nTests(unittest.TestCase):
    def setUp(self):
        set_current_language("fr", persist=False)

    def tearDown(self):
        set_current_language("fr", persist=False)

    def test_supported_languages(self):
        self.assertIn("fr", SUPPORTED_LANGUAGES)
        self.assertIn("en", SUPPORTED_LANGUAGES)
        self.assertEqual(DEFAULT_LANGUAGE, "fr")

    def test_translation_fr_and_en(self):
        self.assertEqual(t("nav_direct_simple", lang="fr"), "Créer une clé")
        self.assertEqual(t("nav_direct_simple", lang="en"), "Create USB")

        self.assertEqual(t("mode_advanced", lang="fr"), "Avancé")
        self.assertEqual(t("mode_advanced", lang="en"), "Advanced")

        self.assertEqual(t("toolbox_badblocks_ro", lang="fr"), "Mode lecture seule (sécurisé, ne modifie pas les données)")
        self.assertEqual(t("toolbox_badblocks_ro", lang="en"), "Read-only mode (safe, does not modify data)")

    def test_interpolation(self):
        msg_fr = t("toolbox_speed_res", lang="fr", speed="45.0 Mo/s")
        self.assertEqual(msg_fr, "Vitesse de lecture moyenne : 45.0 Mo/s")

        msg_en = t("toolbox_speed_res", lang="en", speed="45.0 MB/s")
        self.assertEqual(msg_en, "Average read speed: 45.0 MB/s")

    def test_fallback_on_unknown_key(self):
        self.assertEqual(t("unknown_key_xyz"), "unknown_key_xyz")

    def test_localized_byte_formatting(self):
        size_5g = 5 * 1024**3
        self.assertEqual(format_bytes_i18n(size_5g, lang="fr"), "5.00 Go")
        self.assertEqual(format_bytes_i18n(size_5g, lang="en"), "5.00 GB")
        self.assertEqual(format_bytes_i18n(0, lang="fr"), "0 o")
        self.assertEqual(format_bytes_i18n(0, lang="en"), "0 B")

    def test_localized_speed_formatting(self):
        speed = 25.5 * 1024**2
        self.assertEqual(format_speed_i18n(speed, lang="fr"), "25.5 Mo/s")
        self.assertEqual(format_speed_i18n(speed, lang="en"), "25.5 MB/s")
        self.assertEqual(format_speed_i18n(None, lang="fr"), "")

    def test_subscribe_language_changed(self):
        events = []

        def on_change(lang: str):
            events.append(lang)

        subscribe_language_changed(on_change)
        try:
            set_current_language("en", persist=False)
            self.assertEqual(get_current_language(), "en")
            self.assertEqual(events, ["en"])

            set_current_language("fr", persist=False)
            self.assertEqual(get_current_language(), "fr")
            self.assertEqual(events, ["en", "fr"])
        finally:
            unsubscribe_language_changed(on_change)

    def test_all_ui_literal_keys_exist(self):
        import ast
        import re
        from pathlib import Path
        from engine.i18n import STRINGS

        root = Path(__file__).resolve().parents[2]
        missing = set()
        empty = set()
        for folder in ("bootforge_ui", "bootforge_win", "engine"):
            for path in sorted((root / folder).rglob("*.py")):
                if "tests" in path.parts:
                    continue
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call):
                        fn = node.func
                        name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else None)
                        if (
                            name == "t"
                            and node.args
                            and isinstance(node.args[0], ast.Constant)
                            and isinstance(node.args[0].value, str)
                        ):
                            key = node.args[0].value
                            if key not in STRINGS:
                                missing.add((str(path.relative_to(root)), key))
                            else:
                                for lang in ("fr", "en"):
                                    if not STRINGS[key].get(lang):
                                        empty.add((key, lang))
        self.assertEqual(sorted(missing), [], f"Missing i18n keys: {sorted(missing)}")
        self.assertEqual(sorted(empty), [], f"Empty i18n entries: {sorted(empty)}")

    def test_strings_no_duplicates_and_placeholder_parity(self):
        import ast
        import re
        from pathlib import Path
        from engine.i18n import STRINGS

        i18n_path = Path(__file__).resolve().parents[1] / "i18n.py"
        tree = ast.parse(i18n_path.read_text(encoding="utf-8"), filename=str(i18n_path))
        dups = []
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(tgt, ast.Name) and tgt.id == "STRINGS" for tgt in node.targets
            ):
                if isinstance(node.value, ast.Dict):
                    seen = set()
                    for k in node.value.keys:
                        if isinstance(k, ast.Constant) and isinstance(k.value, str):
                            if k.value in seen:
                                dups.append(k.value)
                            seen.add(k.value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "STRINGS":
                if isinstance(node.value, ast.Dict):
                    seen = set()
                    for k in node.value.keys:
                        if isinstance(k, ast.Constant) and isinstance(k.value, str):
                            if k.value in seen:
                                dups.append(k.value)
                            seen.add(k.value)
        self.assertEqual(dups, [], f"Duplicate keys in STRINGS: {dups}")

        ph_re = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
        mismatches = []
        for key, entry in STRINGS.items():
            for lang in ("fr", "en"):
                self.assertIn(lang, entry, f"Missing lang '{lang}' for key '{key}'")
                self.assertTrue(str(entry[lang]).strip(), f"Empty '{lang}' value for key '{key}'")
            ph_fr = set(ph_re.findall(str(entry["fr"])))
            ph_en = set(ph_re.findall(str(entry["en"])))
            if ph_fr != ph_en:
                mismatches.append((key, sorted(ph_fr), sorted(ph_en)))
        self.assertEqual(mismatches, [], f"Placeholder mismatches between fr and en: {mismatches}")

    @staticmethod
    def _extract_hardcoded_french(source: str, filename: str = "<mem>") -> list[tuple[int, str, str]]:
        import ast
        import re

        fr_hint = re.compile(
            r"[àâäéèêëîïôöùûüçœ’«»]|(Choisir|Analyser|Aucun|Fichier|Clé|Dossier|Options|Mode |Schéma|Système|Formatage|Nom |Espace|Installer|Créer|Copie |Copier|en cours|Supprimer|Annuler|Fermer|Mémoire|Persistance|Télécharg|Mise à jour|Journal|Erreur|Prêt|En attente|Alerte|Astuce|Vérif|Outils|Aperçu|Paramètres|Configuration|Restaurer|Sauvegarder|Vitesse|Taille|Délai|Table |Prise |Masquer|Afficher|Ignorer|Autoriser|Contournement|Compte|Mot de passe|Langue|Personnalis|Conserver|Ajouter|Appliquer|Exécuter|Lire |Simuler|Démarrer|Lecture|Analyse|Test |Réinitialis|Effacer|Branchez|Sélectionnez|Cliquez|Glissez|Veuillez|Toutes|Tous |Impossible|Échec|Introuvable|Insuffisant|Annulé|Corrompu|Opération|Périphérique|Chargeur|Partition|Sauvegarde|Image )",
            re.I,
        )
        target_calls = {
            "Label", "Button", "ToggleButton", "CheckButton", "ActionRow", "SwitchRow",
            "EntryRow", "ExpanderRow", "PreferencesGroup", "AlertDialog", "Dialog",
            "FileDialog", "Window", "QLabel", "QPushButton", "QCheckBox", "QRadioButton",
            "QGroupBox", "set_title", "set_subtitle", "set_description", "set_label",
            "set_tooltip_text", "setText", "setToolTip", "setWindowTitle", "setPlaceholderText",
            "addItem", "addItems", "make_icon_button", "set_button_text", "_on_toast",
            "show_toast", "set_layout", "present_confirm_destroy_dialog", "ConfirmDestroyDialog",
            "_on_log", "append_log", "emit_log", "emit_progress", "emit",
            "RuntimeError", "ValueError", "OSError", "FileNotFoundError", "SafetyViolationError",
            "InterruptedError", "UpdateVerificationError",
        }
        allow_technical = {"VTOY_DEFAULT_MENU_MODE (TreeView)"}
        tree = ast.parse(source, filename=filename)
        hits: list[tuple[int, str, str]] = []

        def _is_t_call(n: ast.AST) -> bool:
            if not isinstance(n, ast.Call):
                return False
            fn = n.func
            name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            return name == "t"

        def _collect_strings(expr: ast.AST) -> list[str]:
            if _is_t_call(expr):
                return []
            if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
                return [expr.value]
            if isinstance(expr, ast.JoinedStr):
                parts = []
                for v in expr.values:
                    if isinstance(v, ast.Constant) and isinstance(v.value, str):
                        parts.append(v.value)
                    elif isinstance(v, ast.FormattedValue):
                        parts.extend(_collect_strings(v.value))
                return ["".join(parts)] if parts else []
            if isinstance(expr, ast.IfExp):
                return _collect_strings(expr.body) + _collect_strings(expr.orelse)
            if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
                left = _collect_strings(expr.left)
                right = _collect_strings(expr.right)
                if left and right:
                    return ["".join(left) + "".join(right)]
                return left + right
            if isinstance(expr, ast.Call):
                out: list[str] = []
                for sub in list(expr.args) + [kw.value for kw in expr.keywords]:
                    out.extend(_collect_strings(sub))
                return out
            if isinstance(expr, (ast.Tuple, ast.List)):
                out = []
                for elt in expr.elts:
                    out.extend(_collect_strings(elt))
                return out
            return []

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if fname not in target_calls:
                continue
            seen_on_node: set[str] = set()
            for snode in list(node.args) + [kw.value for kw in node.keywords]:
                for val in _collect_strings(snode):
                    cleaned = val.strip()
                    if len(cleaned) >= 3 and cleaned not in allow_technical and fr_hint.search(cleaned):
                        if cleaned not in seen_on_node:
                            seen_on_node.add(cleaned)
                            hits.append((node.lineno, fname, cleaned))
        return hits

    def test_ast_detector_catches_all_16_trapped_forms(self):
        samples = [
            'Gtk.Label(label="Choisir une clé")',
            'Gtk.Label(label=f"Erreur : {code}")',
            'btn.set_label("Installer" if ok else "Annuler")',
            'lbl.setText("Téléchargement " + name)',
            'Adw.ActionRow(title="Options", subtitle="Réglages avancés")',
            'self._on_toast(f"Clé lue : {n} système(s)")',
            'self.show_toast("Opération annulée")',
            'self._on_log("info", f"Analyse de {p}")',
            'self.append_log("warn", "Périphérique absent")',
            'emit_log("warn", f"Lien symbolique ignoré : {f}")',
            'emit_progress(50, "copy", f"Copie en cours ({pct}%)")',
            'raise RuntimeError("Impossible de monter la partition")',
            'raise ValueError(f"Taille invalide : {x}")',
            'raise OSError(f"Espace insuffisant : {req}")',
            'QMessageBox_lbl.setToolTip("Effacer toutes les données")',
            'present_confirm_destroy_dialog(self, dev, "Suppression", "Toutes les données seront effacées", cb)',
        ]
        missed = [s for s in samples if not self._extract_hardcoded_french(s)]
        self.assertEqual(missed, [], f"AST detector missed trapped sample(s): {missed}")
        self.assertEqual(len(samples), 16)
        # Ensure translated t(...) calls are NOT flagged
        self.assertEqual(self._extract_hardcoded_french('Gtk.Label(label=t("ui_001"))'), [])

    def test_untranslated_french_audit_ratchet(self):
        """R2-8 Option B: honest AST measurement across bootforge_ui/, bootforge_win/, and engine/.

        Prevents regressions while documenting the exact remaining hardcoded French strings
        (principally f-strings, logs, and exceptions not yet routed through t()).
        """
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        counts: dict[str, int] = {}
        for folder in ("bootforge_ui", "bootforge_win", "engine"):
            total = 0
            for path in sorted((root / folder).rglob("*.py")):
                if "tests" in path.parts or path.name in ("i18n.py", "catalog.py"):
                    continue
                total += len(self._extract_hardcoded_french(path.read_text(encoding="utf-8"), filename=str(path)))
            counts[folder] = total

        # Exact Round 2 ratchet ceilings (measured on 2026-12-23; update downward when extracting more keys)
        ceilings = {"bootforge_ui": 53, "bootforge_win": 43, "engine": 205}
        for folder, ceiling in ceilings.items():
            self.assertLessEqual(
                counts[folder],
                ceiling,
                f"New untranslated French strings added in {folder}/ ({counts[folder]} > ceiling {ceiling})",
            )


if __name__ == "__main__":
    unittest.main()
