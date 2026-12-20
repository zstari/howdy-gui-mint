# Howdy GUI Mint

Grafikus arcfelismerés-kezelő a [Howdy](https://github.com/boltgolt/howdy)
programhoz **Linux Mint 27 (Cinnamon)** alá — a mindennapi használathoz
terminál nélkül.

Ez külön Linux Mint-változat. `howdy-gui-mint.py` néven, saját
asztali bejegyzéssel települ, így nem ütközik más változatokkal.

**[English README](README.md)**

## Funkciók

- IR kamera, ujjlenyomat-olvasó és TPM észlelése
- Egykattintásos Howdy-telepítés automatikus IR kamera beállítással
  (közösségi PPA, lásd a figyelmeztetést lent)
- Arcprofilok rögzítése élő, tükrözött IR előnézettel
- Mentett arcprofilok listázása és törlése
- Felismerési küszöb (certainty) csúszka, a Howdy konfigurációból olvasva
  és oda mentve
- Kiválasztható, hol legyen aktív az arcfeloldás: LightDM bejelentkezés,
  Cinnamon záróképernyő, sudo
- Ujjlenyomat-rögzítés fprintd-n keresztül, ha van olvasó

## Telepítés

    bash install.sh

A telepítő ellenőrzi a függőségeket (`python3-pyqt6`, `python3-opencv`,
`pkexec`), rákérdez, mielőtt APT-tal bármit telepítene, és soha nem indít
csendes rendszerfrissítést. Felhasználói szinten telepít:
`~/.local/bin/howdy-gui-mint.py` és egy asztali bejegyzés.

Vagy telepítés nélkül is futtatható:

    python3 howdy-gui-mint.py

Az arcfelismeréshez IR kamera szükséges.

## Figyelmeztetés a Howdy telepítéséről

Linux Mint 27 / Ubuntu 26.04 alatt a Howdy **közösségi PPA-ból**
(`ppa:ubuntuhandbook1/howdy`) települ, a `python3-numpy`,
`python3-opencv`, `python3-dlib`, `libpam-python`, `dlib-models` és
`libinireader0` csomagokkal együtt. Ez **nem** hivatalos Howdy- vagy
Linux Mint-csomag. A program ezt a figyelmeztetést megmutatja, és
jóváhagyást kér, mielőtt látható terminálban elindítaná a telepítést.

## Biztonság

- PAM-módosítás előtt minden fájlról biztonsági mentés készül
  (`*.bak-howdy-gui-mint`).
- Csak a program saját sorai (`# HOWDY-GUI-MINT` jelöléssel) törlődnek;
  a kézzel hozzáadott PAM-sorok megmaradnak.
- A Howdy `sufficient` módban kerül be, így a jelszavas bejelentkezés
  mindig elérhető marad.
- Az `/etc/pam.d/login` fájlhoz a program nem nyúl, a TTY-s jelszavas
  bejelentkezés érintetlen marad.
- A jogosultságigényes műveletek pkexec-en mennek, jelszóval jóváhagyva.
  A program soha nem látja a jelszavadat.
- Az arcfeloldás kényelmi funkció, nem biztonsági határ: használj erős
  jelszót, és fontold meg, hogy a sudo maradjon csak jelszavas.

PAM-fájl visszaállítása a biztonsági mentésből, például a záróképernyőé:

    sudo cp /etc/pam.d/cinnamon-screensaver.bak-howdy-gui-mint /etc/pam.d/cinnamon-screensaver

## Eltávolítás

    bash uninstall.sh

Ez csak a Howdy GUI Mint saját fájljait távolítja el. Magát a Howdyt és a
PAM-bejegyzéseket nem módosítja; ha azokat is el szeretnéd távolítani,
előbb kapcsold ki a PAM-kapcsolókat a programban.

## Jogi megjegyzés

Független közösségi projekt. Nem áll kapcsolatban a Howdy projekttel vagy
a Linux Mint projekttel. A „Howdy” név a saját szerzőié; a terméknevek
kizárólag a kompatibilitás jelzésére szerepelnek.

A szoftver „ahogy van” alapon, mindenféle garancia nélkül érhető el az
[MIT licenc](LICENSE) feltételei szerint. A szerző nem vállal felelősséget
a használatból eredő károkért, adatvesztésért vagy kizárásért.
PAM-beállítások módosításakor legyen kéznél a jelszavad.

## Licenc

MIT licenc — lásd a [LICENSE](LICENSE) fájlt.
