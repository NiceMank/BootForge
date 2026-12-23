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

    def test_no_hardcoded_french_ui_literals(self):
        import ast
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        fr_hint = re.compile(
            r"[àâäéèêëîïôöùûüçœ’«»]|(Choisir|Analyser|Aucun|Fichier|Clé|Dossier|Options|Mode |Schéma|Système|Formatage|Nom |Espace|Installer|Créer|Copier|Supprimer|Annuler|Fermer|Mémoire|Persistance|Télécharg|Mise à jour|Journal|Erreur|Prêt|En attente|Alerte|Astuce|Vérif|Outils|Aperçu|Paramètres|Configuration|Restaurer|Sauvegarder|Vitesse|Taille|Délai|Table |Prise |Masquer|Afficher|Ignorer|Autoriser|Contournement|Compte|Mot de passe|Langue|Personnalis|Conserver|Ajouter|Appliquer|Exécuter|Lire |Simuler|Démarrer|Lecture|Analyse|Test |Réinitialis|Effacer|Branchez|Sélectionnez|Cliquez|Glissez|Veuillez|Toutes|Tous )",
            re.I,
        )
        widget_funcs = {
            "Label", "Button", "ToggleButton", "CheckButton", "ActionRow", "SwitchRow",
            "EntryRow", "ExpanderRow", "PreferencesGroup", "AlertDialog", "Dialog",
            "FileDialog", "Window", "QLabel", "QPushButton", "QCheckBox", "QRadioButton",
            "QGroupBox", "set_title", "set_subtitle", "set_description", "set_label",
            "set_tooltip_text", "setText", "setToolTip", "setWindowTitle", "setPlaceholderText",
            "addItem", "addItems", "make_icon_button", "set_button_text", "_on_toast",
            "show_toast", "set_layout", "present_confirm_destroy_dialog", "ConfirmDestroyDialog",
        }
        # Technical identifier intentionally untranslated
        allow_technical = {"VTOY_DEFAULT_MENU_MODE (TreeView)"}

        hits = []
        for folder in ("bootforge_ui", "bootforge_win"):
            for path in sorted((root / folder).rglob("*.py")):
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call):
                        fn = node.func
                        fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                        if fname not in widget_funcs:
                            continue
                        for snode in list(node.args) + [kw.value for kw in node.keywords]:
                            if isinstance(snode, ast.Constant) and isinstance(snode.value, str):
                                val = snode.value.strip()
                                if len(val) >= 3 and val not in allow_technical and fr_hint.search(val):
                                    hits.append((str(path.relative_to(root)), node.lineno, fname, val))
        self.assertEqual(hits, [], f"Untranslated hardcoded French UI literals found: {hits}")


if __name__ == "__main__":
    unittest.main()
