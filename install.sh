#!/usr/bin/env bash
# Howdy GUI Mint installer — user level, no silent system update.
set -euo pipefail
cd "$(dirname "$0")"

dry_run=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) dry_run=1 ;;
        -h|--help)
            echo "Usage / Használat: bash install.sh [--dry-run]"
            exit 0
            ;;
        *)
            echo "Unknown argument / Ismeretlen kapcsoló: $arg" >&2
            exit 2
            ;;
    esac
done

# A missing/relative HOME would install into /.local or a relative path
# under the current directory; refuse instead of guessing.
if [ -z "${HOME:-}" ] || [ "${HOME#/}" = "$HOME" ]; then
    echo "Error: HOME is not set to an absolute path. / Hiba: a HOME nincs abszolút útvonalra állítva." >&2
    exit 1
fi
if [ "$(id -u)" -eq 0 ]; then
    echo "Warning: running as root; files go to $HOME (the desktop user will not see them unless that is their home)."
    echo "Figyelem: rootként fut; a fájlok ide kerülnek: $HOME (az asztali felhasználó nem fogja látni őket, ha ez nem az ő home könyvtára)."
fi
for required_file in howdy-gui-mint.py howdy-gui-mint.svg; do
    if [ ! -f "$required_file" ]; then
        echo "Error: $required_file not found next to install.sh. / Hiba: a $required_file nem található az install.sh mellett." >&2
        exit 1
    fi
done

ask_yes() {
    # $1 = prompt.  EOF (non-interactive stdin) means No, with a message,
    # not a silent set -e exit.  Accepts y/yes/i/igen.
    local ans=""
    read -r -p "$1" ans || ans=""
    [[ "$ans" =~ ^([yY]|[yY][eE][sS]|[iI]|[iI][gG][eE][nN])$ ]]
}

echo "== Checking dependencies / Függőségek ellenőrzése =="
missing=()
# Import the widget module, not just the PyQt6 package: a broken Qt
# install can import PyQt6 yet fail on QtWidgets shared libraries.
python3 -c "from PyQt6 import QtWidgets" 2>/dev/null || missing+=("python3-pyqt6")
python3 -c "import cv2" 2>/dev/null || missing+=("python3-opencv")
command -v pkexec >/dev/null || missing+=("pkexec")

# Native Wayland needs Qt's wayland platform plugin, shipped on
# Ubuntu 26.04 / Linux Mint 27 by qt6-wayland.  It is recommended but not
# required: without it the app silently falls back to xcb/XWayland, so
# declining it must not cancel the whole installation.
wayland_plugin_present() {
    compgen -G '/usr/lib/*/qt6/plugins/platforms/libqwayland.so' >/dev/null 2>&1 \
        || [ -f /usr/lib/qt6/plugins/platforms/libqwayland.so ] \
        || [ -f /usr/lib64/qt6/plugins/platforms/libqwayland.so ] \
        || [ "$(dpkg-query -W -f='${Status}' qt6-wayland 2>/dev/null)" = "install ok installed" ]
}
optional_missing=()
wayland_plugin_present || optional_missing+=("qt6-wayland")

bin_dir="$HOME/.local/bin"
apps_dir="$HOME/.local/share/applications"
icon_dir="$HOME/.local/share/icons/hicolor/scalable/apps"

if [ "$dry_run" -eq 1 ]; then
    echo "Dry run: nothing will be installed, copied or changed."
    echo "Próbafutás: semmi nem települ, másolódik vagy módosul."
    if [ ${#missing[@]} -gt 0 ]; then
        echo "Would ask to install / Telepítést kérne: ${missing[*]}"
    else
        echo "Required dependencies present / A kötelező függőségek megvannak."
    fi
    if [ ${#optional_missing[@]} -gt 0 ]; then
        echo "Would offer (native Wayland, optional) / Felajánlaná (natív Wayland, opcionális): ${optional_missing[*]}"
        echo "Without it the app falls back to xcb/XWayland. / Nélküle a program xcb/XWayland módra vált."
    else
        echo "Qt Wayland plugin present / A Qt Wayland plugin megvan."
    fi
    echo "Would copy / Másolná: howdy-gui-mint.py -> $bin_dir/howdy-gui-mint.py (chmod 755)"
    echo "Would copy / Másolná: howdy-gui-mint.svg -> $icon_dir/howdy-gui-mint.svg (chmod 644)"
    echo "Would write / Írná: $apps_dir/howdy-gui-mint.desktop (chmod 644)"
    echo "Would refresh the desktop database if available. / Frissítené az asztali adatbázist, ha elérhető."
    exit 0
fi

if [ ${#missing[@]} -gt 0 ]; then
    echo "Missing packages / Hiányzó csomagok: ${missing[*]}"
    echo "Install command / Telepítő parancs:"
    echo "  sudo apt install ${missing[*]}"
    if ask_yes "Install them now? / Telepítsem most? [y/N] "; then
        if ! sudo apt install -y "${missing[@]}"; then
            echo "Dependency installation failed; nothing was copied." >&2
            echo "A függőségek telepítése sikertelen; semmi nem másolódott." >&2
            echo "If packages were not found, run 'sudo apt update' yourself, then re-run this installer (it never updates silently)." >&2
            echo "Ha a csomagok nem találhatók, futtasd magad a 'sudo apt update' parancsot, majd indítsd újra a telepítőt (az soha nem frissít csendben)." >&2
            exit 1
        fi
    else
        echo "Installation cancelled. / Telepítés megszakítva."
        exit 1
    fi
fi

if [ ${#optional_missing[@]} -gt 0 ]; then
    echo "Qt Wayland plugin missing / Hiányzik a Qt Wayland plugin: ${optional_missing[*]}"
    echo "Recommended for native Wayland on Linux Mint 27. Without it the app"
    echo "still works via xcb/XWayland (no warning). No system update is run."
    echo "Linux Mint 27 alatt natív Waylandhoz ajánlott. Nélküle a program"
    echo "xcb/XWayland módban is működik (figyelmeztetés nélkül). Rendszerfrissítés nem indul."
    echo "Install command / Telepítő parancs:"
    echo "  sudo apt install ${optional_missing[*]}"
    if ask_yes "Install it now? / Telepítsem most? [y/N] "; then
        if ! sudo apt install -y "${optional_missing[@]}"; then
            echo "Warning: qt6-wayland could not be installed; continuing with xcb/XWayland fallback."
            echo "Figyelem: a qt6-wayland nem települt; folytatás xcb/XWayland tartalékkal."
        fi
    else
        echo "Skipped; the app will use xcb/XWayland on Wayland sessions."
        echo "Kihagyva; Wayland munkamenetben a program xcb/XWayland módot használ."
    fi
fi

# Syntax-check the exact file being installed, without writing bytecode.
python3 -c "import sys; compile(open(sys.argv[1], encoding='utf-8').read(), sys.argv[1], 'exec')" howdy-gui-mint.py

echo "== Copying files / Fájlok másolása =="
mkdir -p "$bin_dir" "$apps_dir" "$icon_dir"
# --remove-destination: on reinstall, replace a symlink destination
# itself instead of following it and overwriting its target.
cp --remove-destination howdy-gui-mint.py "$bin_dir/howdy-gui-mint.py"
chmod 755 "$bin_dir/howdy-gui-mint.py"
cp --remove-destination howdy-gui-mint.svg "$icon_dir/howdy-gui-mint.svg"
chmod 644 "$icon_dir/howdy-gui-mint.svg"

# Desktop Entry Exec quoting: escape backslash, quote, dollar and
# backtick inside the quoted path so a HOME containing them cannot
# break out into extra arguments.
exec_path="$bin_dir/howdy-gui-mint.py"
exec_escaped=${exec_path//\\/\\\\}
exec_escaped=${exec_escaped//\"/\\\"}
exec_escaped=${exec_escaped//\$/\\$}
exec_escaped=${exec_escaped//\`/\\\`}
printf '[Desktop Entry]\nName=Howdy GUI Mint\nComment=Face recognition manager for Howdy on Linux Mint\nExec="%s"\nIcon=howdy-gui-mint\nTerminal=false\nType=Application\nCategories=System;Security;\nKeywords=howdy;face;biometric;login;lock;fingerprint;\nStartupWMClass=howdy-gui-mint\n' "$exec_escaped" > "$apps_dir/howdy-gui-mint.desktop"
chmod 644 "$apps_dir/howdy-gui-mint.desktop"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$apps_dir" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true

echo
echo "Installed. Launch: howdy-gui-mint.py"
echo "Telepítve. Indítás: howdy-gui-mint.py"
echo "Note: Howdy itself is installed from inside the app, after a warning, from a community PPA."
echo "Megjegyzés: magát a Howdyt a programon belül, figyelmeztetés után, közösségi PPA-ból lehet telepíteni."
