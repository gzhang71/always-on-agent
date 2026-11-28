from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from always_on_agent.operations import backup


class BackupTests(unittest.TestCase):
    def test_failed_backup_closes_target_removes_partial_and_propagates(self):
        error = RuntimeError('backup failed')
        source = unittest.mock.Mock()
        source.backup.side_effect = error
        target = unittest.mock.Mock()

        with tempfile.TemporaryDirectory() as root:
            destination = Path(root) / 'backup.db'
            with patch('always_on_agent.operations.sqlite3.connect', return_value=target):
                with self.assertRaises(RuntimeError) as raised:
                    backup(source, destination)

            self.assertIs(raised.exception, error)
            target.close.assert_called_once_with()
            self.assertFalse(destination.exists())

    def test_failed_backup_never_removes_preexisting_destination(self):
        source = unittest.mock.Mock()
        source.backup.side_effect = RuntimeError('backup failed')

        with tempfile.TemporaryDirectory() as root:
            destination = Path(root) / 'backup.db'
            destination.write_bytes(b'existing backup')

            with self.assertRaises(ValueError):
                backup(source, destination)

            self.assertEqual(destination.read_bytes(), b'existing backup')
            source.backup.assert_not_called()

    def test_successful_backup_remains_usable(self):
        source = sqlite3.connect(':memory:')
        source.execute('CREATE TABLE records(value TEXT)')
        source.execute("INSERT INTO records VALUES('saved')")
        source.commit()

        try:
            with tempfile.TemporaryDirectory() as root:
                destination = Path(root) / 'backup.db'
                self.assertEqual(backup(source, destination), str(destination.resolve()))
                saved = sqlite3.connect(destination)
                try:
                    self.assertEqual(saved.execute('SELECT value FROM records').fetchone()[0], 'saved')
                finally:
                    saved.close()
        finally:
            source.close()


if __name__ == '__main__':
    unittest.main()
