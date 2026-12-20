#!/usr/bin/env python3
import glob, os, re, shlex, shutil, subprocess
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QCheckBox, QGroupBox, QListWidget, QMessageBox,
    QComboBox, QDoubleSpinBox, QDialog, QLineEdit, QApplication
)
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap

try:
    import cv2
except ImportError:
    cv2 = None

PAM_TARGETS = {
    "login":  ("Login / Bejelentkezés (LightDM)", ["/etc/pam.d/lightdm"]),
    "lock":   ("Lock screen / Záróképernyő feloldása (Cinnamon)", ["/etc/pam.d/cinnamon-screensaver"]),
    "sudo":   ("Terminal admin / Terminál rendszergazda (sudo)", ["/etc/pam.d/sudo"]),
}
PAM_MARKER = "# HOWDY-GUI-MINT"
PAM_BACKUP_SUFFIX = ".bak-howdy-gui-mint-mint"

def detect_ir_camera():
    for path in sorted(glob.glob("/sys/class/video4linux/video*/name")):
        try:
            name = open(path, encoding="utf-8", errors="ignore").read().strip()
            if "ir" in name.lower():
                dev = "/dev/" + os.path.basename(os.path.dirname(path))
                return dev, name
        except OSError:
            pass
    return None, None

def detect_fingerprint():
    if not shutil.which("fprintd-list"):
        return False
    r = subprocess.run(["fprintd-list", os.environ.get("USER", "")],
                       capture_output=True, text=True)
    return "No devices available" not in (r.stdout + r.stderr) and r.returncode == 0

def detect_tpm():
    return os.path.exists("/dev/tpmrm0") or os.path.exists("/dev/tpm0")

def pam_has_module(files, module_name):
    for f in files:
        if os.path.exists(f):
            try:
                if module_name in open(f, encoding="utf-8", errors="ignore").read():
                    return True
            except OSError:
                pass
    return False



class EnrollWorker(QThread):
    done = pyqtSignal(int, str, str)
    def __init__(self, user, name):
        super().__init__(); self.user=user; self.name=name
    def run(self):
        cmd = f"howdy -U {shlex.quote(self.user)} add -y {shlex.quote(self.name)} && echo ---LIST--- && howdy -U {shlex.quote(self.user)} list"
        r = subprocess.run(["pkexec", "bash", "-c", cmd], capture_output=True, text=True)
        self.done.emit(r.returncode, r.stdout, r.stderr)

class FaceEnrollDialog(QDialog):
    def __init__(self, ir_dev, parent=None):
        super().__init__(parent)
        self.ir_dev = ir_dev
        self.cap = None
        self.setWindowTitle("Enrol new face / Új arc rögzítése — IR kamera")
        self.setMinimumWidth(420)

        lay = QVBoxLayout(self)
        self.preview = QLabel("Kamera indítása...")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(384, 288)
        self.preview.setStyleSheet("background: #111; color: #aaa; border-radius: 6px;")
        lay.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignCenter)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Profile name / Profil neve (pl. Alap, Szemüveg)")
        lay.addWidget(self.name_edit)

        self.status_lbl = QLabel("Centre yourself, then click Enrol. / Helyezkedj középre, majd kattints a Rögzítésre.")
        self.status_lbl.setStyleSheet("color: #aaa; font-size: 11px;")
        lay.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        self.btn_go = QPushButton("Start enrolment / Rögzítés indítása")
        self.btn_go.setStyleSheet("font-weight: bold; padding: 6px;")
        self.btn_go.clicked.connect(self._start_enroll)
        btn_cancel = QPushButton("Cancel / Mégse")
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(self.btn_go)
        btns.addWidget(btn_cancel)
        lay.addLayout(btns)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._next_frame)
        self._open_camera()

    def _open_camera(self):
        if cv2 is None:
            self.preview.setText("Előnézethez szükséges: python3-opencv")
            return
        self.cap = cv2.VideoCapture(self.ir_dev)
        if not self.cap.isOpened():
            self.preview.setText(f"Nem sikerült megnyitni: {self.ir_dev}")
            return
        self.timer.start(40)

    def _release_camera(self):
        self.timer.stop()
        if self.cap is not None:
            self.cap.release()
            self.cap = None

    def _next_frame(self):
        if not self.cap:
            return
        ok, frame = self.cap.read()
        if not ok:
            return
        if len(frame.shape) == 2:
            frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2RGB)
        else:
            frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        frame = cv2.flip(frame, 1)
        h, w, ch = frame.shape
        img = QImage(frame.data, w, h, ch * w, QImage.Format.Format_RGB888)
        pix = QPixmap.fromImage(img).scaled(
            self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        self.preview.setPixmap(pix)

    def _start_enroll(self):
        name = self.name_edit.text().strip() or "Alap"
        # Kamera elengedése, hogy a howdy hozzá tudjon férni
        self._release_camera()
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Rögzítés folyamatban...\nNézz a kamerába!")
        self.btn_go.setEnabled(False)
        self.status_lbl.setText("Jelszó megadása után a Howdy elmenti az arcodat...")

        self._name = name
        self.worker = EnrollWorker(os.environ.get("USER", ""), name)
        self.worker.done.connect(self._enroll_done)
        self.worker.start()

    def _enroll_done(self, rc, stdout, stderr):
        if rc == 0:
            self.list_output = stdout.split("---LIST---")[-1]
            QMessageBox.information(self, "Kész / Done", f"Arcprofil elmentve / Face profile saved: {self._name}")
            self.accept()
        else:
            QMessageBox.warning(self, "Hiba / Error", stderr or stdout or "Sikertelen rögzítés / Enrolment failed.")
            self.btn_go.setEnabled(True)
            self._open_camera()

    def closeEvent(self, event):
        self._release_camera()
        super().closeEvent(event)

    def reject(self):
        self._release_camera()
        super().reject()


class BiometricsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ir_dev, self.ir_name = detect_ir_camera()
        self.has_fp = detect_fingerprint()
        self.has_tpm = detect_tpm()
        self.pam_checks = {}
        self._build_ui()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        tpm_txt = "TPM 2.0: Aktív" if self.has_tpm else "TPM 2.0: Nem észlelhető"
        ir_txt = f"IR kamera: {self.ir_dev}" if self.ir_dev else "IR kamera: Nincs"
        fp_txt = "Ujjlenyomat: Elérhető" if self.has_fp else "Ujjlenyomat: Nincs"
        status = QLabel(f"{ir_txt}  |  {fp_txt}  |  {tpm_txt}")
        status.setStyleSheet("color: #aaa; font-size: 11px;")
        lay.addWidget(status)

        if self.ir_dev:
            gb_face = QGroupBox(f"Face recognition / Arcfelismerés (Howdy — {self.ir_dev})")
            fl = QVBoxLayout(gb_face)
            if not shutil.which("howdy"):
                btn_inst = QPushButton("Install and set up Howdy / Arcfelismerés (Howdy) telepítése és beállítása")
                btn_inst.clicked.connect(self._install_howdy)
                fl.addWidget(btn_inst)
            else:
                self.live = QLabel("IR")
                self.live.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.live.setFixedHeight(180)
                self.live.setStyleSheet("background:#111;color:#aaa;border-radius:6px;")
                fl.addWidget(self.live)
                self._live_cap = cv2.VideoCapture(self.ir_dev) if cv2 else None
                self._live_timer = QTimer(self)
                self._live_timer.timeout.connect(self._live_frame)
                if self._live_cap and self._live_cap.isOpened():
                    self._live_timer.start(50)
                else:
                    self.live.setText("Live preview unavailable / Élőkép nem elérhető")
                self.face_list = QListWidget()
                self.face_list.setMaximumHeight(90)
                fl.addWidget(self.face_list)
                self._refresh_faces()

                row = QHBoxLayout()
                btn_add = QPushButton("+ Enrol new face / Új arc rögzítése")
                btn_add.clicked.connect(self._add_face)
                btn_del = QPushButton("Delete / Törlés")
                btn_del.clicked.connect(self._del_face)
                btn_ref = QPushButton("Refresh / Frissítés")
                btn_ref.clicked.connect(lambda: self._refresh_faces(use_pkexec=True))
                row.addWidget(btn_add)
                row.addWidget(btn_del)
                row.addWidget(btn_ref)
                fl.addLayout(row)

                crow = QHBoxLayout()
                crow.addWidget(QLabel("Recognition threshold / Felismerési küszöb (certainty):"))
                self.cert_spin = QDoubleSpinBox()
                self.cert_spin.setRange(2.0, 6.0)
                self.cert_spin.setSingleStep(0.1)
                self.cert_spin.setValue(self._read_certainty())
                crow.addWidget(self.cert_spin)
                crow.addStretch()
                fl.addLayout(crow)
            lay.addWidget(gb_face)

        if self.has_fp:
            gb_fp = QGroupBox("Fingerprint reader / Ujjlenyomat-olvasó (fprintd)")
            fpl = QHBoxLayout(gb_fp)
            self.finger_cb = QComboBox()
            self.finger_cb.addItems([
                "right-index-finger", "left-index-finger",
                "right-thumb", "left-thumb", "right-middle-finger"
            ])
            btn_enr = QPushButton("+ Enrol finger / Ujj rögzítése")
            btn_enr.clicked.connect(self._enroll_fp)
            btn_clr = QPushButton("Delete all / Összes törlése")
            btn_clr.clicked.connect(self._clear_fp)
            fpl.addWidget(self.finger_cb)
            fpl.addWidget(btn_enr)
            fpl.addWidget(btn_clr)
            lay.addWidget(gb_fp)

        if self.ir_dev or self.has_fp:
            gb_pam = QGroupBox("Where should biometric unlock be active? / Hol legyen aktív a biometrikus azonosítás?")
            pl = QVBoxLayout(gb_pam)
            for key, (label, files) in PAM_TARGETS.items():
                cb = QCheckBox(label)
                active = (
                    (self.ir_dev and pam_has_module(files, "pam_howdy.so")) or
                    (self.has_fp and pam_has_module(files, "pam_fprintd.so"))
                )
                cb.setChecked(active)
                self.pam_checks[key] = cb
                pl.addWidget(cb)

            btn_save = QPushButton("Save / Mentés (PAM beállítások alkalmazása)")
            btn_save.setStyleSheet("font-weight: bold; padding: 6px;")
            btn_save.clicked.connect(self._save_pam)
            pl.addWidget(btn_save)
            lay.addWidget(gb_pam)
        else:
            lay.addWidget(QLabel("Nem található támogatott biometrikus eszköz ezen a gépen."))

        lay.addStretch()

    def _live_frame(self):
        if not self._live_cap:
            return
        ok, frame = self._live_cap.read()
        if not ok:
            return
        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2RGB) if len(frame.shape)==2 else cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        frame = cv2.flip(frame, 1)
        h,w,ch = frame.shape
        img = QImage(frame.data, w, h, ch*w, QImage.Format.Format_RGB888)
        self.live.setPixmap(QPixmap.fromImage(img).scaled(self.live.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def _read_certainty(self):
        try:
            txt = open("/etc/howdy/config.ini", encoding="utf-8", errors="ignore").read()
            m = re.search(r"^certainty\s*=\s*([0-9.]+)", txt, flags=re.M)
            if m:
                return float(m.group(1))
        except OSError:
            pass
        return 4.2

    def _run_pkexec(self, cmd, ok_msg):
        r = subprocess.run(["pkexec"] + cmd, capture_output=True, text=True)
        if r.returncode == 0:
            QMessageBox.information(self, "Kész", ok_msg)
            return True
        QMessageBox.warning(self, "Hiba", r.stderr or r.stdout or "Sikertelen művelet.")
        return False

    def _run_in_terminal(self, script):
        term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal")
        if not term:
            QMessageBox.warning(self, "Hiba / Error", "No terminal emulator found / Nem található terminálprogram.")
            return False
        if os.path.basename(term) == "gnome-terminal":
            cmd = [term, "--", "bash", "-c", script]
        else:
            cmd = [term, "-e", "bash", "-c", script]
        subprocess.Popen(cmd)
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
        ans = QMessageBox.question(self, "Community PPA / Közösségi PPA", msg)
        if ans != QMessageBox.StandardButton.Yes:
            return
        script = (
            "set -e; "
            "sudo add-apt-repository -y ppa:ubuntuhandbook1/howdy; "
            "sudo apt update; "
            "sudo apt install -y howdy python3-numpy python3-opencv python3-dlib "
            "libpam-python dlib-models libinireader0; "
            f"sudo sed -i 's|^device_path =.*|device_path = {self.ir_dev}|' /etc/howdy/config.ini; "
            "sudo sed -i 's|^certainty =.*|certainty = 4.2|' /etc/howdy/config.ini; "
            "echo; echo 'Howdy installed. Restart Howdy GUI Mint. / Howdy telepítve. Indítsd újra a Howdy GUI Mint programot.'; "
            "read -r -p 'Press Enter to close / Enter a bezáráshoz...'"
        )
        self._run_in_terminal(script)

    def _refresh_faces(self, use_pkexec=False):
        self.face_list.clear()
        user = os.environ.get("USER", "")
        cmd = (["pkexec"] if use_pkexec else []) + ["howdy", "-U", user, "list"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        found = False
        for line in r.stdout.splitlines():
            if re.match(r"^\s*\d+\s+", line):
                self.face_list.addItem(line.strip())
                found = True
        if not found:
            if not use_pkexec:
                self.face_list.addItem("Kattints a Frissítés gombra a mentett arcok megtekintéséhez (root szükséges)")
            else:
                self.face_list.addItem("Nincs még rögzített arc.")

    def _add_face(self):
        if hasattr(self, "_live_timer"):
            self._live_timer.stop()
        if getattr(self, "_live_cap", None):
            self._live_cap.release(); self._live_cap = None
        dlg = FaceEnrollDialog(self.ir_dev, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._populate_faces(getattr(dlg, "list_output", ""))
        if cv2 and hasattr(self, "live"):
            self._live_cap = cv2.VideoCapture(self.ir_dev)
            if self._live_cap.isOpened():
                self._live_timer.start(50)

    def _populate_faces(self, text):
        self.face_list.clear()
        found = False
        for line in text.splitlines():
            if re.match(r"^\s*\d+\s+", line):
                self.face_list.addItem(line.strip())
                found = True
        if not found:
            self.face_list.addItem("Nincs még rögzített arc.")

    def _del_face(self):
        item = self.face_list.currentItem()
        if not item:
            return
        fid = item.text().split()[0]
        if not fid.isdigit():
            return
        user = os.environ.get("USER", "")
        if self._run_pkexec(["howdy", "-U", user, "remove", "-y", fid], "Arc törölve."):
            self._refresh_faces(use_pkexec=True)

    def _enroll_fp(self):
        finger = self.finger_cb.currentText()
        QMessageBox.information(self, "Ujjlenyomat", f"Érintsd meg többször az olvasót ({finger})!")
        r = subprocess.run(["fprintd-enroll", "-f", finger], capture_output=True, text=True)
        QMessageBox.information(self, "Eredmény", r.stdout or r.stderr)

    def _clear_fp(self):
        r = subprocess.run(["fprintd-delete", os.environ.get("USER", "")], capture_output=True, text=True)
        QMessageBox.information(self, "Törölve", r.stdout or r.stderr or "Ujjlenyomatok törölve.")

    def _save_pam(self):
        lines_to_add = []
        if self.ir_dev and shutil.which("howdy"):
            lines_to_add.append("auth sufficient pam_howdy.so # HOWDY-GUI-MINT")
        if self.has_fp:
            lines_to_add.append("auth sufficient pam_fprintd.so # HOWDY-GUI-MINT")

        selected = {k: cb.isChecked() for k, cb in self.pam_checks.items()}
        cert = self.cert_spin.value() if hasattr(self, "cert_spin") else 4.2

        py_patch = f"""
import os, re
targets = {repr({k: v[1] for k, v in PAM_TARGETS.items()})}
selected = {repr(selected)}
add_lines = {repr(lines_to_add)}
import shutil
for k, files in targets.items():
    for path in files:
        if not os.path.exists(path):
            continue
        shutil.copy2(path, path + ".bak-howdy-gui-mint")
        lines = [l for l in open(path).readlines() if "# HOWDY-GUI-MINT" not in l]
        if selected.get(k) and add_lines:
            idx = next((i for i, l in enumerate(lines) if l.strip().startswith("auth")), 1)
            for al in reversed(add_lines):
                lines.insert(idx, al + "\\n")
        open(path, "w").writelines(lines)
cfg = "/etc/howdy/config.ini"
if os.path.exists(cfg):
    txt = open(cfg).read()
    txt = re.sub(r"^certainty\\s*=.*", "certainty = {cert:.1f}", txt, flags=re.M)
    open(cfg, "w").write(txt)
"""
        self._run_pkexec(["python3", "-c", py_patch], "Biometrikus PAM beállítások elmentve!")

STYLESHEET = """
QMainWindow, QWidget { background: #1b1e24; color: #e8eaed; font-size: 14px; }
QGroupBox { border: 1px solid #3a404c; border-radius: 8px; margin-top: 12px; padding-top: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QPushButton { background: #2a2f38; border: 1px solid #3a404c; border-radius: 8px; padding: 8px 14px; }
QPushButton:hover { background: #343b47; }
QListWidget, QLineEdit, QComboBox, QDoubleSpinBox { background: #14171c; border: 1px solid #2a2f38; border-radius: 6px; padding: 4px; }
"""

if __name__ == "__main__":
    import sys
    from PyQt6.QtWidgets import QMainWindow
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLESHEET)
    win = QMainWindow()
    win.setWindowTitle("Howdy GUI Mint — Face Recognition Manager")
    win.resize(560, 620)
    win.setCentralWidget(BiometricsWidget())
    win.show()
    sys.exit(app.exec())
