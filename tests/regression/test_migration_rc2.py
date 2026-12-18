import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from advbr_websigner import migration as m, backend, components, ctl


class JournalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        env = patch.dict(os.environ, ADVBR_MIGRATION_ROOT=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.files = [self.base / target[1:] for target in (m.TARGETS[0], m.TARGETS[3])]
        for path in self.files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("original")

    def move(self):
        return Path(m.apply(dry_run=False)["cofre"])

    def test_no_removal_before_journal(self):
        with patch.object(m, "_write_journal", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.move()
        self.assertTrue(all(p.exists() for p in self.files))
        self.assertEqual(m.list_journals(), [])

    def test_interrupted_removal(self):
        real_unlink = os.unlink
        def fail_second(path):
            if Path(path) == self.files[1]:
                raise OSError("interruption")
            real_unlink(path)
        with patch.object(m.os, "unlink", side_effect=fail_second):
            with self.assertRaises(m.MigrationError):
                self.move()
        m.rollback(m.list_journals()[0])
        self.assertTrue(all(p.read_text() == "original" for p in self.files))

    def test_validate_all_before_restore(self):
        vault = self.move()
        self.files[1].write_text("posterior")
        with self.assertRaises(m.MigrationError):
            m.rollback(vault)
        self.assertFalse(self.files[0].exists())
        self.assertEqual(self.files[1].read_text(), "posterior")

    def test_tampered_last_copy(self):
        vault = self.move()
        (vault / "backup/3").write_text("bad")
        with self.assertRaises(m.MigrationError):
            m.rollback(vault)
        self.assertFalse(self.files[0].exists())

    def test_reject_unlisted_target(self):
        vault = self.move()
        path = vault / "journal.json"
        data = json.loads(path.read_text())
        data["movidos"][-1]["caminho"] = "/unexpected"
        path.write_text(json.dumps(data))
        with self.assertRaises(m.MigrationError):
            m.rollback(vault)
        self.assertFalse(self.files[0].exists())

    def test_refuse_package_owner(self):
        vault = self.move()
        with patch.object(m, "pacman_owner", return_value="another"):
            with self.assertRaises(m.MigrationError):
                m.rollback(vault)

    def test_unique_and_explicit(self):
        first = self.move()
        for p in self.files:
            p.write_text("second")
        second = self.move()
        self.assertNotEqual(first, second)
        self.assertEqual(ctl.main(["migrate", "--rollback"]), ctl.EXIT_USAGE)
        self.assertEqual(ctl.main(["migrate", "--rollback", str(first)]), 0)
        self.assertEqual(self.files[0].read_text(), "original")

    def test_package_removal_prunes_parent(self):
        vault = self.move()
        self.files[0].parent.rmdir()
        self.files[0].parent.parent.rmdir()
        m.rollback(vault)
        self.assertTrue(all(p.read_text() == "original" for p in self.files))

    def test_blocked_parent_preflight(self):
        vault = self.move()
        self.files[1].parent.rmdir()
        self.files[1].parent.write_text("posterior")
        with self.assertRaises(m.MigrationError):
            m.rollback(vault)
        self.assertFalse(self.files[0].exists())

    def test_missing_resources(self):
        self.assertFalse(components.resources_valid(self.base))
        for name in components.CERTISIGN_FILES:
            (self.base / name).write_text("bad")
        self.assertFalse(components.resources_valid(self.base))

    def test_native_fail_closed(self):
        with self.assertRaises(backend.BackendNotConfigured):
            backend.choose_backend("auto", str(self.base), "certisign")
