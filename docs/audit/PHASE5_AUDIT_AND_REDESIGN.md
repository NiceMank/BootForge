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

*(État mis à jour après les corrections **Round 2** du 2026-12-23 — voir §6.)*

| Vérification | Résultat |
| :--- | :--- |
| Suite `unittest` — env complet (`/usr/bin/python3` : GTK4 + PyQt6 + cryptography) | **`Ran 128 tests in 6.018s — OK` (0 skipped, 0 failure, 0 error)** |
| Suite `unittest` — env minimal (`python3` pyenv : **sans `gi` ni `PyQt6`**, cryptography présent) | **`Ran 128 tests in 5.931s — OK (skipped=26)` (0 failure, 0 error)** |
| Compilation bytecode (`/usr/bin/python3 -m compileall -q bootforge_ui bootforge_win engine`) | **`COMPILEALL_OK` (code 0)** |
| Analyse `ruff` (`F601,F821,E9,PLE,B905` sur `engine bootforge_ui bootforge_win packaging bootforge`) | **`All checks passed!` (0 erreur)** — câblée dans `build-linux` et `build-windows` de `.github/workflows/ci-release.yml` |
| Smoke tests headless UI | **GTK4 (`xvfb-run`) : `GTK4_SMOKE_OK`** *(avertissements `libEGL`/`dbus-launch` bénins)* · **PyQt6 (`QT_QPA_PLATFORM=offscreen`) : `PYQT6_SMOKE_OK`** |
| Détecteur AST i18n durci (`engine/tests/test_i18n.py`) | **16/16 formes piégées détectées** ; **Option B** appliquée : reliquat exact verrouillé par cliquet (`bootforge_ui`: **53**, `bootforge_win`: **43**, `engine`: **205**) |
| Packaging Linux (`bash packaging/build_deb.sh` + `dpkg-deb -f`) | **`release/bootforge_1.0.1_all.deb` (1,5 Mo) & `release/BootForge-1.0.1-linux.tar.gz` (1,5 Mo)** *(générés au Round 1 avec `Depends:` versionnées : `gir1.2-gtk-4.0 (>= 4.10), gir1.2-adw-1 (>= 1.5), adwaita-icon-theme (>= 43), librsvg2-common (>= 2.52)` ; non régénérés au Round 2)* |
| Captures visuelles | Les 8 captures Phase 5 (Simple, Avancé, Ventoy, Catalogue — GTK4 & PyQt6 sous `xvfb-run`, USB simulé) ont été générées **hors dépôt** (répertoire d'artefacts de session) et **n'ont pas été régénérées** après les correctifs P1/P2/Round 2. `assets/screenshots/` contient toujours les 5 captures antérieures à la Phase 5. |

---

## 4. Points restant à valider hors de cette VM headless

1. **Test réel Windows 10/11 & flash USB physique** : élévation UAC réelle, Job Objects Windows réels (limites éventuelles d'imbrication Windows), `WM_DEVICECHANGE` natif, `diskpart`, `Ventoy2Disk.exe`, rendu PyQt6 natif Windows, bundle PyInstaller et amorçage matériel réel restent **non vérifiés** hors Windows.
2. **Test réel Linux sur session bureau & périphérique USB physique** : rendu dans une vraie session GNOME/Wayland/X11, installation du `.deb` sur une distribution ancienne (refus propre des bornes GTK 4.10 / Libadwaita 1.5 / `adwaita-icon-theme >= 43` / `librsvg2-common >= 2.52`), flashage/suppression/restauration USB/FAT réels restent **non vérifiés** hors VM.
3. **Catalogue livré (`OFFICIAL_CATALOG`)** : les 6 entrées livrées n'incluent pas encore de `sha256` ni de `size_bytes` amont vérifiables statiquement ; `inspect_local_catalog_file()` retourne honnêtement `"present_unverified"` (badge ambre) plutôt que `"verified"`, et aucun hash fictif n'a été inventé.

---

## 5. Corrections post-audit P1/P2 — Round 1 (2026-12-23, `21d530a`..`23a5205`)

> **Rectificatif post-ré-audit (Round 2) :** un ré-audit indépendant exécuté sur `23a5205` a validé **P1-2, P2-2, P2-6 et P2-11**, mais a relevé que plusieurs autres points du Round 1 étaient partiels (skips CI absents, mort du groupe entier/deadlock signal, boucles pure-Python non annulables, identité Toolbox absente, pic atomique Ventoy, réserves P2-3/P2-4/P2-5/P2-9, flush hotplug partiel, détecteur AST i18n aveugle et affirmations « zéro littéral » inexactes). Tous ces points sont traités en §6.

*(Historique Round 1 conservé sur la branche `audit/p1-p2-helium` : commits `21d530a`, `4c4d884`, `562b5de`, `56bec9e`, `6021a34`, `3ea5454`, `76b55f3`, `fed34e1`, `23a5205`.)*

---

## 6. Corrections Round 2 (2026-12-23, sur base `23a5205`)

Corrections ciblées des points **R2-1 à R2-9** sur la branche `audit/p1-p2-helium` (aucun push sur `main`, aucune PR, aucune release).

| Point | État | Commit(s) | Preuve exécutée (échec avant / succès après) |
| :--- | :--- | :--- | :--- |
| **R2-1** CI/tests : skips propres GTK4/`gi` & PyQt6 | Corrigé | `726a261` | Avant (`python3` sans `gi`/`PyQt6`) : `92 tests, errors=8, skipped=3`. Après : `128 tests, OK (skipped=26)` sans `gi`/`PyQt6` et `128 tests, OK (0 skipped)` avec GTK4+PyQt6. |
| **R2-2** Garantie d'arrêt du groupe, handler signal sans lock, `communicate()` borné, `reset()` sûr | Corrigé *(Windows Job Object : best-effort non testé sur OS Windows)* | `f940835` | `engine/tests/test_r2_proc_and_cancel.py` — avant : heartbeat petit-enfant avançait (`0 -> 5`), deadlock `SIGTERM` sous `_lock`, `reset()` effaçait `_cancelled` malgré un enfant actif. Après : **4/4 OK**. PowerShell, `Dismount-DiskImage`, `umount`, `7z`, `udisksctl`, `pkexec apt-get` routés via `run_managed` avec timeouts (`lsblk`/`udevadm` restent en `subprocess.run` bornés `timeout=5`/`2` pour préserver les mocks existants). |
| **R2-3** Annulation réelle des boucles pure-Python, UAC (`hProcess` nul, fakes exercés), bouton Annuler honnête, `CancelChannel`/`mkstemp` `finally` | Corrigé *(limites UAC réelles documentées)* | `e93a392` | `engine/tests/test_r2_write_cancel.py` — avant : **5 FAIL + 2 ERROR** (DD écrivait malgré annulation, `_busy` bloqué sur `CancelChannel()`, `hProcess` nul sans diagnostic). Après : **7/7 OK**. Test UAC vide de `test_p1_safety.py` remplacé par le test comportemental exerçant `ShellExecuteExW` et `kernel32`. UI affiche `ANNULATION…` et désactive le bouton jusqu'à fin confirmée. |
| **R2-4** Identité stricte partout (Toolbox inclus), `expected=None` refusé, serial vide refusé sauf `allow_empty_serial`, revalidation tardive, scan Ventoy par identité, bouton Analyser GTK | Corrigé | `2141679`, `3fad739` | `engine/tests/test_r2_identity.py` — avant : **4 FAIL + 1 ERROR** (Toolbox effaçait sans identité et après échange de clé). Après : **5/5 OK** (+ `test_gtk_toolbox_attaches_identity_and_blocks_swap` & `test_gtk_direct_edit_unblocks_analyze_button` dans `test_r2_hotplug_and_update.py`). Tests `assertIn` de `test_p1_confirm_and_races.py` remplacés par des tests comportementaux. |
| **R2-5** Comptabilité Ventoy au pic atomique, contrôle pré-formatage, vérification SHA-256 d'identité, déduplication `remove_isos`, ENOSPC lisible | Corrigé | `2141679`, `66cbdc9` | `engine/tests/test_r2_ventoy_and_engine.py` (`R2VentoyAccountingTests`) — avant : 3/3 probes en échec (pic atomique `90/100/10`, même taille contenu différent, doublon `remove_isos`). Après : **4/4 OK**. |
| **R2-6** Réserves P2-3, P2-4, P2-5, P2-9 | Corrigé *(catalogue amont sans hash statique documenté)* | `66cbdc9` | `engine/tests/test_r2_ventoy_and_engine.py` (`R2EngineReservesTests`) — avant : **8/8 FAIL** (`Content-Length: 0`/vide, `100 %` avant `os.replace`, gzip `200_000`/`60_000`, `expected_total_bytes=0`, collision de casse dossier, dossiers vides perdus, `size_bytes` illisible ignoré). Après : **8/8 OK**. Retour `skipped` honoré sur les 3 appelants (`copy_warning`). Match latent `item_id in name` retiré de `bootforge_win/views_catalog.py`. `max_bytes` câblé quand `size_bytes` existe. |
| **R2-7** Flush hotplug différé après **tous** les jobs, `_busy_net` libéré si `Thread.start()`/`run_update_install()` lève, tests comportementaux | Corrigé | `3fad739` | `engine/tests/test_r2_hotplug_and_update.py` (**7/7 OK**). Tests `assertIn` de `test_p2_threads_and_hotplug.py` remplacés par des appels comportementaux réels. |
| **R2-8** i18n réelle — **Option B** assumée + toast GTK restauré + AST durci | Option B appliquée | `66cbdc9`, `4d40263` | Toast GTK restauré (`catalog_dl_done_toast` / `catalog_dl_err_toast`). Détecteur AST de `engine/tests/test_i18n.py` durci (f-strings, `IfExp`, concaténations, kwargs imbriqués, logs, toasts, exceptions, scan `engine/`). Auto-test **16/16** formes piégées détectées. Reliquat exact verrouillé par cliquet : **`bootforge_ui`: 53**, **`bootforge_win`: 43**, **`engine`: 205**. Les affirmations « traduction intégrale » et « zéro littéral hors allowlist » ne sont plus utilisées. |
| **R2-9** Documentation honnête | Corrigé | Ce commit | §3, §4, §5 et §6 mis à jour avec chiffres par environnement et limites non vérifiées explicites. |

*(Correctif mineur associé : `a5de5ed` — mock `copy_tree_with_progress` dans `engine/tests/test_phase2_regression.py` renvoyant `[]` au lieu d'un `MagicMock` non sérialisable JSON dans `emit("copy_warning")`.)*


