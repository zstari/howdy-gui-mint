#!/usr/bin/env bash
# Howdy GUI Mint uninstaller — removes only this Mint edition's files.
set -e
rm -f ~/.local/bin/howdy-gui-mint.py
rm -f ~/.local/share/applications/howdy-gui-mint.desktop
echo "Howdy GUI Mint removed. / Howdy GUI Mint eltávolítva."
echo "Howdy itself and PAM entries were NOT touched. Remove PAM lines in the app first if needed."
echo "Magát a Howdyt és a PAM-bejegyzéseket NEM módosítottuk. Szükség esetén előbb a programban kapcsold ki őket."
