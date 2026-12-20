# Howdy GUI Mint

Graphical face-recognition manager for [Howdy](https://github.com/boltgolt/howdy)
on **Linux Mint 27 (Cinnamon)** — no terminal needed for everyday use.

This is a separate Linux Mint edition. It installs as `howdy-gui-mint.py`
with its own desktop entry, so it does not clash with other editions.

**[Magyar leírás / Hungarian README](README.hu.md)**

## Features

- IR camera (preferring the `device_path` Howdy itself is configured
  with), fingerprint reader and TPM detection
- One-click Howdy installation with automatic IR camera setup
  (community PPA, see the warning below)
- Enrol face profiles with live mirrored IR camera preview
- List and delete saved face profiles
- Recognition certainty threshold, read from Howdy config and saved with its
  own **Save threshold** button (not silently during PAM save)
- Choose where face unlock is active: LightDM login
  (`/etc/pam.d/lightdm`), Cinnamon lock screen (`/etc/pam.d/cinnamon` on
  Linux Mint 27; `/etc/pam.d/cinnamon-screensaver` is used only as a
  fallback on systems that provide that file instead), and sudo
  (`/etc/pam.d/sudo`). The two Cinnamon filenames are alternatives; both
  do not need to exist. If the Howdy package installed a global line in
  `/etc/pam.d/common-auth`, the app detects and warns about it; saving
  migrates to scoped targets, for example login and lock screen only,
  without sudo
- Fingerprint enrolment via fprintd, if a reader is present
- Deleting a face profile or all fingerprints asks for confirmation
  first (default: No)
- PAM controls stay available even when no biometric device is
  currently detected, so existing global/scoped Howdy lines can always
  be removed from the app

## Install

    bash install.sh

The installer checks dependencies (`python3-pyqt6`, `python3-opencv`,
`pkexec`), asks before installing anything missing with APT, and never
starts a silent system update. It also offers `qt6-wayland` (the Qt 6
Wayland platform plugin on Ubuntu 26.04 / Linux Mint 27) for native
Wayland; that one is optional — without it the app silently falls back
to xcb/XWayland on Wayland sessions instead of printing a
`qt.qpa.plugin` warning, and X11 sessions are unaffected. It installs
at user level: `~/.local/bin/howdy-gui-mint.py`, a desktop entry and
its own icon (`howdy-gui-mint.svg`). It refuses a missing/relative
`HOME` and warns when run as root, because then the files would not
land in the desktop user's home.
`bash install.sh --dry-run` (and `bash uninstall.sh --dry-run`) only
prints what would happen.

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

- Before the first change to a PAM file, a backup is created
  (`*.bak-howdy-gui-mint`); repeated saves do not overwrite that earliest
  backup. PAM saves verify the selected target files exist and re-read them
  after writing, so a missing target is reported as an error, not success.
- The IR preview opens `/dev/videoN` explicitly through OpenCV's V4L2
  backend (default backend only once as a last resort), with bounded
  retries, so GStreamer pipeline warnings do not repeat. If the preview
  still cannot open, the app says so clearly; face authentication itself
  can still work.
- Slow commands, password prompts and the IR preview run outside the GUI
  thread, with status feedback, timeouts and a Cancel operation button, so
  the window stays responsive. The face list is not read automatically at
  startup; Refresh performs one bounded, cancellable authenticated read.
  Before `pkexec` authentication the live IR preview releases the camera,
  because package-global Howdy may itself use the camera to authenticate
  the `pkexec` prompt.
- The Debian/Ubuntu Howdy package may use `pam-auth-update` to put a
  global Howdy line in `/etc/pam.d/common-auth`. Face authentication can
  then work for every service that includes `common-auth`, including
  `sudo`, regardless of this app's checkboxes. The app shows a separate
  warning for this state. After Save and password approval, it removes the
  active global Howdy line and adds scoped lines only to the selected
  targets, with backups, verification, and rollback on failure. If a
  selected target is missing, nothing is changed.
- A Howdy package update or `pam-auth-update` may later restore the global
  `common-auth` line. The app does not silently fight the package manager;
  after such an update, open it again and save again if the global warning
  reappears.
- In target files, only active lines added by this program (marked
  `# HOWDY-GUI-MINT`) are removed; a commented-out marked line or the
  marker in a comment on another module (e.g. `pam_unix`) is preserved.
  Manually added PAM lines are preserved and are not duplicated, and
  the save report warns when a manual line is `required`/`requisite`
  or sits after `pam_deny`/`common-auth` where it may never run. New
  lines are inserted after preliminary auth controls (`pam_nologin`,
  `pam_env`, `pam_succeed_if`, ...) and before `common-auth`/`pam_unix`,
  so face unlock cannot bypass them. A save also refuses to add a line
  whose PAM module file does not exist, instead of reporting a target
  as active when it could never authenticate. During global migration, only active global
  Howdy lines are removed only from Debian's canonical common PAM files
  (`common-auth`, `common-account`, `common-password`, `common-session`,
  `common-session-noninteractive`); backup files such as
  `common-auth.bak-howdy-gui-mint` are never treated as active config.
  Comments and unrelated lines remain.
- Howdy is added as `sufficient`, so password login always remains available.
- `/etc/pam.d/login` is never touched, so TTY password login stays intact.
- Privileged actions run through pkexec, so you approve them with your
  password. The program never sees your password. Dismissing the
  pkexec dialog is reported as a cancellation, not an error. Cancelling
  an operation that already authenticated cannot guarantee a root child
  process was stopped, so after cancelling enrolment/deletion use
  Refresh to verify the real state.
- The certainty threshold is only ever written in the supported
  2.0-6.0 range, section-aware under `[core]` in Howdy's config, with
  verification and rollback on failure; a saved value outside that
  range is shown as-is instead of being silently clamped.
- Face unlock is a convenience feature, not a security boundary: keep a
  strong password and consider leaving sudo on password-only.

To restore a PAM file from its backup, for example the lock screen:

    sudo cp /etc/pam.d/cinnamon.bak-howdy-gui-mint /etc/pam.d/cinnamon

## Uninstall

    bash uninstall.sh

This removes only Howdy GUI Mint's own files. Howdy itself and any PAM
entries are left untouched; disable the PAM toggles in the app and save
first if you want them gone, including any global `common-auth` Howdy line.

## Legal notice and disclaimer

This is an independent community project. It is not affiliated with,
endorsed by, sponsored by or approved by the Howdy project, Linux Mint,
HP or any other trademark owner mentioned in this repository. All product
names, project names and trademarks belong to their respective owners and
are used only to identify compatibility.

This software is provided "as is", without warranty of any kind, express or
implied, under the terms of the [MIT License](LICENSE). Use it entirely at
your own risk. To the maximum extent permitted by applicable law, the
author and contributors are not liable for any claim, damage, data loss,
security incident or lockout arising from its use or inability to use it.
No support, maintenance, updates or compatibility with future system,
Howdy, PAM or hardware versions is guaranteed.

Changing PAM or biometric authentication can lock you out of login, the
lock screen or administrative access if something goes wrong. Before making
changes, create a current system backup or Timeshift snapshot, keep a known
working password available, and make sure you know how to recover access.
Face recognition is a convenience feature and is not equivalent to a strong
password; it may be affected by lighting, camera quality, appearance,
hardware, configuration and the recognition threshold. Consider keeping
sudo password-only.

Third-party software and packages, including Howdy, fprintd, the community
PPA and packages installed through APT, are not part of this project and
remain subject to their own licences, terms, support policies and security
practices. Review them before installation. Adding a PPA or installing
third-party packages is your decision and responsibility.

This app delegates face enrolment, face-model storage and face matching to
Howdy, and fingerprint enrolment and storage to fprintd. The app itself
displays the local IR camera preview and does not save or upload preview
frames. How Howdy and fprintd store, protect or process biometric data is
governed by those projects and your system configuration; review their
documentation and the laws that apply to your use before enrolling biometric
data.

## License

MIT License — see [LICENSE](LICENSE).
