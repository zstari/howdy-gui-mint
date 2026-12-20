import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "howdy_gui_mint", ROOT / "howdy-gui-mint.py"
)
APP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(APP)

HOWDY_LINE = (
    "auth sufficient /usr/lib/security/howdy/pam_howdy.so # HOWDY-GUI-MINT"
)
GLOBAL_HOWDY_LINE = (
    "auth\t[success=2 default=ignore]\t"
    "/usr/lib/security/howdy/pam_howdy.so"
)


def run_script(script):
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
    )


class PamTargetResolutionTests(unittest.TestCase):
    def test_mint27_cinnamon_is_preferred_over_screensaver(self):
        existing = {
            "/etc/pam.d/lightdm",
            "/etc/pam.d/cinnamon",
            "/etc/pam.d/cinnamon-screensaver",
            "/etc/pam.d/sudo",
        }
        targets = APP.resolve_pam_targets(existing.__contains__)
        self.assertEqual(targets["lock"][1], ["/etc/pam.d/cinnamon"])

    def test_cinnamon_screensaver_is_fallback(self):
        existing = {
            "/etc/pam.d/lightdm",
            "/etc/pam.d/cinnamon-screensaver",
            "/etc/pam.d/sudo",
        }
        targets = APP.resolve_pam_targets(existing.__contains__)
        self.assertEqual(
            targets["lock"][1], ["/etc/pam.d/cinnamon-screensaver"]
        )

    def test_missing_both_lock_candidates_names_primary_target(self):
        targets = APP.resolve_pam_targets(lambda _path: False)
        self.assertEqual(targets["lock"][1], ["/etc/pam.d/cinnamon"])


class SelectedMissingPamTargetTests(unittest.TestCase):
    """Regression: Save crashed iterating (label, [path]) tuples as files."""

    def test_exact_resolve_structure_selected_login_lock(self):
        existing = {"/etc/pam.d/lightdm", "/etc/pam.d/cinnamon"}
        targets = APP.resolve_pam_targets(existing.__contains__)
        # Exact live structure: values are (label, [path]) tuples.
        self.assertIsInstance(targets["login"], tuple)
        self.assertEqual(targets["lock"][1], ["/etc/pam.d/cinnamon"])
        # sudo is missing but unselected (password-only): no crash, no hit.
        self.assertEqual(
            APP.selected_missing_pam_targets(
                {"login": True, "lock": True, "sudo": False},
                targets,
                exists=existing.__contains__,
            ),
            [],
        )

    def test_exact_resolve_structure_selected_missing_is_reported(self):
        targets = APP.resolve_pam_targets(lambda _path: False)
        self.assertEqual(
            APP.selected_missing_pam_targets(
                {"login": True, "lock": True, "sudo": False},
                targets,
                exists=lambda _path: False,
            ),
            ["/etc/pam.d/lightdm", "/etc/pam.d/cinnamon"],
        )

    def test_legacy_list_targets_still_work(self):
        targets = {"login": ["/etc/pam.d/lightdm"], "sudo": ["/etc/pam.d/sudo"]}
        self.assertEqual(
            APP.selected_missing_pam_targets(
                {"login": True, "sudo": True}, targets,
                exists=lambda path: path.endswith("lightdm"),
            ),
            ["/etc/pam.d/sudo"],
        )
        self.assertEqual(APP.pam_target_files(targets["login"]),
                         ["/etc/pam.d/lightdm"])
        self.assertEqual(APP.pam_target_label("login", targets["login"]), "login")


class QtPlatformSelectionTests(unittest.TestCase):
    def choose(self, env, plugin_dirs=(), argv=None):
        return APP.choose_qt_platform(env, argv=argv, plugin_dirs=list(plugin_dirs))

    def test_wayland_with_plugin_uses_native_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "libqwayland.so").touch()
            env = {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"}
            self.assertIsNone(self.choose(env, [tmp]))

    def test_wayland_without_plugin_falls_back_to_xcb(self):
        env = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
        self.assertEqual(self.choose(env, []), "xcb")
        applied = dict(env)
        self.assertEqual(
            APP.apply_qt_platform_fallback(applied, plugin_dirs=[]), "xcb"
        )
        self.assertEqual(applied["QT_QPA_PLATFORM"], "xcb")

    def test_wayland_without_plugin_or_display_left_alone(self):
        env = {"XDG_SESSION_TYPE": "wayland"}
        self.assertIsNone(self.choose(env, []))

    def test_x11_session_left_alone(self):
        env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}
        self.assertIsNone(self.choose(env, []))

    def test_explicit_platform_is_respected(self):
        env = {
            "XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0",
            "QT_QPA_PLATFORM": "wayland",
        }
        self.assertIsNone(self.choose(env, []))
        env = {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"}
        self.assertIsNone(self.choose(env, [], argv=["-platform", "wayland"]))
        self.assertIsNone(self.choose(env, [], argv=["-platform=offscreen"]))


class _FakeCapture:
    def __init__(self, opened):
        self._opened = opened
        self.released = False
        self.settings = []

    def isOpened(self):
        return self._opened

    def set(self, prop, value):
        self.settings.append((prop, value))
        return True

    def release(self):
        self.released = True


class _FakeCv2:
    CAP_V4L2 = 200
    CAP_PROP_BUFFERSIZE = 38
    CAP_PROP_OPEN_TIMEOUT_MSEC = 53
    CAP_PROP_READ_TIMEOUT_MSEC = 54

    def __init__(self, results):
        # results: list of bool, one per VideoCapture call, in order.
        self.results = list(results)
        self.calls = []
        self.captures = []

    def VideoCapture(self, source, backend=None):
        self.calls.append((source, backend))
        cap = _FakeCapture(self.results.pop(0) if self.results else False)
        self.captures.append(cap)
        return cap


class CameraOpenTests(unittest.TestCase):
    def test_v4l2_path_first_no_default_backend(self):
        fake = _FakeCv2([True])
        cap, backend = APP.open_camera(
            "/dev/video2", cv2_module=fake, sleep=lambda _s: None
        )
        self.assertIsNotNone(cap)
        self.assertEqual(backend, "V4L2")
        self.assertEqual(fake.calls, [("/dev/video2", _FakeCv2.CAP_V4L2)])

    def test_v4l2_index_fallback_before_default(self):
        fake = _FakeCv2([False, True])
        cap, backend = APP.open_camera(
            "/dev/video2", cv2_module=fake, sleep=lambda _s: None
        )
        self.assertIsNotNone(cap)
        self.assertEqual(backend, "V4L2")
        self.assertEqual(
            fake.calls,
            [("/dev/video2", _FakeCv2.CAP_V4L2), (2, _FakeCv2.CAP_V4L2)],
        )
        self.assertTrue(fake.captures[0].released)

    def test_default_backend_tried_exactly_once_last(self):
        fake = _FakeCv2([False, False, False])
        cap, tried = APP.open_camera(
            "/dev/video2", cv2_module=fake, sleep=lambda _s: None
        )
        self.assertIsNone(cap)
        self.assertEqual(tried, ["V4L2", "V4L2", "default"])
        self.assertEqual(fake.calls[-1], ("/dev/video2", None))
        self.assertEqual(len(fake.calls), 3)  # bounded, no GStreamer loop
        self.assertTrue(all(c.released for c in fake.captures))

    def test_no_v4l2_constant_uses_default_once(self):
        class NoV4l2(_FakeCv2):
            CAP_V4L2 = None

        fake = NoV4l2([True])
        cap, backend = APP.open_camera(
            "/dev/video2", cv2_module=fake, sleep=lambda _s: None
        )
        self.assertIsNotNone(cap)
        self.assertEqual(fake.calls, [("/dev/video2", None)])

    def test_unavailable_message_says_auth_can_still_work(self):
        message = APP.camera_unavailable_message("/dev/video2", ["V4L2"])
        self.assertIn("preview unavailable", message)
        self.assertIn("Face authentication can still work", message)
        self.assertIn("előnézet nem elérhető", message)


class InstallerDryRunTests(unittest.TestCase):
    def run_script_file(self, name, home):
        env = dict(os.environ, HOME=str(home))
        return subprocess.run(
            ["bash", str(ROOT / name), "--dry-run"],
            capture_output=True, text=True, timeout=30, env=env,
            stdin=subprocess.DEVNULL,
        )

    def test_install_dry_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_script_file("install.sh", tmp)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Dry run", result.stdout)
            self.assertFalse(Path(tmp, ".local").exists())

    def test_uninstall_dry_run_removes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = Path(tmp, ".local", "bin", "howdy-gui-mint.py")
            sentinel.parent.mkdir(parents=True)
            sentinel.write_text("keep\n")
            result = self.run_script_file("uninstall.sh", tmp)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Dry run", result.stdout)
            self.assertTrue(sentinel.exists())


class PamPatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.lightdm = self.dir / "lightdm"
        self.lock = self.dir / "cinnamon"
        self.sudo = self.dir / "sudo"
        self.login = self.dir / "login"
        self.common_auth = self.dir / "common-auth"
        for path in (self.lightdm, self.lock, self.sudo, self.login):
            path.write_text("# comment\n@include common-auth\naccount required pam_unix.so\n")
        self.common_auth.write_text(
            "# pam-auth-update generated\n"
            "auth [success=1 default=ignore] pam_unix.so nullok try_first_pass\n"
            "auth requisite pam_deny.so\n"
            "auth required pam_permit.so\n"
        )
        self.targets = {
            "login": [str(self.lightdm)],
            "lock": [str(self.lock)],
            "sudo": [str(self.sudo)],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def patch(self, selected):
        script = APP.build_pam_patch_script(
            selected, [HOWDY_LINE], self.targets,
            global_files=[str(self.common_auth)],
        )
        result = run_script(script)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        return result, payload

    def test_selected_lock_is_added_once_with_backup_and_login_untouched(self):
        login_before = self.login.read_text()
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(payload["changed"], [str(self.lock)])
        text = self.lock.read_text()
        self.assertEqual(text.count(HOWDY_LINE), 1)
        self.assertLess(text.index(HOWDY_LINE), text.index("@include common-auth"))
        backup = Path(str(self.lock) + APP.PAM_BACKUP_SUFFIX)
        self.assertTrue(backup.exists())
        self.assertNotIn(HOWDY_LINE, backup.read_text())
        self.assertEqual(self.login.read_text(), login_before)

        # Saving again is verified as unchanged and does not overwrite the
        # earliest backup with an already-modified file.
        backup_before = backup.read_text()
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn(str(self.lock), payload["unchanged"])
        self.assertEqual(backup.read_text(), backup_before)

    def test_resolved_tuple_targets_payload(self):
        # Root patch payload must receive plain file lists, not the
        # (label, [path]) tuples resolve_pam_targets() returns.
        resolved_like = {
            "login": ("Login label", [str(self.lightdm)]),
            "lock": ("Lock label", [str(self.lock)]),
            "sudo": ("Sudo label", [str(self.sudo)]),
        }
        script = APP.build_pam_patch_script(
            {"login": True, "lock": True, "sudo": False},
            [HOWDY_LINE], resolved_like,
            global_files=[str(self.common_auth)],
        )
        result = run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["scoped_active"], ["login", "lock"])
        self.assertEqual(payload["scoped_inactive"], ["sudo"])
        self.assertNotIn("pam_howdy.so", self.sudo.read_text())

    def test_missing_selected_target_changes_nothing(self):
        self.lock.unlink()
        before = self.sudo.read_text()
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": True}
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(payload["missing_selected"], [str(self.lock)])
        self.assertEqual(self.sudo.read_text(), before)
        self.assertFalse(Path(str(self.sudo) + APP.PAM_BACKUP_SUFFIX).exists())

    def test_unselect_removes_only_own_marker_and_preserves_manual_line(self):
        manual = "auth sufficient pam_howdy.so\n"
        self.lock.write_text(manual + HOWDY_LINE + "\n@include common-auth\n")
        result, payload = self.patch(
            {"login": False, "lock": False, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.lock.read_text()
        self.assertIn(manual, text)
        self.assertNotIn(APP.PAM_MARKER, text)
        self.assertTrue(payload["manual_remaining"])

    def test_manual_module_is_not_duplicated_when_selected(self):
        self.lock.write_text(
            "auth sufficient pam_howdy.so\n@include common-auth\n"
        )
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.lock.read_text().count("pam_howdy.so"), 1)
        self.assertTrue(payload["manual_active"])

    def test_global_common_auth_detection(self):
        self.common_auth.write_text(
            GLOBAL_HOWDY_LINE + "\n"
            "# auth sufficient pam_howdy.so (comment only)\n"
            "auth [success=1 default=ignore] pam_unix.so\n"
        )
        found = APP.detect_global_howdy_pam([str(self.common_auth)])
        self.assertEqual(list(found), [str(self.common_auth)])
        self.assertEqual(len(found[str(self.common_auth)]), 1)
        self.assertEqual(
            APP.preferred_howdy_module(found),
            "/usr/lib/security/howdy/pam_howdy.so",
        )

    def test_backup_common_auth_is_not_global_howdy(self):
        # Live regression: after a successful migration, common-auth is
        # clean but common-auth.bak-howdy-gui-mint intentionally still
        # contains the removed global line.  It must not be detected as
        # active global Howdy (no warning / migration prompt state), and
        # the root patcher must neither check nor modify it.
        backup = self.dir / "common-auth.bak-howdy-gui-mint"
        backup.write_text(GLOBAL_HOWDY_LINE + "\n")
        variants = [
            self.dir / "common-auth.dpkg-old",
            self.dir / "common-auth.tmp",
            self.dir / "common-session.bak-howdy-gui-mint",
        ]
        for path in variants:
            path.write_text(GLOBAL_HOWDY_LINE + "\n")
        supplied = [str(self.common_auth), str(backup)] + [
            str(path) for path in variants
        ]
        self.assertEqual(APP.detect_global_howdy_pam(supplied), {})
        self.assertEqual(
            APP.canonical_global_pam_files(str(self.dir)),
            [
                str(self.dir / name)
                for name in (
                    "common-auth",
                    "common-account",
                    "common-password",
                    "common-session",
                    "common-session-noninteractive",
                )
            ],
        )

        backup_before = backup.read_text()
        script = APP.build_pam_patch_script(
            {"login": True, "lock": True, "sudo": False},
            [HOWDY_LINE],
            self.targets,
            global_files=supplied,
        )
        self.assertNotIn("glob.", script)
        self.assertNotIn("common-*", script)
        result = run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["global_checked"], [str(self.common_auth)])
        self.assertFalse(payload["global_removed"])
        self.assertEqual(payload["global_changed"], [])
        self.assertEqual(payload["scoped_active"], ["login", "lock"])
        self.assertEqual(payload["scoped_inactive"], ["sudo"])
        self.assertEqual(backup.read_text(), backup_before)
        self.assertFalse(
            Path(str(backup) + APP.PAM_BACKUP_SUFFIX).exists()
        )
        for path in variants:
            self.assertEqual(path.read_text(), GLOBAL_HOWDY_LINE + "\n")

    def test_global_migrates_to_login_and_lock_only(self):
        login_before = self.login.read_text()
        self.common_auth.write_text(
            "# pam-auth-update generated\n"
            + GLOBAL_HOWDY_LINE + "\n"
            "auth [success=1 default=ignore] pam_unix.so nullok try_first_pass\n"
            "auth requisite pam_deny.so\n"
            "auth required pam_permit.so\n"
            "# manual note mentioning pam_howdy.so must stay\n"
        )
        result, payload = self.patch(
            {"login": True, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(payload["global_removed"])
        self.assertEqual(payload["global_changed"], [str(self.common_auth)])
        self.assertEqual(payload["scoped_active"], ["login", "lock"])
        self.assertEqual(payload["scoped_inactive"], ["sudo"])

        common = self.common_auth.read_text()
        self.assertNotIn("/usr/lib/security/howdy/pam_howdy.so", common)
        self.assertIn("pam_unix.so", common)  # password fallback preserved
        self.assertIn("# manual note mentioning pam_howdy.so must stay", common)
        backup = Path(str(self.common_auth) + APP.PAM_BACKUP_SUFFIX)
        self.assertIn(GLOBAL_HOWDY_LINE, backup.read_text())

        self.assertEqual(self.lightdm.read_text().count(HOWDY_LINE), 1)
        self.assertEqual(self.lock.read_text().count(HOWDY_LINE), 1)
        self.assertNotIn("pam_howdy.so", self.sudo.read_text())
        self.assertEqual(self.login.read_text(), login_before)

        # Repeated save is idempotent and does not overwrite earliest backup.
        backup_before = backup.read_text()
        result, payload = self.patch(
            {"login": True, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(payload["global_removed"])
        self.assertEqual(payload["scoped_active"], ["login", "lock"])
        self.assertEqual(self.lightdm.read_text().count(HOWDY_LINE), 1)
        self.assertEqual(self.lock.read_text().count(HOWDY_LINE), 1)
        self.assertEqual(backup.read_text(), backup_before)

    def test_fallback_cinnamon_screensaver_target_migrates(self):
        fallback = self.dir / "cinnamon-screensaver"
        fallback.write_text("# comment\n@include common-auth\n")
        self.common_auth.write_text(GLOBAL_HOWDY_LINE + "\nauth required pam_permit.so\n")
        targets = dict(self.targets)
        targets["lock"] = [str(fallback)]
        script = APP.build_pam_patch_script(
            {"login": True, "lock": True, "sudo": False},
            [HOWDY_LINE], targets,
            global_files=[str(self.common_auth)],
        )
        result = run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["scoped_active"], ["login", "lock"])
        self.assertEqual(fallback.read_text().count(HOWDY_LINE), 1)
        self.assertNotIn("pam_howdy.so", self.sudo.read_text())
        self.assertNotIn("pam_howdy.so", self.common_auth.read_text())

    def test_missing_both_lock_candidates_changes_nothing(self):
        self.common_auth.write_text(GLOBAL_HOWDY_LINE + "\nauth required pam_permit.so\n")
        common_before = self.common_auth.read_text()
        lightdm_before = self.lightdm.read_text()
        self.lock.unlink()
        # Resolve exactly as the GUI does when neither candidate exists;
        # the patcher must fail before removing the global line.
        resolved = APP.resolve_pam_targets(
            lambda path: path in {str(self.lightdm), str(self.sudo)}
        )
        # Point the resolved /etc paths at this test's files while keeping
        # the missing primary lock filename.
        targets = {
            "login": [str(self.lightdm)],
            "lock": [str(self.dir / Path(resolved["lock"][1][0]).name)],
            "sudo": [str(self.sudo)],
        }
        script = APP.build_pam_patch_script(
            {"login": True, "lock": True, "sudo": False},
            [HOWDY_LINE], targets,
            global_files=[str(self.common_auth)],
        )
        result = run_script(script)
        self.assertEqual(result.returncode, 2)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["missing_selected"], targets["lock"])
        self.assertEqual(self.common_auth.read_text(), common_before)
        self.assertEqual(self.lightdm.read_text(), lightdm_before)

    def test_missing_selected_target_keeps_global_line_and_changes_nothing(self):
        self.common_auth.write_text(GLOBAL_HOWDY_LINE + "\nauth required pam_permit.so\n")
        common_before = self.common_auth.read_text()
        lightdm_before = self.lightdm.read_text()
        self.lock.unlink()
        result, payload = self.patch(
            {"login": True, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(payload["missing_selected"], [str(self.lock)])
        self.assertEqual(self.common_auth.read_text(), common_before)
        self.assertEqual(self.lightdm.read_text(), lightdm_before)
        self.assertFalse(Path(str(self.common_auth) + APP.PAM_BACKUP_SUFFIX).exists())
        self.assertFalse(Path(str(self.lightdm) + APP.PAM_BACKUP_SUFFIX).exists())

    def test_global_pam_python_line_is_removed_manual_target_preserved(self):
        manual = "auth sufficient /usr/lib/security/howdy/pam_howdy.so\n"
        self.lock.write_text(manual + "@include common-auth\n")
        self.common_auth.write_text(
            "auth [success=2 default=ignore] pam_python.so "
            "/lib/security/howdy/pam.py\n"
            "auth [success=1 default=ignore] pam_unix.so\n"
        )
        result, payload = self.patch(
            {"login": False, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(payload["global_removed"])
        self.assertNotIn("howdy/pam.py", self.common_auth.read_text())
        self.assertEqual(self.lock.read_text().count("pam_howdy.so"), 1)
        self.assertIn(manual, self.lock.read_text())
        self.assertTrue(payload["manual_active"])


class FaceListParserTests(unittest.TestCase):
    def test_real_table_output(self):
        faces = APP.parse_face_list(
            "Known face models for zstari:\n"
            "\tID  Date                 Label\n"
            "\t0   2026-12-20 13:27:53  Alap\n"
            "\t2   2026-12-20 14:01:02  Szemüveg\n"
        )
        self.assertEqual([face_id for face_id, _ in faces], ["0", "2"])
        self.assertIn("Alap", faces[0][1])
        self.assertIn("2026-12-20 13:27:53", faces[0][1])

    def test_plain_csv_and_labelled_variants(self):
        self.assertEqual(
            APP.parse_face_list("0,2026-12-20 13:27:53,Alap\n")[0][0], "0"
        )
        self.assertEqual(APP.parse_face_list("1: Szemüveg\n")[0][0], "1")
        labelled = APP.parse_face_list(
            "ID: 3 Date: 2026-12-20 13:27:53 Label: Alap\n"
        )
        self.assertEqual(labelled[0][0], "3")
        self.assertIn("Alap", labelled[0][1])

    def test_no_models_and_headers_are_empty(self):
        self.assertEqual(APP.parse_face_list("Known face models for zstari:\nID Date Label\n"), [])
        self.assertEqual(APP.parse_face_list("No face models found.\n"), [])


class CertaintyPatchTests(unittest.TestCase):
    def test_existing_value_is_replaced_and_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.ini"
            cfg.write_text("[core]\ncertainty = 4.2\ndevice_path = /dev/video2\n")
            result = run_script(APP.build_certainty_patch_script(3.7, str(cfg)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            payload = json.loads(result.stdout.strip())
            self.assertTrue(payload["changed"])
            self.assertIn("certainty = 3.7", cfg.read_text())

    def test_missing_key_is_inserted_under_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.ini"
            cfg.write_text("[core]\ndevice_path = /dev/video2\n")
            result = run_script(APP.build_certainty_patch_script(4.5, str(cfg)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("[core]\ncertainty = 4.5", cfg.read_text())

    def test_missing_config_is_an_error_not_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "missing.ini"
            result = run_script(APP.build_certainty_patch_script(4.5, str(cfg)))
            self.assertEqual(result.returncode, 2)
            self.assertIn("error", json.loads(result.stdout.strip()))


class AsyncCommandHelperTests(unittest.TestCase):
    def test_success_and_failure_are_reported(self):
        rc, stdout, stderr, timed_out = APP.run_command_sync(
            [sys.executable, "-c", "print('ok')"], timeout=5
        )
        self.assertEqual((rc, stdout.strip(), timed_out), (0, "ok", False))

        rc, stdout, stderr, timed_out = APP.run_command_sync(
            [sys.executable, "-c", "raise SystemExit(7)"], timeout=5
        )
        self.assertEqual(rc, 7)
        self.assertFalse(timed_out)

    def test_timeout_kills_process_group_promptly(self):
        started = time.monotonic()
        rc, stdout, stderr, timed_out = APP.run_command_sync(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout=0.2,
        )
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(rc, 124)
        self.assertTrue(timed_out)
        self.assertIn("timed out", stderr)

    def test_cancellation_kills_process_group_promptly(self):
        cancel = threading.Event()
        timer = threading.Timer(0.2, cancel.set)
        started = time.monotonic()
        timer.start()
        try:
            rc, stdout, stderr, timed_out = APP.run_command_sync(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                timeout=30,
                cancel_event=cancel,
            )
        finally:
            timer.cancel()
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(rc, 130)
        self.assertFalse(timed_out)
        self.assertIn("cancelled", stderr)



class AuditPamRegressionTests(unittest.TestCase):
    """Bugs found by the full audit, each with a regression test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.lightdm = self.dir / "lightdm"
        self.lock = self.dir / "cinnamon"
        self.sudo = self.dir / "sudo"
        self.common_auth = self.dir / "common-auth"
        for path in (self.lightdm, self.lock, self.sudo):
            path.write_text("# comment\n@include common-auth\n")
        self.common_auth.write_text(
            "auth [success=1 default=ignore] pam_unix.so nullok\n"
            "auth requisite pam_deny.so\n"
            "auth required pam_permit.so\n"
        )
        self.targets = {
            "login": [str(self.lightdm)],
            "lock": [str(self.lock)],
            "sudo": [str(self.sudo)],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def patch(self, selected, add_lines=None, targets=None, global_files=None):
        script = APP.build_pam_patch_script(
            selected,
            [HOWDY_LINE] if add_lines is None else add_lines,
            self.targets if targets is None else targets,
            global_files=[str(self.common_auth)]
            if global_files is None else global_files,
        )
        result = run_script(script)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        return result, payload

    def test_commented_own_line_is_not_active_and_is_preserved(self):
        commented = "# auth sufficient pam_howdy.so # HOWDY-GUI-MINT\n"
        self.lock.write_text(commented + "@include common-auth\n")
        self.assertFalse(APP.pam_has_own_line([str(self.lock)]))
        result, payload = self.patch(
            {"login": False, "lock": False, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(commented, self.lock.read_text())
        self.assertEqual(payload["scoped_inactive"], ["login", "lock", "sudo"])

    def test_marker_on_pam_unix_line_is_never_removed(self):
        # The marker in a comment on the password line used to make a
        # save delete pam_unix, breaking password fallback.
        unix_line = "auth sufficient pam_unix.so # HOWDY-GUI-MINT\n"
        self.lock.write_text(unix_line + "@include common-auth\n")
        result, _payload = self.patch(
            {"login": False, "lock": False, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(unix_line, self.lock.read_text())

    def test_insertion_after_preliminary_controls_before_common_auth(self):
        self.lightdm.write_text(
            "auth requisite pam_nologin.so\n"
            "auth required pam_env.so readenv=1\n"
            "auth required pam_succeed_if.so user ingroup users\n"
            "@include common-auth\n"
            "auth optional pam_gnome_keyring.so\n"
        )
        result, _payload = self.patch(
            {"login": True, "lock": False, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.lightdm.read_text()
        self.assertLess(text.index("pam_nologin.so"), text.index(HOWDY_LINE))
        self.assertLess(text.index("pam_succeed_if.so"), text.index(HOWDY_LINE))
        self.assertLess(text.index(HOWDY_LINE), text.index("@include common-auth"))

    def test_insertion_before_pam_unix_without_include(self):
        self.sudo.write_text(
            "auth required pam_env.so\n"
            "auth [success=2 default=ignore] pam_unix.so nullok\n"
            "auth requisite pam_deny.so\n"
        )
        result, payload = self.patch(
            {"login": False, "lock": False, "sudo": True}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = self.sudo.read_text()
        self.assertLess(text.index("pam_env.so"), text.index(HOWDY_LINE))
        self.assertLess(text.index(HOWDY_LINE), text.index("pam_unix.so"))
        self.assertEqual(payload["scoped_active"], ["sudo"])

    def test_all_unselected_removes_own_and_global(self):
        self.common_auth.write_text(
            GLOBAL_HOWDY_LINE + "\nauth required pam_unix.so\n"
        )
        self.lock.write_text(HOWDY_LINE + "\n@include common-auth\n")
        result, payload = self.patch(
            {"login": False, "lock": False, "sudo": False}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(payload["global_removed"])
        self.assertNotIn("pam_howdy.so", self.lock.read_text())
        self.assertNotIn("pam_howdy.so", self.common_auth.read_text())
        self.assertIn("pam_unix.so", self.common_auth.read_text())
        self.assertEqual(payload["scoped_active"], [])

    def test_global_in_common_session_is_removed(self):
        session = self.dir / "common-session"
        session.write_text(GLOBAL_HOWDY_LINE + "\nsession required pam_unix.so\n")
        result, payload = self.patch(
            {"login": True, "lock": False, "sudo": False},
            global_files=[str(self.common_auth), str(session)],
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(payload["global_removed"])
        self.assertNotIn("pam_howdy.so", session.read_text())
        self.assertIn("pam_unix.so", session.read_text())

    def test_manual_required_after_deny_warns(self):
        self.sudo.write_text(
            "auth requisite pam_deny.so\nauth required pam_howdy.so\n"
        )
        result, payload = self.patch(
            {"login": False, "lock": False, "sudo": True}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(payload["manual_warnings"])
        self.assertTrue(any("required" in w for w in payload["manual_warnings"]))
        # Manual line preserved exactly.
        self.assertIn("auth required pam_howdy.so", self.sudo.read_text())

    def test_session_fprintd_does_not_tick_checkbox_helper(self):
        self.lock.write_text("session optional pam_fprintd.so\n")
        self.assertFalse(
            APP.pam_has_manual_module([str(self.lock)], "pam_fprintd.so")
        )
        self.lock.write_text("auth sufficient pam_fprintd.so\n")
        self.assertTrue(
            APP.pam_has_manual_module([str(self.lock)], "pam_fprintd.so")
        )

    def test_login_target_and_bad_add_lines_are_refused(self):
        with self.assertRaises(ValueError):
            APP.build_pam_patch_script(
                {"login": True},
                [HOWDY_LINE],
                {"login": [str(self.dir / "login")]},
                global_files=[],
            )
        with self.assertRaises(ValueError):
            APP.build_pam_patch_script(
                {"lock": True},
                ["auth sufficient pam_unix.so # HOWDY-GUI-MINT"],
                self.targets,
                global_files=[],
            )
        with self.assertRaises(ValueError):
            APP.build_pam_patch_script(
                {"lock": True},
                [HOWDY_LINE, HOWDY_LINE],
                self.targets,
                global_files=[],
            )

    def test_same_file_selected_and_unselected_is_refused(self):
        with self.assertRaises(ValueError):
            APP.build_pam_patch_script(
                {"login": True, "lock": False},
                [HOWDY_LINE],
                {
                    "login": [str(self.lock)],
                    "lock": [str(self.lock)],
                },
                global_files=[],
            )

    def test_dangling_backup_symlink_aborts_unchanged(self):
        victim = self.dir / "victim"
        Path(str(self.lock) + APP.PAM_BACKUP_SUFFIX).symlink_to(victim)
        before = self.lock.read_text()
        result, payload = self.patch(
            {"login": True, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("backup", payload["error"])
        self.assertEqual(self.lock.read_text(), before)
        self.assertNotIn("pam_howdy.so", self.lightdm.read_text())
        self.assertFalse(victim.exists())

    def test_backup_directory_aborts_before_any_write(self):
        Path(str(self.lock) + APP.PAM_BACKUP_SUFFIX).mkdir()
        result, _payload = self.patch(
            {"login": True, "lock": True, "sudo": False}
        )
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("pam_howdy.so", self.lightdm.read_text())
        self.assertNotIn("pam_howdy.so", self.lock.read_text())

    def test_checkbox_initial_state_matrix(self):
        self.lock.write_text(HOWDY_LINE + "\n@include common-auth\n")
        # Scoped own line, no global: checked.
        self.assertTrue(APP.pam_checkbox_initial_state(
            "lock", [str(self.lock)], False, None, False))
        self.assertFalse(APP.pam_checkbox_initial_state(
            "sudo", [str(self.sudo)], False, None, False))
        # Global migration default: login+lock, sudo password-only.
        self.assertTrue(APP.pam_checkbox_initial_state(
            "login", [str(self.lightdm)], True, None, False))
        self.assertFalse(APP.pam_checkbox_initial_state(
            "sudo", [str(self.sudo)], True, None, False))
        # Preserved selection wins; missing target never selected.
        self.assertTrue(APP.pam_checkbox_initial_state(
            "sudo", [str(self.sudo)], True, True, False))
        self.assertFalse(APP.pam_checkbox_initial_state(
            "lock", [str(self.lock)], False, True, True))


class AuditCertaintyTests(unittest.TestCase):
    def test_bounds_and_non_finite_rejected(self):
        for bad in (float("nan"), float("inf"), -5, 0, 1.9, 6.1, 99, "x", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                APP.build_certainty_patch_script(bad, "/tmp/config.ini")
        for good in (2.0, 4.2, 6.0):
            APP.build_certainty_patch_script(good, "/tmp/config.ini")

    def test_other_section_certainty_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.ini"
            cfg.write_text(
                "[video]\ncertainty = 9.9\ndevice_path = /dev/video2\n"
                "[core] # main\n"
            )
            result = run_script(APP.build_certainty_patch_script(4.0, str(cfg)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            text = cfg.read_text()
            self.assertIn("[video]\ncertainty = 9.9", text)
            self.assertEqual(text.count("[core]"), 1)
            self.assertIn("[core] # main\ncertainty = 4.0", text)
            self.assertEqual(APP.parse_howdy_config(text)["certainty"], 4.0)
            self.assertEqual(
                APP.parse_howdy_config(text)["device_path"], "/dev/video2"
            )

    def test_duplicate_core_certainty_collapsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.ini"
            cfg.write_text("[core]\ncertainty = 3.0\ncertainty = 5.0\n")
            result = run_script(APP.build_certainty_patch_script(4.5, str(cfg)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(cfg.read_text().count("certainty ="), 1)
            self.assertIn("certainty = 4.5", cfg.read_text())

    def test_parse_config_ignores_comments_and_other_sections(self):
        parsed = APP.parse_howdy_config(
            "# certainty = 1.0\n[video]\n#device_path = /dev/video9\n"
            "device_path = /dev/video2\n[core]\ncertainty = 4.2\n"
        )
        self.assertEqual(parsed, {"certainty": 4.2, "device_path": "/dev/video2"})


class AuditCameraDetectionTests(unittest.TestCase):
    def make_sysfs(self, root, entries):
        for node, name in entries.items():
            directory = Path(root, node)
            directory.mkdir(parents=True)
            (directory / "name").write_text(name + "\n")

    def test_configured_device_wins_over_sysfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = Path(tmp, "sysfs")
            self.make_sysfs(sysfs, {"video0": "Integrated IR Camera"})
            cfg = Path(tmp, "config.ini")
            cfg.write_text("[video]\ndevice_path = /dev/video2\n")
            dev, _name = APP.detect_ir_camera(
                sysfs_dir=str(sysfs),
                by_id_dir=str(Path(tmp, "by-id")),
                config_path=str(cfg),
                exists=lambda path: path == "/dev/video2",
            )
            self.assertEqual(dev, "/dev/video2")

    def test_ir_word_match_and_numeric_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = Path(tmp, "sysfs")
            self.make_sysfs(sysfs, {
                "video0": "Virtual Camera",
                "video10": "HP IR Camera",
                "video2": "Integrated IR Camera",
            })
            cfg = Path(tmp, "config.ini")
            cfg.write_text("[core]\ncertainty = 4.2\n")
            dev, _name = APP.detect_ir_camera(
                sysfs_dir=str(sysfs),
                by_id_dir=str(Path(tmp, "by-id")),
                config_path=str(cfg),
                exists=lambda path: True,
            )
            self.assertEqual(dev, "/dev/video2")

    def test_no_ir_camera(self):
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = Path(tmp, "sysfs")
            self.make_sysfs(sysfs, {"video0": "Integrated Camera"})
            dev, name = APP.detect_ir_camera(
                sysfs_dir=str(sysfs),
                by_id_dir=str(Path(tmp, "by-id")),
                config_path=str(Path(tmp, "missing.ini")),
                exists=lambda path: False,
            )
            self.assertEqual((dev, name), (None, None))

    def test_normalize_frame_variants(self):
        class FakeFrame:
            def __init__(self, shape, dtype="uint8"):
                self.shape = shape
                self.dtype = dtype

        class FakeCv2:
            COLOR_GRAY2RGB = 1
            COLOR_BGR2RGB = 2
            COLOR_BGRA2RGB = 3

            def __init__(self):
                self.calls = []

            def cvtColor(self, frame, code):
                self.calls.append(code)
                return FakeFrame((frame.shape[0], frame.shape[1], 3))

            def convertScaleAbs(self, frame, alpha=1.0):
                self.calls.append(("scale", alpha))
                return FakeFrame(frame.shape, "uint8")

        fake = FakeCv2()
        APP.normalize_frame(FakeFrame((10, 10)), fake)
        APP.normalize_frame(FakeFrame((10, 10, 1)), fake)
        APP.normalize_frame(FakeFrame((10, 10, 3)), fake)
        APP.normalize_frame(FakeFrame((10, 10, 4)), fake)
        APP.normalize_frame(FakeFrame((10, 10), "uint16"), fake)
        self.assertEqual(
            fake.calls, [1, 1, 2, 3, ("scale", 1.0 / 256.0), 1]
        )
        with self.assertRaises(ValueError):
            APP.normalize_frame(FakeFrame((10, 10, 5)), fake)
        with self.assertRaises(ValueError):
            APP.normalize_frame(FakeFrame((10,)), fake)


class AuditCommandAndValidationTests(unittest.TestCase):
    def test_grandchild_holding_pipes_does_not_hang(self):
        started = time.monotonic()
        rc, stdout, _stderr, timed_out = APP.run_command_sync(
            [sys.executable, "-c",
             "import subprocess, sys; "
             "subprocess.Popen([sys.executable, '-c', "
             "'import time; time.sleep(30)']); print('done', flush=True)"],
            timeout=10,
        )
        self.assertLess(time.monotonic() - started, 6)
        self.assertEqual(rc, 0)
        self.assertIn("done", stdout)
        self.assertFalse(timed_out)

    def test_invalid_utf8_output_is_replaced_not_raised(self):
        rc, stdout, _stderr, _timed_out = APP.run_command_sync(
            [sys.executable, "-c",
             "import sys; sys.stdout.buffer.write(b'ok\\xff\\n')"],
            timeout=5,
        )
        self.assertEqual(rc, 0)
        self.assertIn("ok", stdout)

    def test_empty_command_is_an_error_not_a_crash(self):
        rc, _stdout, stderr, _timed_out = APP.run_command_sync([], timeout=5)
        self.assertEqual(rc, 127)
        self.assertIn("Empty", stderr)

    def test_auth_cancel_detection(self):
        self.assertTrue(APP.is_auth_cancelled(126, ""))
        self.assertTrue(APP.is_auth_cancelled(130, ""))
        self.assertTrue(APP.is_auth_cancelled(1, "Request dismissed"))
        self.assertFalse(APP.is_auth_cancelled(1, "howdy failed"))
        self.assertFalse(APP.is_auth_cancelled(0, ""))

    def test_face_label_and_username_validation(self):
        self.assertEqual(APP.validate_face_label("  Alap  ")[0], "Alap")
        self.assertEqual(APP.validate_face_label("")[0], "Alap")
        self.assertIsNotNone(APP.validate_face_label("-U root")[1])
        self.assertIsNotNone(APP.validate_face_label("x" * 65)[1])
        self.assertIsNotNone(APP.validate_face_label("a---LIST---b")[1])
        self.assertIsNone(APP.validate_username("zstari"))
        self.assertIsNotNone(APP.validate_username("-root"))
        self.assertIsNotNone(APP.validate_username("a; rm -rf /"))
        self.assertIsNotNone(APP.validate_username(""))

    def test_howdy_scripts_quote_injection(self):
        script = APP.build_howdy_add_script("zstari", "Alap'; rm -rf /; echo '")
        self.assertIn("'Alap'\"'\"'; rm -rf /; echo '\"'\"''", script)
        with self.assertRaises(ValueError):
            APP.build_howdy_add_script("zstari", "--help")
        with self.assertRaises(ValueError):
            APP.build_howdy_remove_script("zstari", "0; rm -rf /")
        self.assertIn("remove -y 0", APP.build_howdy_remove_script("zstari", "0"))

    def test_face_parser_ignores_banner_before_header(self):
        faces = APP.parse_face_list(
            "2 cameras found\nWarning: something\n"
            "Known face models for zstari:\n"
            "0 2026-12-20 13:27:53 Alap\n"
        )
        self.assertEqual([face_id for face_id, _ in faces], ["0"])

    def test_install_script_validates_device_and_keeps_terminal_open(self):
        script = APP.build_howdy_install_script("/dev/video2")
        self.assertIn("trap", script)
        self.assertIn("device_path", script)
        self.assertIn("ppa:ubuntuhandbook1/howdy", script)
        with self.assertRaises(ValueError):
            APP.build_howdy_install_script("/dev/video2; rm -rf /")
        with self.assertRaises(ValueError):
            APP.build_howdy_install_script("")

    def test_terminal_command_candidates(self):
        self.assertIsNone(APP.terminal_command("x", which=lambda _n: None))
        cmd = APP.terminal_command(
            "echo hi",
            which=lambda name: "/usr/bin/gnome-terminal"
            if name == "gnome-terminal" else None,
        )
        self.assertEqual(
            cmd, ["/usr/bin/gnome-terminal", "--", "bash", "-c", "echo hi"]
        )

    def test_truncate_message(self):
        self.assertEqual(APP.truncate_message("short"), "short")
        self.assertIn("truncated", APP.truncate_message("x" * 3000))


class AuditInstallerTests(unittest.TestCase):
    def make_stub_env(self, tmp, home):
        stub = Path(tmp, "stubbin")
        stub.mkdir()
        real_python = sys.executable
        (stub / "python3").write_text(
            "#!/bin/sh\n"
            "# Dependency imports succeed; the syntax check delegates.\n"
            "case \"$*\" in\n"
            "  *compile*) exec " + real_python + " \"$@\" ;;\n"
            "  *) exit 0 ;;\n"
            "esac\n"
        )
        for name in ("pkexec", "dpkg-query"):
            (stub / name).write_text("#!/bin/sh\nexit 0\n")
        # dpkg-query must report qt6-wayland installed.
        (stub / "dpkg-query").write_text(
            "#!/bin/sh\necho 'install ok installed'\n"
        )
        for path in stub.iterdir():
            path.chmod(0o755)
        env = dict(
            os.environ,
            HOME=str(home),
            PATH=str(stub) + os.pathsep + os.environ["PATH"],
        )
        return env

    def run_installer(self, env, stdin=""):
        return subprocess.run(
            ["bash", str(ROOT / "install.sh")],
            capture_output=True, text=True, timeout=30, env=env,
            input=stdin,
        )

    def test_fresh_install_reinstall_and_uninstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp, "home dir")
            home.mkdir()
            env = self.make_stub_env(tmp, home)
            result = self.run_installer(env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            installed = home / ".local/bin/howdy-gui-mint.py"
            desktop = home / ".local/share/applications/howdy-gui-mint.desktop"
            icon = (home / ".local/share/icons/hicolor/scalable/apps"
                    / "howdy-gui-mint.svg")
            self.assertTrue(installed.exists())
            self.assertEqual(installed.stat().st_mode & 0o777, 0o755)
            self.assertEqual(desktop.stat().st_mode & 0o777, 0o644)
            self.assertTrue(icon.exists())
            desktop_text = desktop.read_text()
            self.assertIn('Exec="' + str(installed) + '"', desktop_text)
            self.assertIn("Icon=howdy-gui-mint", desktop_text)
            self.assertIn("Categories=System;Security;", desktop_text)

            # Reinstall over a symlink must replace the link, not its target.
            victim = Path(tmp, "victim.txt")
            victim.write_text("important\n")
            installed.unlink()
            installed.symlink_to(victim)
            result = self.run_installer(env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(installed.is_symlink())
            self.assertEqual(victim.read_text(), "important\n")

            # Uninstall removes only its own three files.
            sentinel = home / ".local/share/applications/keep.desktop"
            sentinel.write_text("keep\n")
            result = subprocess.run(
                ["bash", str(ROOT / "uninstall.sh")],
                capture_output=True, text=True, timeout=30, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(installed.exists())
            self.assertFalse(desktop.exists())
            self.assertFalse(icon.exists())
            self.assertTrue(sentinel.exists())
            self.assertIn("NOT touched", result.stdout)

    def test_installer_eof_prompt_cancels_with_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp)
            result = subprocess.run(
                ["bash", str(ROOT / "install.sh")],
                capture_output=True, text=True, timeout=30, env=env,
                stdin=subprocess.DEVNULL,
            )
            # In an environment with all deps present this installs into
            # the temp HOME instead; either way it must not die silently.
            self.assertTrue(
                "cancelled" in result.stdout
                or "Installed" in result.stdout,
                result.stdout + result.stderr,
            )

    def test_installer_rejects_missing_home(self):
        env = dict(os.environ)
        env.pop("HOME", None)
        for script in ("install.sh", "uninstall.sh"):
            result = subprocess.run(
                ["bash", str(ROOT / script), "--dry-run"],
                capture_output=True, text=True, timeout=30, env=env,
                stdin=subprocess.DEVNULL,
            )
            self.assertEqual(result.returncode, 1, script)
            self.assertIn("HOME", result.stderr)

    def test_desktop_exec_escapes_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp, 'ho"me$dir')
            home.mkdir()
            env = self.make_stub_env(tmp, home)
            result = self.run_installer(env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            desktop = (home / ".local/share/applications"
                       / "howdy-gui-mint.desktop").read_text()
            self.assertIn('\\"', desktop)
            self.assertIn("\\$", desktop)


class AuditGuiSimulationTests(unittest.TestCase):
    """GUI flow simulation with fake Qt widgets (PyQt6 may be absent).

    Exercises startup state, global-migration defaults, the PAM save
    callback rebuild, no-device PAM visibility, the close guard,
    refresh cancellation and out-of-range certainty status.
    """

    class FakeSignal:
        def __init__(self): self.slots=[]
        def connect(self, fn): self.slots.append(fn)
        def emit(self, *a):
            for fn in list(self.slots): fn(*a)

    class FakeItem:
        def __init__(self, text=""):
            self._text=text; self._data={}
        def text(self): return self._text
        def setData(self, role, value): self._data[role]=value
        def data(self, role): return self._data.get(role)

    class FakeWidget:
        def __init__(self, *args, **kwargs):
            self._text=args[0] if args and isinstance(args[0], str) else ""
            self._checked=False; self._enabled=True; self._value=4.2
            self._items=[]; self.clicked=AuditGuiSimulationTests.FakeSignal(); self.valueChanged=AuditGuiSimulationTests.FakeSignal()
            self._count=0
        def __getattr__(self, name):
            def method(*args, **kwargs):
                return AuditGuiSimulationTests.FakeWidget()
            return method
        def setText(self, t): self._text=t
        def text(self): return self._text
        def setChecked(self, v): self._checked=bool(v)
        def isChecked(self): return self._checked
        def setEnabled(self, v): self._enabled=bool(v)
        def isEnabled(self): return self._enabled
        def setValue(self, v): self._value=float(v)
        def value(self): return self._value
        def addItem(self, item):
            self._items.append(item if isinstance(item, AuditGuiSimulationTests.FakeItem) else AuditGuiSimulationTests.FakeItem(str(item)))
        def addItems(self, items):
            for i in items: self.addItem(i)
        def count(self): return len(self._items) if self._items else self._count
        def item(self, i): return self._items[i]
        def clear(self): self._items=[]
        def currentItem(self): return self._items[0] if self._items else None
        def currentText(self): return "right-index-finger"
        def addWidget(self, *a, **k): self._count+=1
        def addLayout(self, *a, **k): self._count+=1
        def addStretch(self, *a, **k): self._count+=1
        def takeAt(self, i):
            self._count=max(0,self._count-1)
            item=AuditGuiSimulationTests.FakeWidget(); item.widget=lambda: AuditGuiSimulationTests.FakeWidget(); item.layout=lambda: None
            return item
        def size(self): return AuditGuiSimulationTests.FakeWidget()

    class FakeWorker:
        instances=[]
        def __init__(self, *args, **kwargs):
            self.args=args; self.done=AuditGuiSimulationTests.FakeSignal(); self.frame_ready=AuditGuiSimulationTests.FakeSignal(); self.failed=AuditGuiSimulationTests.FakeSignal()
            self._running=False; self.stopping=False; self.cancelled=False
            AuditGuiSimulationTests.FakeWorker.instances.append(self)
        def start(self): self._running=True
        def isRunning(self): return self._running
        def wait(self, ms=None): self._running=False; return True
        def stop(self): self.stopping=True
        def cancel(self): self.cancelled=True
        def deleteLater(self): pass

    class FakeMessageBox:
        class StandardButton:
            Yes=1; No=2
        question_answer=1
        calls=[]
        @staticmethod
        def question(*a, **k):
            AuditGuiSimulationTests.FakeMessageBox.calls.append(("question", a)); return AuditGuiSimulationTests.FakeMessageBox.question_answer
        @staticmethod
        def information(*a, **k): AuditGuiSimulationTests.FakeMessageBox.calls.append(("info", a))
        @staticmethod
        def warning(*a, **k): AuditGuiSimulationTests.FakeMessageBox.calls.append(("warning", a))

    class FakeQt:
        class AlignmentFlag: AlignCenter=1
        class ItemDataRole: UserRole=1
        class AspectRatioMode: KeepAspectRatio=1
        class TransformationMode: SmoothTransformation=1

    class FakePixmap(FakeWidget):
        @staticmethod
        def fromImage(image):
            p=AuditGuiSimulationTests.FakePixmap(); p.scaled=lambda *a, **k: p; return p


    def setUp(self):
        self._saved = {}
        names = (
            "QCheckBox", "QComboBox", "QDoubleSpinBox", "QGroupBox",
            "QHBoxLayout", "QLabel", "QLineEdit", "QListWidget",
            "QPushButton", "QVBoxLayout", "QScrollArea", "QListWidgetItem",
            "QMessageBox", "Qt", "QPixmap", "CameraWorker", "CommandWorker",
            "detect_ir_camera", "detect_tpm", "detect_global_howdy_pam",
            "resolve_pam_targets", "preferred_howdy_module",
        )
        for name in names:
            self._saved[name] = getattr(APP, name)
        self._saved_which = APP.shutil.which
        self.tmp = tempfile.TemporaryDirectory()
        for name in ("lightdm", "cinnamon", "sudo"):
            Path(self.tmp.name, name).write_text("@include common-auth\n")
        tmp = self.tmp.name
        APP.resolve_pam_targets = lambda exists=None: {
            "login": ("Login", [os.path.join(tmp, "lightdm")]),
            "lock": ("Lock", [os.path.join(tmp, "cinnamon")]),
            "sudo": ("Sudo", [os.path.join(tmp, "sudo")]),
        }
        for name in names[:11]:
            setattr(APP, name, self.FakeWidget)
        APP.QListWidgetItem = self.FakeItem
        APP.QMessageBox = self.FakeMessageBox
        APP.Qt = self.FakeQt
        APP.QPixmap = self.FakePixmap
        APP.CameraWorker = self.FakeWorker
        APP.CommandWorker = self.FakeWorker
        APP.detect_ir_camera = lambda: ("/dev/video2", "IR")
        APP.detect_tpm = lambda: True
        APP.detect_global_howdy_pam = lambda paths=None: {}
        APP.shutil.which = (
            lambda name: "/usr/bin/howdy" if name == "howdy" else None
        )

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(APP, name, value)
        APP.shutil.which = self._saved_which
        self.tmp.cleanup()

    def test_startup_and_global_migration_defaults(self):
        widget = APP.BiometricsWidget()
        self.assertEqual(set(widget.pam_checks), {"login", "lock", "sudo"})
        self.assertFalse(any(
            cb.isChecked() for cb in widget.pam_checks.values()
        ))
        APP.detect_global_howdy_pam = lambda paths=None: {
            "/etc/pam.d/common-auth": ["auth sufficient pam_howdy.so"]
        }
        widget = APP.BiometricsWidget()
        self.assertTrue(widget.pam_checks["login"].isChecked())
        self.assertTrue(widget.pam_checks["lock"].isChecked())
        self.assertFalse(widget.pam_checks["sudo"].isChecked())

    def test_pam_save_callback_rebuild_reflects_manual_state(self):
        APP.detect_global_howdy_pam = lambda paths=None: {
            "/etc/pam.d/common-auth": ["auth sufficient pam_howdy.so"]
        }
        widget = APP.BiometricsWidget()
        captured = {}

        def fake_run_async(cmd, _msg, callback, **kwargs):
            captured["cmd"] = cmd
            captured["callback"] = callback
            captured["kwargs"] = kwargs
            return True

        widget._run_async = fake_run_async
        APP.preferred_howdy_module = (
            lambda global_howdy=None: "/usr/lib/security/howdy/pam_howdy.so"
        )
        real_isfile = os.path.isfile
        APP.os.path.isfile = lambda _path: True
        try:
            widget._save_pam()
        finally:
            APP.os.path.isfile = real_isfile
        self.assertEqual(captured["cmd"][:2], ["pkexec", "python3"])
        self.assertFalse(captured["kwargs"]["cancellable"])
        result = {
            "changed": ["/etc/pam.d/lightdm"], "unchanged": [],
            "manual_active": [],
            "manual_remaining": ["/etc/pam.d/sudo (pam_howdy.so)"],
            "manual_warnings": [], "global_removed": True,
            "global_changed": ["/etc/pam.d/common-auth"],
            "scoped_active": ["login", "lock", "sudo"],
            "scoped_inactive": [],
        }
        APP.detect_global_howdy_pam = lambda paths=None: {}
        captured["callback"](0, json.dumps(result), "", False)
        # Manual sudo line keeps sudo active: checkbox must show it.
        self.assertTrue(widget.pam_checks["sudo"].isChecked())

    def test_no_device_pam_visibility_and_close_guard(self):
        APP.detect_ir_camera = lambda: (None, None)
        widget = APP.BiometricsWidget()
        self.assertEqual(widget.pam_checks, {})
        APP.detect_global_howdy_pam = lambda paths=None: {
            "/etc/pam.d/common-auth": ["auth sufficient pam_howdy.so"]
        }
        widget = APP.BiometricsWidget()
        self.assertEqual(set(widget.pam_checks), {"login", "lock", "sudo"})
        widget._command_worker = self.FakeWorker()
        widget._command_worker.start()
        self.assertFalse(widget.request_close())
        widget._command_worker._running = False
        self.assertTrue(widget.request_close())

    def test_refresh_cancel_and_certainty_out_of_range(self):
        widget = APP.BiometricsWidget()
        captured = {}
        widget._run_async = (
            lambda cmd, _msg, callback, **kw: captured.update(
                callback=callback) or True
        )
        widget._refresh_faces()
        captured["callback"](126, "", "dismissed", False)
        self.assertIn("cancelled", widget.operation_status.text())
        widget._saved_certainty = 7.5
        widget._certainty_changed(6.0)
        self.assertIn("outside", widget.certainty_status.text())


if __name__ == "__main__":
    unittest.main()
