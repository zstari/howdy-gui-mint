# Howdy GUI Mint

Graphical face-recognition manager for [Howdy](https://github.com/boltgolt/howdy)
on **Linux Mint 27 (Cinnamon)** — no terminal needed for everyday use.

This is a separate Linux Mint edition. It installs as `howdy-gui-mint.py`
with its own desktop entry, so it does not clash with other editions.

**[Magyar leírás / Hungarian README](README.hu.md)**

## Features

- IR camera, fingerprint reader and TPM detection
- One-click Howdy installation with automatic IR camera setup
  (community PPA, see the warning below)
- Enrol face profiles with live mirrored IR camera preview
- List and delete saved face profiles
- Recognition certainty threshold slider, read from and saved to Howdy config
- Choose where face unlock is active: LightDM login, Cinnamon lock screen, sudo
- Fingerprint enrolment via fprintd, if a reader is present

## Install

    bash install.sh

The installer checks dependencies (`python3-pyqt6`, `python3-opencv`,
`pkexec`), asks before installing anything missing with APT, and never
starts a silent system update. It installs at user level:
`~/.local/bin/howdy-gui-mint.py` plus a desktop entry.

Or run without installing:

    python3 howdy-gui-mint.py

Requires an IR camera for face recognition.

## Howdy installation warning

On Linux Mint 27 / Ubuntu 26.04, Howdy is installed from a **community PPA**
(`ppa:ubuntuhandbook1/howdy`) together with `python3-numpy`,
`python3-opencv`, `python3-dlib`, `libpam-python`, `dlib-models` and
`libinireader0`. This is **not** an official Howdy or Linux Mint package.
The app shows this warning and asks for confirmation before opening a
visible terminal that runs the installation.

## Safety

- PAM files are backed up before every change (`*.bak-howdy-gui-mint`).
- Only lines added by this program (marked `# HOWDY-GUI-MINT`) are removed;
  manually added PAM lines are preserved.
- Howdy is added as `sufficient`, so password login always remains available.
- `/etc/pam.d/login` is never touched, so TTY password login stays intact.
- Privileged actions run through pkexec, so you approve them with your
  password. The program never sees your password.
- Face unlock is a convenience feature, not a security boundary: keep a
  strong password and consider leaving sudo on password-only.

To restore a PAM file from its backup, for example the lock screen:

    sudo cp /etc/pam.d/cinnamon-screensaver.bak-howdy-gui-mint /etc/pam.d/cinnamon-screensaver

## Uninstall

    bash uninstall.sh

This removes only Howdy GUI Mint's own files. Howdy itself and any PAM
entries are left untouched; disable the PAM toggles in the app first if
you want them gone.

## Legal notice

Independent community project. Not affiliated with the Howdy project or the
Linux Mint project. "Howdy" belongs to its respective authors; product
names are used only to indicate compatibility.

The software is provided "as is", without warranty of any kind, under the
terms of the [MIT License](LICENSE). The author is not liable for any damage,
data loss or lockout arising from its use. Keep your password handy when
changing PAM settings.

## License

MIT License — see [LICENSE](LICENSE).
