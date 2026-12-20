#!/usr/bin/env bash
# Howdy GUI Mint installer — user level, no silent system update.
set -e
cd "$(dirname "$0")"

echo "== Checking dependencies / Függőségek ellenőrzése =="
missing=()
python3 -c "import PyQt6" 2>/dev/null || missing+=("python3-pyqt6")
python3 -c "import cv2" 2>/dev/null || missing+=("python3-opencv")
command -v pkexec >/dev/null || missing+=("pkexec")

if [ ${#missing[@]} -gt 0 ]; then
    echo "Missing packages / Hiányzó csomagok: ${missing[*]}"
    echo "Install command / Telepítő parancs:"
    echo "  sudo apt install ${missing[*]}"
    read -r -p "Install them now? / Telepítsem most? [y/N] " ans
    if [[ "$ans" =~ ^[yYiI]$ ]]; then
        sudo apt install -y "${missing[@]}"
    else
        echo "Installation cancelled. / Telepítés megszakítva."
        exit 1
    fi
fi

echo "== Copying files / Fájlok másolása =="
mkdir -p ~/.local/bin ~/.local/share/applications
cp howdy-gui-mint.py ~/.local/bin/
chmod +x ~/.local/bin/howdy-gui-mint.py
printf "[Desktop Entry]\nName=Howdy GUI Mint\nComment=Face recognition manager for Howdy on Linux Mint\nExec=%s/.local/bin/howdy-gui-mint.py\nIcon=face-recognition\nTerminal=false\nType=Application\nCategories=System;Settings;\n" "$HOME" > ~/.local/share/applications/howdy-gui-mint.desktop

echo
echo "Installed. Launch: howdy-gui-mint.py"
echo "Telepítve. Indítás: howdy-gui-mint.py"
echo "Note: Howdy itself is installed from inside the app, after a warning, from a community PPA."
echo "Megjegyzés: magát a Howdyt a programon belül, figyelmeztetés után, közösségi PPA-ból lehet telepíteni."
