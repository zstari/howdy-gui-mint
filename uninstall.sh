#!/usr/bin/env bash
# Howdy GUI Mint uninstaller — removes only this Mint edition's files.
# Howdy itself, PAM entries, face models and user data are preserved.
set -euo pipefail

dry_run=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) dry_run=1 ;;
        -h|--help)
            echo "Usage / Használat: bash uninstall.sh [--dry-run]"
            exit 0
            ;;
        *)
            echo "Unknown argument / Ismeretlen kapcsoló: $arg" >&2
            exit 2
            ;;
    esac
done

if [ -z "${HOME:-}" ] || [ "${HOME#/}" = "$HOME" ]; then
    echo "Error: HOME is not set to an absolute path. / Hiba: a HOME nincs abszolút útvonalra állítva." >&2
    exit 1
fi

bin_file="$HOME/.local/bin/howdy-gui-mint.py"
desktop_file="$HOME/.local/share/applications/howdy-gui-mint.desktop"
icon_file="$HOME/.local/share/icons/hicolor/scalable/apps/howdy-gui-mint.svg"

if [ "$dry_run" -eq 1 ]; then
    echo "Dry run: nothing will be removed. / Próbafutás: semmi nem törlődik."
    echo "Would remove / Törölné: $bin_file"
    echo "Would remove / Törölné: $desktop_file"
    echo "Would remove / Törölné: $icon_file"
    echo "Howdy, PAM entries and user data would be preserved. / A Howdy, a PAM-bejegyzések és a felhasználói adatok megmaradnának."
    exit 0
fi

# rm -f on a symlink removes the link itself, never its target.
rm -f "$bin_file" "$desktop_file" "$icon_file"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
echo "Howdy GUI Mint removed. / Howdy GUI Mint eltávolítva."
echo "Howdy itself and PAM entries were NOT touched. Remove PAM lines in the app first if needed."
echo "Magát a Howdyt és a PAM-bejegyzéseket NEM módosítottuk. Szükség esetén előbb a programban kapcsold ki őket."
