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
        """Reproducible AST/regex heuristic covering lowercase+uppercase French accents and unaccented French vocabulary/phrases."""
        import ast
        import re

        fr_accent_re = re.compile(r"[àâäéèêëîïôöùûüçœÀÂÄÉÈÊËÎÏÔÖÙÛÜÇŒ’«»]")
        fr_word_re = re.compile(
            r"\b(?:choisir|aucun|aucune|fichier|fichiers|dossier|dossiers|repertoire|repertoires|"
            r"schema|systeme|systemes|formatage|espace|installer|installation|creer|creation|copie|copier|"
            r"en cours|supprimer|suppression|annuler|annule|annulee|annulation|fermer|fermeture|memoire|"
            r"persistance|telechargement|telecharger|telecharge|mise a jour|journal|erreur|erreurs|pret|prete|"
            r"en attente|attente|alerte|astuce|verification|verifier|verifie|verifiee|outils|apercu|parametres|"
            r"configuration|restaurer|restauration|sauvegarder|sauvegarde|vitesse|taille|delai|masquer|afficher|"
            r"ignorer|ignore|ignoree|autoriser|contournement|compte|mot de passe|langue|personnaliser|conserver|"
            r"ajouter|appliquer|executer|simuler|simulation|demarrer|demarrage|amorcage|redemarrage|lecture|"
            r"ecriture|analyse|reinitialiser|effacer|effacement|branchez|branche|branchee|debranche|"
            r"selectionnez|selectionner|cliquez|glissez|veuillez|patienter|toutes|impossible|echec|echoue|"
            r"introuvable|insuffisant|corrompu|corrompue|operation|peripherique|chargeur|cle|cles|disque|disques|"
            r"secteur|secteurs|bloquee|bloque|termine|terminee|succes|attention|invalide|detecte|detectee|"
            r"absent|absente|requis|requise|donnees|montage|demontage|monter|demonter|partition|partitions|"
            r"pilote|pilotes|empreinte|hachage|calcul|acces|refuse|refusee|serveur|distant|distante|reponse|"
            r"reseau|connexion|inconnu|inconnue|manquant|manquante|numerique|signature|securite|avertissement|"
            r"administrateur|droits|privileges|fenetre|bouton|onglet|liste|propos|nom du|du volume|la cle|"
            r"le disque|les donnees|un fichier|sur le|du moteur|du serveur|pendant la|non branchee)\b",
            re.I,
        )
        fr_single_word_re = re.compile(
            r"\b(?:choisir|aucun|aucune|fichier|dossier|repertoire|formatage|installer|supprimer|annuler|"
            r"fermer|erreur|outils|apercu|restaurer|sauvegarder|effacer|introuvable|insuffisant|corrompu|"
            r"peripherique|disque|invalide|absent|requis|donnees|attention|echec|montage|demontage|"
            r"demarrage|avertissement|administrateur|patienter|inconnu|inconnue|refuse|refusee|empreinte)\b",
            re.I,
        )
        tech_skip_re = re.compile(
            r"^(?:https?://|/|\\|\.\.?/|#|@|--?[a-z]|SELECT |<[\w?]|function |\$[A-Z]|[A-Za-z0-9_./:\\-]+$)"
        )
        allow_technical = {
            "VTOY_DEFAULT_MENU_MODE (TreeView)",
            "EFFACER",
            "ERASE",
        }

        tree = ast.parse(source, filename=filename)

        docstring_nodes: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if (
                    node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    docstring_nodes.add(id(node.body[0].value))

        t_key_nodes: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                if (
                    name == "t"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    t_key_nodes.add(id(node.args[0]))

        hits: list[tuple[int, str, str]] = []
        visited_sub: set[int] = set()

        def _is_french_text(s: str) -> bool:
            cleaned = " ".join(s.split()).strip()
            if len(cleaned) < 3 or cleaned in allow_technical:
                return False
            if fr_accent_re.search(cleaned):
                return True
            if tech_skip_re.match(cleaned) and not fr_single_word_re.fullmatch(cleaned):
                return False
            if fr_word_re.search(cleaned):
                return (" " in cleaned) or bool(fr_single_word_re.search(cleaned))
            return False

        def _flatten_str_expr(node: ast.AST) -> str | None:
            if id(node) in docstring_nodes or id(node) in t_key_nodes:
                return None
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value
            if isinstance(node, ast.JoinedStr):
                parts = []
                for v in node.values:
                    if isinstance(v, ast.Constant) and isinstance(v.value, str):
                        parts.append(v.value)
                        visited_sub.add(id(v))
                    elif isinstance(v, ast.FormattedValue):
                        parts.append("{}")
                return "".join(parts)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
                if isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
                    visited_sub.add(id(node.left))
                    return node.left.value
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
                if isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str):
                    visited_sub.add(id(node.func.value))
                    return node.func.value.value
            return None

        def _walk(node: ast.AST) -> None:
            if id(node) in visited_sub or id(node) in docstring_nodes or id(node) in t_key_nodes:
                return
            text = _flatten_str_expr(node)
            if text is not None:
                if _is_french_text(text):
                    hits.append((getattr(node, "lineno", 0), type(node).__name__, " ".join(text.split())[:80]))
                if isinstance(node, ast.JoinedStr):
                    for v in node.values:
                        if isinstance(v, ast.FormattedValue):
                            _walk(v.value)
                elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
                    _walk(node.right)
                elif isinstance(node, ast.Call):
                    for a in node.args:
                        _walk(a)
                    for kw in node.keywords:
                        _walk(kw.value)
                return
            for child in ast.iter_child_nodes(node):
                _walk(child)

        _walk(tree)
        return hits

    def test_ast_detector_catches_all_24_freeform_forms(self):
        """R3-7: Verify free-form AST detector catches 24/24 constructs (not just a closed widget call list)."""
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
            'QMessageBox.warning(self, "Attention", "Toutes les données seront effacées")',
            'entry.setPlaceholderText("Nom du volume USB")',
            'logging.warning("Disque cible introuvable")',
            'msg = "Aucune clé détectée"',
            'def f(): return "Opération terminée"',
            'info = {"status": "Formatage en cours"}',
            'choices = ["Effacer le disque", "Conserver les fichiers"]',
            'txt = "Erreur code %d" % rc',
            'txt = "Taille attendue : {}".format(sz)',
            'msg = "Aucune cle USB detectee"',
        ]
        missed = [s for s in samples if not self._extract_hardcoded_french(s)]
        self.assertEqual(missed, [], f"Free-form AST detector missed sample(s): {missed}")
        self.assertEqual(len(samples), 24)
        # Ensure translated t(...) calls and docstrings are NOT flagged
        self.assertEqual(self._extract_hardcoded_french('Gtk.Label(label=t("ui_001"))'), [])
        self.assertEqual(self._extract_hardcoded_french('def f():\n    """Docstring en français ignorée."""\n    return 1'), [])

    def test_untranslated_french_audit_ratchet(self):
        """R4-6: Reproducible AST/regex ratchet across bootforge_ui/, bootforge_win/, and engine/ (including catalog.py).

        Scope: all .py files in bootforge_ui/, bootforge_win/, engine/, excluding ONLY engine/i18n.py (the translation
        dictionary itself) and tests/. Heuristic covers lowercase+uppercase French accents and unaccented French lexicon.
        Baseline measured on fa16c32: bootforge_ui=100, bootforge_win=75, engine=315 (including catalog.py).
        Round 4 ceilings strictly below fa16c32 in every directory so fa16c32 and regressions both fail.
        """
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        counts: dict[str, int] = {}
        for folder in ("bootforge_ui", "bootforge_win", "engine"):
            total = 0
            for path in sorted((root / folder).rglob("*.py")):
                if "tests" in path.parts or path.name == "i18n.py":
                    continue
                total += len(self._extract_hardcoded_french(path.read_text(encoding="utf-8"), filename=str(path)))
            counts[folder] = total

        ceilings = {"bootforge_ui": 92, "bootforge_win": 73, "engine": 306}
        for folder, ceiling in ceilings.items():
            self.assertLessEqual(
                counts[folder],
                ceiling,
                f"Untranslated French string count exceeded ratchet in {folder}/ ({counts[folder]} > ceiling {ceiling})",
            )


if __name__ == "__main__":
    unittest.main()
