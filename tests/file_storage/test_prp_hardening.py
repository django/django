import os
import stat
import tempfile

from django.core.files.storage import FileSystemStorage
from django.test import SimpleTestCase


class FileStoragePermissionTests(SimpleTestCase):
    def test_c62_upload_mode_applied_before_streaming(self):
        seen = []
        with tempfile.TemporaryDirectory() as location:
            storage = FileSystemStorage(location=location, file_permissions_mode=0o600)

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
