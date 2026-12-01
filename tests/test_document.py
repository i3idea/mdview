import os
import tempfile
import unittest
from pathlib import Path

from mdview.document import Conflict, Document


class DocumentTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "a.md"

    def document(self, data):
        self.path.write_bytes(data)
        document = Document(self.path)
        document.load()
        return document

    def test_round_trip_keeps_bytes(self):
        for data in (b"# a\nb\n", b"a\r\nb\r\n", b"\xef\xbb\xbfcitt\xc3\xa0\n", b"no newline", b""):
            document = self.document(data)
            self.assertNotIn("\r", document.text)
            document.save(document.text)
            self.assertEqual(self.path.read_bytes(), data)

    def test_mixed_line_endings_are_not_rewritten(self):
        document = self.document(b"a\r\nb\n")
        document.save(document.text)
        self.assertEqual(self.path.read_bytes(), b"a\r\nb\n")

    def test_invalid_utf8_is_readable_but_not_writable(self):
        document = self.document(b"caf\xe9\n")
        self.assertFalse(document.editable)
        self.assertIn("caf", document.text)
        with self.assertRaises(ValueError):
            document.save("x")
        self.assertEqual(self.path.read_bytes(), b"caf\xe9\n")

    def test_save_keeps_permissions_and_leaves_no_temporary_file(self):
        document = self.document(b"a\n")
        os.chmod(self.path, 0o640)
        document.save("b\n")
        self.assertEqual(self.path.read_text(), "b\n")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(os.listdir(self.folder), ["a.md"])

    def test_save_refuses_to_overwrite_a_change_made_elsewhere(self):
        document = self.document(b"a\n")
        self.path.write_text("theirs\n")
        self.assertTrue(document.changed_on_disk())
        with self.assertRaises(Conflict):
            document.save("mine\n")
        self.assertEqual(self.path.read_text(), "theirs\n")
        document.save("mine\n", force=True)
        self.assertEqual(self.path.read_text(), "mine\n")
        self.assertFalse(document.changed_on_disk())

    def test_deleted_file_is_written_again(self):
        document = self.document(b"a\n")
        self.path.unlink()
        self.assertFalse(document.changed_on_disk())
        document.save("b\n")
        self.assertEqual(self.path.read_text(), "b\n")

    def test_read_only_file_is_not_replaced(self):
        document = self.document(b"a\n")
        os.chmod(self.path, 0o444)
        with self.assertRaises(PermissionError):
            document.save("b\n")
        self.assertEqual(self.path.read_text(), "a\n")


if __name__ == "__main__":
    unittest.main()
