"""Internationalization (i18n) module for BootForge.

Provides French and English localization, system language auto-detection,
persistent preference storage, and reactive language switching across
Linux (GTK4/Libadwaita) and Windows (PyQt6) editions.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

SUPPORTED_LANGUAGES = {
    "fr": "Français",
    "en": "English",
}

DEFAULT_LANGUAGE = "fr"

_current_language = DEFAULT_LANGUAGE
_subscribers: List[Callable[[str], None]] = []


def _get_settings_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "bootforge" / "settings.json"


def detect_system_language() -> str:
    """Detect OS display language, defaulting to 'fr' if French or 'en' for others."""
    # 1. Environment variables (Linux / POSIX / overridden)
    for env_var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(env_var, "")
        if val:
            val = val.lower()
            if val.startswith("fr") or "french" in val:
                return "fr"
            if val.startswith("en") or "english" in val:
                return "en"

    # 2. Windows API if running on win32
    if sys.platform == "win32":
        try:
            import ctypes
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0xFF
            # Primary language ID: 0x0C = French, 0x09 = English
            if lang_id == 0x0C:
                return "fr"
            return "en"
        except Exception:
            pass

    return "fr"


def init_language() -> str:
    """Load language from user settings or auto-detect."""
    global _current_language
    path = _get_settings_path()
    saved_lang = None
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                saved_lang = data.get("language")
    except Exception:
        pass

    if saved_lang in SUPPORTED_LANGUAGES:
        _current_language = saved_lang
    else:
        _current_language = detect_system_language()

    return _current_language


def get_current_language() -> str:
    return _current_language


def set_current_language(lang: str, persist: bool = True) -> None:
    global _current_language
    if lang not in SUPPORTED_LANGUAGES:
        return
    if _current_language == lang and not persist:
        return
    _current_language = lang

    if persist:
        path = _get_settings_path()
        try:
            data = {}
            if path.is_file():
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if not isinstance(data, dict):
                        data = {}
                except Exception:
                    data = {}
            data["language"] = lang
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        except Exception:
            pass

    # Notify all subscribed views/windows
    for sub in list(_subscribers):
        try:
            sub(lang)
        except Exception:
            pass


def subscribe_language_changed(cb: Callable[[str], None]) -> None:
    if cb not in _subscribers:
        _subscribers.append(cb)


def unsubscribe_language_changed(cb: Callable[[str], None]) -> None:
    if cb in _subscribers:
        _subscribers.remove(cb)


# ================= DICTIONARY =================

STRINGS: Dict[str, Dict[str, str]] = {
    # Navigation Tabs
    "nav_direct_simple": {
        "fr": "Créer une clé",
        "en": "Create USB",
    },
    "nav_direct_adv": {
        "fr": "Flash direct",
        "en": "Direct Flash",
    },
    "nav_ventoy_simple": {
        "fr": "Multi-systèmes",
        "en": "Multi-OS",
    },
    "nav_ventoy_adv": {
        "fr": "Multi-Boot",
        "en": "Multi-Boot",
    },
    "nav_toolbox_simple": {
        "fr": "Réparer",
        "en": "Repair & Tools",
    },
    "nav_toolbox_adv": {
        "fr": "Outils USB",
        "en": "USB Tools",
    },
    "nav_catalog_simple": {
        "fr": "Télécharger",
        "en": "Download OS",
    },
    "nav_catalog_adv": {
        "fr": "Catalogue ISO",
        "en": "OS Catalog",
    },

    # Modes
    "mode_simple": {
        "fr": "Simple",
        "en": "Simple",
    },
    "mode_advanced": {
        "fr": "Avancé",
        "en": "Advanced",
    },
    "mode_simple_tip": {
        "fr": "Interface guidée sans réglages techniques",
        "en": "Guided interface without technical jargon",
    },
    "mode_advanced_tip": {
        "fr": "Affiche toutes les options Rufus, Ventoy, partitions et console",
        "en": "Shows full Rufus, Ventoy, partition layout and console options",
    },

    # Top & Target bar
    "app_device_label": {
        "fr": "Clé USB :",
        "en": "USB Drive:",
    },
    "app_device_target": {
        "fr": "Périphérique cible :",
        "en": "Target device:",
    },
    "app_refresh": {
        "fr": "Actualiser",
        "en": "Refresh",
    },
    "app_system_disks": {
        "fr": "Disques système",
        "en": "System drives",
    },
    "app_theme_tip": {
        "fr": "Basculer thème Sombre / Clair",
        "en": "Toggle Dark / Light theme",
    },
    "app_console_tip": {
        "fr": "Afficher ou masquer le journal système",
        "en": "Toggle system execution log",
    },
    "app_tools_tip": {
        "fr": "Outils système installés...",
        "en": "Installed system tools...",
    },
    "app_about_tip": {
        "fr": "À propos de BootForge",
        "en": "About BootForge",
    },
    "app_lang_tip": {
        "fr": "Changer la langue (Français / English)",
        "en": "Switch language (Français / English)",
    },
    "app_ready": {
        "fr": "Prêt",
        "en": "Ready",
    },
    "app_busy": {
        "fr": "Opération en cours...",
        "en": "Operation in progress...",
    },
    "app_success": {
        "fr": "Opération terminée avec succès.",
        "en": "Operation completed successfully.",
    },
    "app_error": {
        "fr": "Erreur lors de l'opération.",
        "en": "Error during operation.",
    },
    "app_no_device": {
        "fr": "Aucune clé USB détectée. Branchez une clé USB pour commencer.",
        "en": "No USB drive detected. Insert a USB drive to begin.",
    },

    # Direct / Rufus Flash
    "direct_s_step1_title": {
        "fr": "1. Choisissez votre système",
        "en": "1. Choose your operating system",
    },
    "direct_s_step1_desc": {
        "fr": "Sélectionnez le fichier .iso ou .img à installer sur votre clé.",
        "en": "Select the .iso or .img file to write to your USB drive.",
    },
    "direct_s_step2_title": {
        "fr": "2. Options pratiques",
        "en": "2. Practical options",
    },
    "direct_s_step2_desc": {
        "fr": "Ajustements automatiques pour votre installation.",
        "en": "Automatic tweaks for your installation.",
    },
    "direct_s_step3_title": {
        "fr": "3. Prêt à créer la clé",
        "en": "3. Ready to create USB",
    },
    "direct_s_step3_desc": {
        "fr": "Toutes les données de la clé sélectionnée seront effacées.",
        "en": "All data on the selected USB drive will be erased.",
    },
    "direct_adv_group_src": {
        "fr": "Image système et schéma de partition",
        "en": "Disk or ISO image & partition scheme",
    },
    "direct_adv_group_tgt": {
        "fr": "Système de fichiers et formatage",
        "en": "File system & formatting",
    },
    "direct_drop_title": {
        "fr": "Glissez-déposez une image .iso ou .img ici\nou cliquez pour parcourir vos dossiers",
        "en": "Drag and drop an .iso or .img image here\nor click to browse your files",
    },
    "direct_browse_btn": {
        "fr": "Choisir un fichier",
        "en": "Browse file",
    },
    "direct_browse_btn_adv": {
        "fr": "Parcourir...",
        "en": "Browse...",
    },
    "direct_win11_tweak_chk": {
        "fr": "Faciliter l'installation de Windows 11 (sans compte Microsoft ni exigences TPM)",
        "en": "Facilitate Windows 11 setup (bypass TPM, Secure Boot & Microsoft Account)",
    },
    "direct_win11_adv_btn": {
        "fr": "Personnaliser Windows 11 (Tweaks)...",
        "en": "Customize Windows 11 (Tweaks)...",
    },
    "direct_persistence_label": {
        "fr": "Espace de persistance Linux (Go) :",
        "en": "Linux persistence storage (GB):",
    },
    "direct_scheme_label": {
        "fr": "Schéma de partition :",
        "en": "Partition scheme:",
    },
    "direct_scheme_gpt": {
        "fr": "GPT (UEFI moderne)",
        "en": "GPT (Modern UEFI)",
    },
    "direct_scheme_mbr": {
        "fr": "MBR (BIOS hérité / CSM)",
        "en": "MBR (Legacy BIOS / CSM)",
    },
    "direct_target_label": {
        "fr": "Système cible :",
        "en": "Target system:",
    },
    "direct_target_uefi": {
        "fr": "UEFI (non CSM)",
        "en": "UEFI (non CSM)",
    },
    "direct_target_bios": {
        "fr": "BIOS ou UEFI-CSM",
        "en": "BIOS or UEFI-CSM",
    },
    "direct_fs_label": {
        "fr": "Système de fichiers :",
        "en": "File system:",
    },
    "direct_fs_ntfs": {
        "fr": "NTFS + UEFI:NTFS",
        "en": "NTFS + UEFI:NTFS",
    },
    "direct_fs_fat32": {
        "fr": "FAT32 (par défaut)",
        "en": "FAT32 (default)",
    },
    "direct_fs_exfat": {
        "fr": "exFAT",
        "en": "exFAT",
    },
    "direct_fs_dd": {
        "fr": "Image brute (DD)",
        "en": "Raw image (DD)",
    },
    "direct_volume_label": {
        "fr": "Nom de volume :",
        "en": "Volume label:",
    },
    "direct_cluster_label": {
        "fr": "Taille d'unité d'allocation :",
        "en": "Cluster size:",
    },
    "direct_cluster_default": {
        "fr": "Défaut (4096 octets)",
        "en": "Default (4096 bytes)",
    },
    "direct_btn_start": {
        "fr": "Démarrer",
        "en": "Start",
    },
    "direct_btn_dry": {
        "fr": "Simuler (dry-run)",
        "en": "Simulate (dry-run)",
    },
    "direct_part_map_title": {
        "fr": "Schéma prévisionnel des partitions",
        "en": "Partition layout preview",
    },

    # Ventoy / Multi-Boot
    "ventoy_s_step1_title": {
        "fr": "1. Que voulez-vous faire sur la clé ?",
        "en": "1. What do you want to do on the USB drive?",
    },
    "ventoy_s_step1_desc": {
        "fr": "Placez plusieurs systèmes (Windows, Ubuntu, etc.) sur la même clé USB.",
        "en": "Put multiple operating systems (Windows, Ubuntu, etc.) on the same USB drive.",
    },
    "ventoy_s_opt_fresh": {
        "fr": "Préparer une clé multi-systèmes de zéro (efface la clé)",
        "en": "Prepare multi-boot USB from scratch (erases drive)",
    },
    "ventoy_s_opt_sync": {
        "fr": "Ajouter ou retirer des systèmes sans tout effacer",
        "en": "Add or remove systems without erasing drive",
    },
    "ventoy_s_step2_title": {
        "fr": "2. Option pratique",
        "en": "2. Practical option",
    },
    "ventoy_s_win11_chk": {
        "fr": "Faciliter l'installation de Windows 11 (contournement TPM / Secure Boot)",
        "en": "Facilitate Windows 11 setup (bypass TPM / Secure Boot)",
    },
    "ventoy_s_step3_title": {
        "fr": "3. Systèmes à mettre sur la clé",
        "en": "3. Systems to put on the USB drive",
    },
    "ventoy_s_step3_desc": {
        "fr": "Ajoutez un ou plusieurs fichiers .iso (Windows, Ubuntu, Mint...).",
        "en": "Add one or more .iso files (Windows, Ubuntu, Mint...).",
    },
    "ventoy_adv_act_title": {
        "fr": "Opération Ventoy",
        "en": "Ventoy Operation",
    },
    "ventoy_adv_act_desc": {
        "fr": "Installe le chargeur multi-OS ou synchronise vos images ISO.",
        "en": "Installs multi-OS bootloader or synchronizes ISO images.",
    },
    "ventoy_adv_opt_install": {
        "fr": "Installer Ventoy (initialisation complète du disque)",
        "en": "Install Ventoy (full disk initialization)",
    },
    "ventoy_adv_opt_apply": {
        "fr": "Synchroniser les ISO et ventoy.json (sans formater)",
        "en": "Synchronize ISOs and ventoy.json (without formatting)",
    },
    "ventoy_adv_opt_update": {
        "fr": "Mettre à jour le chargeur Ventoy uniquement (sans toucher aux ISO)",
        "en": "Update Ventoy bootloader only (leave ISOs untouched)",
    },
    "ventoy_card_cont_title": {
        "fr": "Paramètres du conteneur Ventoy",
        "en": "Ventoy Container Settings",
    },
    "ventoy_secureboot_chk": {
        "fr": "Prise en charge Secure Boot (VTOYEFI)",
        "en": "Secure Boot support (VTOYEFI)",
    },
    "ventoy_volume_label": {
        "fr": "Nom du volume (exFAT) :",
        "en": "Volume label (exFAT):",
    },
    "ventoy_reserve_label": {
        "fr": "Espace réservé en fin de disque (Mo) :",
        "en": "Reserved space at end of disk (MB):",
    },
    "ventoy_rules_title": {
        "fr": "Règles globales (/ventoy/ventoy.json)",
        "en": "Global rules (/ventoy/ventoy.json)",
    },
    "ventoy_win11_nro_chk": {
        "fr": "Autoriser un compte local Windows 11 (VTOY_WIN11_BYPASS_NRO)",
        "en": "Allow local account on Windows 11 (VTOY_WIN11_BYPASS_NRO)",
    },
    "ventoy_tree_chk": {
        "fr": "Afficher le menu de démarrage en arborescence",
        "en": "Display boot menu as a directory tree",
    },
    "ventoy_filter_chk": {
        "fr": "Masquer les fichiers cachés (._*)",
        "en": "Hide hidden files (._*)",
    },
    "ventoy_timeout_label": {
        "fr": "Délai de démarrage automatique (sec) :",
        "en": "Auto-boot timeout (sec):",
    },
    "ventoy_queue_title": {
        "fr": "File Multi-Boot et réglages par système",
        "en": "Multi-Boot Queue & Per-System Settings",
    },
    "ventoy_queue_desc": {
        "fr": "Gérez les images, l'alias de menu et les profils de démarrage.",
        "en": "Manage images, menu aliases and boot profiles.",
    },
    "ventoy_btn_read": {
        "fr": "Lire la clé",
        "en": "Read USB drive",
    },
    "ventoy_btn_json": {
        "fr": "Aperçu JSON",
        "en": "JSON Preview",
    },
    "ventoy_btn_add": {
        "fr": "Ajouter un fichier",
        "en": "Add a file",
    },
    "ventoy_btn_add_adv": {
        "fr": "Ajouter des ISO",
        "en": "Add ISOs",
    },
    "ventoy_empty_title": {
        "fr": "Aucun système dans la file d’attente",
        "en": "No systems queued yet",
    },
    "ventoy_item_on_usb": {
        "fr": "Déjà sur la clé",
        "en": "On USB drive",
    },
    "ventoy_item_queued": {
        "fr": "À copier",
        "en": "To copy",
    },
    "ventoy_item_remove": {
        "fr": "Retirer",
        "en": "Remove",
    },
    "ventoy_item_alias": {
        "fr": "Nom au menu :",
        "en": "Menu alias:",
    },
    "ventoy_item_alias_ph": {
        "fr": "Nom personnalisé dans le menu de démarrage...",
        "en": "Custom name in boot menu...",
    },
    "ventoy_item_default": {
        "fr": "Démarrer par défaut sur ce système",
        "en": "Boot this system by default",
    },
    "ventoy_btn_run_simple": {
        "fr": "Préparer la clé",
        "en": "Prepare USB drive",
    },
    "ventoy_btn_run_adv": {
        "fr": "Exécuter Ventoy",
        "en": "Execute Ventoy",
    },

    # Toolbox
    "toolbox_hash_title": {
        "fr": "Vérifier l'intégrité d'un fichier (SHA-256 / SHA-1 / MD5)",
        "en": "Verify file integrity (SHA-256 / SHA-1 / MD5)",
    },
    "toolbox_hash_title_simple": {
        "fr": "Vérifier qu'un fichier téléchargé n'est pas abîmé",
        "en": "Check if a downloaded file is corrupted",
    },
    "toolbox_hash_title_adv": {
        "fr": "Vérificateur d'empreintes numériques (SHA-256 / SHA-1 / MD5)",
        "en": "Checksum Verifier (SHA-256 / SHA-1 / MD5)",
    },
    "toolbox_hash_desc": {
        "fr": "Calcule les empreintes d'un fichier .iso ou .img pour vérifier qu'il n'est pas corrompu.",
        "en": "Compute checksums of an .iso or .img file to verify it is not corrupted.",
    },
    "toolbox_hash_desc_simple": {
        "fr": "Optionnel : compare votre fichier ISO avec le code officiel fourni sur le site.",
        "en": "Optional: compare your ISO file with the official checksum from the download site.",
    },
    "toolbox_hash_desc_adv": {
        "fr": "Calcul en flux continu et comparaison en temps constant.",
        "en": "Streaming computation and constant-time checksum comparison.",
    },
    "toolbox_hash_btn_simple": {
        "fr": "Vérifier le fichier",
        "en": "Verify file",
    },
    "toolbox_hash_btn_adv": {
        "fr": "Calculer et vérifier",
        "en": "Compute & Verify",
    },
    "toolbox_hash_file_ph": {
        "fr": "Fichier à vérifier (.iso, .img)...",
        "en": "File to verify (.iso, .img)...",
    },
    "toolbox_hash_expected_ph": {
        "fr": "Code SHA-256 attendu (facultatif)...",
        "en": "Expected SHA-256 code (optional)...",
    },
    "toolbox_btn_browse": {
        "fr": "Parcourir...",
        "en": "Browse...",
    },
    "toolbox_btn_copy": {
        "fr": "Copier",
        "en": "Copy",
    },
    "toolbox_hash_choose": {
        "fr": "Choisir un fichier...",
        "en": "Choose file...",
    },
    "toolbox_hash_calc_btn": {
        "fr": "Calculer les empreintes",
        "en": "Compute checksums",
    },
    "toolbox_hash_expected": {
        "fr": "Empreinte attendue (facultatif) :",
        "en": "Expected checksum (optional):",
    },
    "toolbox_hash_match": {
        "fr": "Correspondance validée !",
        "en": "Checksum verified match!",
    },
    "toolbox_hash_mismatch": {
        "fr": "Empreinte différente !",
        "en": "Checksum mismatch!",
    },
    "toolbox_speed_title": {
        "fr": "Test de débit séquentiel",
        "en": "Sequential read benchmark",
    },
    "toolbox_speed_desc": {
        "fr": "Mesure la vitesse de lecture continue réelle de la clé USB (Mo/s).",
        "en": "Measure continuous read speed of the USB drive (MB/s).",
    },
    "toolbox_speed_btn": {
        "fr": "Lancer le test de vitesse",
        "en": "Run speed benchmark",
    },
    "toolbox_bench_title_simple": {
        "fr": "Vitesse de la clé USB",
        "en": "USB Drive Speed",
    },
    "toolbox_bench_desc_simple": {
        "fr": "Mesure la rapidité de lecture de votre clé sur ce port USB.",
        "en": "Measures read speed of your USB drive on this port.",
    },
    "toolbox_bench_btn_simple": {
        "fr": "Mesurer la vitesse",
        "en": "Measure speed",
    },
    "toolbox_bench_title_adv": {
        "fr": "Diagnostic de débit séquentiel (256 Mo)",
        "en": "Sequential Read Benchmark (256 MB)",
    },
    "toolbox_bench_desc_adv": {
        "fr": "Évalue la vitesse de lecture brute sur le contrôleur USB.",
        "en": "Evaluates raw read throughput on the USB controller.",
    },
    "toolbox_bench_btn_adv": {
        "fr": "Lancer le benchmark",
        "en": "Run benchmark",
    },
    "toolbox_speed_res": {
        "fr": "Vitesse de lecture moyenne : {speed}",
        "en": "Average read speed: {speed}",
    },
    "toolbox_badblocks_title": {
        "fr": "Contrôle de surface (badblocks)",
        "en": "Surface scan (badblocks)",
    },
    "toolbox_bb_title_simple": {
        "fr": "Vérifier l'état de la clé USB",
        "en": "Check USB Drive Health",
    },
    "toolbox_bb_desc_simple": {
        "fr": "Recherche les erreurs matérielles sans rien effacer.",
        "en": "Searches for hardware errors without erasing anything.",
    },
    "toolbox_bb_btn_simple": {
        "fr": "Tester la fiabilité",
        "en": "Test drive health",
    },
    "toolbox_bb_title_adv": {
        "fr": "Contrôle de surface (secteurs défectueux)",
        "en": "Surface Scan (bad blocks)",
    },
    "toolbox_bb_desc_adv": {
        "fr": "Analyse des blocs physiques et détection de fausses clés.",
        "en": "Physical block inspection and counterfeit drive detection.",
    },
    "toolbox_bb_btn_adv": {
        "fr": "Démarrer l'analyse",
        "en": "Start surface scan",
    },
    "toolbox_bb_destructive_chk": {
        "fr": "Test complet en écriture + lecture (efface tout pour tester la capacité réelle)",
        "en": "Full write + read test (wipes everything to test real hardware capacity)",
    },
    "toolbox_badblocks_desc": {
        "fr": "Recherche d'éventuels secteurs défectueux sur la clé USB.",
        "en": "Search for bad sectors on the USB storage drive.",
    },
    "toolbox_badblocks_ro": {
        "fr": "Mode lecture seule (sécurisé, ne modifie pas les données)",
        "en": "Read-only mode (safe, does not modify data)",
    },
    "toolbox_badblocks_rw": {
        "fr": "Mode écriture destructeur (-w) (ATTENTION: efface le disque)",
        "en": "Destructive write mode (-w) (WARNING: wipes disk)",
    },
    "toolbox_badblocks_btn": {
        "fr": "Démarrer l'analyse de surface",
        "en": "Start surface scan",
    },
    "toolbox_reset_title": {
        "fr": "Remise à zéro d'usine de la clé",
        "en": "Factory Reset & Wipe USB Drive",
    },
    "toolbox_reset_desc": {
        "fr": "Efface les partitions résiduelles (tables MBR/GPT) et reformate la clé proprement.",
        "en": "Wipes residual partitions (MBR/GPT tables) and creates a clean filesystem.",
    },
    "toolbox_wipe_title_simple": {
        "fr": "Réparer une clé USB (tout effacer)",
        "en": "Repair USB Drive (wipe everything)",
    },
    "toolbox_wipe_desc_simple": {
        "fr": "Si votre clé affiche une capacité réduite ou est illisible, ce nettoyage restaure toute sa taille normale.",
        "en": "If your drive shows reduced capacity or errors, this restores its full original size.",
    },
    "toolbox_wipe_btn_simple": {
        "fr": "Tout effacer et réparer",
        "en": "Wipe & Repair Drive",
    },
    "toolbox_wipe_title_adv": {
        "fr": "Remise à zéro d'usine (Clean & Partition)",
        "en": "Factory Reset (Clean & Partition)",
    },
    "toolbox_wipe_desc_adv": {
        "fr": "Supprime toutes les signatures et recrée une table propre.",
        "en": "Erases all partition signatures and creates a clean partition table.",
    },
    "toolbox_wipe_btn_adv": {
        "fr": "Effacer et restaurer d'usine",
        "en": "Factory Reset USB Drive",
    },
    "toolbox_wipe_lbl_table": {
        "fr": "Table :",
        "en": "Table:",
    },
    "toolbox_wipe_lbl_format": {
        "fr": "Format :",
        "en": "Format:",
    },
    "toolbox_wipe_lbl_name": {
        "fr": "Nom :",
        "en": "Label:",
    },
    "toolbox_reset_fs": {
        "fr": "Formater en :",
        "en": "Format as:",
    },
    "toolbox_reset_btn": {
        "fr": "Remettre la clé à zéro",
        "en": "Reset USB drive",
    },
    "toolbox_clone_title": {
        "fr": "Sauvegarde et restauration d'image disque",
        "en": "Disk Image Backup & Restore",
    },
    "toolbox_backup_title": {
        "fr": "Cloner la clé USB vers un fichier image (.img)",
        "en": "Clone USB drive to disk image (.img)",
    },
    "toolbox_backup_desc": {
        "fr": "Crée une copie brute secteur par secteur de la clé USB, avec option de compression gzip.",
        "en": "Creates a raw sector-by-sector copy of the USB drive, with optional gzip compression.",
    },
    "toolbox_backup_btn": {
        "fr": "Sauvegarder l'image (.img)...",
        "en": "Backup disk image (.img)...",
    },
    "toolbox_clone_desc": {
        "fr": "Sauvegardez l'intégralité de votre clé vers un fichier image, ou restaurez une image précédente.",
        "en": "Backup your entire USB drive to an image file, or restore a previous image.",
    },
    "toolbox_clone_backup_opt": {
        "fr": "Créer une image .img / .img.gz de la clé",
        "en": "Backup USB drive to .img / .img.gz",
    },
    "toolbox_clone_restore_opt": {
        "fr": "Restaurer une image .img vers la clé",
        "en": "Restore an .img image to USB drive",
    },
    "toolbox_clone_dest": {
        "fr": "Fichier image :",
        "en": "Image file:",
    },
    "toolbox_clone_btn_backup": {
        "fr": "Sauvegarder",
        "en": "Backup",
    },
    "toolbox_clone_btn_restore": {
        "fr": "Restaurer",
        "en": "Restore",
    },
    "toolbox_qemu_title": {
        "fr": "Tester la clé en machine virtuelle (QEMU)",
        "en": "Test boot without restarting (QEMU)",
    },
    "toolbox_qemu_desc": {
        "fr": "Ouvre une machine virtuelle en lecture seule (-snapshot) pour vérifier le menu de démarrage.",
        "en": "Launches a read-only virtual machine (-snapshot) to test the boot menu.",
    },
    "toolbox_qemu_mode": {
        "fr": "Mode de démarrage :",
        "en": "Boot mode:",
    },
    "toolbox_qemu_ovmf": {
        "fr": "UEFI (OVMF)",
        "en": "UEFI (OVMF)",
    },
    "toolbox_qemu_bios": {
        "fr": "BIOS hérité (Legacy)",
        "en": "Legacy BIOS",
    },
    "toolbox_qemu_btn": {
        "fr": "Lancer le test virtuel QEMU",
        "en": "Launch QEMU virtual test",
    },

    # Catalog
    "catalog_title": {
        "fr": "Télécharger des images officielles vérifiées",
        "en": "Download official verified OS images",
    },
    "catalog_desc": {
        "fr": "Images directes depuis les serveurs officiels des distributions.",
        "en": "Direct images from distribution official servers.",
    },
    "catalog_filter_all": {
        "fr": "Tous",
        "en": "All",
    },
    "catalog_filter_all_adv": {
        "fr": "Toutes",
        "en": "All",
    },
    "catalog_cat_all_simple": {
        "fr": "Tous",
        "en": "All",
    },
    "catalog_cat_current_simple": {
        "fr": "Systèmes courants",
        "en": "Standard Systems",
    },
    "catalog_cat_rescue_simple": {
        "fr": "Dépannage",
        "en": "Rescue & Repair",
    },
    "catalog_cat_security_simple": {
        "fr": "Sécurité",
        "en": "Security & Pentest",
    },
    "catalog_cat_all_adv": {
        "fr": "Toutes",
        "en": "All",
    },
    "catalog_cat_desktop_adv": {
        "fr": "Linux Desktop",
        "en": "Linux Desktop",
    },
    "catalog_cat_security_adv": {
        "fr": "Sécurité & Pentest",
        "en": "Security & Pentest",
    },
    "catalog_cat_rescue_adv": {
        "fr": "Secours & Disque",
        "en": "Rescue & Disk",
    },
    "catalog_folder_lbl": {
        "fr": "Dossier : {path}",
        "en": "Folder: {path}",
    },
    "catalog_folder_btn": {
        "fr": "Dossier...",
        "en": "Folder...",
    },
    "catalog_btn_use_simple": {
        "fr": "Mettre sur une clé",
        "en": "Flash to USB",
    },
    "catalog_btn_use_adv": {
        "fr": "Flash direct",
        "en": "Direct Flash",
    },
    "catalog_btn_ventoy_simple": {
        "fr": "+ Multi-systèmes",
        "en": "+ Multi-OS",
    },
    "catalog_btn_ventoy_adv": {
        "fr": "+ Ventoy",
        "en": "+ Ventoy",
    },
    "catalog_btn_dl_simple": {
        "fr": "Télécharger",
        "en": "Download",
    },
    "catalog_btn_dl_adv": {
        "fr": "Télécharger ISO",
        "en": "Download ISO",
    },
    "catalog_btn_checksum": {
        "fr": "Somme SHA-256",
        "en": "SHA-256 Hash",
    },
    "catalog_dest_folder": {
        "fr": "Dossier de téléchargement :",
        "en": "Download destination folder:",
    },
    "catalog_btn_browse": {
        "fr": "Parcourir...",
        "en": "Browse...",
    },
    "catalog_btn_download": {
        "fr": "Télécharger",
        "en": "Download",
    },
    "catalog_btn_use": {
        "fr": "Utiliser pour créer la clé",
        "en": "Use to flash USB",
    },
    "catalog_status_downloading": {
        "fr": "Téléchargement en cours : {pct}% ({speed})",
        "en": "Downloading: {pct}% ({speed})",
    },
    "catalog_status_done": {
        "fr": "Téléchargement terminé !",
        "en": "Download complete!",
    },
    "catalog_status_error": {
        "fr": "Erreur de téléchargement : {err}",
        "en": "Download error: {err}",
    },

    # Dialogs & Global chrome
    "menu_theme": {
        "fr": "Changer thème Clair / Sombre",
        "en": "Toggle Light / Dark Theme",
    },
    "menu_preflight": {
        "fr": "Outils système installés...",
        "en": "Installed System Tools...",
    },
    "menu_logs": {
        "fr": "Afficher / masquer le journal",
        "en": "Show / Hide Log Console",
    },
    "menu_about": {
        "fr": "À propos de BootForge",
        "en": "About BootForge",
    },
    "status_ready": {
        "fr": "Prêt",
        "en": "Ready",
    },
    "status_waiting": {
        "fr": "En attente d’instructions",
        "en": "Waiting for instructions",
    },
    "status_badge_ready": {
        "fr": "PRÊT",
        "en": "READY",
    },
    "status_badge_working": {
        "fr": "EN COURS",
        "en": "WORKING",
    },
    "status_badge_done": {
        "fr": "TERMINÉ",
        "en": "DONE",
    },
    "status_badge_error": {
        "fr": "ERREUR",
        "en": "ERROR",
    },
    "bar_journal_title": {
        "fr": "Journal des opérations",
        "en": "Operation Log",
    },
    "bar_journal_copy": {
        "fr": "Copier",
        "en": "Copy",
    },
    "bar_journal_clear": {
        "fr": "Effacer",
        "en": "Clear",
    },
    "bar_journal_btn": {
        "fr": "Journal ({count})",
        "en": "Logs ({count})",
    },
    "bar_btn_cancel": {
        "fr": "Annuler",
        "en": "Cancel",
    },

    "dialog_tweaks_grp_bypass": {
        "fr": "Contournements Windows 11 (24H2 / 25H2)",
        "en": "Windows 11 Bypasses (24H2 / 25H2)",
    },
    "dialog_tweaks_chk_enabled": {
        "fr": "Activer l'injection autounattend.xml sur la clé",
        "en": "Enable autounattend.xml injection on USB drive",
    },
    "dialog_tweaks_chk_hw": {
        "fr": "Ignorer TPM 2.0, Secure Boot, RAM et CPU (BypassTPMCheck)",
        "en": "Bypass TPM 2.0, Secure Boot, RAM & CPU requirements",
    },
    "dialog_tweaks_chk_nro": {
        "fr": "Autoriser l'installation sans compte Microsoft (BypassNRO)",
        "en": "Allow installation without Microsoft Account (BypassNRO)",
    },
    "dialog_tweaks_chk_bitlocker": {
        "fr": "Désactiver le chiffrement automatique BitLocker",
        "en": "Disable automatic BitLocker device encryption",
    },
    "dialog_tweaks_chk_telemetry": {
        "fr": "Désactiver les questions de télémétrie et suivi",
        "en": "Disable telemetry and diagnostic questions",
    },
    "dialog_tweaks_chk_bloat": {
        "fr": "Désactiver les applications suggérées et widgets promotionnels",
        "en": "Disable suggested apps and promotional widgets",
    },
    "dialog_tweaks_chk_key": {
        "fr": "Passer l'écran de saisie de clé produit (activation ultérieure)",
        "en": "Skip product key prompt (activate later)",
    },
    "dialog_tweaks_grp_acct": {
        "fr": "Compte local et langue",
        "en": "Local Account & Locale",
    },
    "dialog_tweaks_chk_local": {
        "fr": "Créer un compte administrateur local automatiquement",
        "en": "Automatically create local administrator account",
    },
    "dialog_tweaks_lbl_user": {
        "fr": "Nom d'utilisateur :",
        "en": "Username:",
    },
    "dialog_tweaks_lbl_pass": {
        "fr": "Mot de passe (optionnel) :",
        "en": "Password (optional):",
    },
    "dialog_tweaks_lbl_loc": {
        "fr": "Langue et clavier :",
        "en": "Language & Keyboard:",
    },
    "dialog_tweaks_lbl_xml_preview": {
        "fr": "Aperçu généré pour autounattend.xml :",
        "en": "Generated autounattend.xml preview:",
    },
    "dialog_tweaks_btn_copy_xml": {
        "fr": "Copier le code XML",
        "en": "Copy XML code",
    },
    "dialog_tweaks_btn_cancel": {
        "fr": "Annuler",
        "en": "Cancel",
    },
    "dialog_tweaks_btn_save": {
        "fr": "Enregistrer les options",
        "en": "Save Options",
    },

    "dialog_confirm_title_simple": {
        "fr": "Confirmer l'effacement",
        "en": "Confirm Erase",
    },
    "dialog_confirm_title_adv": {
        "fr": "Confirmation requise",
        "en": "Confirmation Required",
    },
    "dialog_confirm_intro_simple": {
        "fr": "Tout le contenu de cette clé USB va être effacé.\n{detail}",
        "en": "All content on this USB drive will be erased.\n{detail}",
    },
    "dialog_confirm_intro_adv": {
        "fr": "Toutes les partitions existantes sur ce disque vont être supprimées.\n{detail}",
        "en": "All existing partitions on this disk will be deleted.\n{detail}",
    },
    "dialog_confirm_action_lbl": {
        "fr": "Action : <b>{action}</b>",
        "en": "Action: <b>{action}</b>",
    },
    "dialog_confirm_target_lbl": {
        "fr": "Périphérique cible : <b>{dev}</b>",
        "en": "Target device: <b>{dev}</b>",
    },
    "dialog_confirm_prompt_msg": {
        "fr": "Pour confirmer l'opération, tapez <b>{word}</b> ci-dessous :",
        "en": "To confirm this operation, type <b>{word}</b> below:",
    },
    "dialog_confirm_btn_exec": {
        "fr": "Effacer et démarrer",
        "en": "Erase and start",
    },
    "dialog_confirm_btn_cancel": {
        "fr": "Annuler",
        "en": "Cancel",
    },

    "dialog_preflight_win_title": {
        "fr": "Outils système et composants",
        "en": "System Tools & Components",
    },
    "dialog_preflight_win_core": {
        "fr": "Outils Windows natifs indispensables",
        "en": "Core required native Windows tools",
    },
    "dialog_preflight_win_embedded": {
        "fr": "Composants BootForge embarqués",
        "en": "Embedded BootForge components",
    },
    "dialog_preflight_win_uefi": {
        "fr": "Chargeur UEFI:NTFS (démarrage Windows NTFS)",
        "en": "UEFI:NTFS bootloader (Windows NTFS boot)",
    },
    "dialog_preflight_win_opt": {
        "fr": "Outils facultatifs (recommandés)",
        "en": "Optional tools (recommended)",
    },
    "dialog_preflight_btn_refresh": {
        "fr": "Actualiser",
        "en": "Refresh",
    },
    "dialog_preflight_btn_close": {
        "fr": "Fermer",
        "en": "Close",
    },
    "dialog_preflight_status_ok": {
        "fr": "Présent",
        "en": "Installed",
    },
    "dialog_preflight_status_miss": {
        "fr": "Manquant",
        "en": "Missing",
    },
    "dialog_preflight_status_ready": {
        "fr": "Prêt",
        "en": "Ready",
    },
    "dialog_preflight_status_dl": {
        "fr": "Téléchargement auto",
        "en": "Auto-download",
    },
    "dialog_preflight_status_opt": {
        "fr": "Optionnel",
        "en": "Optional",
    },

    "dialog_about_edition_win": {
        "fr": "Version {ver} · Windows Edition (64 bits)",
        "en": "Version {ver} · Windows Edition (64-bit)",
    },
    "dialog_about_desc": {
        "fr": "Studio de création de clés USB bootables (Rufus direct) et multi-systèmes (Ventoy).\nConçu et développé par NiceMank.",
        "en": "Studio for bootable (Rufus direct) and multi-boot (Ventoy) USB drives.\nDesigned and developed by NiceMank.",
    },
    "dialog_about_link_repo": {
        "fr": "Dépôt GitHub",
        "en": "GitHub Repository",
    },
    "dialog_about_link_issues": {
        "fr": "Signaler un bug",
        "en": "Report an Issue",
    },
    "dialog_about_link_license": {
        "fr": "Licence GPL-3.0",
        "en": "GPL-3.0 License",
    },
    "dialog_about_btn_close": {
        "fr": "Fermer",
        "en": "Close",
    },

    "dialog_json_title": {
        "fr": "Aperçu /ventoy/ventoy.json",
        "en": "Preview /ventoy/ventoy.json",
    },
    "dialog_json_intro": {
        "fr": "Configuration générée automatiquement pour la clé Ventoy :",
        "en": "Automatically generated configuration for Ventoy drive:",
    },
    "dialog_json_btn_copy": {
        "fr": "Copier",
        "en": "Copy",
    },
    "dialog_json_btn_close": {
        "fr": "Fermer",
        "en": "Close",
    },

    # Dialogs
    "dialog_tweaks_title": {
        "fr": "Ajustements d'installation Windows 11",
        "en": "Windows 11 Setup Tweaks",
    },
    "dialog_tweaks_tab_opts": {
        "fr": "Options de personnalisation",
        "en": "Customization options",
    },
    "dialog_tweaks_tab_xml": {
        "fr": "Aperçu autounattend.xml",
        "en": "autounattend.xml Preview",
    },
    "dialog_tweaks_tpm": {
        "fr": "Contourner les exigences TPM 2.0, Secure Boot et 4 Go de RAM",
        "en": "Bypass TPM 2.0, Secure Boot & 4 GB RAM requirements",
    },
    "dialog_tweaks_account": {
        "fr": "Créer un compte local hors ligne (sans compte Microsoft)",
        "en": "Create a local offline account (bypass Microsoft Account)",
    },
    "dialog_tweaks_user": {
        "fr": "Nom d'utilisateur local :",
        "en": "Local username:",
    },
    "dialog_tweaks_pass": {
        "fr": "Mot de passe (optionnel) :",
        "en": "Password (optional):",
    },
    "dialog_tweaks_bitlocker": {
        "fr": "Désactiver le chiffrement automatique de lecteur BitLocker",
        "en": "Disable automatic BitLocker device encryption",
    },
    "dialog_tweaks_telemetry": {
        "fr": "Désactiver la télémétrie et le suivi de diagnostic",
        "en": "Disable diagnostic data collection & telemetry",
    },
    "dialog_tweaks_bloat": {
        "fr": "Désactiver les applications suggérées par défaut",
        "en": "Disable consumer bloatware & suggested apps",
    },
    "dialog_tweaks_drivers": {
        "fr": "Injecter des pilotes supplémentaires ($WinPEDriver$)",
        "en": "Inject additional drivers ($WinPEDriver$)",
    },
    "dialog_tweaks_driver_folder": {
        "fr": "Dossier de pilotes :",
        "en": "Driver folder:",
    },
    "dialog_tweaks_save": {
        "fr": "Enregistrer les réglages",
        "en": "Save settings",
    },
    "dialog_tweaks_cancel": {
        "fr": "Annuler",
        "en": "Cancel",
    },
    "dialog_confirm_title": {
        "fr": "Confirmation de destruction des données",
        "en": "Confirm Data Destruction",
    },
    "dialog_confirm_warn": {
        "fr": "Toutes les données présentes sur ce périphérique seront définitivement effacées !",
        "en": "All data on this storage device will be permanently erased!",
    },
    "dialog_confirm_prompt": {
        "fr": "Pour confirmer, tapez le mot « {word} » ci-dessous :",
        "en": "To confirm, type the word '{word}' below:",
    },
    "dialog_confirm_word": {
        "fr": "EFFACER",
        "en": "ERASE",
    },
    "dialog_confirm_btn": {
        "fr": "Effacer et continuer",
        "en": "Erase and continue",
    },
    "dialog_confirm_cancel": {
        "fr": "Annuler",
        "en": "Cancel",
    },
    "dialog_preflight_title": {
        "fr": "Outils système installés",
        "en": "Installed System Tools",
    },
    "dialog_preflight_core": {
        "fr": "Outils indispensables",
        "en": "Core required tools",
    },
    "dialog_preflight_opt": {
        "fr": "Outils optionnels",
        "en": "Optional tools",
    },
    "dialog_preflight_close": {
        "fr": "Fermer",
        "en": "Close",
    },
    "dialog_about_title": {
        "fr": "À propos de BootForge",
        "en": "About BootForge",
    },
    "dialog_about_sub": {
        "fr": "Studio de création de clés USB bootables et multi-boot",
        "en": "Bootable & multi-boot USB creation studio",
    },
    "dialog_about_author": {
        "fr": "Auteur",
        "en": "Author",
    },
    "dialog_about_license": {
        "fr": "Licence",
        "en": "License",
    },
    "dialog_about_version": {
        "fr": "Version",
        "en": "Version",
    },
    # Auto-updater
    "menu_updates": {
        "fr": "Mises à jour...",
        "en": "Check for Updates...",
    },
    "app_updates_tip": {
        "fr": "Vérifier les mises à jour sécurisées sur GitHub",
        "en": "Check for verified GitHub updates",
    },
    "update_title": {
        "fr": "Mises à jour de BootForge",
        "en": "BootForge Software Updates",
    },
    "update_current_ver": {
        "fr": "Version installée : v{ver}",
        "en": "Installed version: v{ver}",
    },
    "update_auto_chk": {
        "fr": "Vérifier automatiquement au démarrage",
        "en": "Check automatically at startup",
    },
    "update_btn_check": {
        "fr": "Vérifier maintenant",
        "en": "Check now",
    },
    "update_btn_install": {
        "fr": "Télécharger et installer",
        "en": "Download & Install",
    },
    "update_btn_skip": {
        "fr": "Ignorer cette version",
        "en": "Skip this version",
    },
    "update_btn_open_release": {
        "fr": "Voir sur GitHub",
        "en": "Open GitHub Release",
    },
    "update_btn_close": {
        "fr": "Fermer",
        "en": "Close",
    },
    "update_status_idle": {
        "fr": "Prêt à interroger GitHub Releases (vérification Ed25519 + SHA-256).",
        "en": "Ready to query GitHub Releases (Ed25519 + SHA-256 verification).",
    },
    "update_status_checking": {
        "fr": "Vérification en cours via HTTPS (Ed25519)...",
        "en": "Checking GitHub Releases over verified HTTPS...",
    },
    "update_status_up_to_date": {
        "fr": "BootForge est à jour (v{ver}).",
        "en": "BootForge is up to date (v{ver}).",
    },
    "update_status_available": {
        "fr": "Mise à jour vérifiée disponible : v{ver} ({asset})",
        "en": "Verified update available: v{ver} ({asset})",
    },
    "update_status_blocked": {
        "fr": "Installation automatique bloquée : {reason}",
        "en": "Automatic update blocked: {reason}",
    },
    "update_status_busy": {
        "fr": "Opération USB active : installation différée jusqu'à la fin du travail.",
        "en": "USB operation active: installation deferred until job finishes.",
    },
    "update_status_downloading": {
        "fr": "Téléchargement sécurisé et contrôle SHA-256...",
        "en": "Downloading and verifying SHA-256...",
    },
    "update_status_installed_deb": {
        "fr": "Paquet .deb installé. Redémarrez BootForge pour utiliser la nouvelle version.",
        "en": ".deb package installed. Restart BootForge to launch the new version.",
    },
    "update_status_extracted": {
        "fr": "Archive vérifiée extraite dans : {path}",
        "en": "Verified archive extracted to: {path}",
    },
    "update_status_win_launched": {
        "fr": "Installateur Windows vérifié lancé. Fermeture de BootForge...",
        "en": "Verified Windows installer launched. Closing BootForge...",
    },
    "update_badge_ready": {
        "fr": "MàJ v{ver}",
        "en": "Update v{ver}",
    },
    "status_badge_running": {
        "fr": "EN COURS",
        "en": "RUNNING",
    },
    "status_badge_sim": {
        "fr": "SIMULATION",
        "en": "DRY RUN",
    },
    "status_badge_cancelled": {
        "fr": "ANNULÉ",
        "en": "CANCELLED",
    },
    "status_badge_cancelling": {
        "fr": "ANNULATION…",
        "en": "CANCELLING…",
    },
    "ui_cancelling_requested": {
        "fr": "Annulation demandée — arrêt en cours…",
        "en": "Cancellation requested — stopping…",
    },
    "app_system_disk_tag": {
        "fr": "DISQUE SYSTÈME",
        "en": "SYSTEM DISK",
    },
    "app_usb_removable_tag": {
        "fr": "USB AMOVIBLE",
        "en": "REMOVABLE USB",
    },
    "app_hotplug_changed": {
        "fr": "Périphériques USB mis à jour.",
        "en": "USB devices updated.",
    },
    "app_job_busy": {
        "fr": "Une opération est déjà en cours.",
        "en": "An operation is already running.",
    },
    "app_missing_tools_toast": {
        "fr": "Certains outils Linux manquent : vérifiez le menu « Outils système ».",
        "en": "Some Linux tools are missing: check the System Tools menu.",
    },
    "close_guard_title": {
        "fr": "Opération USB en cours",
        "en": "USB operation in progress",
    },
    "close_guard_body": {
        "fr": "Fermer BootForge maintenant risque d’interrompre l’écriture et de corrompre la clé USB. Voulez-vous vraiment annuler et quitter ?",
        "en": "Closing BootForge now may interrupt the write and leave the USB drive unusable. Are you sure you want to cancel and quit?",
    },
    "close_guard_stay": {
        "fr": "Rester",
        "en": "Stay",
    },
    "close_guard_quit": {
        "fr": "Annuler et quitter",
        "en": "Cancel & Quit",
    },
    "close_untracked_uac_title": {
        "fr": "Processus élevé non suivi actif",
        "en": "Untracked elevated process active",
    },
    "close_untracked_uac_body": {
        "fr": "Le processus administrateur lancé via UAC n'a pas renvoyé de handle suivi : BootForge ne peut pas confirmer son arrêt et il peut encore écrire sur la clé USB. Un signal d'annulation coopératif sera envoyé, mais vérifiez le Gestionnaire des tâches avant de débrancher la clé. Forcer la fermeture de la fenêtre BootForge quand même ?",
        "en": "The elevated UAC worker returned no tracked process handle: BootForge cannot confirm it has stopped and it may still be writing to the USB drive. A cooperative cancel signal will be sent, but check Task Manager before unplugging the drive. Force-close the BootForge window anyway?",
    },
    "err_check_deps": {
        "fr": "Erreur vérification outils : {err}",
        "en": "Tools check error: {err}",
    },
    "err_engine_generic": {
        "fr": "Erreur moteur",
        "en": "Engine error",
    },
    "log_usb_speed_mbps": {
        "fr": "Vitesse de lecture USB : {mbps:.2f} Mo/s",
        "en": "USB read speed: {mbps:.2f} MB/s",
    },
    "log_dry_run_ok": {
        "fr": "Simulation validée : {mode} sur {device}",
        "en": "Simulation validated: {mode} on {device}",
    },
    "err_xml_gen": {
        "fr": "Erreur de génération : {err}",
        "en": "Generation error: {err}",
    },
    "driver_walk_err": {
        "fr": "Lecture dossier pilotes impossible ({path}) : {err}",
        "en": "Unable to read driver directory ({path}): {err}",
    },
    "driver_case_collision": {
        "fr": "Collision de casse détectée dans les pilotes (incompatible FAT/exFAT) : {a} vs {b}",
        "en": "Case collision detected in drivers (FAT/exFAT incompatible): {a} vs {b}",
    },
    "driver_skip_symlink_dir": {
        "fr": "Dossier lien symbolique ignoré (pilotes) : {path}",
        "en": "Skipped symlink directory (drivers): {path}",
    },
    "driver_skip_symlink": {
        "fr": "Lien symbolique ignoré (pilotes) : {path}",
        "en": "Skipped symlink (drivers): {path}",
    },
    "driver_skip_nonreg": {
        "fr": "Entrée non régulière ignorée (pilotes) : {path}",
        "en": "Skipped non-regular entry (drivers): {path}",
    },
    "driver_skip_summary": {
        "fr": "{count} élément(s) ignoré(s) pendant l'injection des pilotes.",
        "en": "{count} item(s) skipped during driver injection.",
    },
    "driver_copy_cancelled": {
        "fr": "Injection des pilotes annulée par l'utilisateur.",
        "en": "Driver injection cancelled by user.",
    },
    "copy_walk_err": {
        "fr": "Lecture dossier source impossible ({path}) : {err}",
        "en": "Unable to read source directory ({path}): {err}",
    },
    "copy_interrupted": {
        "fr": "Copie interrompue par l'utilisateur.",
        "en": "Copy interrupted by user.",
    },
    "direct_summary_wait_usb": {
        "fr": "Branchez une clé USB dans la barre supérieure pour continuer.",
        "en": "Plug in a USB drive in the top bar to continue.",
    },
    "direct_summary_wait_iso": {
        "fr": "Choisissez un fichier .iso ou .img à l’étape 1.",
        "en": "Select an .iso or .img file in step 1.",
    },
    "direct_summary_erase_note": {
        "fr": "Toutes les données présentes sur la clé sélectionnée seront effacées.",
        "en": "All existing data on the selected USB drive will be erased.",
    },
    "ventoy_drop_hint": {
        "fr": "Glissez plusieurs fichiers .iso ici ou cliquez sur Ajouter",
        "en": "Drop multiple .iso files here or click Add",
    },
    "ventoy_btn_run_update": {
        "fr": "Mettre à jour la clé",
        "en": "Update USB drive",
    },
    "ventoy_btn_run_apply": {
        "fr": "Appliquer les changements",
        "en": "Apply changes",
    },
    "ventoy_btn_run_exec": {
        "fr": "Exécuter Ventoy",
        "en": "Run Ventoy",
    },
    "catalog_search_ph": {
        "fr": "Rechercher un système (Ubuntu, Kali, secours…)",
        "en": "Search an OS (Ubuntu, Kali, rescue…)",
    },
    "catalog_downloaded_badge": {
        "fr": "Téléchargé",
        "en": "Downloaded",
    },
    "catalog_empty_search": {
        "fr": "Aucun système ne correspond à votre recherche.",
        "en": "No operating system matches your search.",
    },
    "catalog_open_folder": {
        "fr": "Ouvrir le dossier",
        "en": "Open folder",
    },
    "dialog_copy_btn": {
        "fr": "Copier",
        "en": "Copy",
    },
    "dialog_save_btn": {
        "fr": "Valider",
        "en": "Apply",
    },
    # Previously missing keys discovered via AST audit
    "app_locked_tip": {
        "fr": "Afficher les disques système / protégés (mode avancé uniquement)",
        "en": "Show system / protected drives (advanced mode only)",
    },
    "bar_refresh": {
        "fr": "Actualiser",
        "en": "Refresh",
    },
    "menu_lang": {
        "fr": "Langue (FR / EN)",
        "en": "Language (FR / EN)",
    },
    "direct_btn_analyze": {
        "fr": "Analyser",
        "en": "Analyze",
    },
    "direct_s_btn_flash": {
        "fr": "Créer la clé USB",
        "en": "Create USB drive",
    },
    "direct_s_drop_label": {
        "fr": "Glissez une image .iso ou .img ici\nou cliquez pour parcourir",
        "en": "Drop an .iso or .img image here\nor click to browse",
    },
    "direct_s_label_title": {
        "fr": "Nom de la clé",
        "en": "Drive label",
    },
    "direct_s_persist_desc": {
        "fr": "Conservez vos fichiers et réglages entre deux démarrages Live Linux.",
        "en": "Keep your files and settings across Live Linux reboots.",
    },
    "direct_s_persist_size": {
        "fr": "Espace de sauvegarde",
        "en": "Storage space",
    },
    "direct_s_persist_sub": {
        "fr": "Taille allouée à la persistance (0 = désactivée)",
        "en": "Space allocated for persistence (0 = disabled)",
    },
    "direct_s_persist_title": {
        "fr": "Mémoire persistante (Linux)",
        "en": "Persistent storage (Linux)",
    },
    "direct_s_win_title": {
        "fr": "Options Windows 11",
        "en": "Windows 11 options",
    },
    "direct_s_win_tweaks_row": {
        "fr": "Ignorer TPM 2.0, Secure Boot et compte Microsoft",
        "en": "Bypass TPM 2.0, Secure Boot & Microsoft account",
    },
    "direct_s_win_tweaks_sub": {
        "fr": "Injecte automatiquement un fichier autounattend.xml recommandé.",
        "en": "Automatically injects a recommended autounattend.xml file.",
    },
    "direct_a_btn_flash": {
        "fr": "Démarrer le flash",
        "en": "Start flashing",
    },
    "direct_a_drop_label": {
        "fr": "Déposez une image ISO / IMG\nou cliquez pour sélectionner un fichier",
        "en": "Drop an ISO / IMG image\nor click to select a file",
    },
    "direct_a_label_title": {
        "fr": "Nom de volume (label)",
        "en": "Volume label",
    },
    "direct_a_persist_desc": {
        "fr": "Partition casper-rw / persistence pour distributions Live Linux.",
        "en": "casper-rw / persistence partition for Live Linux distributions.",
    },
    "direct_a_persist_size": {
        "fr": "Taille persistance (Go)",
        "en": "Persistence size (GB)",
    },
    "direct_a_persist_sub": {
        "fr": "Disponible pour Ubuntu, Mint, Debian Live et Kali Linux.",
        "en": "Available for Ubuntu, Mint, Debian Live, and Kali Linux.",
    },
    "direct_a_persist_title": {
        "fr": "Persistance Linux (casper-rw)",
        "en": "Linux persistence (casper-rw)",
    },
    "direct_a_step1_desc": {
        "fr": "Sélectionnez et inspectez l’image source avant l’écriture.",
        "en": "Select and inspect the source image before writing.",
    },
    "direct_a_step1_title": {
        "fr": "1. Image source (.iso / .img)",
        "en": "1. Source image (.iso / .img)",
    },
    "direct_a_step2_desc": {
        "fr": "Configurez le moteur, le schéma de partition et le système de fichiers.",
        "en": "Configure the engine, partition scheme, and filesystem.",
    },
    "direct_a_step2_title": {
        "fr": "2. Paramètres d’écriture et de partition",
        "en": "2. Write & partition settings",
    },
    "direct_a_win_title": {
        "fr": "Personnalisation Windows (autounattend.xml)",
        "en": "Windows customization (autounattend.xml)",
    },
    "direct_a_win_tweaks_row": {
        "fr": "Options d’installation Windows 11",
        "en": "Windows 11 setup options",
    },
    "ventoy_btn_add_simple": {
        "fr": "Ajouter des ISO…",
        "en": "Add ISOs…",
    },
    "ventoy_btn_read_usb": {
        "fr": "Lire la clé",
        "en": "Scan drive",
    },
    "ventoy_s_act_apply_sub": {
        "fr": "Ajoute des ISO et applique les réglages sans formater la clé.",
        "en": "Adds ISOs and applies settings without erasing the drive.",
    },
    "ventoy_s_act_apply_title": {
        "fr": "Ajouter des systèmes (sans effacer)",
        "en": "Add systems (keep data)",
    },
    "ventoy_s_act_install_sub": {
        "fr": "Efface et prépare une nouvelle clé multi-boot Ventoy.",
        "en": "Erases and sets up a fresh Ventoy multi-boot drive.",
    },
    "ventoy_s_act_install_title": {
        "fr": "Préparer une nouvelle clé multi-boot",
        "en": "Create a fresh multi-boot drive",
    },
    "ventoy_s_step3_sub": {
        "fr": "Ajoutez un ou plusieurs fichiers .iso à copier sur la clé.",
        "en": "Add one or more .iso files to copy onto the drive.",
    },
    "ventoy_s_win_tweaks_row": {
        "fr": "Simplifier l’installation Windows 11",
        "en": "Simplify Windows 11 setup",
    },
    "ventoy_s_win_tweaks_sub": {
        "fr": "Contourne TPM 2.0, Secure Boot et le compte Microsoft obligatoire.",
        "en": "Bypasses TPM 2.0, Secure Boot, and mandatory Microsoft account.",
    },
    "ventoy_a_act_apply_sub": {
        "fr": "Copie les ISO et met à jour ventoy.json sans perte de données.",
        "en": "Copies ISOs and updates ventoy.json without data loss.",
    },
    "ventoy_a_act_apply_title": {
        "fr": "Appliquer / ajouter des ISO",
        "en": "Apply / add ISOs",
    },
    "ventoy_a_act_install_sub": {
        "fr": "Formate la cible et installe le chargeur Ventoy complet.",
        "en": "Formats the target and installs the full Ventoy bootloader.",
    },
    "ventoy_a_act_install_title": {
        "fr": "Installer Ventoy (efface le disque)",
        "en": "Install Ventoy (erases drive)",
    },
    "ventoy_a_act_update_sub": {
        "fr": "Met à niveau le chargeur Ventoy en préservant les ISO.",
        "en": "Upgrades the Ventoy bootloader while preserving ISOs.",
    },
    "ventoy_a_act_update_title": {
        "fr": "Mettre à jour Ventoy (sans effacer)",
        "en": "Update Ventoy (keep data)",
    },
    "ventoy_a_step1_desc": {
        "fr": "Choisissez l’opération à effectuer sur la clé cible.",
        "en": "Choose the operation to perform on the target drive.",
    },
    "ventoy_a_step1_title": {
        "fr": "1. Action Ventoy",
        "en": "1. Ventoy action",
    },
    "ventoy_a_step2_desc": {
        "fr": "Configurez le schéma, Secure Boot, le thème et l’injection XML.",
        "en": "Configure partition style, Secure Boot, theme, and XML injection.",
    },
    "ventoy_a_step2_title": {
        "fr": "2. Règles et configuration (ventoy.json)",
        "en": "2. Rules & configuration (ventoy.json)",
    },
    "ventoy_a_step3_sub": {
        "fr": "Glissez des images .iso ou sélectionnez celles à injecter.",
        "en": "Drop .iso images or pick files to inject.",
    },
    "ventoy_a_step3_title": {
        "fr": "3. File d’attente des images ISO",
        "en": "3. ISO image queue",
    },
    "ventoy_confirm_remove_title": {
        "fr": "Confirmer la suppression d’images ISO",
        "en": "Confirm ISO file removal",
    },
    "ventoy_confirm_remove_body": {
        "fr": "Les fichiers suivants seront définitivement supprimés de {dev} :\n\n{files}",
        "en": "The following files will be permanently deleted from {dev}:\n\n{files}",
    },
    "ventoy_confirm_remove_btn": {
        "fr": "Supprimer et appliquer",
        "en": "Remove and apply",
    },
    "device_swapped_error": {
        "fr": "Opération annulée : la clé USB sélectionnée a changé depuis la confirmation.",
        "en": "Operation aborted: the selected USB drive changed after confirmation.",
    },
    "dialog_empty_serial_title": {
        "fr": "Numéro de série absent — échange indétectable",
        "en": "Missing serial number — undetectable swap",
    },
    "dialog_empty_serial_warn": {
        "fr": "Attention : cette clé USB n'expose aucun numéro de série matériel. Un échange avec une clé identique sur le même port sera indétectable avant écriture. Vérifiez physiquement la clé.",
        "en": "Warning: this USB drive exposes no hardware serial number. Swapping for an identical drive on the same port will be undetectable before writing. Physically verify the drive.",
    },
    "dialog_empty_serial_ack": {
        "fr": "Je confirme qu'il s'agit de la bonne clé et j'accepte le risque d'échange indétectable",
        "en": "I confirm this is the intended drive and accept the undetectable swap risk",
    },
    "dialog_empty_serial_btn": {
        "fr": "Confirmer et continuer",
        "en": "Confirm and continue",
    },
    "status_badge_done_warn": {
        "fr": "TERMINÉ (AVEC AVERTISSEMENTS)",
        "en": "DONE (WITH WARNINGS)",
    },
    "status_done_with_warnings_toast": {
        "fr": "Opération terminée avec {count} élément(s) ignoré(s) — consultez le journal.",
        "en": "Operation completed with {count} skipped item(s) — check the log.",
    },
    "status_copy_warning_log": {
        "fr": "Avertissement copie : {count} élément(s) ignoré(s) ({items})",
        "en": "Copy warning: {count} item(s) skipped ({items})",
    },
    "status_sim_done_toast": {
        "fr": "Simulation validée sans écriture.",
        "en": "Simulation validated with no writes.",
    },
    "status_op_done_toast": {
        "fr": "Opération terminée avec succès !",
        "en": "Operation completed successfully!",
    },
    "status_op_failed_simple": {
        "fr": "L’opération a été annulée ou a échoué.",
        "en": "The operation was cancelled or failed.",
    },
    "status_op_failed_adv": {
        "fr": "Opération arrêtée ou en erreur (code {code}).",
        "en": "Operation stopped or failed (code {code}).",
    },
    "status_op_failed_win": {
        "fr": "Échec de l'opération : {err}",
        "en": "Operation failed: {err}",
    },
    "status_verifying_plan": {
        "fr": "Vérification du plan...",
        "en": "Verifying plan...",
    },
    "status_auth_required": {
        "fr": "Autorisation requise pour écrire sur la clé...",
        "en": "Authorization required to write to the drive...",
    },
    "status_running_action": {
        "fr": "Exécution ({action})...",
        "en": "Running ({action})...",
    },
    "log_disk_read_error": {
        "fr": "Erreur lecture disques : {err}",
        "en": "Disk inventory error: {err}",
    },
    "log_benchmark_speed": {
        "fr": "Débit de lecture mesuré : {speed} Mo/s",
        "en": "Measured read speed: {speed} MB/s",
    },
    "app_device_multiboot_tag": {
        "fr": " (Multi-systèmes)",
        "en": " (Multi-boot)",
    },
    "app_device_locked_tag": {
        "fr": " [SYSTÈME VERROUILLÉ]",
        "en": " [SYSTEM LOCKED]",
    },
    "app_device_usb_fallback": {
        "fr": "Clé USB",
        "en": "USB Drive",
    },
    "app_device_disk_fallback": {
        "fr": "Disque",
        "en": "Disk",
    },
    "device_removed_notice": {
        "fr": "La clé USB sélectionnée a été débranchée. Choisissez un périphérique.",
        "en": "The selected USB drive was disconnected. Please choose a device.",
    },
    "app_select_device_placeholder": {
        "fr": "— Sélectionnez une clé USB —",
        "en": "— Select a USB drive —",
    },
    "catalog_present_unverified_badge": {
        "fr": "Présent (non vérifié)",
        "en": "Present (unverified)",
    },
    "catalog_dl_done_toast": {
        "fr": "Téléchargement terminé : {name}",
        "en": "Download complete: {name}",
    },
    "catalog_dl_err_toast": {
        "fr": "Échec du téléchargement : {err}",
        "en": "Download failed: {err}",
    },
    # P2-8: Full extraction of hardcoded visible UI strings (FR + EN parity)
    "ui_001": {"fr": "+ Ajouter un fichier", "en": "+ Add a file"},
    "ui_002": {"fr": "0 = utiliser toute la capacité de la clé", "en": "0 = use full drive capacity"},
    "ui_003": {"fr": "1. Choisir le système à mettre sur la clé", "en": "1. Choose the operating system to install"},
    "ui_004": {"fr": "2. Réglages de la clé", "en": "2. Drive settings"},
    "ui_005": {"fr": "6 options actives (autounattend.xml)", "en": "6 active options (autounattend.xml)"},
    "ui_006": {"fr": "Active l’installation hors ligne avec un compte local", "en": "Enables offline setup with a local account"},
    "ui_007": {"fr": "Activer le fichier autounattend.xml", "en": "Enable autounattend.xml"},
    "ui_008": {"fr": "Actualise le chargeur VTOYEFI sans toucher aux images ISO déjà copiées", "en": "Updates the VTOYEFI bootloader without touching existing ISOs"},
    "ui_009": {"fr": "Afficher le menu en arborescence", "en": "Show menu in tree view"},
    "ui_010": {"fr": "Ajouter", "en": "Add"},
    "ui_011": {"fr": "Ajouter des fichiers .iso ou .img", "en": "Add .iso or .img files"},
    "ui_012": {"fr": "Ajouter ou retirer des systèmes sans tout effacer (synchroniser)", "en": "Add or remove systems without erasing (sync)"},
    "ui_013": {"fr": "Ajoutez au moins une image ISO à copier.", "en": "Add at least one ISO image to copy."},
    "ui_014": {"fr": "Amorce UEFI / BIOS détectée automatiquement", "en": "UEFI / BIOS boot detected automatically"},
    "ui_015": {"fr": "Analyse du fichier en cours...", "en": "Analyzing file..."},
    "ui_016": {"fr": "Aperçu virtuel QEMU lancé en lecture seule.", "en": "QEMU read-only virtual preview launched."},
    "ui_017": {"fr": "Astuce : débranchez vos autres disques externes pendant l'installation Windows.", "en": "Tip: unplug other external drives during Windows setup."},
    "ui_018": {"fr": "Attention : ce fichier ne correspond pas au code attendu.", "en": "Warning: this file does not match the expected checksum."},
    "ui_019": {"fr": "Attention : empreinte différente !", "en": "Warning: checksum mismatch!"},
    "ui_020": {"fr": "Attention : le fichier ne correspond pas au code fourni !", "en": "Warning: file does not match the provided checksum!"},
    "ui_021": {"fr": "Aucun calcul lancé", "en": "No calculation started"},
    "ui_022": {"fr": "Aucun dossier sélectionné", "en": "No folder selected"},
    "ui_023": {"fr": "Aucun fichier choisi pour l'instant", "en": "No file selected yet"},
    "ui_024": {"fr": "Aucun fichier choisi pour l’instant", "en": "No file selected yet"},
    "ui_025": {"fr": "Aucune connexion Internet requise à la fin de l’installation", "en": "No internet connection required at the end of setup"},
    "ui_026": {"fr": "Autoriser l’installation sans compte Microsoft", "en": "Allow setup without a Microsoft account"},
    "ui_027": {"fr": "Autoriser un compte local Windows 11", "en": "Allow Windows 11 local account"},
    "ui_028": {"fr": "CALCULÉ", "en": "COMPUTED"},
    "ui_029": {"fr": "Calcul terminé.", "en": "Calculation complete."},
    "ui_030": {"fr": "Chemin complet du fichier", "en": "Full file path"},
    "ui_031": {"fr": "Chemin complet du fichier ISO...", "en": "Full ISO file path..."},
    "ui_032": {"fr": "Choisir le dossier de pilotes ($WinPEDriver$)", "en": "Choose drivers folder ($WinPEDriver$)"},
    "ui_033": {"fr": "Choisir un fichier système (.iso ou .img)", "en": "Choose a system image (.iso or .img)"},
    "ui_034": {"fr": "Choisir un fichier à vérifier", "en": "Choose a file to verify"},
    "ui_035": {"fr": "Choisir...", "en": "Browse..."},
    "ui_036": {"fr": "Configuration copiée.", "en": "Configuration copied."},
    "ui_037": {"fr": "Conseil lors de l’installation", "en": "Installation tip"},
    "ui_038": {"fr": "Conserver vos données personnelles (Linux Live)", "en": "Keep personal data (Linux Live persistence)"},
    "ui_039": {"fr": "Contenu qui sera écrit dans autounattend.xml :", "en": "Content to be written to autounattend.xml:"},
    "ui_040": {"fr": "Contournement TPM, compte local, BitLocker, télémétrie", "en": "TPM bypass, local account, BitLocker, telemetry"},
    "ui_041": {"fr": "Créer la clé démarrable", "en": "Create bootable USB"},
    "ui_042": {"fr": "Créer un compte administrateur local", "en": "Create a local administrator account"},
    "ui_043": {"fr": "DIFFÉRENT", "en": "MISMATCH"},
    "ui_044": {"fr": "Disque système protégé : écriture bloquée.", "en": "Protected system disk: writing blocked."},
    "ui_045": {"fr": "Dossier de pilotes (.inf)", "en": "Drivers folder (.inf)"},
    "ui_046": {"fr": "Débranchez si possible les autres disques pendant l’installation Windows.", "en": "Unplug other external drives if possible during Windows setup."},
    "ui_047": {"fr": "Délai de démarrage automatique (s)", "en": "Automatic boot timeout (s)"},
    "ui_048": {"fr": "Désactive la vérification TPM 2.0, Secure Boot et évite le compte Microsoft obligatoire", "en": "Bypasses TPM 2.0, Secure Boot checks, and mandatory Microsoft account"},
    "ui_049": {"fr": "Désactiver le chiffrement BitLocker automatique", "en": "Disable automatic BitLocker encryption"},
    "ui_050": {"fr": "Désactiver les applications suggérées et Copilot", "en": "Disable suggested apps and Copilot"},
    "ui_051": {"fr": "Désactiver les questions de confidentialité", "en": "Disable privacy questions"},
    "ui_052": {"fr": "Désactivez pour copier l’image Windows d’origine sans modification", "en": "Disable to copy the original Windows image unmodified"},
    "ui_053": {"fr": "Désactivé", "en": "Disabled"},
    "ui_054": {"fr": "Empreinte copiée dans le presse-papiers.", "en": "Checksum copied to clipboard."},
    "ui_055": {"fr": "Empêche l’installation automatique d’applications promotionnelles", "en": "Prevents automatic installation of promotional apps"},
    "ui_056": {"fr": "En attente", "en": "Waiting"},
    "ui_057": {"fr": "Erreur", "en": "Error"},
    "ui_058": {"fr": "Espace de sauvegarde persistant (Go) :", "en": "Persistent storage space (GB):"},
    "ui_059": {"fr": "Espace non alloué en fin de clé (Mio)", "en": "Unallocated space at end of drive (MiB)"},
    "ui_060": {"fr": "Espace pour garder vos fichiers (Go)", "en": "Space to keep your files (GB)"},
    "ui_061": {"fr": "Faciliter l’installation Windows", "en": "Simplify Windows setup"},
    "ui_062": {"fr": "Faciliter l’installation de Windows 11", "en": "Simplify Windows 11 setup"},
    "ui_063": {"fr": "Fichier image introuvable.", "en": "Image file not found."},
    "ui_064": {"fr": "Fichier intact et conforme.", "en": "File is intact and valid."},
    "ui_065": {"fr": "Fichier introuvable.", "en": "File not found."},
    "ui_066": {"fr": "Fichier sélectionné", "en": "Selected file"},
    "ui_067": {"fr": "Fichier vérifié : conforme au code officiel !", "en": "File verified: matches official checksum!"},
    "ui_068": {"fr": "Fichier vérifié et conforme.", "en": "File verified and valid."},
    "ui_069": {"fr": "Fichier à vérifier", "en": "File to verify"},
    "ui_070": {"fr": "Formatage rapide", "en": "Quick format"},
    "ui_071": {"fr": "Glissez un fichier .iso ou .img ici, ou cliquez sur Choisir", "en": "Drop an .iso or .img file here, or click Browse"},
    "ui_072": {"fr": "Ignorer TPM 2.0, Secure Boot et RAM", "en": "Bypass TPM 2.0, Secure Boot, and RAM"},
    "ui_073": {"fr": "Ignorer TPM 2.0, Secure Boot, RAM et CPU", "en": "Bypass TPM 2.0, Secure Boot, RAM, and CPU"},
    "ui_074": {"fr": "Installation complète de Ventoy Multi-Boot", "en": "Full Ventoy Multi-Boot installation"},
    "ui_075": {"fr": "Installer Windows 11 sans blocage", "en": "Install Windows 11 without restrictions"},
    "ui_076": {"fr": "Installer Windows 11 sans blocage matériel (TPM, Secure Boot, compte en ligne)", "en": "Install Windows 11 without hardware/account restrictions (TPM, Secure Boot, online account)"},
    "ui_077": {"fr": "Journal copié.", "en": "Log copied."},
    "ui_078": {"fr": "La licence pourra être activée après l’installation", "en": "License can be activated after installation"},
    "ui_079": {"fr": "Le mode écriture + lecture efface tous les secteurs pour tester la capacité réelle.", "en": "Write + read mode erases all sectors to test true capacity."},
    "ui_080": {"fr": "Le mode écriture + lecture efface toutes les données pour tester la mémoire flash réelle.", "en": "Write + read mode erases all data to test real flash memory."},
    "ui_081": {"fr": "Les options techniques sont choisies automatiquement selon votre fichier.", "en": "Technical options are picked automatically based on your file."},
    "ui_082": {"fr": "Mesure le débit de lecture réel de votre clé sur ce port USB (échantillon 256 Mo).", "en": "Measures real read speed of your drive on this USB port (256 MB sample)."},
    "ui_083": {"fr": "Mettre à jour Ventoy uniquement", "en": "Update Ventoy only"},
    "ui_084": {"fr": "Mode d'écriture :", "en": "Write mode:"},
    "ui_085": {"fr": "Méthode d’amorçage détectée", "en": "Detected boot method"},
    "ui_086": {"fr": "Nom de la clé :", "en": "Drive label:"},
    "ui_087": {"fr": "Nom du volume", "en": "Volume label"},
    "ui_088": {"fr": "Nom du volume (exFAT)", "en": "Volume label (exFAT)"},
    "ui_089": {"fr": "Nom d’utilisateur", "en": "Username"},
    "ui_090": {"fr": "Options Windows (XML)", "en": "Windows options (XML)"},
    "ui_091": {"fr": "Options Windows (autounattend.xml) mises à jour.", "en": "Windows options (autounattend.xml) updated."},
    "ui_092": {"fr": "Opération en cours, veuillez patienter...", "en": "Operation in progress, please wait..."},
    "ui_093": {"fr": "Opération terminée avec succès !", "en": "Operation completed successfully!"},
    "ui_094": {"fr": "Ouvre un aperçu virtuel en lecture seule (-snapshot) avec OVMF", "en": "Opens a read-only virtual preview (-snapshot) with OVMF"},
    "ui_095": {"fr": "Paramètres Windows (autounattend.xml) enregistrés.", "en": "Windows settings (autounattend.xml) saved."},
    "ui_096": {"fr": "Paramètres Windows 11 (autounattend.xml)", "en": "Windows 11 settings (autounattend.xml)"},
    "ui_097": {"fr": "Partitions prévues sur la clé USB", "en": "Planned USB partition layout"},
    "ui_098": {"fr": "Passe les écrans de suivi et le CLUF au démarrage", "en": "Skips telemetry prompts and EULA during setup"},
    "ui_099": {"fr": "Passer la saisie de clé de produit", "en": "Skip product key entry"},
    "ui_100": {"fr": "Permet de détecter les fausses capacités sur clés USB suspectes", "en": "Detects fake capacities on suspicious USB drives"},
    "ui_101": {"fr": "Permet d’installer Windows 11 sur des PC non compatibles", "en": "Allows installing Windows 11 on unsupported PCs"},
    "ui_102": {"fr": "Personnaliser XML...", "en": "Customize XML..."},
    "ui_103": {"fr": "Pilotes Windows supplémentaires ($WinPEDriver$)", "en": "Extra Windows drivers ($WinPEDriver$)"},
    "ui_104": {"fr": "Préparation de l'opération...", "en": "Preparing operation..."},
    "ui_105": {"fr": "QEMU n'est pas installé (installez-le via winget install SoftwareFreedomConservancy.QEMU).", "en": "QEMU is not installed (install via winget install SoftwareFreedomConservancy.QEMU)."},
    "ui_106": {"fr": "Recherche d'éventuels secteurs défectueux ou fausses capacités matérielles.", "en": "Scans for bad sectors or fake hardware capacities."},
    "ui_107": {"fr": "Recommandé pour démarrer sur les ordinateurs UEFI récents", "en": "Recommended to boot on modern UEFI computers"},
    "ui_108": {"fr": "Recommandé pour préparer la clé rapidement", "en": "Recommended to prepare the drive quickly"},
    "ui_109": {"fr": "Remettre à neuf", "en": "Reset to factory"},
    "ui_110": {"fr": "Résultat", "en": "Result"},
    "ui_111": {"fr": "Schéma de partitionnement cible", "en": "Target partition scheme"},
    "ui_112": {"fr": "Si votre clé affiche une capacité réduite ou est illisible, ce nettoyage restaure toute sa taille d'origine.", "en": "If your drive shows reduced capacity or is unreadable, this reset restores its full original size."},
    "ui_113": {"fr": "Système détecté", "en": "Detected system"},
    "ui_114": {"fr": "Sélectionnez le fichier .iso ou .img que vous avez téléchargé.", "en": "Select the .iso or .img file you downloaded."},
    "ui_115": {"fr": "Sélectionnez un fichier .iso ou .img à l'étape 1.", "en": "Select an .iso or .img file in step 1."},
    "ui_116": {"fr": "Table de partitions :", "en": "Partition table:"},
    "ui_117": {"fr": "Test complet en écriture + lecture (-w, efface la clé)", "en": "Full write + read test (-w, erases drive)"},
    "ui_118": {"fr": "Test de surface destructif", "en": "Destructive surface test"},
    "ui_119": {"fr": "Test destructif badblocks (-w)", "en": "Destructive badblocks test (-w)"},
    "ui_120": {"fr": "Tester le démarrage sans redémarrer (QEMU)", "en": "Test boot without rebooting (QEMU)"},
    "ui_121": {"fr": "Toutes les données présentes sur la clé seront définitivement effacées pour créer les partitions Ventoy.", "en": "All data on the drive will be permanently erased to create the Ventoy partitions."},
    "ui_122": {"fr": "UEFI:NTFS, découpe FAT32 ou mode DD sélectionné automatiquement.", "en": "UEFI:NTFS, FAT32 split, or DD mode selected automatically."},
    "ui_123": {"fr": "Vérifier", "en": "Verify"},
    "ui_124": {"fr": "Vérifier la clé", "en": "Check drive"},
    "ui_125": {"fr": "Évite le chiffrement du disque dès le premier démarrage", "en": "Prevents disk encryption on first boot"},
    "ui_126": {"fr": "Évite les blocages matériels (TPM / Secure Boot) et l’obligation de compte Microsoft", "en": "Bypasses hardware checks (TPM / Secure Boot) and mandatory Microsoft account"},
    "ui_127": {"fr": "Évite les blocages matériels et le compte Microsoft obligatoire", "en": "Bypasses hardware checks and mandatory Microsoft account"},
}


def t(key: str, lang: Optional[str] = None, **kwargs: Any) -> str:
    """Translate a key with optional string interpolation."""
    target_lang = lang or _current_language
    entry = STRINGS.get(key)
    if not entry:
        return key

    val = entry.get(target_lang) or entry.get(DEFAULT_LANGUAGE) or entry.get("en") or key
    if kwargs:
        try:
            return val.format(**kwargs)
        except Exception:
            return val
    return val


def format_bytes_i18n(num_bytes: int | float, lang: Optional[str] = None) -> str:
    """Format bytes nicely with localized unit suffix."""
    target_lang = lang or _current_language
    n = max(float(num_bytes or 0), 0.0)
    units = ["o", "Ko", "Mo", "Go", "To"] if target_lang == "fr" else ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while n >= 1024.0 and idx < len(units) - 1:
        n /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(n)} {units[idx]}"
    return f"{n:.2f} {units[idx]}"


def format_speed_i18n(bytes_per_sec: Optional[float], lang: Optional[str] = None) -> str:
    """Format speed with localized unit suffix."""
    if bytes_per_sec is None or bytes_per_sec <= 0:
        return ""
    target_lang = lang or _current_language
    unit = "Mo/s" if target_lang == "fr" else "MB/s"
    return f"{bytes_per_sec / (1024.0 * 1024.0):.1f} {unit}"


# Initialize language on import
init_language()
