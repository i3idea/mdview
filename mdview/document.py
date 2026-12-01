"""The file behind a window: reading it and writing it back without surprises."""

import os
import tempfile

_BOM = b"\xef\xbb\xbf"


class Conflict(Exception):
    """The file on disk is not the one that was loaded."""


class Document:
    def __init__(self, path):
        self.path = path
        self.text = ""
        self.editable = False
        self._bytes = None  # what the disk held at the last load or save
        self._bom = False
        self._newline = "\n"

    def _read(self):
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return None

    def load(self):
        """Read the file. Raises OSError, and then keeps the previous content."""
        data = self.path.read_bytes()
        self._bytes = data
        self._bom = data.startswith(_BOM)
        body = data[len(_BOM) :] if self._bom else data
        try:
            text = body.decode("utf-8")
            self.editable = True
        except UnicodeDecodeError:
            # Shown with replacement characters, so saving it would lose bytes.
            text = body.decode("utf-8", errors="replace")
            self.editable = False
        # Edit CRLF files with plain newlines; leave mixed endings exactly as they are.
        crlf = text.count("\r\n")
        if crlf and crlf == text.count("\n") == text.count("\r"):
            self._newline = "\r\n"
            text = text.replace("\r\n", "\n")
        else:
            self._newline = "\n"
        self.text = text

    def changed_on_disk(self):
        data = self._read()
        return data is not None and data != self._bytes

    def save(self, text, force=False):
        if not self.editable:
            raise ValueError("not a UTF-8 file, it cannot be saved")
        if not force and self.changed_on_disk():
            raise Conflict(self.path)
        target = self.path.resolve()
        data = text.replace("\n", self._newline).encode("utf-8") if self._newline != "\n" else text.encode("utf-8")
        if self._bom:
            data = _BOM + data
        try:
            mode = target.stat().st_mode & 0o7777
        except FileNotFoundError:
            mode = 0o644
        else:
            # Replacing by rename would silently get around a read-only file.
            if not mode & 0o222 or not os.access(target, os.W_OK):
                raise PermissionError(13, "the file is read-only", str(target))
        handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, mode)
            os.replace(temporary, target)
        except BaseException:
            if os.path.exists(temporary):
                os.unlink(temporary)
            raise
        self._bytes = data
        self.text = text
