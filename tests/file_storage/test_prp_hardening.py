import os
import stat
import sys
import tempfile
import unittest

from django.core.files.storage import FileSystemStorage
from django.test import SimpleTestCase


@unittest.skipIf(
    sys.platform == "win32", "Windows only partially supports umasks and chmod."
)
class FileStoragePermissionTests(SimpleTestCase):
    def test_c62_upload_mode_applied_before_streaming(self):
        self._assert_mode_during_streaming()

    def test_c62_upload_mode_applied_before_streaming_overwrite(self):
        self._assert_mode_during_streaming(existing_mode=0o644)

    def _assert_mode_during_streaming(self, existing_mode=None):
        seen = []
        with tempfile.TemporaryDirectory() as location:
            if existing_mode is not None:
                path = os.path.join(location, "test.txt")
                with open(path, "wb") as f:
                    f.write(b"old")
                os.chmod(path, existing_mode)
            storage = FileSystemStorage(
                location=location,
                file_permissions_mode=0o600,
                allow_overwrite=existing_mode is not None,
            )

            class Content:
                name = "test.txt"
                size = 4

                def chunks(self, chunk_size=None):
                    for f in os.listdir(location):
                        p = os.path.join(location, f)
                        if os.path.isfile(p):
                            seen.append(stat.S_IMODE(os.stat(p).st_mode))
                    yield b"abcd"

                def close(self):
                    pass

            storage._save("test.txt", Content())
            self.assertEqual(seen, [0o600])
