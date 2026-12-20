#!/usr/bin/env python3
"""Howdy GUI Mint.

The privileged PAM/certainty patchers are generated as self-contained Python
programs and are also exercised by the mock tests.  All potentially slow
commands and camera reads run outside the GUI thread.
"""

import getpass
import glob
import json
import math
import os
import pwd
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time

try:
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QDoubleSpinBox,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QScrollArea,
        QVBoxLayout,
        QWidget,
    )
    from PyQt6.QtCore import QLibraryInfo, Qt, QThread, pyqtSignal
    from PyQt6.QtGui import QImage, QPixmap

    HAVE_QT = True
except ImportError:  # Allows the pure helpers/tests to run without PyQt6.
    HAVE_QT = False

    class _Dummy:
        def __init__(self, *args, **kwargs):
            pass

    QWidget = QDialog = QThread = QLibraryInfo = _Dummy
    QApplication = QCheckBox = QComboBox = QDoubleSpinBox = QGroupBox = _Dummy
    QHBoxLayout = QLabel = QLineEdit = QListWidget = QListWidgetItem = QMainWindow = _Dummy
    QMessageBox = QPushButton = QScrollArea = QVBoxLayout = QImage = QPixmap = _Dummy

    class Qt:  # Only referenced from GUI methods.
        pass

    def pyqtSignal(*args, **kwargs):
        return object()


try:
    import cv2
except ImportError:
    cv2 = None


# Candidate PAM services for each scoped target.  Linux Mint 27 uses
# /etc/pam.d/cinnamon for the Cinnamon lock screen; older/other Cinnamon
# installations may provide /etc/pam.d/cinnamon-screensaver instead.  Only
# the first existing lock candidate is used, so the two are alternatives,
# never a pair that both have to exist.
PAM_TARGET_CANDIDATES = {
    "login": ("Login / Bejelentkezés (LightDM)", ["/etc/pam.d/lightdm"]),
    "lock": (
        "Lock screen / Záróképernyő feloldása (Cinnamon)",
        ["/etc/pam.d/cinnamon", "/etc/pam.d/cinnamon-screensaver"],
    ),
    "sudo": ("Terminal admin / Terminál rendszergazda (sudo)", ["/etc/pam.d/sudo"]),
}


def resolve_pam_targets(exists=os.path.isfile):
    """Resolve candidate PAM services to one concrete file per target.

    If no candidate exists, the first candidate is retained as the named
    missing target so the UI and root patcher can report it precisely.
    """
    resolved = {}
    for key, (label, candidates) in PAM_TARGET_CANDIDATES.items():
        chosen = next((path for path in candidates if exists(path)), candidates[0])
        resolved[key] = (label, [chosen])
    return resolved


def pam_target_files(value):
    """Return the file list for one PAM target value.

    ``resolve_pam_targets()`` returns ``{key: (label, [path])}``; older
    callers/tests may pass ``{key: [path]}``.  Every consumer must go
    through this helper: iterating the resolved tuple directly yields the
    label string and then the *list* itself, which crashed Save with
    ``os.path.isfile([...])`` on Linux Mint 27.
    """
    if (
        isinstance(value, tuple)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], (list, tuple))
    ):
        return list(value[1])
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, str):
        return [value]
    return []


def pam_target_label(key, value):
    """Return the display label for one PAM target value."""
    if (
        isinstance(value, tuple)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], (list, tuple))
    ):
        return value[0]
    return key


def selected_missing_pam_targets(selected, targets, exists=os.path.isfile):
    """Return selected PAM target paths that do not exist.

    ``targets`` is the exact structure from ``resolve_pam_targets()``
    (``{key: (label, [path])}``); unselected missing targets are ignored.
    """
    missing = []
    for key, value in (targets or {}).items():
        if selected.get(key):
            missing.extend(
                path for path in pam_target_files(value) if not exists(path)
            )
    return missing


# Backwards-compatible name for helpers/tests; this is already resolved to
# one file per target on the current machine.
PAM_TARGETS = resolve_pam_targets()
PAM_MARKER = "# HOWDY-GUI-MINT"
PAM_BACKUP_SUFFIX = ".bak-howdy-gui-mint"
# Debian/Ubuntu Howdy packages commonly enable face authentication through
# pam-auth-update, which writes a Howdy line into common-auth.  That makes
# it active for every PAM service including common-auth (login, lock screen,
# sudo, polkit, ...), regardless of this app's scoped target checkboxes.
# Only Debian's canonical common PAM files are active global config.
# Never glob common-*: that also matches backups such as
# common-auth.bak-howdy-gui-mint (which intentionally still contains the
# removed global line), dpkg leftovers and temp files, causing a false
# "global Howdy still active" state after a successful migration.
PAM_GLOBAL_BASENAMES = (
    "common-auth",
    "common-account",
    "common-password",
    "common-session",
    "common-session-noninteractive",
)
PAM_GLOBAL_FILES = ["/etc/pam.d/" + name for name in PAM_GLOBAL_BASENAMES]
HOWDY_MODULE_CANDIDATES = [
    "/usr/lib/security/howdy/pam_howdy.so",
    "/lib/security/howdy/pam_howdy.so",
    "/usr/lib/x86_64-linux-gnu/security/howdy/pam_howdy.so",
]

# pkexec can legitimately wait while the user reads/types a password, but
# the wait must be visible, cancellable and bounded.  A face-list refresh is
# a small read, so it gets a much shorter bound than enrolment/PAM saving.
COMMAND_TIMEOUT = 180
PKEXEC_TIMEOUT = 120
FACE_REFRESH_TIMEOUT = 60
FACE_ENROLL_TIMEOUT = 180
FINGERPRINT_ENROLL_TIMEOUT = 180

# The GUI spin box and the root certainty patcher enforce exactly the same
# range.  Howdy accepts a wider range in its config file, but values far
# outside this band either make face matching trivially permissive or
# practically impossible, so this app never writes them.
CERTAINTY_MIN = 2.0
CERTAINTY_MAX = 6.0
CERTAINTY_DEFAULT = 4.2
HOWDY_CONFIG_PATH = "/etc/howdy/config.ini"
# Scoped PAM targets this app may ever write.  Enforced again in the root
# patcher so a GUI bug can never turn a save into a write to e.g.
# /etc/pam.d/login (TTY password login must stay untouched) or a backup.
PAM_TARGET_BASENAMES = ("lightdm", "cinnamon", "cinnamon-screensaver", "sudo")


# --- Qt platform selection -------------------------------------------------
# On a Wayland session Qt looks for the "wayland" platform plugin, shipped
# on Ubuntu 26.04 / Linux Mint 27 by the qt6-wayland package.  When it is
# missing Qt prints 'qt.qpa.plugin: Could not find the Qt platform plugin
# "wayland"' and falls back.  Prefer native Wayland when the plugin exists
# (leave QT_QPA_PLATFORM unset so Qt picks it); when it is missing but
# XWayland is available (DISPLAY set), select xcb explicitly so the same
# fallback happens silently.  An explicit user QT_QPA_PLATFORM / -platform
# and plain X11 sessions are never overridden.
QT_WAYLAND_PLUGIN_NAMES = ("libqwayland.so",)


def qt_platform_plugin_dirs(environ=None):
    """Candidate directories that may contain Qt platform plugins."""
    env = os.environ if environ is None else environ
    dirs = []
    for part in (env.get("QT_QPA_PLATFORM_PLUGIN_PATH") or "").split(os.pathsep):
        if part:
            dirs.append(part)
    for part in (env.get("QT_PLUGIN_PATH") or "").split(os.pathsep):
        if part:
            dirs.append(part)
            dirs.append(os.path.join(part, "platforms"))
    if HAVE_QT:
        try:
            plugins = QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)
            if plugins:
                dirs.append(os.path.join(plugins, "platforms"))
        except Exception:
            pass
    for pattern in (
        "/usr/lib/*/qt6/plugins/platforms",
        "/usr/lib/qt6/plugins/platforms",
        "/usr/lib64/qt6/plugins/platforms",
        "/usr/local/lib/*/qt6/plugins/platforms",
        "/usr/local/lib/qt6/plugins/platforms",
    ):
        dirs.extend(sorted(glob.glob(pattern)))
    seen = set()
    unique = []
    for directory in dirs:
        if directory not in seen:
            seen.add(directory)
            unique.append(directory)
    return unique


def qt_wayland_plugin_available(environ=None, plugin_dirs=None, exists=os.path.isfile):
    if plugin_dirs is None:
        plugin_dirs = qt_platform_plugin_dirs(environ)
    return any(
        exists(os.path.join(directory, name))
        for directory in plugin_dirs
        for name in QT_WAYLAND_PLUGIN_NAMES
    )


def choose_qt_platform(environ=None, argv=None, plugin_dirs=None, exists=os.path.isfile):
    """Return a QT_QPA_PLATFORM value to set, or None to leave Qt's default."""
    env = os.environ if environ is None else environ
    if (env.get("QT_QPA_PLATFORM") or "").strip():
        return None
    if argv and any(
        arg == "-platform" or arg.startswith("-platform=") for arg in argv
    ):
        return None
    is_wayland = (
        (env.get("XDG_SESSION_TYPE") or "").strip().lower() == "wayland"
        or bool(env.get("WAYLAND_DISPLAY"))
    )
    if not is_wayland:
        return None
    if qt_wayland_plugin_available(env, plugin_dirs=plugin_dirs, exists=exists):
        return None  # Native Wayland available; Qt selects it by default.
    if env.get("DISPLAY"):
        return "xcb"  # Silent XWayland fallback instead of the Qt warning.
    return None


def apply_qt_platform_fallback(environ=None, argv=None, plugin_dirs=None,
                               exists=os.path.isfile):
    env = os.environ if environ is None else environ
    chosen = choose_qt_platform(
        env, argv=argv, plugin_dirs=plugin_dirs, exists=exists
    )
    if chosen:
        env["QT_QPA_PLATFORM"] = chosen
    return chosen


def parse_howdy_config(text):
    """Return {'certainty': float|None, 'device_path': str|None}.

    Section-aware: ``certainty`` only counts under ``[core]`` and
    ``device_path`` only under ``[video]`` (Howdy's real layout).  A
    same-named key in another section, or a commented-out key, is ignored.
    """
    result = {"certainty": None, "device_path": None}
    section = None
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        header = re.match(r"\[\s*([^\]]+?)\s*\]", line)
        if header:
            section = header.group(1).strip().lower()
            continue
        match = re.match(r"([A-Za-z_][\w-]*)\s*=\s*(.*?)\s*$", line)
        if not match:
            continue
        key, value = match.group(1).lower(), match.group(2).strip()
        # Strip a trailing inline comment only when separated by space.
        value = re.split(r"\s+[;#]", value, maxsplit=1)[0].strip()
        if section == "core" and key == "certainty" and result["certainty"] is None:
            try:
                number = float(value)
            except ValueError:
                continue
            if math.isfinite(number):
                result["certainty"] = number
        elif section == "video" and key == "device_path" and not result["device_path"]:
            if value and value.lower() not in ("none", "default"):
                result["device_path"] = value
    return result


def read_howdy_config(config_path=HOWDY_CONFIG_PATH):
    try:
        with open(config_path, encoding="utf-8", errors="ignore") as fh:
            return parse_howdy_config(fh.read())
    except OSError:
        return {"certainty": None, "device_path": None}


def _is_ir_camera_name(name):
    # Word match, not substring: "Virtual Camera"/"DirectShow" contain
    # "ir" but are not infrared cameras.
    return bool(re.search(r"\bir\b|infrared", name or "", flags=re.IGNORECASE))


def _video_node_sort_key(path):
    match = re.search(r"video(\d+)", os.path.basename(os.path.dirname(path)))
    return (int(match.group(1)) if match else 1 << 30, path)


def detect_ir_camera(
    sysfs_dir="/sys/class/video4linux",
    by_id_dir="/dev/v4l/by-id",
    config_path=HOWDY_CONFIG_PATH,
    exists=os.path.exists,
):
    """Detect the IR camera device, preferring Howdy's configured path.

    Order: (1) ``device_path`` from Howdy's config when it exists — that
    is the device face authentication itself uses, and the sysfs name
    alone cannot distinguish the capture node from the metadata node of
    the same camera; (2) a ``/dev/v4l/by-id/*-video-index0`` link whose
    name says IR (index0 is the capture node, index1 is metadata);
    (3) the lowest-numbered sysfs video node with an IR name.
    """
    configured = read_howdy_config(config_path)["device_path"]
    if configured and exists(configured):
        return configured, "configured in Howdy / Howdyban beállítva"
    try:
        by_id_names = sorted(os.listdir(by_id_dir))
    except OSError:
        by_id_names = []
    for name in by_id_names:
        if _is_ir_camera_name(name) and name.endswith("-video-index0"):
            dev = os.path.realpath(os.path.join(by_id_dir, name))
            if exists(dev):
                return dev, name
    for path in sorted(
        glob.glob(os.path.join(sysfs_dir, "video*", "name")),
        key=_video_node_sort_key,
    ):
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                name = fh.read().strip()
        except OSError:
            continue
        if _is_ir_camera_name(name):
            return "/dev/" + os.path.basename(os.path.dirname(path)), name
    return None, None


def detect_tpm():
    return os.path.exists("/dev/tpmrm0") or os.path.exists("/dev/tpm0")


def current_username():
    """Return the desktop user's name without trusting a stale $USER."""
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except (KeyError, OSError):
        return getpass.getuser() or os.environ.get("USER", "")


def validate_username(user):
    """Return an error string, or None for a plausible local username."""
    if not user or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*\$?", str(user)):
        return (
            "Could not determine a valid current user. / "
            "Nem sikerült érvényes aktuális felhasználót meghatározni."
        )
    return None


def validate_face_label(name):
    """Return (cleaned_label, error).  Labels reach `howdy add` as one
    shell-quoted argument, but a leading dash would still be parsed by
    Howdy itself as an option, and control characters / our list marker
    would corrupt the refreshed-list parsing."""
    cleaned = " ".join(str(name or "").split()) or "Alap"
    if len(cleaned) > 64:
        return cleaned, (
            "Profile name is too long (max. 64 characters). / "
            "A profil neve túl hosszú (max. 64 karakter)."
        )
    if cleaned.startswith("-") or "---LIST---" in cleaned or any(
        ord(char) < 32 for char in cleaned
    ):
        return cleaned, (
            "Profile name must not start with '-' or contain control "
            "characters. / A profil neve nem kezdődhet '-' jellel és nem "
            "tartalmazhat vezérlőkaraktert."
        )
    return cleaned, None


def build_howdy_add_script(user, name):
    cleaned, error = validate_face_label(name)
    if error or validate_username(user):
        raise ValueError(error or validate_username(user))
    return (
        f"howdy -U {shlex.quote(user)} add -y {shlex.quote(cleaned)} "
        f"&& echo ---LIST--- && howdy -U {shlex.quote(user)} list"
    )


def build_howdy_remove_script(user, face_id):
    if validate_username(user) or not str(face_id).isdigit():
        raise ValueError("Invalid user or face id / Érvénytelen felhasználó vagy arcazonosító")
    return (
        f"howdy -U {shlex.quote(user)} remove -y {shlex.quote(str(face_id))} "
        f"&& echo ---LIST--- && howdy -U {shlex.quote(user)} list"
    )


def is_auth_cancelled(returncode, stderr=""):
    """True when pkexec authentication was dismissed/not authorised.

    pkexec exits 126 when the dialog is dismissed or authorisation
    fails; our own Cancel button produces 130.  These are user choices,
    not errors to show in a warning dialog.
    """
    if returncode in (126, 130):
        return True
    text = (stderr or "").lower()
    return "dismissed" in text or "not authorized" in text or "not authorised" in text


def truncate_message(message, limit=2000):
    text = str(message or "")
    if len(text) <= limit:
        return text
    return text[:limit] + "\n… (truncated / rövidítve)"


def parse_face_list(text):
    """Parse real Howdy ``list`` output variants.

    Returns a list of ``(id, display_text)`` tuples.  Supported forms
    include the normal table (``0 2026-12-20 13:27:53 Alap``), tabbed
    tables, CSV/plain output, ``0: Alap`` and ``ID: 0 ... Label: Alap``.
    Header/no-model lines are ignored.
    """
    faces = []
    seen = set()
    lines = (text or "").splitlines()
    # When Howdy prints its header, anything before it is a warning or
    # banner, never a profile (e.g. "2 cameras found" must not become
    # face id 2 that Delete would then try to remove).
    header_index = next(
        (
            index
            for index, raw in enumerate(lines)
            if raw.strip().lower().startswith("known face models")
        ),
        None,
    )
    if header_index is not None:
        lines = lines[header_index + 1:]
    for raw_line in lines:
        line = raw_line.strip().strip("\ufeff")
        if not line:
            continue
        lower = line.lower()
        if (
            lower.startswith("known face models")
            or lower.startswith("no face models")
            or lower.startswith("no models")
            or lower.startswith(("warning", "error", "failed"))
            or re.match(r"^(id|#)\s+(date|label)\b", lower)
        ):
            continue

        face_id = None
        label = ""
        date = ""

        labelled = re.match(
            r"^(?:[-*]\s*)?id\s*[:#]?\s*(\d+)\b"
            r"(?:.*?date\s*[:=]\s*([0-9]{4}[-/][0-9]{2}[-/][0-9]{2}"
            r"(?:[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?))?"
            r"(?:.*?label\s*[:=]\s*(.+))?$",
            line,
            flags=re.IGNORECASE,
        )
        table = re.match(
            r"^(?:[-*]\s*)?(\d+)\s+"
            r"([0-9]{4}[-/][0-9]{2}[-/][0-9]{2}"
            r"(?:[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?)"
            r"\s+(.+)$",
            line,
        )
        csv = re.match(
            r"^(\d+)\s*,\s*"
            r"([0-9]{4}[-/][0-9]{2}[-/][0-9]{2}"
            r"(?:[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?)?"
            r"\s*,\s*(.+)$",
            line,
        )
        simple = re.match(r"^(?:[-*]\s*)?(\d+)\s*[:.)-]\s*(.+)$", line)
        bare = re.match(r"^(?:[-*]\s*)?(\d+)\s+(.+)$", line)

        match = labelled or table or csv
        if match:
            face_id = match.group(1)
            date = (match.group(2) or "").strip()
            label = (match.group(3) or "").strip().strip(",")
        elif simple:
            face_id, label = simple.group(1), simple.group(2).strip()
        elif bare and not re.match(r"^[0-9]{4}[-/]", bare.group(2)):
            # Last-resort variant: "0 Alap".  The date guard avoids taking
            # a year-like fragment from an unrecognised header as a label.
            face_id, label = bare.group(1), bare.group(2).strip()

        if face_id is None or face_id in seen:
            continue
        seen.add(face_id)
        label = label or "Face profile / Arcprofil"
        display = f"{face_id} — {label}"
        if date:
            display += f" ({date})"
        faces.append((face_id, display))
    return faces


def pam_has_own_line(files):
    """Return True only for this program's active marked PAM lines.

    A commented-out marked line, or the marker in a comment on an
    unrelated module (e.g. pam_unix), is not an active own line and must
    neither tick the checkbox nor be removed by a save.
    """
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                if any(is_own_pam_line(line) for line in fh):
                    return True
        except OSError:
            pass
    return False


def pam_line_parts(line):
    """Parse an active PAM line, including bracketed control values.

    Returns (type, module, args) or None for comments/blank/invalid lines.
    Example: auth [success=2 default=ignore] /path/pam_howdy.so
    """
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    # Remove a trailing comment only when it is separated from arguments;
    # module paths themselves do not contain '#'.
    stripped = re.split(r"\s+#", stripped, maxsplit=1)[0]
    parts = stripped.split()
    if len(parts) < 3:
        return None
    pam_type = parts[0].lstrip("-")
    index = 1
    if parts[index].startswith("["):
        while index < len(parts) and not parts[index].endswith("]"):
            index += 1
        index += 1
    else:
        index += 1
    if index >= len(parts):
        return None
    return pam_type, parts[index], parts[index + 1:]


def pam_line_module(line):
    parsed = pam_line_parts(line)
    return parsed[1] if parsed else None


def pam_line_module_basename(line):
    module = pam_line_module(line)
    return os.path.basename(module) if module else None


def is_howdy_pam_line(line):
    parsed = pam_line_parts(line)
    if not parsed or parsed[0] != "auth":
        return False
    module = parsed[1]
    args = parsed[2]
    if os.path.basename(module) == "pam_howdy.so":
        return True
    # Older Howdy packages used pam_python.so with Howdy's pam.py.
    return (
        os.path.basename(module) == "pam_python.so"
        and any(arg.endswith("/howdy/pam.py") or arg == "howdy/pam.py" for arg in args)
    )


def is_own_pam_line(line):
    """True for an active auth line this program added (marker present)."""
    if PAM_MARKER not in line:
        return False
    parsed = pam_line_parts(line)
    if not parsed or parsed[0] != "auth":
        return False
    return is_howdy_pam_line(line) or os.path.basename(parsed[1]) == "pam_fprintd.so"


def pam_has_manual_module(files, module_name):
    """True for a manually added active *auth* line for the module.

    A session/account line for the same module does not authenticate
    anyone and must not tick the checkbox (the root patcher already
    only considered auth lines, so the UI could disagree with it).
    """
    wanted = os.path.basename(module_name)
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if is_own_pam_line(line):
                        continue
                    parsed = pam_line_parts(line)
                    if not parsed or parsed[0] != "auth":
                        continue
                    if wanted == "pam_howdy.so" and is_howdy_pam_line(line):
                        return True
                    if os.path.basename(parsed[1]) == wanted:
                        return True
        except OSError:
            pass
    return False


def pam_checkbox_initial_state(key, files, global_active, preserved, missing):
    """Initial checkbox state for one PAM target (pure, testable).

    ``preserved`` is the previous UI selection when rebuilding, or None
    at startup.  With package-global Howdy the startup selection is the
    migration default (login+lock, sudo password-only); otherwise it
    reflects the file's actual own/manual biometric lines.  A missing
    target is never shown selected.
    """
    if missing:
        return False
    if preserved is not None:
        return bool(preserved)
    if global_active:
        return key in ("login", "lock")
    return (
        pam_has_own_line(files)
        or pam_has_manual_module(files, "pam_howdy.so")
        or pam_has_manual_module(files, "pam_fprintd.so")
    )


def find_pam_module(module_name, search_dirs=None):
    """Locate a PAM module in the standard security directories."""
    if search_dirs is None:
        search_dirs = [
            "/lib/security",
            "/usr/lib/security",
            *sorted(glob.glob("/lib/*/security")),
            *sorted(glob.glob("/usr/lib/*/security")),
        ]
    for directory in search_dirs:
        candidate = os.path.join(directory, os.path.basename(module_name))
        if os.path.isfile(candidate):
            return candidate
    return None


def is_canonical_global_pam_path(path):
    """True only for Debian's canonical active common PAM filenames."""
    return os.path.basename(str(path)) in PAM_GLOBAL_BASENAMES


def canonical_global_pam_files(directory="/etc/pam.d"):
    """Canonical global PAM paths under ``directory`` (never backups)."""
    return [os.path.join(directory, name) for name in PAM_GLOBAL_BASENAMES]


def _canonical_global_paths(paths):
    """Filter/dedupe caller-supplied paths to canonical global PAM files."""
    result = []
    for path in paths or []:
        path = str(path)
        if is_canonical_global_pam_path(path) and path not in result:
            result.append(path)
    return result


def detect_global_howdy_pam(paths=None):
    """Return {path: [active Howdy lines]} for canonical common PAM files.

    Backup/temp/package-suffix files (e.g.
    ``common-auth.bak-howdy-gui-mint``) are ignored even when a caller
    passes them explicitly.
    """
    if paths is None:
        paths = canonical_global_pam_files()
    else:
        paths = _canonical_global_paths(paths)
    found = {}
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                lines = [line.strip() for line in fh if is_howdy_pam_line(line)]
        except OSError:
            continue
        if lines:
            found[path] = lines
    return found


def preferred_howdy_module(global_howdy=None):
    """Use the package's real module path when it can be determined."""
    for lines in (global_howdy or {}).values():
        for line in lines:
            module = pam_line_module(line)
            if module and os.path.basename(module) == "pam_howdy.so" and "/" in module:
                return module
    for candidate in HOWDY_MODULE_CANDIDATES:
        if os.path.exists(candidate):
            return candidate
    return HOWDY_MODULE_CANDIDATES[0]


def _signal_process_group(proc, sig):
    # The group can outlive its leader (a grandchild holding our pipes),
    # and root-owned children (pkexec -> howdy) may refuse our signals.
    # Both are expected; never let them raise into the GUI worker.
    try:
        os.killpg(proc.pid, sig)
        return
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        if sig == signal.SIGKILL:
            proc.kill()
        else:
            proc.terminate()
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _terminate_process_group(proc):
    """Terminate a command and its children, escalating if necessary.

    Always bounded: even if the leader already exited while a grandchild
    keeps stdout/stderr open, communicate() gets a timeout at every step
    (the old code called it unbounded in exactly that case, so a timeout
    or Cancel could hang the worker forever).
    """
    _signal_process_group(proc, signal.SIGTERM)
    try:
        return proc.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        pass
    _signal_process_group(proc, signal.SIGKILL)
    try:
        return proc.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        # A root-owned child may survive SIGKILL from us.  Close our pipe
        # ends so the worker thread can report instead of hanging; the
        # caller tells the user the operation may still have completed.
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        return "", ""


def run_command_sync(cmd, timeout=COMMAND_TIMEOUT, cancel_event=None):
    """Run a command with timeout/cancellation; worker threads only.

    Returns (returncode, stdout, stderr, timed_out).  Cancellation returns
    130 with an explicit bilingual message.  A new session is used so a
    timeout/cancel can terminate the whole process group (important for
    pkexec/bash/howdy children) instead of leaving a child holding the
    camera or a PAM operation half-finished.  stdin is closed so a CLI
    that unexpectedly asks a question cannot wait forever for terminal
    input that the GUI cannot provide.
    """
    if not cmd or not all(isinstance(part, str) and part for part in cmd):
        return 127, "", "Empty command / Üres parancs", False
    if timeout is None or not math.isfinite(timeout) or timeout <= 0:
        timeout = COMMAND_TIMEOUT
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except (OSError, ValueError) as exc:
        return 127, "", str(exc), False

    deadline = time.monotonic() + timeout
    leader_exited_at = None
    while True:
        if cancel_event is not None and cancel_event.is_set():
            stdout, stderr = _terminate_process_group(proc)
            message = (
                "Operation cancelled by user. / "
                "A műveletet a felhasználó megszakította."
            )
            return 130, stdout, (stderr + "\n" + message).strip(), False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            stdout, stderr = _terminate_process_group(proc)
            message = (
                f"Command timed out after {timeout:g} seconds. / "
                f"A művelet {timeout:g} másodperc után időtúllépés miatt leállt."
            )
            return 124, stdout, (stderr + "\n" + message).strip(), True
        try:
            stdout, stderr = proc.communicate(timeout=min(0.1, remaining))
            return proc.returncode, stdout, stderr, False
        except subprocess.TimeoutExpired:
            if proc.poll() is not None:
                # Leader is done but a grandchild holds the pipes open.
                # Give it a short grace period to flush/exit, then kill
                # the group and report the leader's real result instead
                # of waiting for the full operation timeout.
                if leader_exited_at is None:
                    leader_exited_at = time.monotonic()
                elif time.monotonic() - leader_exited_at > 1.0:
                    stdout, stderr = _terminate_process_group(proc)
                    return proc.returncode, stdout, stderr, False
            continue


def build_pam_patch_script(selected, add_lines, targets=None, global_files=None):
    """Build the root-side PAM patcher.

    The generated program is deliberately self-contained because it is run
    through pkexec.  It validates every selected target before writing,
    prepares all new contents first, writes atomically, verifies by
    re-reading, and rolls back in-memory originals on failure.  It prints
    one JSON object describing exactly what happened.
    """
    resolved_targets = targets or resolve_pam_targets()
    # Validate before generating a root program: only the known scoped
    # target basenames may be written (never login, a backup or a common
    # file), and only this program's own sufficient biometric lines may
    # be inserted.  The root script repeats these checks.
    seen_paths = {}
    for key, value in resolved_targets.items():
        for path in pam_target_files(value):
            if (
                not os.path.isabs(path)
                or os.path.basename(path) not in PAM_TARGET_BASENAMES
            ):
                raise ValueError(f"Refusing unexpected PAM target: {path}")
            previous = seen_paths.get(path)
            if previous is not None and bool(selected.get(previous)) != bool(
                selected.get(key)
            ):
                raise ValueError(
                    f"PAM target {path} is both selected and unselected"
                )
            seen_paths[path] = key
    if len(set(add_lines or [])) != len(add_lines or []):
        raise ValueError("Duplicate PAM lines to add")
    for line in add_lines or []:
        parsed = pam_line_parts(line)
        if (
            not parsed
            or parsed[0] != "auth"
            or not is_own_pam_line(line)
            or "sufficient" not in line.split()
        ):
            raise ValueError(f"Refusing unexpected PAM line: {line}")
    payload = {
        "targets": {
            key: pam_target_files(value)
            for key, value in resolved_targets.items()
        },
        "selected": selected,
        "add_lines": add_lines,
        "marker": PAM_MARKER,
        "backup_suffix": PAM_BACKUP_SUFFIX,
        # None means the canonical Debian common PAM files.  Caller-
        # supplied backup/temp paths are filtered out here and again in
        # the root script (defence in depth).
        "global_files": (
            list(PAM_GLOBAL_FILES)
            if global_files is None
            else _canonical_global_paths(global_files)
        ),
        "global_basenames": list(PAM_GLOBAL_BASENAMES),
        "target_basenames": list(PAM_TARGET_BASENAMES),
    }
    return f"""
import json, os, re, shutil, stat, sys, tempfile

payload = {payload!r}
targets = payload["targets"]
selected = payload["selected"]
add_lines = payload["add_lines"]
marker = payload["marker"]
backup_suffix = payload["backup_suffix"]
# Only canonical active Debian common PAM files may be treated as global
# config.  Basename filtering here means a backup such as
# common-auth.bak-howdy-gui-mint can never be checked, migrated or
# reported as still-active global Howdy, even if it reaches the payload.
_global_basenames = set(payload.get("global_basenames") or [])
global_files = []
for _path in payload.get("global_files") or []:
    _path = str(_path)
    if os.path.basename(_path) in _global_basenames and _path not in global_files:
        global_files.append(_path)
result = {{"changed": [], "unchanged": [], "missing_selected": [],
           "missing_unselected": [], "manual_active": [],
           "manual_remaining": [], "manual_warnings": [],
           "backups_created": [],
           "backups_existing": [], "global_checked": [],
           "global_changed": [], "global_removed": False,
           "global_removed_lines": [], "scoped_active": [],
           "scoped_inactive": []}}

def emit(code):
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(code)

def _excepthook(exc_type, exc, tb):
    # Any unexpected failure before/during preparation must still report
    # one JSON object, not a bare traceback the GUI cannot interpret.
    # (Failures after writes go through the rollback handler below.)
    if exc_type is SystemExit:
        raise exc
    result["error"] = str(exc) or exc_type.__name__
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(1)

sys.excepthook = _excepthook

# Re-validate the payload root-side: only known scoped basenames, never
# login/backups/common files, and no file both selected and unselected
# (including through symlinks to the same real file).
_target_basenames = set(payload.get("target_basenames") or [])
_seen_real = {{}}
for _key, _files in targets.items():
    for _path in _files:
        if (not os.path.isabs(_path)
                or os.path.basename(_path) not in _target_basenames):
            result["error"] = "Refusing unexpected PAM target: " + str(_path)
            emit(2)
        _real = os.path.realpath(_path)
        if _real in _seen_real and _seen_real[_real][1] != bool(selected.get(_key)):
            result["error"] = ("PAM target is both selected and unselected: "
                               + str(_path))
            emit(2)
        _seen_real[_real] = (_key, bool(selected.get(_key)))
        if _real in [os.path.realpath(_g) for _g in global_files]:
            result["error"] = "PAM target overlaps a global common file: " + str(_path)
            emit(2)

if any(selected.get(k) for k in targets) and not add_lines:
    result["error"] = "No biometric PAM module is available / Nincs elérhető biometrikus PAM-modul"
    emit(2)

# Validate selected targets before touching anything.  A missing selected
# file (for example neither cinnamon nor cinnamon-screensaver exists) must
# never be reported as success and must not leave targets half-updated.
for key, files in targets.items():
    for path in files:
        if not os.path.isfile(path):
            if selected.get(key):
                result["missing_selected"].append(path)
            else:
                result["missing_unselected"].append(path)
if result["missing_selected"]:
    result["error"] = "Selected PAM target does not exist / A kiválasztott PAM-fájl nem létezik"
    emit(2)

def pam_parts(line):
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    stripped = re.split(r"\\s+#", stripped, maxsplit=1)[0]
    parts = stripped.split()
    if len(parts) < 3:
        return None
    pam_type = parts[0].lstrip("-")
    index = 1
    if parts[index].startswith("["):
        while index < len(parts) and not parts[index].endswith("]"):
            index += 1
        index += 1
    else:
        index += 1
    if index >= len(parts):
        return None
    return pam_type, parts[index], parts[index + 1:]

def module_of(line):
    parsed = pam_parts(line)
    return os.path.basename(parsed[1]) if parsed and parsed[0] == "auth" else None

def is_howdy_line(line):
    parsed = pam_parts(line)
    if not parsed or parsed[0] != "auth":
        return False
    module, args = parsed[1], parsed[2]
    if os.path.basename(module) == "pam_howdy.so":
        return True
    return (os.path.basename(module) == "pam_python.so" and
            any(arg.endswith("/howdy/pam.py") or arg == "howdy/pam.py"
                for arg in args))

def is_own_line(line):
    # Only an active auth biometric line carrying our marker is ours.
    # A commented marked line, or the marker in a comment on pam_unix,
    # must be preserved, never removed as if it were our line.
    if marker not in line:
        return False
    parsed = pam_parts(line)
    if not parsed or parsed[0] != "auth":
        return False
    return is_howdy_line(line) or os.path.basename(parsed[1]) == "pam_fprintd.so"

def control_of(line):
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    parts = re.split(r"\\s+#", stripped, maxsplit=1)[0].split()
    if len(parts) < 2:
        return None
    if parts[1].startswith("["):
        return " ".join(parts[1:])
    return parts[1]

def manual_warnings_for(path, lines):
    # A manual biometric line is preserved, but the user must be told
    # when it may not behave like our sufficient line: required/
    # requisite can block password fallback, and a line after
    # pam_deny/common-auth may never be reached for face unlock.
    warnings = []
    seen_deny = False
    seen_common_auth = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("@include common-auth") or re.match(
                r"^-?auth\\s+include\\s+common-auth\\b", stripped):
            seen_common_auth = True
            continue
        module = module_of(line)
        if module == "pam_deny.so" and control_of(line) in ("requisite", "required"):
            seen_deny = True
        if is_own_line(line):
            continue
        if is_howdy_line(line) or module == "pam_fprintd.so":
            name = "pam_howdy.so" if is_howdy_line(line) else module
            control = control_of(line) or ""
            if control.startswith(("required", "requisite")):
                warnings.append(path + " (" + name + " is " + control +
                                "; a failed face/finger check may block "
                                "password fallback)")
            if seen_deny or seen_common_auth:
                warnings.append(path + " (" + name + " sits after "
                                "pam_deny/common-auth and may never run)")
    return warnings

def insertion_index(lines):
    # Insert after preliminary auth controls (pam_nologin, pam_env,
    # pam_succeed_if, pam_listfile, ...) but before the password stack:
    # a sufficient Howdy line before pam_nologin would bypass it, and
    # one after @include common-auth would only run after a password
    # prompt.  Prefer immediately before common-auth, then before
    # pam_unix/pam_deny/pam_permit, then before the first auth line.
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("@include common-auth") or re.match(
                r"^-?auth\\s+include\\s+common-auth\\b", stripped):
            return i
    for i, line in enumerate(lines):
        if module_of(line) in ("pam_unix.so", "pam_deny.so", "pam_permit.so"):
            return i
    for i, line in enumerate(lines):
        parsed = pam_parts(line)
        if parsed and parsed[0] == "auth":
            return i
    for i, line in enumerate(lines):
        stripped = line.strip().lstrip("-")
        if stripped.startswith(("account", "password", "session")):
            return i
    return len(lines)

# Validate add_lines root-side as well.
for _line in add_lines or []:
    if not is_own_line(_line) or "sufficient" not in _line.split():
        result["error"] = "Refusing unexpected PAM line: " + str(_line)
        emit(2)
if len(set(add_lines or [])) != len(add_lines or []):
    result["error"] = "Duplicate PAM lines to add"
    emit(2)

prepared = []  # (path, write_path, original_text, new_text, mode, uid, gid)

# Migrate away from package-global Howdy in canonical common PAM
# files.  Only active
# Howdy auth lines are removed; comments and every unrelated/manual line
# (including pam_unix password fallback) are preserved exactly.
for path in global_files:
    if not os.path.isfile(path):
        continue
    result["global_checked"].append(path)
    with open(path, encoding="utf-8", errors="surrogateescape") as fh:
        original = fh.read()
    lines = original.splitlines(keepends=True)
    removed = [line.strip() for line in lines if is_howdy_line(line)]
    kept = [line for line in lines if not is_howdy_line(line)]
    if removed:
        result["global_removed_lines"].extend(
            path + ": " + line for line in removed
        )
    new_text = "".join(kept)
    if new_text and not new_text.endswith("\\n"):
        new_text += "\\n"
    st = os.stat(path)
    prepared.append((path, os.path.realpath(path), original, new_text,
                     stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid))

for key, files in targets.items():
    for path in files:
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="surrogateescape") as fh:
            original = fh.read()
        lines = original.splitlines(keepends=True)
        manual_modules = {{
            ("pam_howdy.so" if is_howdy_line(line) else module_of(line))
            for line in lines
            if not is_own_line(line) and module_of(line)
        }}
        result["manual_warnings"].extend(manual_warnings_for(path, lines))
        kept = [line for line in lines if not is_own_line(line)]
        if selected.get(key):
            to_insert = []
            for line in add_lines:
                module = module_of(line)
                if module in manual_modules:
                    result["manual_active"].append(path + " (" + str(module) + ")")
                else:
                    to_insert.append(line + "\\n")
            idx = insertion_index(kept)
            for line in reversed(to_insert):
                kept.insert(idx, line)
        else:
            for module in sorted(m for m in manual_modules
                                 if m in ("pam_howdy.so", "pam_fprintd.so")):
                result["manual_remaining"].append(path + " (" + module + ")")
        new_text = "".join(kept)
        if new_text and not new_text.endswith("\\n"):
            new_text += "\\n"
        st = os.stat(path)
        prepared.append((path, os.path.realpath(path), original, new_text,
                         stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid))

def atomic_write(path, text, mode, uid, gid):
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".howdy-gui-mint-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        try:
            os.chown(tmp, uid, gid)
        except PermissionError:
            pass
        os.replace(tmp, path)
        try:
            dir_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

# The same real file can appear under two keys with the same selection;
# write it once, not twice from the same stale original.
_deduped = []
_seen_write = set()
for _entry in prepared:
    if _entry[1] in _seen_write:
        continue
    _seen_write.add(_entry[1])
    _deduped.append(_entry)
prepared = _deduped

# Pre-validate every backup before writing anything: a backup path that
# is a symlink (dangling or not) or a directory must never be followed
# or overwritten by root, and must abort the whole save unchanged.
for path, write_path, original, new_text, mode, uid, gid in prepared:
    if original == new_text:
        continue
    backup = path + backup_suffix
    if os.path.islink(backup) or (os.path.lexists(backup)
                                  and not os.path.isfile(backup)):
        result["error"] = ("PAM backup path is not a regular file; "
                           "nothing was changed: " + backup)
        emit(2)

written = []
try:
    for path, write_path, original, new_text, mode, uid, gid in prepared:
        if original == new_text:
            result["unchanged"].append(path)
            continue
        # Race guard: if the file changed since it was read (package
        # update, admin edit), abort and roll back instead of silently
        # overwriting that change with our prepared text.
        with open(write_path, encoding="utf-8", errors="surrogateescape") as fh:
            if fh.read() != original:
                raise RuntimeError(
                    "PAM file changed during save; rolled back: " + path)
        backup = path + backup_suffix
        if os.path.lexists(backup):
            # Keep the earliest pre-change backup; repeated saves must not
            # overwrite it with an already-modified PAM file.
            result["backups_existing"].append(backup)
        else:
            shutil.copy2(path, backup)
            result["backups_created"].append(backup)
        atomic_write(write_path, new_text, mode, uid, gid)
        written.append((path, write_path, original, mode, uid, gid))
        result["changed"].append(path)
        if path in global_files:
            result["global_changed"].append(path)

    # Verify global migration first: no active Howdy line may remain in
    # any checked canonical common PAM file.
    for path in global_files:
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="surrogateescape") as fh:
            text = fh.read()
        if any(is_howdy_line(line) for line in text.splitlines()):
            raise RuntimeError("Global Howdy PAM line still present in " + path)
    result["global_removed"] = bool(result["global_removed_lines"])

    # Verify the exact requested state by re-reading every target.
    for key, files in targets.items():
        key_active = False
        for path in files:
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8", errors="surrogateescape") as fh:
                text = fh.read()
            own_lines = [line.strip() for line in text.splitlines()
                         if is_own_line(line)]
            manual_biometric = any(
                not is_own_line(line) and (
                    is_howdy_line(line) or module_of(line) == "pam_fprintd.so"
                )
                for line in text.splitlines()
            )
            if own_lines or manual_biometric:
                key_active = True
            if selected.get(key):
                for wanted in add_lines:
                    module = module_of(wanted)
                    manual = any(
                        not is_own_line(line) and (
                            is_howdy_line(line) if module == "pam_howdy.so"
                            else module_of(line) == module
                        )
                        for line in text.splitlines()
                    )
                    if not manual and own_lines.count(wanted.strip()) != 1:
                        raise RuntimeError("Verification failed for " + path)
            elif own_lines:
                raise RuntimeError("Own PAM line still present in " + path)
        if key_active:
            result["scoped_active"].append(key)
        else:
            result["scoped_inactive"].append(key)
except BaseException as exc:
    rollback_errors = []
    for path, write_path, original, mode, uid, gid in reversed(written):
        try:
            atomic_write(write_path, original, mode, uid, gid)
        except BaseException as rollback_exc:
            rollback_errors.append(path + ": " + str(rollback_exc))
    result["error"] = str(exc)
    if rollback_errors:
        result["rollback_errors"] = rollback_errors
    emit(1)

emit(0)
"""


def validate_certainty(certainty):
    """Return the certainty as a float, or raise ValueError.

    Enforced in the GUI, in this builder and again in the root script:
    NaN/infinity previously generated a root program that crashed with
    NameError, and an out-of-band value could make face matching
    trivially permissive or impossible.
    """
    try:
        value = float(certainty)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid certainty: {certainty!r}") from None
    if not math.isfinite(value) or not (CERTAINTY_MIN <= value <= CERTAINTY_MAX):
        raise ValueError(
            f"Certainty must be between {CERTAINTY_MIN:.1f} and "
            f"{CERTAINTY_MAX:.1f}: {certainty!r}"
        )
    return round(value, 1)


def build_certainty_patch_script(certainty, config_path=HOWDY_CONFIG_PATH):
    payload = {
        "certainty": validate_certainty(certainty),
        "config_path": config_path,
        "min": CERTAINTY_MIN,
        "max": CERTAINTY_MAX,
    }
    return f"""
import json, math, os, re, stat, sys, tempfile

payload = {payload!r}
cfg = payload["config_path"]
wanted = payload["certainty"]
result = {{"config": cfg, "certainty": wanted, "changed": False}}

def emit(code):
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(code)

def _excepthook(exc_type, exc, tb):
    if exc_type is SystemExit:
        raise exc
    result["error"] = str(exc) or exc_type.__name__
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    raise SystemExit(1)

sys.excepthook = _excepthook

if (not isinstance(wanted, (int, float)) or not math.isfinite(wanted)
        or not (payload["min"] <= wanted <= payload["max"])):
    result["error"] = "Certainty out of range / A certainty értéke tartományon kívül van"
    emit(2)

if not os.path.isfile(cfg):
    result["error"] = "Howdy config does not exist / A Howdy konfigurációs fájlja nem létezik"
    emit(2)

with open(cfg, encoding="utf-8", errors="surrogateescape") as fh:
    original = fh.read()

def patched_text(text):
    # Section-aware: only a certainty key under [core] counts.  A
    # same-named key in another section is left alone, a "[core] # x"
    # header is recognised (no duplicate section is appended), and
    # duplicate certainty keys under [core] are dropped because
    # configparser rejects duplicate options.
    replacement = "certainty = {{:.1f}}".format(wanted)
    lines = text.splitlines(keepends=True)
    section = None
    core_header_index = None
    out = []
    replaced = False
    for line in lines:
        stripped = line.strip()
        header = re.match(r"\\[\\s*([^\\]]+?)\\s*\\]", stripped)
        if header and not stripped.startswith(("#", ";")):
            section = header.group(1).strip().lower()
            if section == "core" and core_header_index is None:
                core_header_index = len(out)
            out.append(line)
            continue
        if section == "core" and re.match(r"certainty\\s*=", stripped):
            if not replaced:
                out.append(replacement + "\\n")
                replaced = True
            continue
        out.append(line)
    if replaced:
        return "".join(out)
    if core_header_index is not None:
        out.insert(core_header_index + 1, replacement + "\\n")
        return "".join(out)
    return text.rstrip() + "\\n\\n[core]\\n" + replacement + "\\n"

def core_certainty(text):
    section = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        header = re.match(r"\\[\\s*([^\\]]+?)\\s*\\]", line)
        if header:
            section = header.group(1).strip().lower()
            continue
        if section == "core":
            match = re.match(r"certainty\\s*=\\s*([0-9]+(?:\\.[0-9]+)?)", line)
            if match:
                return float(match.group(1))
    return None

def atomic_write(path, text, mode, uid, gid):
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".howdy-gui-mint-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        try:
            os.chown(tmp, uid, gid)
        except PermissionError:
            pass
        os.replace(tmp, path)
        try:
            dir_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

new_text = patched_text(original)
st = os.stat(cfg)
write_path = os.path.realpath(cfg)
mode, uid, gid = stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid
if new_text != original:
    # Race guard, as in the PAM patcher.
    with open(write_path, encoding="utf-8", errors="surrogateescape") as fh:
        if fh.read() != original:
            result["error"] = "Howdy config changed during save / A Howdy konfiguráció mentés közben megváltozott"
            emit(1)
    try:
        atomic_write(write_path, new_text, mode, uid, gid)
    except BaseException as exc:
        result["error"] = str(exc)
        emit(1)
    result["changed"] = True

with open(cfg, encoding="utf-8", errors="surrogateescape") as fh:
    check = fh.read()
found = core_certainty(check)
if found is None or abs(found - wanted) > 0.0001:
    # Verification failed after writing: restore the original instead
    # of leaving an unverified config behind.
    if result["changed"]:
        try:
            atomic_write(write_path, original, mode, uid, gid)
            result["changed"] = False
            result["rolled_back"] = True
        except BaseException as rollback_exc:
            result["rollback_error"] = str(rollback_exc)
    result["error"] = "Certainty verification failed / A certainty visszaellenőrzése sikertelen"
    emit(1)
emit(0)
"""


def parse_json_result(stdout):
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                pass
    return None


class CommandWorker(QThread):
    done = pyqtSignal(int, str, str, bool)

    def __init__(self, cmd, timeout=COMMAND_TIMEOUT, parent=None):
        super().__init__(parent)
        self.cmd = cmd
        self.timeout = timeout
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancel_event.set()

    @property
    def cancelled(self):
        return self._cancel_event.is_set()

    def run(self):
        # The done signal is the GUI's only route back to an enabled state,
        # so it must be emitted even if the helper raises unexpectedly.
        try:
            rc, stdout, stderr, timed_out = run_command_sync(
                self.cmd, self.timeout, cancel_event=self._cancel_event
            )
        except Exception as exc:  # pragma: no cover - defensive GUI path
            rc, stdout, stderr, timed_out = 127, "", str(exc), False
        self.done.emit(rc, stdout, stderr, timed_out)


# --- IR preview camera opening ---------------------------------------------
# A bare cv2.VideoCapture("/dev/video2") lets OpenCV pick a backend by
# priority; on Mint 27 that tried GStreamer repeatedly ("Could not read
# from resource", "unable to start pipeline") even though Howdy face
# authentication itself worked.  For a /dev/videoN device explicitly use
# the V4L2 backend (path form, then index form), and only as a last resort
# the default backend exactly once per open.  Every failed capture is
# released immediately so the device is never held into pkexec/auth.
CAMERA_OPEN_BACKOFFS = (0.25, 0.5)
CAMERA_MAX_REOPENS = 2
CAMERA_READ_FAILURE_LIMIT = 30


def camera_open_attempts(device, cv2_module):
    """Ordered (source, backend, backend_name) attempts for *device*.

    ``backend`` is None for OpenCV's default backend selection.
    """
    attempts = []
    match = re.fullmatch(r"/dev/video(\d+)", device or "")
    v4l2 = getattr(cv2_module, "CAP_V4L2", None) if cv2_module else None
    if v4l2 is not None and match:
        attempts.append((device, v4l2, "V4L2"))
        attempts.append((int(match.group(1)), v4l2, "V4L2"))
    elif v4l2 is not None and device:
        attempts.append((device, v4l2, "V4L2"))
    attempts.append((device, None, "default"))
    # De-duplicate while preserving order (e.g. no V4L2 constant).
    seen = set()
    unique = []
    for attempt in attempts:
        key = (repr(attempt[0]), attempt[1])
        if key not in seen:
            seen.add(key)
            unique.append(attempt)
    return unique


def _configure_capture(cap, cv2_module):
    for prop_name, value in (
        ("CAP_PROP_BUFFERSIZE", 1),
        # Bounded open/read so stop()/release before pkexec cannot hang
        # forever on a wedged driver; ignored where unsupported.
        ("CAP_PROP_OPEN_TIMEOUT_MSEC", 3000),
        ("CAP_PROP_READ_TIMEOUT_MSEC", 3000),
    ):
        prop = getattr(cv2_module, prop_name, None)
        if prop is None:
            continue
        try:
            cap.set(prop, value)
        except Exception:
            pass


def _release_capture(cap):
    if cap is not None:
        try:
            cap.release()
        except Exception:
            pass


def open_camera(device, cv2_module=None, attempts=None, sleep=time.sleep,
                should_stop=None):
    """Open *device* with bounded attempts/backoff.

    Returns ``(capture, backend_name)`` on success or ``(None, tried)``
    where *tried* is the list of backend names attempted.  The default
    (potentially GStreamer) backend is tried at most once, and only after
    the explicit V4L2 forms failed.
    """
    module = cv2 if cv2_module is None else cv2_module
    if module is None:
        return None, []
    if attempts is None:
        attempts = camera_open_attempts(device, module)
    tried = []
    for index, (source, backend, name) in enumerate(attempts):
        if should_stop is not None and should_stop():
            break
        if index:
            sleep(CAMERA_OPEN_BACKOFFS[min(index - 1, len(CAMERA_OPEN_BACKOFFS) - 1)])
            if should_stop is not None and should_stop():
                break
        tried.append(name)
        cap = None
        try:
            if backend is None:
                cap = module.VideoCapture(source)
            else:
                cap = module.VideoCapture(source, backend)
            _configure_capture(cap, module)
            if cap.isOpened():
                return cap, name
        except Exception:
            pass
        _release_capture(cap)
    return None, tried


def camera_unavailable_message(device, tried=None):
    detail = f" ({device}"
    if tried:
        detail += "; tried / próbálva: " + ", ".join(tried)
    detail += ")"
    return (
        "IR preview unavailable" + detail + ". Face authentication can "
        "still work; only the preview failed. / Az IR előnézet nem "
        "elérhető" + detail + ". Az arcfelismerés továbbra is működhet; "
        "csak az előnézet nem sikerült."
    )


def normalize_frame(frame, cv2_module):
    """Convert a captured frame to 8-bit RGB for QImage.

    Handles greyscale, 1/3/4-channel and 16-bit IR frames; the old code
    assumed 8-bit 3-channel (or 2-D) and either raised or handed QImage
    a buffer with the wrong depth for anything else.
    """
    shape = getattr(frame, "shape", None)
    if not shape or len(shape) not in (2, 3):
        raise ValueError(f"Unexpected camera frame shape: {shape!r}")
    if str(getattr(frame, "dtype", "uint8")) != "uint8":
        convert = getattr(cv2_module, "convertScaleAbs", None)
        if convert is None:
            raise ValueError("16-bit camera frame without convertScaleAbs")
        # 16-bit IR values are typically in the high byte.
        frame = convert(frame, alpha=1.0 / 256.0)
    if len(frame.shape) == 2:
        return cv2_module.cvtColor(frame, cv2_module.COLOR_GRAY2RGB)
    channels = frame.shape[2]
    if channels == 1:
        return cv2_module.cvtColor(frame, cv2_module.COLOR_GRAY2RGB)
    if channels == 3:
        return cv2_module.cvtColor(frame, cv2_module.COLOR_BGR2RGB)
    if channels == 4:
        code = getattr(cv2_module, "COLOR_BGRA2RGB", None)
        if code is None:
            raise ValueError("4-channel camera frame without COLOR_BGRA2RGB")
        return cv2_module.cvtColor(frame, code)
    raise ValueError(f"Unexpected camera channel count: {channels}")


class CameraWorker(QThread):
    """Reads/converts IR frames away from the GUI thread."""

    frame_ready = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, device, parent=None):
        super().__init__(parent)
        self.device = device
        self._stop = False

    def stop(self):
        self._stop = True

    @property
    def stopping(self):
        return self._stop

    def _sleep_while_running(self, seconds):
        deadline = time.monotonic() + seconds
        while not self._stop and time.monotonic() < deadline:
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))

    def run(self):
        if cv2 is None:
            self.failed.emit(
                "IR preview unavailable: python3-opencv is required. "
                "Face authentication can still work. / Az IR előnézet nem "
                "elérhető: python3-opencv szükséges. Az arcfelismerés "
                "továbbra is működhet."
            )
            return
        cap = None
        try:
            cap, backend = open_camera(
                self.device, should_stop=lambda: self._stop
            )
            if cap is None:
                if not self._stop:
                    self.failed.emit(
                        camera_unavailable_message(self.device, backend)
                    )
                return
            failures = 0
            reopens = 0
            good_frames = 0
            while not self._stop:
                ok, frame = cap.read()
                if self._stop:
                    break
                if not ok or frame is None:
                    failures += 1
                    if failures >= CAMERA_READ_FAILURE_LIMIT:
                        # Bounded reopen with the backend that worked
                        # before (never a fresh GStreamer attempt loop).
                        if reopens >= CAMERA_MAX_REOPENS:
                            self.failed.emit(
                                camera_unavailable_message(
                                    self.device, [backend]
                                )
                            )
                            return
                        reopens += 1
                        failures = 0
                        _release_capture(cap)
                        cap = None
                        self._sleep_while_running(0.5 * reopens)
                        if self._stop:
                            break
                        attempts = [
                            attempt
                            for attempt in camera_open_attempts(self.device, cv2)
                            if attempt[2] == backend
                        ]
                        cap, result = open_camera(
                            self.device, attempts=attempts,
                            should_stop=lambda: self._stop,
                        )
                        if cap is None:
                            if not self._stop:
                                self.failed.emit(
                                    camera_unavailable_message(
                                        self.device, result
                                    )
                                )
                            return
                        backend = result
                    else:
                        time.sleep(0.05)
                    continue
                failures = 0
                good_frames += 1
                if good_frames >= 100:
                    # Sustained success earns back the reopen budget, so
                    # two glitches hours apart do not kill the preview
                    # for the rest of the session.
                    reopens = 0
                    good_frames = 0
                frame = normalize_frame(frame, cv2)
                frame = cv2.flip(frame, 1)
                height, width, channels = frame.shape
                image = QImage(
                    frame.data, width, height, channels * width,
                    QImage.Format.Format_RGB888,
                ).copy()
                self.frame_ready.emit(image)
                time.sleep(0.08)  # ~10 fps is plenty and keeps GUI load low.
        except Exception as exc:  # OpenCV errors must not kill/freeze the GUI.
            if not self._stop:
                self.failed.emit(
                    camera_unavailable_message(self.device)
                    + f" ({exc})"
                )
        finally:
            _release_capture(cap)


def stop_camera_worker(worker, timeout_ms=2000):
    if worker is None:
        return True
    worker.stop()
    return worker.wait(timeout_ms)


def build_howdy_install_script(ir_dev):
    """Visible-terminal Howdy install script (community PPA).

    The device path is validated and every interpolated value is quoted:
    the old script spliced the device into a sed expression unquoted,
    silently did nothing when config.ini used ``#device_path``/spacing
    variants, and closed the terminal on the first error (``set -e``
    skipped the final read) so the failure could not be read.
    """
    if not ir_dev or not re.fullmatch(
        r"/dev/(video\d+|v4l/by-(id|path)/[A-Za-z0-9._+:-]+)", ir_dev
    ):
        raise ValueError(f"Unexpected IR camera device: {ir_dev!r}")
    config_editor = (
        "import os, re, sys\n"
        "cfg = '/etc/howdy/config.ini'\n"
        f"device = {ir_dev!r}\n"
        "if not os.path.isfile(cfg):\n"
        "    sys.exit('Howdy config missing: ' + cfg)\n"
        "text = open(cfg, encoding='utf-8', errors='ignore').read()\n"
        "def set_key(text, section, key, value):\n"
        "    lines = text.splitlines(keepends=True)\n"
        "    current = None\n"
        "    header = None\n"
        "    out = []\n"
        "    done = False\n"
        "    for line in lines:\n"
        "        stripped = line.strip()\n"
        "        match = re.match(r'\\[\\s*([^\\]]+?)\\s*\\]', stripped)\n"
        "        if match and not stripped.startswith(('#', ';')):\n"
        "            current = match.group(1).strip().lower()\n"
        "            if current == section and header is None:\n"
        "                header = len(out)\n"
        "            out.append(line)\n"
        "            continue\n"
        "        if current == section and re.match(key + r'\\s*=', stripped):\n"
        "            if not done:\n"
        "                out.append(key + ' = ' + value + '\\n')\n"
        "                done = True\n"
        "            continue\n"
        "        out.append(line)\n"
        "    if done:\n"
        "        return ''.join(out)\n"
        "    if header is not None:\n"
        "        out.insert(header + 1, key + ' = ' + value + '\\n')\n"
        "        return ''.join(out)\n"
        "    return text.rstrip() + '\\n\\n[' + section + ']\\n' + key + ' = ' + value + '\\n'\n"
        "text = set_key(text, 'video', 'device_path', device)\n"
        "text = set_key(text, 'core', 'certainty', '4.2')\n"
        "open(cfg, 'w', encoding='utf-8').write(text)\n"
        "check = open(cfg, encoding='utf-8', errors='ignore').read()\n"
        "assert device in check, 'device_path was not written'\n"
        "print('Howdy config updated: device_path =', device)\n"
    )
    return (
        "set -e; "
        "trap 'echo; echo \"Installation failed or finished. / "
        "A telepítés sikertelen vagy befejeződött.\"; "
        "read -r -p \"Press Enter to close / Enter a bezáráshoz...\"' EXIT; "
        "sudo add-apt-repository -y ppa:ubuntuhandbook1/howdy; "
        "sudo apt update; "
        "sudo apt install -y howdy python3-numpy python3-opencv python3-dlib "
        "libpam-python dlib-models libinireader0; "
        f"sudo python3 -c {shlex.quote(config_editor)}; "
        "echo; echo 'Howdy installed. Restart Howdy GUI Mint. / "
        "Howdy telepítve. Indítsd újra a Howdy GUI Mint programot.'"
    )


def terminal_command(script, which=shutil.which):
    """Return an argv list running *script* in a visible terminal."""
    candidates = (
        ("x-terminal-emulator", ["-e"]),
        ("gnome-terminal", ["--"]),
        ("ptyxis", ["--"]),
        ("tilix", ["-e"]),
        ("konsole", ["-e"]),
        ("xfce4-terminal", ["-e"]),
        ("mate-terminal", ["-e"]),
        ("kitty", []),
        ("alacritty", ["-e"]),
    )
    for name, args in candidates:
        term = which(name)
        if term:
            return [term, *args, "bash", "-c", script]
    return None


class FaceEnrollDialog(QDialog):
    def __init__(self, ir_dev, parent=None):
        super().__init__(parent)
        self.ir_dev = ir_dev
        self.camera_worker = None
        self.command_worker = None
        self.list_output = ""
        self.setWindowTitle("Enrol new face / Új arc rögzítése — IR kamera")
        self.setMinimumWidth(420)

        lay = QVBoxLayout(self)
        self.preview = QLabel("Starting camera... / Kamera indítása...")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(384, 288)
        self.preview.setStyleSheet("background: #111; color: #aaa; border-radius: 6px;")
        self.preview.setWordWrap(True)
        lay.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignCenter)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Profile name / Profil neve (pl. Alap, Szemüveg)")
        lay.addWidget(self.name_edit)

        self.status_lbl = QLabel(
            "Centre yourself, then click Enrol. / Helyezkedj középre, majd kattints a Rögzítésre."
        )
        self.status_lbl.setStyleSheet("color: #aaa; font-size: 11px;")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        self.btn_go = QPushButton("Start enrolment / Rögzítés indítása")
        self.btn_go.setStyleSheet("font-weight: bold; padding: 6px;")
        self.btn_go.clicked.connect(self._start_enroll)
        self.btn_cancel = QPushButton("Cancel / Mégse")
        self.btn_cancel.clicked.connect(self._cancel_or_reject)
        btns.addWidget(self.btn_go)
        btns.addWidget(self.btn_cancel)
        lay.addLayout(btns)

        self._open_camera()

    def _open_camera(self):
        # Never run two captures on the same device: if the previous
        # worker is still stopping, keep it (frames still arrive here)
        # instead of opening a second one that races it for the camera.
        existing = self.camera_worker
        if existing is not None and existing.isRunning():
            if not existing.stopping:
                return
            if not self._stop_camera():
                return
        worker = CameraWorker(self.ir_dev, self)
        self.camera_worker = worker
        worker.frame_ready.connect(
            lambda image, w=worker: self._show_frame(image) if self.camera_worker is w else None
        )
        worker.failed.connect(
            lambda message, w=worker: self._camera_failed(message) if self.camera_worker is w else None
        )
        worker.start()

    def _show_frame(self, image):
        pix = QPixmap.fromImage(image).scaled(
            self.preview.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview.setPixmap(pix)

    def _camera_failed(self, message):
        self.preview.setPixmap(QPixmap())
        self.preview.setText(message)
        self.status_lbl.setText(message)

    def _stop_camera(self):
        # Keep the reference when the worker does not stop in time, so
        # a retry stops the same worker instead of believing the camera
        # is free while the preview still holds it (which would race
        # Howdy enrolment/authentication for the device).
        worker = self.camera_worker
        if stop_camera_worker(worker):
            self.camera_worker = None
            return True
        return False

    def _set_enrolling(self, enrolling):
        self.btn_go.setEnabled(not enrolling)
        # Cancel stays available so a hidden/stuck auth prompt can be
        # abandoned without killing the whole application.
        self.btn_cancel.setEnabled(True)
        self.name_edit.setEnabled(not enrolling)

    def _cancel_or_reject(self):
        if self.command_worker is not None and self.command_worker.isRunning():
            self.status_lbl.setText(
                "Cancelling enrolment... / Rögzítés megszakítása..."
            )
            self.command_worker.cancel()
            return
        self.reject()

    def _start_enroll(self):
        if self.command_worker is not None and self.command_worker.isRunning():
            return
        name, label_error = validate_face_label(self.name_edit.text())
        user = current_username()
        user_error = validate_username(user)
        if label_error or user_error:
            self.status_lbl.setText(label_error or user_error)
            return
        self._set_enrolling(True)
        self.status_lbl.setText("Releasing camera... / Kamera elengedése...")
        if not self._stop_camera():
            self._set_enrolling(False)
            self.status_lbl.setText(
                "Camera did not stop in time; enrolment was not started. / "
                "A kamera nem állt le időben; a rögzítés nem indult el."
            )
            return
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Enrolling...\nLook at the camera! / Rögzítés folyamatban...\nNézz a kamerába!")
        self.status_lbl.setText(
            "Waiting for authentication/Howdy (camera released for face "
            "authentication; Cancel is available)... / Várakozás a "
            "hitelesítésre/Howdyra (a kamera felszabadítva az "
            "arcfelismeréshez; a Mégse gomb használható)..."
        )
        # One pkexec prompt for enrolment + refreshed list.
        script = build_howdy_add_script(user, name)
        self._name = name
        self.command_worker = CommandWorker(
            ["pkexec", "bash", "-c", script], timeout=FACE_ENROLL_TIMEOUT, parent=self
        )
        self.command_worker.done.connect(self._enroll_done)
        self.command_worker.start()

    def _enroll_done(self, rc, stdout, stderr, timed_out):
        self.command_worker = None
        self._set_enrolling(False)
        if rc == 0:
            self.list_output = stdout.split("---LIST---")[-1]
            QMessageBox.information(
                self, "Done / Kész",
                f"Face profile saved / Arcprofil elmentve: {self._name}",
            )
            self.accept()
        elif is_auth_cancelled(rc, stderr):
            # Cancelling pkexec cannot guarantee a root Howdy child that
            # already started was stopped; say so honestly instead of
            # claiming nothing was saved.
            message = (
                "Enrolment cancelled. If authentication had already "
                "succeeded, a profile may still have been saved; use "
                "Refresh in the main window to check. / A rögzítés "
                "megszakítva. Ha a hitelesítés már sikerült, a profil "
                "még elmentődhetett; a főablak Frissítés gombjával "
                "ellenőrizheted."
            )
            self.status_lbl.setText(message)
            self._open_camera()
        else:
            message = truncate_message(
                stderr or stdout or "Enrolment failed / Sikertelen rögzítés."
            )
            self.status_lbl.setText(message)
            QMessageBox.warning(self, "Error / Hiba", message)
            self._open_camera()

    def _can_close(self):
        if self.command_worker is not None and self.command_worker.isRunning():
            self.status_lbl.setText(
                "Enrolment is still running; wait or use Cancel. / "
                "A rögzítés még fut; várj vagy használd a Mégse gombot."
            )
            return False
        if not self._stop_camera():
            self.status_lbl.setText(
                "Camera is still stopping; try closing again in a "
                "moment. / A kamera még leállás alatt van; próbáld újra "
                "a bezárást egy pillanat múlva."
            )
            return False
        return True

    def closeEvent(self, event):
        if not self._can_close():
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self):
        if not self._can_close():
            return
        super().reject()


class BiometricsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ir_dev, self.ir_name = detect_ir_camera()
        self.has_fp = False
        self.fingerprint_probe_done = False
        self.has_tpm = detect_tpm()
        self.global_howdy = detect_global_howdy_pam()
        self.pam_targets = resolve_pam_targets()
        self.pam_checks = {}
        self._controls = []
        self._command_worker = None
        self._probe_worker = None
        self.camera_worker = None
        self._pending_fingerprint_rebuild = False
        self._camera_failed_message = None
        self._howdy_install_launched = False
        self._closing = False
        self._saved_certainty = self._read_certainty()
        self._root_layout = QVBoxLayout(self)
        self._build_ui()
        self._probe_fingerprint_async()

    # ---------- UI construction ----------
    def _register_control(self, widget):
        self._controls.append(widget)
        return widget

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            child_layout = item.layout()
            if widget is not None:
                widget.deleteLater()
            elif child_layout is not None:
                self._clear_layout(child_layout)

    def _build_ui(self, preserve=None):
        preserve = preserve or {}
        # Resolve on every rebuild: Mint 27 lock is /etc/pam.d/cinnamon,
        # older Cinnamon may use cinnamon-screensaver as the alternative.
        self.pam_targets = resolve_pam_targets()
        # Re-read global state on every rebuild so the warning never
        # shows a stale package-global line (or misses a restored one).
        self.global_howdy = detect_global_howdy_pam()
        show_preview = bool(self.ir_dev and shutil.which("howdy"))
        if not show_preview:
            self._stop_live_camera()
        # With a preview, keep the running camera worker across the
        # rebuild: stopping/restarting it on every rebuild (fingerprint
        # probe, PAM save) flickered, repeated open warnings and could
        # race the old capture.  Frames go to the new label because
        # _show_live_frame looks up self.live at delivery time.
        self._clear_layout(self._root_layout)
        self._controls = []
        self.pam_checks = {}
        lay = self._root_layout
        lay.setSpacing(10)

        # A /dev/tpm* node proves presence, not that a TPM 2.0 is active.
        tpm_txt = "TPM: Detected / Észlelve" if self.has_tpm else "TPM: Not detected / Nem észlelhető"
        ir_txt = f"IR camera / kamera: {self.ir_dev}" if self.ir_dev else "IR camera / kamera: None / Nincs"
        if not self.fingerprint_probe_done:
            fp_txt = "Fingerprint / Ujjlenyomat: Checking... / Ellenőrzés..."
        elif self.has_fp:
            fp_txt = "Fingerprint / Ujjlenyomat: Available / Elérhető"
        else:
            fp_txt = "Fingerprint / Ujjlenyomat: None / Nincs"
        self.hardware_status = QLabel(f"{ir_txt}  |  {fp_txt}  |  {tpm_txt}")
        self.hardware_status.setStyleSheet("color: #aaa; font-size: 11px;")
        self.hardware_status.setWordWrap(True)
        lay.addWidget(self.hardware_status)

        status_row = QHBoxLayout()
        self.operation_status = QLabel(preserve.get("status", "Ready / Kész"))
        self.operation_status.setStyleSheet("color: #9fd3a8; font-size: 12px;")
        self.operation_status.setWordWrap(True)
        status_row.addWidget(self.operation_status, 1)
        self.btn_cancel_operation = QPushButton("Cancel operation / Művelet megszakítása")
        self.btn_cancel_operation.setEnabled(False)
        self.btn_cancel_operation.clicked.connect(self._cancel_operation)
        status_row.addWidget(self.btn_cancel_operation)
        lay.addLayout(status_row)

        if self.ir_dev:
            gb_face = QGroupBox(f"Face recognition / Arcfelismerés (Howdy — {self.ir_dev})")
            fl = QVBoxLayout(gb_face)
            if not shutil.which("howdy"):
                self.btn_install_howdy = self._register_control(QPushButton(
                    "Install and set up Howdy / Arcfelismerés (Howdy) telepítése és beállítása"
                ))
                self.btn_install_howdy.clicked.connect(self._install_howdy)
                fl.addWidget(self.btn_install_howdy)
            else:
                self.live = QLabel(
                    self._camera_failed_message
                    or "Starting IR preview... / IR élőkép indítása..."
                )
                self.live.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.live.setFixedHeight(180)
                self.live.setStyleSheet("background:#111;color:#aaa;border-radius:6px;")
                self.live.setWordWrap(True)
                fl.addWidget(self.live)

                self.face_list = self._register_control(QListWidget())
                self.face_list.setMaximumHeight(90)
                preserved_faces = preserve.get("faces") or []
                if preserved_faces:
                    for face_id, display in preserved_faces:
                        item = QListWidgetItem(display)
                        if face_id:
                            item.setData(Qt.ItemDataRole.UserRole, face_id)
                        self.face_list.addItem(item)
                else:
                    self.face_list.addItem(
                        "Click Refresh to view saved faces (authentication required). / "
                        "Kattints a Frissítés gombra a mentett arcokhoz "
                        "(hitelesítés szükséges)."
                    )
                fl.addWidget(self.face_list)

                row = QHBoxLayout()
                self.btn_add_face = self._register_control(
                    QPushButton("+ Enrol new face / Új arc rögzítése")
                )
                self.btn_add_face.clicked.connect(self._add_face)
                self.btn_del_face = self._register_control(QPushButton("Delete / Törlés"))
                self.btn_del_face.clicked.connect(self._del_face)
                self.btn_refresh_faces = self._register_control(
                    QPushButton("Refresh / Frissítés")
                )
                self.btn_refresh_faces.clicked.connect(
                    lambda: self._refresh_faces(use_pkexec=True)
                )
                row.addWidget(self.btn_add_face)
                row.addWidget(self.btn_del_face)
                row.addWidget(self.btn_refresh_faces)
                fl.addLayout(row)

                crow = QHBoxLayout()
                crow.addWidget(QLabel(
                    "Recognition threshold / Felismerési küszöb (certainty):"
                ))
                self.cert_spin = self._register_control(QDoubleSpinBox())
                self.cert_spin.setRange(CERTAINTY_MIN, CERTAINTY_MAX)
                self.cert_spin.setSingleStep(0.1)
                self.cert_spin.setDecimals(1)
                self.cert_spin.setValue(preserve.get("certainty", self._saved_certainty))
                self.cert_spin.valueChanged.connect(self._certainty_changed)
                crow.addWidget(self.cert_spin)
                self.btn_save_certainty = self._register_control(
                    QPushButton("Save threshold / Küszöb mentése")
                )
                self.btn_save_certainty.clicked.connect(self._save_certainty)
                crow.addWidget(self.btn_save_certainty)
                crow.addStretch()
                fl.addLayout(crow)
                self.certainty_status = QLabel("")
                self.certainty_status.setStyleSheet("color: #aaa; font-size: 11px;")
                self.certainty_status.setWordWrap(True)
                fl.addWidget(self.certainty_status)
                self._certainty_changed(self.cert_spin.value())
            lay.addWidget(gb_face)

        if self.has_fp:
            gb_fp = QGroupBox("Fingerprint reader / Ujjlenyomat-olvasó (fprintd)")
            fpl = QHBoxLayout(gb_fp)
            self.finger_cb = self._register_control(QComboBox())
            self.finger_cb.addItems([
                "right-index-finger", "left-index-finger",
                "right-thumb", "left-thumb", "right-middle-finger",
            ])
            btn_enr = self._register_control(QPushButton("+ Enrol finger / Ujj rögzítése"))
            btn_enr.clicked.connect(self._enroll_fp)
            btn_clr = self._register_control(QPushButton("Delete all / Összes törlése"))
            btn_clr.clicked.connect(self._clear_fp)
            fpl.addWidget(self.finger_cb)
            fpl.addWidget(btn_enr)
            fpl.addWidget(btn_clr)
            lay.addWidget(gb_fp)

        # Show PAM controls whenever there is something to manage, even
        # if no device is currently detected: otherwise an existing
        # global/own line could not be removed from this app at all.
        show_pam = bool(
            self.ir_dev or self.has_fp or self.global_howdy
            or self._has_existing_pam_biometric()
        )
        if not (self.ir_dev or self.has_fp):
            lay.addWidget(QLabel(
                "No supported biometric device found. / "
                "Nem található támogatott biometrikus eszköz ezen a gépen."
            ))
        if show_pam:
            gb_pam = QGroupBox(
                "Where should biometric unlock be active? / "
                "Hol legyen aktív a biometrikus azonosítás?"
            )
            pl = QVBoxLayout(gb_pam)
            if self.global_howdy:
                global_paths = ", ".join(sorted(self.global_howdy))
                self.global_pam_warning = QLabel(
                    "⚠ Package-global Howdy is currently active in "
                    f"{global_paths}. Until you press Save and approve the "
                    "password prompt, face authentication may also work for "
                    "sudo and other services using common-auth; the checkboxes "
                    "below are the scoped selection to migrate to, not the "
                    "current state. Saving removes the global Howdy line and "
                    "keeps Howdy only in the selected targets. A Howdy package "
                    "update or pam-auth-update may restore the global line; "
                    "check here again after such an update.\n"
                    "⚠ A Howdy csomag globális sora jelenleg aktív itt: "
                    f"{global_paths}. Amíg nem nyomsz Mentést és nem hagyod jóvá "
                    "a jelszókérést, az arcfelismerés sudohoz és más, "
                    "common-authot használó szolgáltatáshoz is működhet; az "
                    "alábbi jelölőnégyzetek a célzott, migrálás utáni "
                    "beállítást mutatják, nem a jelenlegi állapotot. Mentéskor "
                    "a globális Howdy-sor kikerül, és csak a kiválasztott "
                    "célokban marad arcfelismerés. Howdy-csomagfrissítés vagy "
                    "pam-auth-update visszaállíthatja a globális sort; ilyen "
                    "frissítés után ellenőrizd újra itt."
                )
                self.global_pam_warning.setWordWrap(True)
                self.global_pam_warning.setStyleSheet(
                    "color: #ffd479; border: 1px solid #8a6d2f; "
                    "border-radius: 6px; padding: 8px;"
                )
                pl.addWidget(self.global_pam_warning)
            preserved_checks = preserve.get("pam_checks", {})
            for key, value in self.pam_targets.items():
                label = pam_target_label(key, value)
                files = pam_target_files(value)
                missing = [path for path in files if not os.path.isfile(path)]
                suffix = f" [{files[0]}]"
                if missing:
                    suffix += " — target missing / célfájl hiányzik"
                if self.global_howdy and key == "sudo":
                    suffix += " — currently global until Save / mentésig globálisan aktív"
                cb = self._register_control(QCheckBox(label + suffix))
                cb.setChecked(pam_checkbox_initial_state(
                    key,
                    files,
                    global_active=bool(self.global_howdy),
                    preserved=preserved_checks.get(key),
                    missing=bool(missing),
                ))
                cb.setEnabled(not missing)
                candidates = pam_target_files(PAM_TARGET_CANDIDATES[key])
                cb.setToolTip(
                    ("Missing / Hiányzik: " + ", ".join(candidates))
                    if missing else files[0]
                )
                self.pam_checks[key] = cb
                pl.addWidget(cb)

            self.btn_save_pam = self._register_control(QPushButton(
                "Save / Mentés (PAM beállítások alkalmazása)"
            ))
            self.btn_save_pam.setStyleSheet("font-weight: bold; padding: 6px;")
            self.btn_save_pam.clicked.connect(self._save_pam)
            pl.addWidget(self.btn_save_pam)
            lay.addWidget(gb_pam)

        lay.addStretch()
        if self.ir_dev and shutil.which("howdy"):
            self._start_live_camera()
            # Deliberately do not auto-run `howdy list` at startup.  The
            # model metadata is root-protected, an unprivileged read can
            # fail or stall in Howdy imports, and the old startup refresh
            # disabled every control (including Refresh itself).  Explicit
            # Refresh performs one bounded, cancellable pkexec read.

    def _has_existing_pam_biometric(self):
        for value in self.pam_targets.values():
            files = pam_target_files(value)
            if (
                pam_has_own_line(files)
                or pam_has_manual_module(files, "pam_howdy.so")
                or pam_has_manual_module(files, "pam_fprintd.so")
            ):
                return True
        return False

    def _probe_fingerprint_async(self):
        if not shutil.which("fprintd-list"):
            # UI was already built without fingerprint controls; a full
            # rebuild here only restarted the camera for nothing.
            self.fingerprint_probe_done = True
            self._fingerprint_probe_done(1, "", "fprintd-list missing", False)
            return
        user = current_username()
        if validate_username(user):
            self.fingerprint_probe_done = True
            self._fingerprint_probe_done(1, "", "invalid user", False)
            return
        self._probe_worker = CommandWorker(
            ["fprintd-list", user], timeout=10, parent=self
        )
        self._probe_worker.done.connect(self._fingerprint_probe_done)
        self._probe_worker.start()

    def _fingerprint_probe_done(self, rc, stdout, stderr, timed_out):
        self._probe_worker = None
        if self._closing:
            return
        self.fingerprint_probe_done = True
        output = stdout + stderr
        self.has_fp = rc == 0 and not any(
            phrase in output
            for phrase in (
                "No devices available",
                "No devices found",
                "no devices",
            )
        )
        if not self.has_fp:
            if hasattr(self, "hardware_status"):
                text = self.hardware_status.text().replace(
                    "Checking... / Ellenőrzés...", "None / Nincs"
                )
                self.hardware_status.setText(text)
            return
        # Rebuild once so fingerprint controls/PAM state are accurate.  If
        # a user operation is running, defer until it ends rather than
        # replacing widgets underneath its callback.
        if self._command_worker is None or not self._command_worker.isRunning():
            self._rebuild_preserving_state()
        else:
            self._pending_fingerprint_rebuild = True

    def _rebuild_preserving_state(self, pam_checks=None):
        # pam_checks overrides the preserved selection after a PAM save,
        # so checkboxes reflect the verified scoped state (including a
        # manual line the user unchecked but that is still active),
        # not merely what was ticked before saving.
        preserve = {
            "pam_checks": (
                dict(pam_checks)
                if pam_checks is not None
                else {key: cb.isChecked() for key, cb in self.pam_checks.items()}
            ),
        }
        if hasattr(self, "cert_spin"):
            preserve["certainty"] = self.cert_spin.value()
        if hasattr(self, "face_list"):
            faces = []
            for index in range(self.face_list.count()):
                item = self.face_list.item(index)
                faces.append((item.data(Qt.ItemDataRole.UserRole), item.text()))
            # A placeholder has no ID; only preserve real profiles.
            if any(face_id for face_id, _display in faces):
                preserve["faces"] = faces
        if hasattr(self, "operation_status"):
            preserve["status"] = self.operation_status.text()
        self._build_ui(preserve=preserve)

    # ---------- busy/status/async command plumbing ----------
    def _set_status(self, message, error=False):
        if hasattr(self, "operation_status"):
            self.operation_status.setText(message)
            self.operation_status.setStyleSheet(
                "color: #ff9c9c; font-size: 12px;" if error
                else "color: #9fd3a8; font-size: 12px;"
            )

    def _set_busy(self, busy, cancellable=True):
        for control in self._controls:
            # Missing PAM targets stay disabled even after an operation.
            if control in self.pam_checks.values():
                key = next(k for k, v in self.pam_checks.items() if v is control)
                files = pam_target_files(self.pam_targets[key])
                control.setEnabled(
                    not busy and all(os.path.isfile(path) for path in files)
                )
            else:
                control.setEnabled(not busy)
        if hasattr(self, "btn_cancel_operation"):
            self.btn_cancel_operation.setEnabled(busy and cancellable)
        if not busy and hasattr(self, "cert_spin"):
            self._certainty_changed(self.cert_spin.value())

    def _cancel_operation(self):
        worker = self._command_worker
        if worker is not None and worker.isRunning():
            self._set_status(
                "Cancelling operation... / Művelet megszakítása...", error=True
            )
            if hasattr(self, "btn_cancel_operation"):
                self.btn_cancel_operation.setEnabled(False)
            worker.cancel()

    def _run_async(
        self, cmd, busy_message, callback, timeout=COMMAND_TIMEOUT,
        release_camera_for_auth=False, cancellable=True,
    ):
        if self._command_worker is not None and self._command_worker.isRunning():
            self._set_status(
                "Another operation is already running; cancel it or wait. / "
                "Egy másik művelet már fut; szakítsd meg vagy várj.",
                error=True,
            )
            return False

        camera_released = False
        if release_camera_for_auth and self.camera_worker is not None:
            # Critical with package-global Howdy: pkexec authentication may
            # itself invoke Howdy through common-auth.  If the live preview
            # keeps /dev/video* open, face authentication can wait/fail and
            # the password dialog may appear stuck.  Release the camera
            # before pkexec and restart preview afterwards.
            self._set_status(
                "Releasing IR camera for authentication... / "
                "IR kamera felszabadítása a hitelesítéshez..."
            )
            if not self._stop_live_camera():
                self._set_status(
                    "IR camera did not stop in time; operation was not started. / "
                    "Az IR kamera nem állt le időben; a művelet nem indult el.",
                    error=True,
                )
                self._start_live_camera()
                return False
            camera_released = True
            if hasattr(self, "live"):
                self.live.setPixmap(QPixmap())
                self.live.setText(
                    "Preview paused for authentication / "
                    "Előkép szünetel a hitelesítés alatt"
                )

        self._set_busy(True, cancellable=cancellable)
        self._set_status(busy_message)
        worker = CommandWorker(cmd, timeout=timeout, parent=self)
        self._command_worker = worker

        def finished(rc, stdout, stderr, timed_out):
            if self._command_worker is worker:
                self._command_worker = None
            self._set_busy(False)
            try:
                callback(rc, stdout, stderr, timed_out)
            except Exception as exc:  # Never leave the UI in a busy state.
                self._set_status(
                    f"Internal UI error / Belső felületi hiba: {exc}", error=True
                )
            finally:
                if camera_released and self.ir_dev and shutil.which("howdy"):
                    self._start_live_camera(force=True)
                worker.deleteLater()
            if self._pending_fingerprint_rebuild:
                self._pending_fingerprint_rebuild = False
                self._rebuild_preserving_state()

        worker.done.connect(finished)
        worker.start()
        return True

    def _show_command_error(self, title, stdout, stderr):
        message = truncate_message(
            (stderr or stdout or "Operation failed / Sikertelen művelet.").strip()
        )
        self._set_status(message, error=True)
        QMessageBox.warning(self, title, message)
        return message

    # ---------- camera ----------
    def _start_live_camera(self, force=False):
        if not hasattr(self, "live") or not self.ir_dev:
            return
        existing = self.camera_worker
        if existing is not None and existing.isRunning():
            # Idempotent: a rebuild or an auth-release restart must not
            # stop and reopen a healthy preview (double open, repeated
            # backend warnings, capture race).
            if not existing.stopping:
                return
            if not self._stop_live_camera():
                return
        elif existing is not None:
            self.camera_worker = None
            if self._camera_failed_message and not force:
                # Do not retry a failed preview on every rebuild; an
                # explicit user operation (force) may try again.
                self.live.setPixmap(QPixmap())
                self.live.setText(self._camera_failed_message)
                return
        worker = CameraWorker(self.ir_dev, self)
        self.camera_worker = worker
        worker.frame_ready.connect(
            lambda image, w=worker: self._show_live_frame(image) if self.camera_worker is w else None
        )
        worker.failed.connect(
            lambda message, w=worker: self._live_camera_failed(message) if self.camera_worker is w else None
        )
        worker.start()

    def _show_live_frame(self, image):
        if not hasattr(self, "live"):
            return
        self._camera_failed_message = None
        pix = QPixmap.fromImage(image).scaled(
            self.live.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.live.setPixmap(pix)

    def _live_camera_failed(self, message):
        self._camera_failed_message = message
        if hasattr(self, "live"):
            self.live.setPixmap(QPixmap())
            self.live.setText(message)

    def _stop_live_camera(self):
        # Keep the reference on timeout (see FaceEnrollDialog): the
        # camera is not free until this worker actually stops.
        worker = self.camera_worker
        if stop_camera_worker(worker):
            self.camera_worker = None
            return True
        return False

    def request_close(self):
        """True when the window may close; called by the main window.

        QMainWindow delivers closeEvent only to itself, never to its
        central widget, so the old widget closeEvent guard (operation
        running / camera release) never ran on a real window close.
        """
        if self._command_worker is not None and self._command_worker.isRunning():
            self._set_status(
                "An operation is still running; cancel it or wait "
                "before closing. / Egy művelet még fut; szakítsd meg "
                "vagy várj a bezárás előtt.",
                error=True,
            )
            return False
        if self._probe_worker is not None and self._probe_worker.isRunning():
            self._probe_worker.cancel()
        if not self._stop_live_camera():
            self._set_status(
                "IR camera is still stopping; try closing again in a "
                "moment. / Az IR kamera még leállás alatt van; próbáld "
                "újra a bezárást egy pillanat múlva.",
                error=True,
            )
            return False
        self._closing = True
        return True

    def closeEvent(self, event):
        if not self.request_close():
            event.ignore()
            return
        super().closeEvent(event)

    # ---------- Howdy install / faces ----------
    def _run_in_terminal(self, script):
        cmd = terminal_command(script)
        if not cmd:
            self._show_command_error(
                "Error / Hiba", "",
                "No terminal emulator found / Nem található terminálprogram.",
            )
            return False
        try:
            # Own session: closing this app must not SIGHUP an
            # installation terminal halfway through apt.
            subprocess.Popen(cmd, start_new_session=True)
        except OSError as exc:
            self._show_command_error("Error / Hiba", "", str(exc))
            return False
        self._set_status(
            "Installation terminal opened. / A telepítő terminál megnyílt."
        )
        return True

    def _install_howdy(self):
        msg = (
            "Howdy on Linux Mint 27 / Ubuntu 26.04 is installed from a COMMUNITY PPA "
            "(ppa:ubuntuhandbook1/howdy). This is NOT an official Howdy or Linux Mint package.\n\n"
            "A Howdy Linux Mint 27 / Ubuntu 26.04 alatt KÖZÖSSÉGI PPA-ból "
            "(ppa:ubuntuhandbook1/howdy) települ. Ez NEM hivatalos Howdy- vagy Linux Mint-csomag.\n\n"
            "A terminal will open and show every step. / Terminál nyílik, minden lépés látható lesz.\n"
            "Continue? / Folytatod?"
        )
        if self._howdy_install_launched:
            msg += (
                "\n\nAn installation terminal was already opened; "
                "opening another can race apt/dpkg. / Már megnyílt egy "
                "telepítő terminál; egy újabb ütközhet az apt/dpkg "
                "folyamattal."
            )
        ans = QMessageBox.question(
            self, "Community PPA / Közösségi PPA", msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            script = build_howdy_install_script(self.ir_dev)
        except ValueError as exc:
            self._show_command_error("Error / Hiba", "", str(exc))
            return
        if self._run_in_terminal(script):
            self._howdy_install_launched = True

    def _populate_faces(self, text, empty_message=None):
        """Populate the list and return the number of parsed profiles."""
        if not hasattr(self, "face_list"):
            return 0
        self.face_list.clear()
        faces = parse_face_list(text)
        for face_id, display in faces:
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, face_id)
            self.face_list.addItem(item)
        if not faces:
            self.face_list.addItem(
                empty_message or "No face enrolled yet. / Nincs még rögzített arc."
            )
        return len(faces)

    def _refresh_faces(self, use_pkexec=True):
        if not hasattr(self, "face_list"):
            return
        user = current_username()
        if validate_username(user):
            self._show_command_error("Error / Hiba", "", validate_username(user))
            return
        cmd = (["pkexec"] if use_pkexec else []) + ["howdy", "-U", user, "list"]

        def done(rc, stdout, stderr, timed_out):
            if rc == 0:
                count = self._populate_faces(stdout)
                if count:
                    self._set_status(
                        f"Face list refreshed: {count} profile(s). / "
                        f"Az arclista frissült: {count} profil."
                    )
                elif re.search(
                    r"no (face )?models|no faces|known face models", stdout, re.I
                ):
                    self._set_status(
                        "Face list refreshed: no profiles. / "
                        "Az arclista frissült: nincs profil."
                    )
                else:
                    # Do not silently claim an empty list if a future Howdy
                    # version changes its output format.
                    detail = (stdout or stderr or "").strip()
                    self._populate_faces(
                        "",
                        "Howdy returned an unrecognised face list. / "
                        "A Howdy felismerhetetlen arclistát adott vissza.",
                    )
                    self._show_command_error(
                        "Error / Hiba", "",
                        "Could not parse Howdy face list. / "
                        "Nem sikerült értelmezni a Howdy arclistáját."
                        + (f"\n{detail[:1000]}" if detail else ""),
                    )
            elif is_auth_cancelled(rc, stderr):
                self._set_status(
                    "Face-list refresh cancelled. / Az arclista frissítése megszakítva.",
                    error=True,
                )
            elif timed_out:
                self._show_command_error(
                    "Error / Hiba", stdout,
                    (stderr or "").strip()
                    + "\nAuthentication/list did not finish in time. Check for "
                    "a hidden password dialog, then try Refresh again. / "
                    "A hitelesítés/lista nem fejeződött be időben. Ellenőrizd, "
                    "nincs-e rejtett jelszóablak, majd próbáld újra a Frissítést.",
                )
            elif not use_pkexec:
                self._populate_faces(
                    "",
                    "Click Refresh to view saved faces (authentication required). / "
                    "Kattints a Frissítés gombra a mentett arcokhoz "
                    "(hitelesítés szükséges).",
                )
                self._set_status(
                    "Face list needs Refresh/authentication. / "
                    "Az arclistához Frissítés/hitelesítés kell.",
                    error=True,
                )
            else:
                # Keep any previously shown profiles instead of replacing
                # them with a misleading empty list on auth failure.
                self._show_command_error("Error / Hiba", stdout, stderr)

        self._run_async(
            cmd,
            "Waiting for authentication, then refreshing face list "
            f"(max {FACE_REFRESH_TIMEOUT} s; Cancel is available)... / "
            "Várakozás a hitelesítésre, majd arclista frissítése "
            f"(max. {FACE_REFRESH_TIMEOUT} mp; a megszakítás használható)...",
            done,
            timeout=FACE_REFRESH_TIMEOUT if use_pkexec else 15,
            release_camera_for_auth=use_pkexec,
        )

    def _add_face(self):
        if self._command_worker is not None and self._command_worker.isRunning():
            self._set_status(
                "Another operation is already running. / Egy másik művelet már fut.",
                error=True,
            )
            return
        self._set_status("Releasing camera... / Kamera elengedése...")
        if not self._stop_live_camera():
            self._set_status(
                "Camera did not stop in time; enrolment was not started. / "
                "A kamera nem állt le időben; a rögzítés nem indult el.",
                error=True,
            )
            self._start_live_camera()
            return
        dlg = FaceEnrollDialog(self.ir_dev, self)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                count = self._populate_faces(
                    getattr(dlg, "list_output", ""),
                    "Face saved; click Refresh to view profiles. / "
                    "Arc elmentve; a profilokhoz kattints a Frissítésre.",
                )
                self._set_status(
                    "Face profile saved. / Arcprofil elmentve."
                    if count else
                    "Face profile saved; Refresh to verify the list. / "
                    "Arcprofil elmentve; Frissítéssel ellenőrizheted a listát."
                )
        finally:
            self._start_live_camera(force=True)

    def _del_face(self):
        item = self.face_list.currentItem() if hasattr(self, "face_list") else None
        if not item:
            self._set_status(
                "Select a face profile first. / Előbb jelölj ki egy arcprofilt.",
                error=True,
            )
            return
        fid = item.data(Qt.ItemDataRole.UserRole)
        if not fid:
            match = re.match(r"^\s*(\d+)\b", item.text())
            fid = match.group(1) if match else ""
        if not str(fid).isdigit():
            self._set_status(
                "Select a saved face profile first. / Előbb jelölj ki egy mentett arcprofilt.",
                error=True,
            )
            return
        user = current_username()
        if validate_username(user):
            self._show_command_error("Error / Hiba", "", validate_username(user))
            return
        answer = QMessageBox.question(
            self,
            "Delete face / Arc törlése",
            f"Delete this face profile? / Törlöd ezt az arcprofilt?\n{item.text()}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        # Delete + list in one pkexec prompt.
        script = build_howdy_remove_script(user, fid)

        def done(rc, stdout, stderr, timed_out):
            if rc == 0:
                self._populate_faces(
                    stdout.split("---LIST---")[-1],
                    "Face deleted; click Refresh to view profiles. / "
                    "Arc törölve; a profilokhoz kattints a Frissítésre.",
                )
                self._set_status("Face deleted. / Arc törölve.")
                QMessageBox.information(self, "Done / Kész", "Face deleted. / Arc törölve.")
            elif is_auth_cancelled(rc, stderr):
                self._set_status(
                    "Face deletion cancelled; Refresh to verify. / "
                    "Az arctörlés megszakítva; Frissítéssel ellenőrizheted.",
                    error=True,
                )
            else:
                self._show_command_error("Error / Hiba", stdout, stderr)

        self._run_async(
            ["pkexec", "bash", "-c", script],
            "Waiting for authentication, then deleting face... / "
            "Várakozás a hitelesítésre, majd arc törlése...",
            done,
            timeout=PKEXEC_TIMEOUT,
            release_camera_for_auth=True,
        )

    # ---------- certainty ----------
    def _read_certainty(self):
        value = read_howdy_config()["certainty"]
        return CERTAINTY_DEFAULT if value is None else value

    def _certainty_changed(self, value):
        if not hasattr(self, "certainty_status"):
            return
        changed = abs(float(value) - self._saved_certainty) > 0.0001
        if not (CERTAINTY_MIN <= self._saved_certainty <= CERTAINTY_MAX):
            # Config value outside the supported band: the spin box
            # clamps it, so say what is really saved instead of
            # pretending the clamped value is the saved one.
            text = (
                f"Saved threshold {self._saved_certainty:.1f} is outside "
                f"the supported {CERTAINTY_MIN:.1f}-{CERTAINTY_MAX:.1f} "
                "range; saving writes the shown value. / A mentett "
                f"küszöb ({self._saved_certainty:.1f}) a támogatott "
                f"{CERTAINTY_MIN:.1f}-{CERTAINTY_MAX:.1f} tartományon "
                "kívül van; mentéskor a mutatott érték íródik be."
            )
        elif changed:
            text = (
                "Threshold changed but not saved yet. / "
                "A küszöb módosult, de még nincs elmentve."
            )
        else:
            text = f"Saved threshold / Mentett küszöb: {self._saved_certainty:.1f}"
        self.certainty_status.setText(text)
        if hasattr(self, "btn_save_certainty"):
            busy = self._command_worker is not None and self._command_worker.isRunning()
            self.btn_save_certainty.setEnabled(changed and not busy)

    def _save_certainty(self):
        try:
            value = validate_certainty(self.cert_spin.value())
            script = build_certainty_patch_script(value)
        except ValueError as exc:
            self._show_command_error("Error / Hiba", "", str(exc))
            return

        def done(rc, stdout, stderr, timed_out):
            result = parse_json_result(stdout)
            if rc == 0 and result and abs(float(result.get("certainty", -1)) - value) < 0.0001:
                self._saved_certainty = value
                self._certainty_changed(value)
                self._set_status(
                    f"Certainty saved and verified: {value:.1f} / "
                    f"A certainty mentve és visszaellenőrizve: {value:.1f}"
                )
                QMessageBox.information(
                    self, "Done / Kész",
                    f"Certainty saved and verified: {value:.1f}\n"
                    f"A certainty mentve és visszaellenőrizve: {value:.1f}",
                )
            elif is_auth_cancelled(rc, stderr):
                self._saved_certainty = self._read_certainty()
                self._certainty_changed(self.cert_spin.value())
                self._set_status(
                    "Certainty save cancelled; nothing was changed. / "
                    "A certainty mentése megszakítva; semmi nem módosult.",
                    error=True,
                )
            else:
                detail = ""
                if result and result.get("error"):
                    detail = str(result["error"])
                self._saved_certainty = self._read_certainty()
                self._certainty_changed(self.cert_spin.value())
                self._show_command_error("Error / Hiba", stdout, detail or stderr)

        self._run_async(
            ["pkexec", "python3", "-c", script],
            "Waiting for authentication, then saving certainty... / "
            "Várakozás a hitelesítésre, majd certainty mentése...",
            done,
            timeout=PKEXEC_TIMEOUT,
            release_camera_for_auth=True,
        )

    # ---------- fingerprint ----------
    def _enroll_fp(self):
        finger = self.finger_cb.currentText()
        if finger not in (
            "right-index-finger", "left-index-finger", "right-thumb",
            "left-thumb", "right-middle-finger",
        ):
            self._show_command_error(
                "Error / Hiba", "", "Unknown finger / Ismeretlen ujj."
            )
            return
        QMessageBox.information(
            self, "Fingerprint / Ujjlenyomat",
            f"Touch the reader repeatedly ({finger}). / Érintsd meg többször az olvasót ({finger})!",
        )

        def done(rc, stdout, stderr, timed_out):
            if rc == 0:
                self._set_status("Fingerprint enrolled. / Ujjlenyomat rögzítve.")
                QMessageBox.information(
                    self, "Done / Kész",
                    truncate_message(stdout) or "Fingerprint enrolled. / Ujjlenyomat rögzítve.",
                )
            else:
                self._show_command_error("Error / Hiba", stdout, stderr)

        self._run_async(
            ["fprintd-enroll", "-f", finger],
            "Enrolling fingerprint... / Ujjlenyomat rögzítése...",
            done,
            timeout=FINGERPRINT_ENROLL_TIMEOUT,
        )

    def _clear_fp(self):
        user = current_username()
        if validate_username(user):
            self._show_command_error("Error / Hiba", "", validate_username(user))
            return
        answer = QMessageBox.question(
            self,
            "Delete fingerprints / Ujjlenyomatok törlése",
            "Delete ALL enrolled fingerprints for this user? / "
            "Törlöd az összes rögzített ujjlenyomatot ehhez a felhasználóhoz?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        def done(rc, stdout, stderr, timed_out):
            if rc == 0:
                self._set_status("Fingerprints deleted. / Ujjlenyomatok törölve.")
                QMessageBox.information(
                    self, "Done / Kész",
                    truncate_message(stdout) or "Fingerprints deleted. / Ujjlenyomatok törölve.",
                )
            else:
                self._show_command_error("Error / Hiba", stdout, stderr)

        self._run_async(
            ["fprintd-delete", user],
            "Deleting fingerprints... / Ujjlenyomatok törlése...",
            done,
            timeout=60,
        )

    # ---------- PAM ----------
    def _save_pam(self):
        # Re-check reality at save time; a package update may have restored
        # the global line since the window opened.
        self.global_howdy = detect_global_howdy_pam()
        self.pam_targets = resolve_pam_targets()
        lines_to_add = []
        module_warnings = []
        if self.ir_dev and shutil.which("howdy"):
            module = preferred_howdy_module(self.global_howdy)
            # A line pointing at a missing .so would verify as text but
            # never authenticate; refuse/warn instead of claiming the
            # scoped target is active.
            module_exists = (
                os.path.isfile(module)
                if "/" in module
                else find_pam_module(module) is not None
            )
            if module_exists:
                lines_to_add.append(f"auth sufficient {module} {PAM_MARKER}")
            else:
                module_warnings.append(
                    f"Howdy PAM module not found ({module}); face lines "
                    "were not added. Reinstall Howdy. / A Howdy PAM-modul "
                    f"nem található ({module}); arcfelismerő sor nem "
                    "került be. Telepítsd újra a Howdyt."
                )
        if self.has_fp:
            if find_pam_module("pam_fprintd.so"):
                lines_to_add.append(
                    f"auth sufficient pam_fprintd.so {PAM_MARKER}"
                )
            else:
                module_warnings.append(
                    "Fingerprint PAM module (pam_fprintd.so) not found; "
                    "fingerprint lines were not added. Install "
                    "libpam-fprintd. / Az ujjlenyomat PAM-modul "
                    "(pam_fprintd.so) nem található; ujjlenyomat-sor nem "
                    "került be. Telepítsd a libpam-fprintd csomagot."
                )

        selected = {key: cb.isChecked() for key, cb in self.pam_checks.items()}
        missing_selected = selected_missing_pam_targets(
            selected, self.pam_targets
        )
        if missing_selected:
            message = (
                "Selected PAM target does not exist; nothing was changed: "
                + ", ".join(missing_selected)
                + "\nA kiválasztott PAM-fájl nem létezik; semmi nem módosult: "
                + ", ".join(missing_selected)
            )
            self._set_status(message, error=True)
            QMessageBox.warning(self, "Error / Hiba", message)
            return
        if any(selected.values()) and not lines_to_add:
            message = (
                "No biometric PAM module is available; nothing was changed.\n"
                "Nincs elérhető biometrikus PAM-modul; semmi nem módosult."
                + ("\n" + "\n".join(module_warnings) if module_warnings else "")
            )
            self._set_status(message, error=True)
            QMessageBox.warning(self, "Error / Hiba", message)
            return

        if self.global_howdy:
            active_labels = [
                pam_target_label(key, self.pam_targets[key])
                for key in self.pam_targets if selected.get(key)
            ]
            inactive_labels = [
                pam_target_label(key, self.pam_targets[key])
                for key in self.pam_targets if not selected.get(key)
            ]
            question = (
                "Migrate global Howdy to scoped targets?\n"
                "Remove global line from: "
                + ", ".join(sorted(self.global_howdy))
                + "\nActive only: "
                + (", ".join(active_labels) or "none")
                + "\nPassword remains: "
                + (", ".join(inactive_labels) or "none")
                + " (unless a manual PAM line exists)"
                + "\nBackup + verification; rollback on failure. "
                "Package updates may restore the global line.\n\n"
                "Átállítod a globális Howdyt célzott célokra?\n"
                "Globális sor törlése innen: "
                + ", ".join(sorted(self.global_howdy))
                + "\nCsak itt lesz aktív: "
                + (", ".join(active_labels) or "sehol")
                + "\nJelszó marad: "
                + (", ".join(inactive_labels) or "nincs")
                + " (kézi PAM-sor kivételével)"
                + "\nMentés + visszaellenőrzés; hiba esetén visszaállítás. "
                "Csomagfrissítés visszaállíthatja a globális sort."
            )
            answer = QMessageBox.question(
                self, "Migrate global Howdy / Globális Howdy átállítása", question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._set_status(
                    "Migration cancelled; global Howdy is still active. / "
                    "Az átállítás megszakítva; a globális Howdy továbbra is aktív."
                )
                return

        try:
            script = build_pam_patch_script(
                selected, lines_to_add, targets=self.pam_targets
            )
        except ValueError as exc:
            self._show_command_error("Error / Hiba", "", str(exc))
            return

        def done(rc, stdout, stderr, timed_out):
            result = parse_json_result(stdout)
            if rc == 0 and result is not None:
                changed = result.get("changed") or []
                unchanged = result.get("unchanged") or []
                manual_active = result.get("manual_active") or []
                manual_remaining = result.get("manual_remaining") or []
                manual_warnings = result.get("manual_warnings") or []
                lines = list(module_warnings)
                if result.get("global_removed"):
                    lines.append(
                        "Global common-auth Howdy line removed and verified / "
                        "A globális common-auth Howdy-sor eltávolítva és visszaellenőrizve: "
                        + ", ".join(result.get("global_changed") or [])
                    )
                else:
                    lines.append(
                        "No global common-auth Howdy line present / "
                        "Nincs globális common-auth Howdy-sor."
                    )
                scoped_active = result.get("scoped_active") or []
                scoped_inactive = result.get("scoped_inactive") or []
                lines.append(
                    "Scoped biometric unlock active / Célzott biometrikus feloldás aktív: "
                    + (", ".join(
                        f"{pam_target_label(key, self.pam_targets[key])} "
                        f"({', '.join(pam_target_files(self.pam_targets[key]))})"
                        for key in scoped_active if key in self.pam_targets
                    ) or "none / sehol")
                )
                lines.append(
                    "Scoped biometric unlock inactive / Célzott biometrikus feloldás inaktív: "
                    + (", ".join(
                        f"{pam_target_label(key, self.pam_targets[key])} "
                        f"({', '.join(pam_target_files(self.pam_targets[key]))})"
                        for key in scoped_inactive if key in self.pam_targets
                    ) or "none / nincs")
                )
                if changed:
                    lines.append("Changed / Módosítva: " + ", ".join(changed))
                if unchanged:
                    lines.append("Already correct / Már rendben volt: " + ", ".join(unchanged))
                if manual_active:
                    lines.append(
                        "Already active via manual PAM line / Már aktív kézi PAM-sorral: "
                        + ", ".join(manual_active)
                    )
                if manual_remaining:
                    lines.append(
                        "Manual PAM line left untouched / Kézi PAM-sor érintetlenül maradt: "
                        + ", ".join(manual_remaining)
                    )
                if manual_warnings:
                    lines.append(
                        "Manual PAM line warning / Kézi PAM-sor figyelmeztetés: "
                        + "; ".join(manual_warnings)
                    )
                message = "\n".join(lines) or (
                    "PAM settings verified. / A PAM-beállítások visszaellenőrizve."
                )
                self.global_howdy = detect_global_howdy_pam()
                QMessageBox.information(
                    self, "Done / Kész", truncate_message(message)
                )
                # Rebuild so the global warning and checkboxes reflect
                # the verified scoped state, not the pre-save ticks
                # (a manual line can keep a target active even when it
                # was unchecked).
                self._rebuild_preserving_state(pam_checks={
                    key: key in scoped_active for key in self.pam_targets
                })
                self._set_status(message)
            elif is_auth_cancelled(rc, stderr):
                self.global_howdy = detect_global_howdy_pam()
                self._rebuild_preserving_state()
                self._set_status(
                    "PAM save cancelled; nothing was changed. / "
                    "A PAM-mentés megszakítva; semmi nem módosult.",
                    error=True,
                )
            else:
                detail = ""
                if result:
                    detail = str(result.get("error") or "")
                    missing = result.get("missing_selected") or []
                    if missing:
                        detail += "\nMissing / Hiányzik: " + ", ".join(missing)
                    rollback_errors = result.get("rollback_errors") or []
                    if rollback_errors:
                        detail += (
                            "\nRollback errors / Visszaállítási hibák: "
                            + "; ".join(rollback_errors)
                        )
                # Re-detect reality after a failed save (rollback should
                # have restored it) before showing the error.
                self.global_howdy = detect_global_howdy_pam()
                self._rebuild_preserving_state()
                self._show_command_error("Error / Hiba", stdout, detail or stderr)

        self._run_async(
            ["pkexec", "python3", "-c", script],
            "Waiting for authentication, then saving PAM settings... / "
            "Várakozás a hitelesítésre, majd PAM-beállítások mentése...",
            done,
            timeout=PKEXEC_TIMEOUT,
            release_camera_for_auth=True,
            # Do not offer cancellation while the root PAM patcher may be
            # writing; it is short, atomic per file, verified and rolled
            # back on ordinary failure.  The auth wait is bounded above.
            cancellable=False,
        )


STYLESHEET = """
QMainWindow, QWidget { background: #1b1e24; color: #e8eaed; font-size: 14px; }
QGroupBox { border: 1px solid #3a404c; border-radius: 8px; margin-top: 12px; padding-top: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QPushButton { background: #2a2f38; border: 1px solid #3a404c; border-radius: 8px; padding: 8px 14px; }
QPushButton:hover { background: #343b47; }
QPushButton:disabled, QCheckBox:disabled { color: #777; }
QListWidget, QLineEdit, QComboBox, QDoubleSpinBox { background: #14171c; border: 1px solid #2a2f38; border-radius: 6px; padding: 4px; }
"""


class MainWindow(QMainWindow):
    """Top-level window; owns the close guard.

    QMainWindow sends closeEvent only to itself, so delegating here is
    the only way the operation/camera guards in BiometricsWidget run
    when the user closes the real window.
    """

    def __init__(self, biometrics):
        super().__init__()
        self.biometrics = biometrics
        self.setWindowTitle("Howdy GUI Mint — Face Recognition Manager")
        self.resize(560, 660)
        # The global-PAM warning plus face/fingerprint/PAM groups can
        # exceed a small or scaled display; scroll instead of clipping
        # the Save button off-screen.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(biometrics)
        self.setCentralWidget(scroll)

    def closeEvent(self, event):
        if not self.biometrics.request_close():
            event.ignore()
            return
        super().closeEvent(event)


def main():
    if not HAVE_QT:
        raise SystemExit("PyQt6 is required / A PyQt6 szükséges")
    import sys

    # Must run before QApplication: native Wayland if qt6-wayland's plugin
    # is present, otherwise a silent xcb/XWayland fallback (no qt.qpa
    # warning).  Covers both the desktop entry and terminal launches.
    apply_qt_platform_fallback(argv=sys.argv[1:])
    app = QApplication(sys.argv)
    app.setApplicationName("Howdy GUI Mint")
    # Match the installed desktop entry so Wayland/taskbar icon and
    # window grouping associate with howdy-gui-mint.desktop.
    if hasattr(app, "setDesktopFileName"):
        app.setDesktopFileName("howdy-gui-mint")
    app.setStyleSheet(STYLESHEET)
    win = MainWindow(BiometricsWidget())
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
