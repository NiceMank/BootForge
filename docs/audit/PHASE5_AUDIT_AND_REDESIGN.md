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
| `bootforge_ui/window.py` | Nombreux libellés codés en dur en français ; `Adw.AboutDialog` avec icône générique ; pas de hotplug ni de garde de fermeture ; journal illimité. | Icône `bootforge`, `Gio.VolumeMonitor` debouncé (650 ms), `Adw.AlertDialog` sur `close-request`, raccourcis `Ctrl+*`, buffer limité à 1 500 lignes, pastille de MàJ persistante. *(Note post-audit : l'affirmation initiale « traduction intégrale » était inexacte en Phase 5 ; les principaux widgets ont été extraits en P2-8, et le reliquat libre réel — logs, erreurs moteur et quelques libellés secondaires — est mesuré et verrouillé par cliquet AST en §7.)* |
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

*(État mis à jour après les corrections **Round 4** du 2026-12-24 — voir §8.)*

| Vérification | Résultat |
| :--- | :--- |
| Suite `unittest` — env complet + `xvfb-run` (`QT_QPA_PLATFORM=offscreen /usr/bin/python3` : GTK4 live + PyQt6 offscreen + cryptography) | **`Ran 197 tests — OK` (0 skipped, 0 failure, 0 error)** |
| Suite `unittest` — env complet sans `DISPLAY` (`QT_QPA_PLATFORM=offscreen /usr/bin/python3` : GTK4 + PyQt6 offscreen + cryptography) | **`Ran 197 tests — OK (skipped=1)`** *(le test end-to-end `Adw.Application` requiert `DISPLAY`/`WAYLAND_DISPLAY`)* |
| Suite `unittest` — env minimal (`python3` pyenv : **sans `gi` ni `PyQt6`**, cryptography présent) | **`Ran 197 tests — OK (skipped=52)` (0 failure, 0 error)** |
| Suite `unittest` — env minimal **sans `gi`, sans `PyQt6` ET sans `cryptography`** (simulé via `sys.meta_path`) | **`Ran 197 tests — OK (skipped=58)` (0 failure, 0 error)** |
| Compilation bytecode (`/usr/bin/python3 -m compileall -q bootforge_ui bootforge_win engine`) | **`COMPILEALL_OK` (code 0)** |
| Analyse `ruff` (`F601,F821,E9,PLE,B905` sur `engine bootforge_ui bootforge_win packaging bootforge`) | **`All checks passed!` (0 erreur)** — câblée dans `build-linux` et `build-windows` de `.github/workflows/ci-release.yml` |
| Smoke tests headless UI | **GTK4 (`xvfb-run`) : `GTK4_SMOKE_OK`** *(avertissements `libEGL`/`dbus-launch` bénins)* · **PyQt6 (`QT_QPA_PLATFORM=offscreen`) : `PYQT6_SMOKE_OK`** |
| Cliquet heuristique AST i18n (`engine/tests/test_i18n.py`) | **Heuristique AST/regex reproductible** (accents français minuscules **et majuscules** + lexique/phrases sans accent ; **non** un analyseur linguistique exhaustif à 100 %). Périmètre : `bootforge_ui/`, `bootforge_win/`, `engine/` **y compris `engine/catalog.py`**, excluant **uniquement** `engine/i18n.py` (catalogue de traductions) et `engine/tests/`. Plafonds verrouillés strictement sous `fa16c32` (`100 / 75 / 315` → **`bootforge_ui`: 92**, **`bootforge_win`: 73**, **`engine`: 306**). |
| Packaging Linux (`bash packaging/build_deb.sh` + `dpkg-deb -f`) | **`release/bootforge_1.0.1_all.deb` (1,5 Mo) & `release/BootForge-1.0.1-linux.tar.gz` (1,5 Mo)** *(générés au Round 1 avec `Depends:` versionnées : `gir1.2-gtk-4.0 (>= 4.10), gir1.2-adw-1 (>= 1.5), adwaita-icon-theme (>= 43), librsvg2-common (>= 2.52)` ; non régénérés aux Rounds 2-4)* |
| Captures visuelles | Les 8 captures Phase 5 (Simple, Avancé, Ventoy, Catalogue — GTK4 & PyQt6 sous `xvfb-run`, USB simulé) ont été générées **hors dépôt** (répertoire d'artefacts de session) et **n'ont pas été régénérées** après les correctifs P1/P2/Rounds 2-4. `assets/screenshots/` contient toujours les 5 captures antérieures à la Phase 5. |

---

## 4. Points restant à valider hors de cette VM headless

1. **Test réel Windows 10/11 & flash USB physique** : élévation UAC réelle (`ShellExecuteExW`), Job Objects Windows réels (y compris la fenêtre résiduelle entre le démarrage du processus et `AssignProcessToJobObject`, inévitable avec `ShellExecuteExW`, ainsi que les éventuelles limites d'imbrication Windows), `WM_DEVICECHANGE` natif, `diskpart`, `Ventoy2Disk.exe`, rendu PyQt6 natif Windows, bundle PyInstaller/NSIS et amorçage matériel réel restent **non vérifiés** hors Windows.
2. **Test réel Linux sur session bureau & périphérique USB physique** : rendu dans une vraie session GNOME/Wayland/X11, installation du `.deb` sur une distribution ancienne (refus propre des bornes GTK 4.10 / Libadwaita 1.5 / `adwaita-icon-theme >= 43` / `librsvg2-common >= 2.52`), flashage/suppression/restauration USB/FAT réels restent **non vérifiés** hors VM.
3. **Limites de confinement de processus sans cgroup dédié** : sur Linux, la capture pré-arrêt des descendants via `/proc` (avant terminaison des leaders) couvre les petits-enfants `setsid`, et `PR_SET_CHILD_SUBREAPER` dans `bootforge_engine.py` rattrape les démons double-fork ; toutefois, sur POSIX non-Linux (absence de `/proc` / `prctl`) ou si un processus enfant crée un démon double-fork sans `PR_SET_CHILD_SUBREAPER` et avant le scan, l'isolation complète exigerait un cgroup/namespace dédié.
4. **CI GitHub Actions sur la branche `audit/p1-p2-helium`** : `.github/workflows/ci-release.yml` se déclenche uniquement sur `push` vers `main` / tags `v*` et `pull_request` vers `main` (aucun déclencheur `workflow_dispatch`). Conformément aux contraintes (aucun push sur `main`, aucune PR, aucune modification hors périmètre des déclencheurs CI), les jobs CI distants `build-linux` et `build-windows` n'ont **pas** tourné sur `audit/p1-p2-helium`.
5. **Catalogue livré (`OFFICIAL_CATALOG`)** : les 6 entrées livrées n'incluent pas encore de `sha256` ni de `size_bytes` amont vérifiables statiquement ; `inspect_local_catalog_file()` retourne honnêtement `"present_unverified"` (badge ambre) plutôt que `"verified"`, et aucun hash fictif n'a été inventé.

---

## 5. Corrections post-audit P1/P2 — Round 1 (2026-12-23, `21d530a`..`23a5205`)

> **Rectificatif post-ré-audit (Rounds 2 et 3) :** un ré-audit indépendant exécuté sur `23a5205` a validé **P1-2, P2-2, P2-6 et P2-11**, puis un second ré-audit sur `81b6ff7` a identifié les défauts de concurrence fine et cas limites résiduels corrigés en §7.

*(Historique Round 1 conservé sur la branche `audit/p1-p2-helium` : commits `21d530a`, `4c4d884`, `562b5de`, `56bec9e`, `6021a34`, `3ea5454`, `76b55f3`, `fed34e1`, `23a5205`.)*

---

## 6. Corrections Round 2 (2026-12-23, sur base `23a5205` → `81b6ff7`)

> **Rectificatif post-ré-audit Round 3 :** les sondes exécutées sur `81b6ff7` ont révélé que **R2-1** laissait des tests POSIX (`os.killpg`/signaux) non gardés pour Windows et des gardes `QtCore`/`find_spec` insuffisantes sans `libEGL`, **R2-2** régressait sous `SIGTERM` lorsque `_lock` était tenu (reaper daemon tué par `SystemExit`), **R2-7** ne flushait pas le hotplug après update GTK ni ne coalesçait les refreshs manuels, et **R2-8** mesurait seulement une liste fermée d'appels (5/24 formes libres) tout en laissant « intégralement traduits » dans `README.fr.md:80`. Tous ces points ont été corrigés et prouvés en **§7 (Round 3)**.

*(Historique Round 2 conservé sur `audit/p1-p2-helium` : commits `726a261`, `f940835`, `e93a392`, `2141679`, `66cbdc9`, `3fad739`, `4d40263`, `a5de5ed`, `81b6ff7`.)*

---

## 7. Corrections Round 3 (2026-12-23, sur base `81b6ff7` → `fa16c32`)

> **Rectificatif post-ré-audit Round 4 :** les sondes indépendantes sur `fa16c32` ont validé les cas écrits du Round 3 et mis au jour 6 variantes voisines (petit-enfant `setsid` reparenté après mort du leader, échange de clé pendant `unmount`/Phase 2 Ventoy/assign Windows, typo `self._on_busy_change` masquée par stub, états bloqués `_untracked_elevated_active`/registre Windows/`finally` GTK, gardes CI `cryptography`/`gi` `OSError`/`0o600`, portée surévaluée du détecteur i18n excluant `catalog.py` et accents majuscules), toutes corrigées et prouvées en **§8 (Round 4)**.

*(Historique Round 3 conservé sur la branche `audit/p1-p2-helium` : commits `9a80e75`, `0cb3a9b`, `9b8e8f4`, `3bbffea`, `c8a857f`, `5674db1`, `fa16c32`.)*

---

## 8. Corrections Round 4 (2026-12-24, sur base `fa16c32`)

Corrections courtes et strictement ciblées des points **R4-1 à R4-6** sur `audit/p1-p2-helium` (aucun push sur `main`, aucune PR, aucune release). Chaque contre-exemple a été vérifié en **échec sur `fa16c32`** puis en **succès après correctif**.

| Point | État | Commit(s) | Preuve comportementale exécutée (avant sur `fa16c32` → après) |
| :--- | :--- | :--- | :--- |
| **R4-1** Petit-enfant `setsid`, `setsid` ignorant `SIGTERM`, double-fork, signal pendant scan | Corrigé *(Linux `/proc` + `PR_SET_CHILD_SUBREAPER` vérifiés ; limites hors Linux/cgroup documentées en §4)* | `bf2c6a7` | `engine/tests/test_r4_setsid_signals.py` — avant (`fa16c32`) : **5/5 FAIL** (heartbeats `1→8`, `2→9`, `10→17`). Après : **5/5 OK** (capture `/proc` `(pid, pgid, starttime)` **avant** terminaison des leaders dans `terminate_process_tree`, `ProcessRegistry.terminate_all` et `_reap_all_children_on_stop`, synchronisation par `Event` avec le thread reaper, et `PR_SET_CHILD_SUBREAPER` dans `_ensure_stop_reaper`). |
| **R4-2** Échange de clé pendant `unmount` (direct, wipe, restore, badblocks, ventoy_install), Phase 2 Ventoy (Linux & Windows) et `diskpart assign` Windows | Corrigé | `fc2b141` | `engine/tests/test_r4_post_unmount_identity.py` — avant (`fa16c32`) : **8/8 FAIL/ERROR** (`wipefs`, `badblocks -w`, `Ventoy2Disk.sh`, `diskpart assign` et écritures Phase 2 exécutés sur la clé échangée). Après : **8/8 OK** (revalidation avant **et** après `unmount_device_partitions`, avant `diskpart assign` et en Phase 2 pour toutes les actions Ventoy). |
| **R4-3** Crash `AttributeError` dialogue mise à jour GTK (`_on_busy_change` → `_on_busy_changed`) | Corrigé | `f20ebf2` + ce commit | `engine/tests/test_r4_gtk_update_dialog.py` — avant (`fa16c32`) : **2/2 ERROR (`AttributeError`)** sur `BootForgeWindow._open_updates` réel et sur fenêtre `Adw.Application` live sous `xvfb-run` (sans stub masquant). Après : **2/2 OK** + suppression du stub masquant dans `test_r3_hotplug_and_i18n.py` et audit AST de tous les callbacks des deux UI (0 autre référence cassée). |
| **R4-4** Récupération honnête `_untracked_elevated_active`, reset registre Windows fin de job, `finally` update GTK blindé | Corrigé | `89197c3` | `engine/tests/test_r4_stuck_states.py` — avant (`fa16c32`) : **3/3 FAIL** (fenêtre Windows impossible à fermer, registre empoisonné `_cancelled=True` après job annulé, `_busy` coincé si `reg.reset()` lève). Après : **3/3 OK** (avertissement explicite `close_untracked_uac_*` sans mentir sur l'élevé, `reset()` protégé en fin de job Windows et dans le `finally` update GTK). |
| **R4-5** Gardes CI restantes (`cryptography`, `gi` `OSError` sur QEMU, Windows `0o600` & symlinks) | Corrigé *(CI distante non déclenchée faute de `workflow_dispatch`)* | `550b8fe` | `engine/tests/test_r4_ci_guards.py` — avant (`fa16c32`) : **3/3 FAIL** (3 ERROR sans `cryptography`, 1 ERROR sur `gi` `OSError` QEMU, échec `0o600`/symlinks simulés Windows). Après : **3/3 OK** ; suite complète verte sans `gi`/`PyQt6` **ni `cryptography`** (`197 tests, OK, skipped=58`). |
| **R4-6** Honnêteté i18n (accents majuscules + lexique sans accent + `catalog.py` inclus) + pilotes collision de casse & `os.walk(onerror=...)` | Corrigé | Ce commit | `engine/tests/test_r4_copy_and_i18n.py` — avant (`fa16c32`) : **4/4 FAIL** (collision pilotes non rejetée, `os.walk` silencieux sur erreur, `"Échec montage"` / `"À propos"` / sans-accent manqués). Après : **4/4 OK**. Cliquet AST élargi (`engine/tests/test_i18n.py`, `catalog.py` inclus) : **FAIL sur `fa16c32` (`100 / 75 / 315`)** → **PASS sur HEAD (`92 / 73 / 306`)**. Doc §3/§4/§7/§8 rectifiée sans surévaluation. |


