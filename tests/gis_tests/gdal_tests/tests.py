import ctypes
import unittest

from django.contrib.gis.gdal import GDAL_VERSION, gdal_full_version, gdal_version
from django.contrib.gis.gdal.prototypes.geom import get_wkbsize


class GDALTest(unittest.TestCase):
    def test_gdal_version(self):
        if GDAL_VERSION:
            self.assertEqual(gdal_version(), ("%s.%s.%s" % GDAL_VERSION).encode())
        else:
            self.assertIn(b".", gdal_version())

    def test_gdal_full_version(self):
        full_version = gdal_full_version()
        self.assertIn(gdal_version(), full_version)
        self.assertTrue(full_version.startswith(b"GDAL"))


class BindingsTests(unittest.TestCase):
    def test_get_wkbsize(self):
        self.assertIs(get_wkbsize.restype, ctypes.c_size_t)
