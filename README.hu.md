# Howdy GUI Mint

Grafikus arcfelismerés-kezelő a [Howdy](https://github.com/boltgolt/howdy)
programhoz **Linux Mint 27 (Cinnamon)** alá — a mindennapi használathoz
terminál nélkül.

Ez külön Linux Mint-változat. `howdy-gui-mint.py` néven, saját
asztali bejegyzéssel települ, így nem ütközik más változatokkal.

**[English README](README.md)**

## Funkciók

- IR kamera (elsősorban a Howdyban beállított `device_path` alapján),
  ujjlenyomat-olvasó és TPM észlelése
- Egykattintásos Howdy-telepítés automatikus IR kamera beállítással
  (közösségi PPA, lásd a figyelmeztetést lent)
- Arcprofilok rögzítése élő, tükrözött IR előnézettel
- Mentett arcprofilok listázása és törlése
- Felismerési küszöb (certainty), a Howdy konfigurációból olvasva és külön
  **Küszöb mentése** gombbal mentve (nem csendben a PAM-mentés közben)
- Kiválasztható, hol legyen aktív az arcfeloldás: LightDM bejelentkezés
  (`/etc/pam.d/lightdm`), Cinnamon záróképernyő (Linux Mint 27 alatt
  `/etc/pam.d/cinnamon`; a `/etc/pam.d/cinnamon-screensaver` csak olyan
  rendszeren tartalék, ahol ez a fájl van meg helyette), valamint sudo
  (`/etc/pam.d/sudo`). A két Cinnamon-fájlnév alternatíva, nem kell
  mindkettőnek léteznie. Ha a Howdy csomag globális sort tett a
  `/etc/pam.d/common-auth` fájlba, a program ezt felismeri és figyelmeztet;
  mentéskor célzott beállításra állítja át, például csak bejelentkezésre és
  záróképernyőre, sudo nélkül
- Ujjlenyomat-rögzítés fprintd-n keresztül, ha van olvasó
- Arcprofil vagy az összes ujjlenyomat törlése előtt megerősítést kér
  (alapértelmezés: Nem)
- A PAM-vezérlők akkor is elérhetők, ha éppen nem észlelhető
  biometrikus eszköz, így a meglévő globális/célzott Howdy-sorok
  mindig eltávolíthatók a programból

## Telepítés

    bash install.sh

A telepítő ellenőrzi a függőségeket (`python3-pyqt6`, `python3-opencv`,
`pkexec`), rákérdez, mielőtt APT-tal bármit telepítene, és soha nem indít
csendes rendszerfrissítést. Natív Waylandhoz felajánlja a `qt6-wayland`
csomagot is (Ubuntu 26.04 / Linux Mint 27 alatt ez adja a Qt 6 Wayland
platform plugint); ez opcionális — nélküle a program Wayland
munkamenetben csendben xcb/XWayland módra vált `qt.qpa.plugin`
figyelmeztetés helyett, X11 alatt pedig semmi nem változik.
Felhasználói szinten telepít: `~/.local/bin/howdy-gui-mint.py`, egy
asztali bejegyzés és saját ikon (`howdy-gui-mint.svg`). Hiányzó vagy
relatív `HOME` esetén nem telepít, rootként futtatva pedig figyelmeztet,
mert a fájlok nem az asztali felhasználó home könyvtárába kerülnének. A `bash install.sh --dry-run` (és az
`uninstall.sh --dry-run`) csak kiírja, mi történne.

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

- Egy PAM-fájl első módosítása előtt biztonsági mentés készül
  (`*.bak-howdy-gui-mint`); az ismételt mentések nem írják felül ezt a
  legkorábbi mentést. A PAM-mentés ellenőrzi, hogy a kiválasztott célfájlok
  léteznek, írás után pedig visszaolvassa őket, így a hiányzó célfájl hiba,
  nem sikerüzenet.
- Az IR előnézet a `/dev/videoN` eszközt kifejezetten az OpenCV V4L2
  backendjével nyitja meg (az alapértelmezett backend csak végső esetben,
  egyszer próbálkozik), korlátozott újrapróbálással, így a GStreamer
  pipeline-figyelmeztetések nem ismétlődnek. Ha az előnézet mégsem nyílik
  meg, a program ezt egyértelműen jelzi; maga az arcfelismerés ilyenkor is
  működhet.
- A lassú parancsok, jelszókérések és az IR előnézet nem a felületi szálon
  futnak; állapotjelzés, időkorlát és Művelet megszakítása gomb tartozik
  hozzájuk, így az ablak kezelhető marad. Az arclista induláskor nem
  töltődik automatikusan; a Frissítés egy időkorlátos, megszakítható,
  hitelesített olvasást végez. `pkexec` hitelesítés előtt az élő IR-előkép
  elengedi a kamerát, mert a csomag globális Howdy-beállítása magát a
  `pkexec` kérést is arcfelismeréssel hitelesítheti.
- A Howdy Debian/Ubuntu csomagja `pam-auth-update` útján globális
  Howdy-sort tehet a `/etc/pam.d/common-auth` fájlba. Ilyenkor az
  arcfelismerés minden `common-auth`-ot használó szolgáltatásnál működhet,
  beleértve a `sudo`-t is, függetlenül a program jelölőnégyzeteitől. A
  program ezt külön figyelmeztetéssel jelzi. Mentés és jelszavas jóváhagyás
  után eltávolítja a globális aktív Howdy-sort, és csak a kiválasztott
  célfájlokba tesz célzott sort; a művelet biztonsági mentéssel,
  visszaellenőrzéssel és hiba esetén visszaállítással történik. Hiányzó
  kiválasztott célfájl esetén semmi nem módosul.
- Howdy-csomagfrissítés vagy `pam-auth-update` később visszaállíthatja a
  globális `common-auth` sort. A program nem harcol csendben a
  csomagkezelővel; ilyen frissítés után nyisd meg újra, és ha megjelenik a
  globális figyelmeztetés, ments újra a célzott beállítás visszaállításához.
- A célfájlokban csak a program saját, aktív sorai (`# HOWDY-GUI-MINT`
  jelöléssel) törlődnek; a kikommentezett jelölt sor vagy egy másik
  modul (pl. `pam_unix`) kommentjében lévő jelölés megmarad. A kézzel
  hozzáadott PAM-sorok megmaradnak és nem duplikálódnak, a mentési
  jelentés pedig figyelmeztet, ha egy kézi sor `required`/`requisite`,
  vagy `pam_deny`/`common-auth` után áll, ahol esetleg soha nem fut le.
  Az új sorok az előzetes auth-vezérlők (`pam_nologin`, `pam_env`,
  `pam_succeed_if`, ...) után és a `common-auth`/`pam_unix` elé
  kerülnek, így az arcfeloldás nem kerülheti meg őket. A mentés olyan
  sort sem tesz be, amelynek PAM-modulfájlja nem létezik, ahelyett hogy
  aktívnak jelentene egy célt, amely soha nem tudna hitelesíteni. A globális átállításkor kizárólag az aktív globális
  Howdy-sor csak a Debian kanonikus common PAM-fájljaiból kerül ki
  (`common-auth`, `common-account`, `common-password`, `common-session`,
  `common-session-noninteractive`); a `common-auth.bak-howdy-gui-mint`
  típusú mentések soha nem számítanak aktív beállításnak. A megjegyzések
  és más sorok megmaradnak.
- A Howdy `sufficient` módban kerül be, így a jelszavas bejelentkezés
  mindig elérhető marad.
- Az `/etc/pam.d/login` fájlhoz a program nem nyúl, a TTY-s jelszavas
  bejelentkezés érintetlen marad.
- A jogosultságigényes műveletek pkexec-en mennek, jelszóval jóváhagyva.
  A program soha nem látja a jelszavadat. A pkexec ablak bezárása
  megszakításként jelenik meg, nem hibaként. Egy már hitelesített művelet
  megszakítása nem garantálja, hogy a root gyermekfolyamat leállt, ezért
  rögzítés/törlés megszakítása után Frissítéssel ellenőrizd a valós
  állapotot.
- A certainty küszöb csak a támogatott 2,0-6,0 tartományban íródik be,
  szekcióérzékenyen a Howdy konfiguráció `[core]` részébe,
  visszaellenőrzéssel és hiba esetén visszaállítással; az e tartományon
  kívüli mentett érték valós értékén jelenik meg, nem csendben
  levágva.
- Az arcfeloldás kényelmi funkció, nem biztonsági határ: használj erős
  jelszót, és fontold meg, hogy a sudo maradjon csak jelszavas.

PAM-fájl visszaállítása a biztonsági mentésből, például a záróképernyőé:

    sudo cp /etc/pam.d/cinnamon.bak-howdy-gui-mint /etc/pam.d/cinnamon

## Eltávolítás

    bash uninstall.sh

Ez csak a Howdy GUI Mint saját fájljait távolítja el. Magát a Howdyt és a
PAM-bejegyzéseket nem módosítja; ha azokat is el szeretnéd távolítani,
előbb kapcsold ki a PAM-kapcsolókat a programban és ments, hogy a globális
`common-auth` Howdy-sor is kikerüljön.

## Jogi megjegyzés és felelősségkizárás

Ez független közösségi projekt. Nem áll kapcsolatban a Howdy projekttel, a
Linux Minttel, a HP-val vagy az ebben a repóban említett más
védjegytulajdonosokkal, és azok nem támogatják, szponzorálják vagy hagyták
jóvá. Minden terméknév, projektnév és védjegy a saját tulajdonosáé, és
kizárólag a kompatibilitás jelzésére szerepel.

A szoftver „ahogy van” alapon, kifejezett vagy hallgatólagos garancia nélkül
érhető el az [MIT licenc](LICENSE) feltételei szerint. Kizárólag saját
felelősségedre használd. Az alkalmazandó jog által megengedett legnagyobb
mértékben a szerző és a közreműködők nem vállalnak felelősséget a
használatból vagy a használhatatlanságból eredő igényekért, károkért,
adatvesztésért, biztonsági incidensekért vagy kizárásért. Támogatás,
karbantartás, frissítések, valamint a jövőbeli rendszer-, Howdy-, PAM- vagy
hardververziókkal való kompatibilitás nem garantált.

A PAM vagy a biometrikus hitelesítés módosítása hiba esetén kizárhat a
bejelentkezésből, a záróképernyőről vagy a rendszergazdai hozzáférésből.
Módosítás előtt készíts friss rendszermentést vagy Timeshift-pillanatképet,
legyen kéznél egy biztosan működő jelszó, és tudd, hogyan tudod
visszaállítani a hozzáférést. Az arcfelismerés kényelmi funkció, nem azonos
biztonsági szintű egy erős jelszóval; működését befolyásolhatja a világítás,
a kamera minősége, a megjelenés, a hardver, a konfiguráció és a felismerési
küszöb. Fontold meg, hogy a sudo maradjon csak jelszavas.

A harmadik féltől származó szoftverek és csomagok, köztük a Howdy, az
fprintd, a közösségi PPA és az APT-tal telepített csomagok nem részei ennek
a projektnek, és a saját licenceik, feltételeik, támogatási szabályaik és
biztonsági gyakorlataik vonatkoznak rájuk. Telepítés előtt nézd át őket. A
PPA hozzáadása és a harmadik féltől származó csomagok telepítése a te
döntésed és felelősséged.

A program az arcrögzítést, az arcmodellek tárolását és az arcegyeztetést a
Howdyra, az ujjlenyomat-rögzítést és -tárolást pedig az fprintd-re bízza.
Maga a program a helyi IR kamera előnézetét jeleníti meg, az előnézeti
képeket nem menti és nem tölti fel. Azt, hogy a Howdy és az fprintd hogyan
tárolja, védi vagy kezeli a biometrikus adatokat, ezek a projektek és a
rendszered konfigurációja határozza meg; biometrikus adatok rögzítése előtt
nézd át a dokumentációjukat és a használatodra vonatkozó jogszabályokat.

## Licenc

MIT licenc — lásd a [LICENSE](LICENSE) fájlt.
