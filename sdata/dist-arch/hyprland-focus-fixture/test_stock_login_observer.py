import errno
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import stock_login_observer as observer


class LoginObserverTest(unittest.TestCase):
    def setUp(self):
        area = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(area)
        self.proc = self.root / "proc"
        self.proc.mkdir()
        self.runtime = self.root / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.folder = self.runtime / observer.DIRECTORY
        self.folder.mkdir(mode=0o700)
        self.receipt = self.folder / "receipt.json"
        self.arm = self.folder / "arm"
        self.entry = 100_000_000_000
        self.deadline = self.entry + 30_000_000_000
        self.write_arm(self.deadline)
        self.write_process(30, 20, observer.OWNER, "/usr/bin/timeout")
        self.write_process(20, 10, observer.OWNER, "/usr/bin/zsh")
        self.write_process(10, 2, 0, "/usr/lib/sddm/sddm-helper")
        self.original_login = observer.stock_login
        self.native_sample = observer.sample
        self.login = self.enterContext(patch.object(observer, "stock_login", side_effect=lambda shell, timeout:
                                                    self.original_login(shell, timeout, self.proc)))
        self.sample = self.enterContext(patch.object(observer, "sample", return_value={"sample": "allowlisted"}))

    def write_process(self, pid, parent, uid, exe):
        path = self.proc / str(pid)
        path.mkdir()
        path.joinpath("exe").symlink_to(exe)
        path.joinpath("comm").write_text(Path(exe).name + "\n")
        path.joinpath("status").write_text(f"PPid:\t{parent}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
        path.joinpath("cmdline").write_bytes(observer.LOGIN)

    def write_arm(self, deadline):
        self.arm.write_text(f"{deadline}\n")
        self.arm.chmod(0o600)

    def launch(self):
        observer.observe(20, 30, self.entry, self.runtime)

    def test_exact_login_writes_one_owner_only_record(self):
        self.launch()
        self.assertEqual(self.receipt.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.receipt.read_text()), {"sample": "allowlisted"})
        self.assertFalse(self.arm.exists())
        self.write_arm(self.deadline)
        with self.assertRaises(FileExistsError):
            self.launch()
        self.sample.assert_called_once_with(20, 10, self.entry)

    def test_other_shell_and_unprivileged_imitation_never_claim(self):
        cmdline = self.proc / "20/cmdline"
        cmdline.write_bytes(b"/usr/bin/zsh\0--login\0-c\0true\0")
        self.launch()
        cmdline.write_bytes(observer.LOGIN)
        self.proc.joinpath("10/status").write_text(f"PPid:\t2\nUid:\t" + "\t".join([str(observer.OWNER)] * 4))
        self.launch()
        self.assertFalse(self.receipt.exists())
        self.sample.assert_not_called()

    def test_expired_excessive_malformed_or_wrong_mode_arm_never_claims(self):
        for deadline in (self.entry - 1, self.entry + observer.MAX_ARM_NS + 1):
            self.write_arm(deadline)
            self.launch()
        self.arm.write_text("invalid deadline\n")
        self.launch()
        self.write_arm(self.entry + 1)
        self.arm.chmod(0o644)
        self.launch()
        self.assertFalse(self.receipt.exists())
        self.sample.assert_not_called()

    def test_fifo_arm_and_non_private_directory_are_refused(self):
        self.arm.unlink()
        os.mkfifo(self.arm, 0o600)
        self.launch()
        self.arm.unlink()
        self.write_arm(self.deadline)
        self.folder.chmod(0o755)
        self.launch()
        self.assertFalse(self.receipt.exists())
        self.sample.assert_not_called()

    def test_symlink_arm_and_output_are_never_followed(self):
        other = self.root / "untouched"
        other.write_text("unchanged")
        self.arm.unlink()
        self.arm.symlink_to(other)
        with self.assertRaises(OSError) as arm_failure:
            self.launch()
        self.assertEqual(arm_failure.exception.errno, errno.ELOOP)
        self.arm.unlink()
        self.write_arm(self.entry + 1)
        self.receipt.symlink_to(other)
        with self.assertRaises(FileExistsError):
            self.launch()
        self.assertEqual(other.read_text(), "unchanged")
        self.sample.assert_not_called()

    def test_replacing_private_directory_with_a_symlink_is_refused(self):
        self.folder.rename(self.root / "redirect")
        self.folder.symlink_to(self.root / "redirect")
        with self.assertRaises(OSError):
            self.launch()
        self.sample.assert_not_called()
        self.assertFalse(self.root.joinpath("redirect/receipt.json").exists())

    def test_sample_failure_consumes_slot_without_retry(self):
        self.sample.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.launch()
        self.assertEqual(self.receipt.read_bytes(), b"")
        self.assertFalse(self.arm.exists())
        self.write_arm(self.deadline)
        with self.assertRaises(FileExistsError):
            self.launch()
        self.sample.assert_called_once()

    def test_native_logind_has_allowlisted_output_for_absent_pids(self):
        with patch.dict(os.environ, {"XDG_SESSION_ID": "invalid/value"}):
            record = self.native_sample(2_147_483_647, 2_147_483_646, self.entry)
        self.assertIsNone(record["pam_session_id"])
        self.assertIn("errno", record["launcher_logind_session"])
        self.assertIn("errno", record["helper_logind_session"])
        self.assertNotIn("session", record)


if __name__ == "__main__":
    unittest.main()
