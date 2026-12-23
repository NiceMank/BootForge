# BootForge — Phase 5 : Nouvel Audit Complet & Refonte Desktop (Linux GTK4 & Windows PyQt6)

**Date :** 2026-12-23  
**Base :** `main` @ `39fe968`  
**Périmètre audité :** `engine/`, `bootforge_ui/` (GTK4/Libadwaita), `bootforge_win/` (PyQt6), `packaging/`, `assets/screenshots/`

---

## 1. Synthèse de l'audit visuel & code

L'inspection complète des 5 captures natives (`assets/screenshots/*.png`), l'analyse statique (`ruff`, `mypy`) et la lecture ligne par ligne des modules moteur et UI ont révélé les défauts majeurs suivants :

### A. Défauts d'ergonomie & de fluidité desktop (observés sur captures & code)
1. **Boutons d'action principale et carte de partitions coupés hors écran (`views_direct.py`, `views_ventoy.py`)** : sur Linux GTK4, la `PartitionMapWidget` et la barre d'action (*Créer la clé*, *Exécuter Ventoy*) se trouvaient dans le `Gtk.ScrolledWindow`, obligeant à faire défiler pour voir ou cliquer le CTA principal.
2. **Mode Simple déséquilibré & étape 3 absente (`bootforge-simple.png`)** : grande zone vide en bas de fenêtre sans carte de synthèse pré-vol (`ISO → Clé USB`).
3. **Barre d'état redondante (`PRÊT  Prêt`)** : badge texte + message identiques côte à côte.
4. **Incohérence chromatique** : mélange de boutons bleus (`suggested-action`), de commutateurs/radios roses/magenta (thème hôte GTK ou `#D92654` côté Windows) et de bordures orange.
5. **Catalogue ISO perfectible (`bootforge-catalog.png`)** :
   - Versions dupliquées dans les titres (`Ubuntu Desktop 24.04.2 LTS · 24.04.2 LTS`).
   - Icône d'engrenage générique identique pour toutes les distributions.
   - Absence de barre de recherche et de détection des ISOs déjà téléchargées sur disque.
6. **Absence de garde-fous desktop essentiels** :
   - Pas de confirmation de fermeture lorsqu'une écriture USB est en cours (risque de corruption de clé).
   - Pas de raccourcis clavier (`Ctrl+R`, `Ctrl+L`, `Ctrl+O`, `Ctrl+Shift+M`, `Ctrl+U`, `Ctrl+1..4`).
   - Pas de rafraîchissement automatique à chaud (`hotplug`) lors du branchement/débranchement d'une clé USB sous Linux.
   - Journal de logs non borné (ralentissement UI lors de longues passes `badblocks` ou copies multi-Go).
   - Badge de mise à jour disponible éphémère (toast 4 s sans indicateur persistant dans l'en-tête).

### B. Bugs fonctionnels, sécurité & intégrité corrigés
| Module | Bug détecté | Correction appliquée |
| :--- | :--- | :--- |
| `engine/net_security.py` | Téléchargements interrompus avec `Content-Length` connu potentiellement acceptés si `expected_sha256` absent ; débit final affiché à `0.0` ; `User-Agent` figé à `1.1`. | Vérification stricte `received != total` (`OSError` + suppression `.part`), calcul du débit moyen réel et `_user_agent()` dynamique depuis `engine.__version__`. |
| `engine/bootforge_engine.py` | Branche `split_wim` utilisant `shutil.copy2` (bloquant sans débit Mo/s et sujet à `EPERM` sur FAT32) ; copie Ventoy sans contrôle préalable d'espace libre ; sauvegarde `.img` non atomique laissant des fichiers corrompus ; `badblocks` non interrompu proprement sur `SIGTERM` ; noms `unattend_profiles`/`create_persistence` insuffisamment filtrés ; benchmark non throttlé sans `speed_bps` ; fuite potentielle de `_EVENT_LOG_FP` ; erreur mypy sur `stream_ctx`. | Réutilisation de `copy_tree_with_progress(..., exclude_path=install_wim)` (flux chunké, skip symlinks, `speed_bps`), pré-vérification `shutil.disk_usage(vroot).free`, écriture `.part` + `fsync` + `os.replace`, handler `SIGTERM` relayé vers `_ACTIVE_SUBPROC`, nettoyage `SAFE_SCRIPT_NAME_RE`, throttling benchmark + `speed_bps`, fermeture de l'ancien fd log et typage `stream_ctx: Any`. |
| `engine/win_backend.py` | Mêmes problèmes dans `split_wim` (`shutil.copy2`), copie Ventoy sans contrôle `free_bytes`, sauvegarde `.img` non atomique, benchmark sans `speed_bps` et nom XML non filtré. | Alignement complet avec les corrections Linux. |
| `engine/iso_inspector.py` | `x64/sources/install.esd` non listé ; `compute_hashes()` impossible à annuler en cours de lecture d'une grosse ISO. | Ajout du candidat `x64/sources/install.esd` et du paramètre optionnel `cancel_check` levant `InterruptedError`. |
| `engine/catalog.py` | Versions dupliquées dans `name` ; `default_downloads_dir()` ignorant `XDG_DOWNLOAD_DIR` ; pas de détection locale des fichiers déjà téléchargés ; pas d'unités localisées `GB`/`MB`. | Noms nettoyés, métadonnées `icon_key`/`accent`, prise en charge `user-dirs.dirs`, helpers `catalog_item_filename()` & `find_downloaded_catalog_path()`. |
| `engine/i18n.py` & `bootforge_win/theme.py` | Divergence de casse sur Linux (`bootforge/settings.json` vs `BootForge/settings.json`) et écriture non atomique de `set_current_language()`. | Chemin unifié `bootforge/settings.json`, écriture atomique `.tmp` + `os.replace()`, ajout des clés FR/EN manquantes (badges d'état, garde fermeture, synthèse étape 3, recherche catalogue, Ventoy). |
| `engine/disk_utils.py` | 2 erreurs mypy sur `ID_VENDOR_ID` / `ID_MODEL_ID` (`str | None`) et variable `gib` inutilisée. | Typage sûr et nettoyage. |
| `bootforge_ui/views_toolbox.py` | `self._btn_qemu.set_label(...)` écrasait et détruisait l'icône `Adw.ButtonContent` lors du changement de langue. | Remplacé par `set_button_text(self._btn_qemu, ...)`. |
| `bootforge_ui/window.py` | Nombreux libellés codés en dur en français ; `Adw.AboutDialog` avec icône générique ; pas de hotplug ni de garde de fermeture ; journal illimité. | Icône `bootforge`, `Gio.VolumeMonitor` debouncé (650 ms), `Adw.AlertDialog` sur `close-request`, raccourcis `Ctrl+*`, buffer limité à 1 500 lignes, pastille de MàJ persistante. *(Note post-audit : l'affirmation initiale « traduction intégrale » était inexacte en Phase 5 — 195 littéraux français subsistaient dans `bootforge_ui/` et `bootforge_win/`, corrigés en §5 / P2-8.)* |
| `bootforge_ui/views_ventoy.py` | Locale XML `fr-FR` figée même en mode anglais ; libellés CTA codés en dur dans `sync_sensitivity()` ; pas de glisser-déposer multi-ISO. | Locale dynamique (`fr-FR`/`en-US`), traduction `t()`, glisser-déposer `Gdk.FileList` directement sur la file Ventoy. |
| `bootforge_win/window.py` | **Bug critique :** `PreflightDialog(deps=None, on_refresh=self.refresh_devices)` affichait toujours des outils vides et rafraîchissait les disques au lieu des dépendances. De plus `show_toast()` créait des `QTimer.singleShot` concurrents fermant prématurément le toast suivant. | Appel réel à `check_system_dependencies()`, `QTimer` unique réutilisable + couleurs sémantiques (`success`/`warn`/`error`/`info`), garde `closeEvent`, raccourcis clavier, `setMaximumBlockCount(1500)`, pastille MàJ persistante. |
| `bootforge_win/theme.py` | Propriété QSS invalide `opacity: 0.45` sur `QPushButton:disabled`. | Remplacée par de vraies couleurs de fond/bordure/texte désactivées + thème **Cobalt Électrique** unifié avec GTK4. |
| `bootforge_win/views_catalog.py` | Erreur mypy `None in str` dans `_on_download_done` et titre inséré en HTML sans échappement. | Correspondance sûre via `catalog_item_filename()`, `html.escape()`, barre de recherche, badges monogrammes OS et détection locale. |
| `bootforge_win/views_ventoy.py` | Erreur mypy `var-annotated` sur `auto_install`. | Typage explicite ajouté. |

---

## 2. Système de design unifié (« Precision Studio »)

Appliqué de façon cohérente sur **Linux GTK4/Libadwaita** et **Windows PyQt6** :
- **Palette unifiée** : Cobalt électrique (`#2563EB` / `#3B82F6`) comme accent principal, Émeraude (`#10B981`) pour prêt/succès, Cyan (`#06B6D4`) pour info/Linux, Ambre (`#F59E0B`) pour avertissement/Windows, Cramoisi (`#EF4444`) pour actions destructrices, Violet (`#8B5CF6`) pour la persistance `ext4`.
- **Barre d'action ancrée en bas** dans *Flash direct* et *Multi-Boot Ventoy* : la carte de partitions et le bouton principal restent **toujours visibles sans défilement**.
- **Mode Simple en vraies 3 étapes** avec grande zone de glisser-déposer et **carte de synthèse en direct** (`ISO → Clé USB`) passant au vert émeraude quand tout est prêt.
- **Barre d'état épurée** : pastille lumineuse unique + message contextuel + débit temps réel + barre de progression fine + pourcentage + bouton *Annuler* contextuel + compteur *Journal*.
- **Catalogue enrichi** : badges monogrammes colorés par OS (`Ub`, `Lm`, `Db`, `Sr`, `Gp`, `Kl`), recherche instantanée, détection automatique des fichiers déjà présents dans *Téléchargements* et bouton d'ouverture du dossier.

---

## 3. Résultats de vérification exécutés

*(État mis à jour après les corrections post-audit P1/P2 du 2026-12-23 — voir §5.)*

| Vérification | Résultat |
| :--- | :--- |
| Suite complète `unittest` (`/usr/bin/python3 -m unittest discover -s engine/tests`) | **`Ran 92 tests in 4.421s — OK` (0 skipped, 0 failure, 0 error)** *(base Phase 5 : 56 tests ; +36 tests de régression P1/P2 et i18n durcis)* |
| Compilation bytecode (`/usr/bin/python3 -m compileall -q bootforge_ui bootforge_win engine`) | **Succès (code 0)** |
| Analyse `ruff` (`F601,F821,E9,PLE,B905` sur `engine bootforge_ui bootforge_win packaging bootforge`) | **`All checks passed!` (0 erreur)** — **câblée en CI** dans les jobs `build-linux` et `build-windows` de `.github/workflows/ci-release.yml` *(n'était pas câblée en CI en Phase 5)* |
| Smoke tests headless UI | **GTK4 (`xvfb-run`) : exit 0** *(avertissements `libEGL`/`dbus-launch` bénins)* · **PyQt6 (`QT_QPA_PLATFORM=offscreen`) : `PYQT6_SMOKE_OK`** |
| Packaging Linux (`bash packaging/build_deb.sh` + `dpkg-deb -f`) | **`release/bootforge_1.0.1_all.deb` (1,5 Mo) & `release/BootForge-1.0.1-linux.tar.gz` (1,5 Mo) régénérés** avec dépendances versionnées : `gir1.2-gtk-4.0 (>= 4.10), gir1.2-adw-1 (>= 1.5), adwaita-icon-theme (>= 43), librsvg2-common (>= 2.52)` *(les bornes de version manquaient en Phase 5, corrigé en P2-11 ; non versionné dans git car dossier `release/` local)* |
| Audit icônes vectorielles / zéro emoji | Icônes `QPainter` 2× DPR dans `bootforge_win/icons.py`, coche `assets/check_white.png`, icônes symboliques Adwaita SVG sous Linux + `librsvg2-common (>= 2.52)` |
| Captures visuelles | Les 8 captures Phase 5 (Simple, Avancé, Ventoy, Catalogue — GTK4 & PyQt6 sous `xvfb-run`, USB simulé) ont été générées **hors dépôt** (répertoire d'artefacts de la session) et **n'ont pas été régénérées** après les correctifs P1/P2. `assets/screenshots/` contient toujours les 5 captures antérieures à la Phase 5. |

---

## 4. Points restant à valider hors de cette VM headless

1. **Test réel Windows 10/11 & flash USB physique** : l'élévation UAC réelle, `WM_DEVICECHANGE` natif, `diskpart`, `Ventoy2Disk.exe`, le rendu PyQt6 natif Windows, le bundle PyInstaller et l'amorçage matériel réel restent à valider sur un poste Windows avec une clé dédiée.
2. **Test réel Linux sur session bureau & périphérique USB physique** : le packaging `.deb`, les smoke tests headless GTK4/Libadwaita et les tests unitaires ont réussi, mais le rendu dans une vraie session GNOME/Wayland/X11, l'installation du `.deb` sur une distribution ancienne (refus propre des bornes GTK/Adw) et le flashage réel sur clé physique restent à confirmer hors VM.

---

## 5. Corrections post-audit P1/P2 (2026-12-23)

Corrections réalisées sur la base `837cbfcec10372e57ff69593aee17d72058c7999` (aucun `git push` effectué dans cette session). Chaque correctif P1/P2 est accompagné d'un test de régression vérifié en échec avant correctif puis passant après.

| Finding | État | Commit(s) | Fichiers principaux | Test(s) de régression & preuve avant correctif |
| :--- | :--- | :--- | :--- | :--- |
| **P1-1** Arrêt garanti (annulation/fermeture) GTK & Windows + MàJ sous garde | Corrigé | `21d530a`, `fed34e1` | `engine/proc_control.py`, `bootforge`, `bootforge_ui/backend.py`, `bootforge_ui/widgets.py`, `bootforge_ui/window.py`, `bootforge_win/backend.py`, `bootforge_win/window.py` | `engine/tests/test_p1_safety.py` (6/7 en échec avant : annulation avant `_proc`, processus ignorant `SIGTERM`, MàJ hors contrôleur, `wait_all`/annulation admin et UAC `--cancel-file` ; `fed34e1` isole en plus l'annulation du `ProcessRegistry` global aux seuls jobs moteur). |
| **P1-2** Backup `.part` vulnérable aux symlinks (root/admin) | Corrigé | `4c4d884` | `engine/proc_control.py`, `engine/bootforge_engine.py`, `engine/win_backend.py` | `engine/tests/test_p1_backup.py` (`test_linux_backup_ignores_planted_part_symlink`, `test_windows_backup_ignores_planted_part_symlink`) — avant : le symlink `.backup.img.part` écrasait effectivement `canary.txt`. |
| **P1-3** Relais `SIGTERM`/`SIGINT` complet (tous `Popen`, groupes de processus) | Corrigé | `21d530a` | `engine/proc_control.py`, `engine/bootforge_engine.py`, `engine/ventoy_manager.py`, `engine/win_backend.py` | `engine/tests/test_p1_safety.py` (`test_terminate_process_tree_kills_sigterm_ignoring_child_and_grandchild`, `test_engine_sigterm_and_sigint_relay_kills_managed_child`). |
| **P1-4** Ventoy : confirmation suppression, revalidation identité cible, courses async & `_busy` | Corrigé | `562b5de` | `engine/disk_utils.py`, `engine/bootforge_engine.py`, `engine/win_backend.py`, `bootforge_ui/widgets.py`, `bootforge_ui/views_direct.py`, `bootforge_ui/views_ventoy.py`, `bootforge_win/views_direct.py`, `bootforge_win/views_ventoy.py`, `engine/i18n.py` | `engine/tests/test_p1_confirm_and_races.py` (4 FAIL + 1 ERROR avant ; 6/6 OK après). |
| **P2-1** Pré-check Ventoy avant mutation, comptabilité nette & copie ISO atomique | Corrigé | `56bec9e` | `engine/bootforge_engine.py`, `engine/win_backend.py` | `engine/tests/test_p2_engine_integrity.py` (`test_validate_ventoy_add_isos_rejects_missing_and_collisions`, `test_copy_with_progress_is_atomic_and_preserves_old_file_on_error`). |
| **P2-2** Hash annulable câblé sous Windows | Corrigé | `56bec9e` | `bootforge_win/backend.py` | `engine/tests/test_p2_engine_integrity.py` (`test_win_hash_check_cancels_mid_stream`). |
| **P2-3** `Content-Length` strict, borne dure de flux & 100 % après SHA-256 | Corrigé | `56bec9e` | `engine/net_security.py` | `engine/tests/test_p2_engine_integrity.py` (en-têtes `abc`, `-5`, dépassement de taille, dépassement `max_bytes`, 100 % bloqué si SHA-256 invalide). |
| **P2-4** Backup vérifié complet (espace, `copied == total`, `fsync` fichier + dossier parent) | Corrigé | `4c4d884` | `engine/proc_control.py`, `engine/bootforge_engine.py`, `engine/win_backend.py` | `engine/tests/test_p1_backup.py` (`test_linux_backup_fails_on_short_read_and_leaves_no_final_file`, `test_linux_backup_prechecks_free_space`). |
| **P2-5** `copy_tree_with_progress` sans perte silencieuse, collisions casse FAT & `fsync` | Corrigé | `56bec9e` | `engine/bootforge_engine.py`, `engine/win_backend.py` | `engine/tests/test_p2_engine_integrity.py` (`test_copy_tree_reports_skipped_symlinks_and_detects_case_collision`). |
| **P2-6** Callbacks `AsyncHelper` garantis sur le thread GUI (`_CallbackBridge` + `QueuedConnection`) | Corrigé | `6021a34` | `bootforge_win/backend.py` | `engine/tests/test_p2_threads_and_hotplug.py` (`test_async_helper_callbacks_run_on_gui_thread_and_use_queued_context`). *(Observation empirique PyQt6 6.6.1 Linux : le `QThread` créé sur le thread principal livrait déjà le callback sur `MAIN_TID` ; le pont `QObject` explicite en `QueuedConnection` verrouille le contrat Qt.)* |
| **P2-7** Hotplug Windows (`WM_DEVICECHANGE`), refresh avec génération & pas de re-sélection silencieuse | Corrigé | `6021a34` | `bootforge_ui/window.py`, `bootforge_win/window.py`, `bootforge_ui/views_ventoy.py`, `bootforge_win/views_ventoy.py`, `engine/i18n.py` | `engine/tests/test_p2_threads_and_hotplug.py` (3/3 en échec avant ; 3/3 OK après). |
| **P2-8** i18n réelle (195 littéraux UI extraits), toast catalogue restauré, AST durci & `ruff` en CI | Corrigé *(nuance moteur ci-dessous)* | `76b55f3` | `engine/i18n.py`, 9 fichiers UI (`bootforge_ui/` & `bootforge_win/`), `bootforge_win/views_catalog.py`, `engine/tests/test_i18n.py`, `.github/workflows/ci-release.yml` | `engine/tests/test_i18n.py` (10/10 OK : zéro doublon, parité FR/EN et placeholders, clés `t(...)` dans UI + `engine/`, zéro littéral UI français hors allowlist). |
| **P2-9** Badge catalogue honnête (intégrité vérifiée vs non vérifiée) & sanitisation `id` | Corrigé | `3ea5454` | `engine/catalog.py`, `bootforge_ui/views_catalog.py`, `bootforge_win/views_catalog.py`, `engine/i18n.py` | `engine/tests/test_p2_catalog_update_deb.py` (`test_catalog_item_filename_sanitizes_malicious_id`, `test_corrupted_file_with_reference_sha_not_reported_downloaded`, `test_file_without_reference_sha_marked_unverified`). |
| **P2-10** Pastille de MàJ masquée après skip / « à jour » & `_busy_net` libéré sur exception | Corrigé | `3ea5454` | `bootforge_ui/widgets.py`, `bootforge_win/dialogs.py`, `bootforge_win/window.py` | `engine/tests/test_p2_catalog_update_deb.py` (`test_gtk_and_win_update_dialogs_catch_check_exceptions_and_sync_pill`). |
| **P2-11** Dépendances `.deb` versionnées (GTK `>= 4.10`, Adw `>= 1.5`, icônes/rsvg) | Corrigé | `3ea5454` | `packaging/build_deb.sh` | `engine/tests/test_p2_catalog_update_deb.py` (`test_deb_control_has_versioned_gtk_and_adw_bounds`) + `dpkg-deb -f release/bootforge_1.0.1_all.deb Depends`. |

### Notes de transparence sur P2-8
- **Chaîne technique volontairement non traduite (allowlist AST) :** `"VTOY_DEFAULT_MENU_MODE (TreeView)"` (identifiant de configuration JSON Ventoy).
- **Messages internes du moteur (`engine/*.py`) :** le test AST vérifie toutes les clés `t("...")` utilisées dans `engine/`, `bootforge_ui/` et `bootforge_win/` ainsi que l'absence de littéraux français codés en dur dans les widgets UI (`bootforge_ui/` et `bootforge_win/`). Les journaux et erreurs CLI bruts produits par `engine/*.py` hors `t(...)` ne sont pas traduits à ce stade.
- **Test de régression tiers ajusté :** dans `fed34e1`, le mock de `engine/tests/test_phase2_regression.py` pour `_run_diskpart` a été migré de `subprocess.run` vers `engine.proc_control.ProcessRegistry.run_managed` afin de refléter le nouveau chemin géré (P1-3), sans affaiblir aucune assertion.

