import time
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime as format_datetime_rfc5322
from http import cookies

from django.http import HttpResponse
from django.test import SimpleTestCase
from django.test.utils import freeze_time
from django.utils.http import http_date


class SetCookieTests(SimpleTestCase):
    def test_near_expiration(self):
        """Cookie will expire when a near expiration time is provided."""
        response = HttpResponse()
        # There's a timing weakness in this test; The expected result for
        # max-age requires that there be a very slight difference between the
        # evaluated expiration time and the time evaluated in set_cookie(). If
        # this difference doesn't exist, the cookie time will be 1 second
        # larger. The sleep guarantees that there will be a time difference.
        expires = datetime.now(tz=UTC).replace(tzinfo=None) + timedelta(seconds=10)
        time.sleep(0.001)
        response.set_cookie("datetime", expires=expires)
        datetime_cookie = response.cookies["datetime"]
        self.assertEqual(datetime_cookie["max-age"], 10)

    def test_aware_expiration(self):
        """set_cookie() accepts an aware datetime as expiration time."""
        response = HttpResponse()
        expires = datetime.now(tz=UTC) + timedelta(seconds=10)
        time.sleep(0.001)
        response.set_cookie("datetime", expires=expires)
        datetime_cookie = response.cookies["datetime"]
        self.assertEqual(datetime_cookie["max-age"], 10)

    def test_create_cookie_after_deleting_cookie(self):
        """Setting a cookie after deletion clears the expiry date."""
        response = HttpResponse()
        response.set_cookie("c", "old-value")
        self.assertEqual(response.cookies["c"]["expires"], "")
        response.delete_cookie("c")
        self.assertEqual(
            response.cookies["c"]["expires"], "Thu, 01 Jan 1970 00:00:00 GMT"
        )
        response.set_cookie("c", "new-value")
        self.assertEqual(response.cookies["c"]["expires"], "")

    def test_far_expiration(self):
        """Cookie will expire when a distant expiration time is provided."""
        response = HttpResponse()
        future_datetime = datetime(date.today().year + 2, 1, 1, 4, 5, 6, tzinfo=UTC)
        response.set_cookie("datetime", expires=future_datetime)
        datetime_cookie = response.cookies["datetime"]
        self.assertIn(
            datetime_cookie["expires"],
            # assertIn accounts for slight time dependency (#23450)
            (
                format_datetime_rfc5322(future_datetime, usegmt=True),
                format_datetime_rfc5322(future_datetime.replace(second=7), usegmt=True),
            ),
        )

    def test_max_age_expiration(self):
        """Cookie will expire if max_age is provided."""
        response = HttpResponse()
        set_cookie_time = time.time()
        with freeze_time(set_cookie_time):
            response.set_cookie("max_age", max_age=10)
        max_age_cookie = response.cookies["max_age"]
        self.assertEqual(max_age_cookie["max-age"], 10)
        self.assertEqual(max_age_cookie["expires"], http_date(set_cookie_time + 10))

    def test_max_age_int(self):
        response = HttpResponse()
        response.set_cookie("max_age", max_age=10.6)
        self.assertEqual(response.cookies["max_age"]["max-age"], 10)

    def test_max_age_timedelta(self):
        response = HttpResponse()
        response.set_cookie("max_age", max_age=timedelta(hours=1))
        self.assertEqual(response.cookies["max_age"]["max-age"], 3600)

    def test_max_age_with_expires(self):
        response = HttpResponse()
        msg = "'expires' and 'max_age' can't be used together."
        with self.assertRaisesMessage(ValueError, msg):
            response.set_cookie(
                "max_age", expires=datetime(2000, 1, 1), max_age=timedelta(hours=1)
            )

    def test_httponly_cookie(self):
        response = HttpResponse()
        response.set_cookie("example", httponly=True)
        example_cookie = response.cookies["example"]
        self.assertIn(
            "; %s" % cookies.Morsel._reserved["httponly"], str(example_cookie)
        )
        self.assertIs(example_cookie["httponly"], True)

    def test_unicode_cookie(self):
        """HttpResponse.set_cookie() works with Unicode data."""
        response = HttpResponse()
        cookie_value = "清風"
        response.set_cookie("test", cookie_value)
        self.assertEqual(response.cookies["test"].value, cookie_value)

    def test_samesite(self):
        response = HttpResponse()
        response.set_cookie("example", samesite="None")
        self.assertEqual(response.cookies["example"]["samesite"], "None")
        response.set_cookie("example", samesite="Lax")
        self.assertEqual(response.cookies["example"]["samesite"], "Lax")
        response.set_cookie("example", samesite="strict")
        self.assertEqual(response.cookies["example"]["samesite"], "strict")

    def test_invalid_samesite(self):
        msg = 'samesite must be "lax", "none", or "strict".'
        with self.assertRaisesMessage(ValueError, msg):
            HttpResponse().set_cookie("example", samesite="invalid")

    def test_partitioned_cookie(self):
        response = HttpResponse()
        response.set_cookie("example", partitioned=True)
        example_cookie = response.cookies["example"]
        self.assertIn("; Partitioned", str(example_cookie))
        self.assertIs(example_cookie["partitioned"], True)


class DeleteCookieTests(SimpleTestCase):
    def test_default(self):
        response = HttpResponse()
        response.delete_cookie("c")
        cookie = response.cookies["c"]
        self.assertEqual(cookie["expires"], "Thu, 01 Jan 1970 00:00:00 GMT")
        self.assertEqual(cookie["max-age"], 0)
        self.assertEqual(cookie["path"], "/")
        self.assertEqual(cookie["secure"], "")
        self.assertEqual(cookie["domain"], "")
        self.assertEqual(cookie["samesite"], "")
        self.assertEqual(cookie["partitioned"], "")

    def test_delete_cookie_secure_prefix(self):
        response = HttpResponse()
        for prefix in ("Secure", "Host", "Http", "Host-Http"):
            with self.subTest(prefix=prefix):
                cookie_name = "__%s-c" % prefix
                response.delete_cookie(cookie_name)
                self.assertIs(response.cookies[cookie_name]["secure"], True)

    def test_delete_cookie_http_prefix(self):
        response = HttpResponse()
        for prefix in ("Http", "Host-Http"):
            with self.subTest(prefix=prefix):
                cookie_name = f"__{prefix}-c"
                response.delete_cookie(cookie_name)
                self.assertIs(response.cookies[cookie_name]["httponly"], True)

    def test_delete_cookie_secure_samesite_none(self):
        # delete_cookie() sets the secure flag if samesite='none'.
        response = HttpResponse()
        response.delete_cookie("c", samesite="none")
        self.assertIs(response.cookies["c"]["secure"], True)

    def test_delete_cookie_samesite(self):
        response = HttpResponse()
        response.delete_cookie("c", samesite="lax")
        self.assertEqual(response.cookies["c"]["samesite"], "lax")

    def test_delete_cookie_partitioned(self):
        """
        delete_cookie() sets the partitioned and secure flags with
        partitioned=True (without secure, browsers ignore partitioned
        cookies).
        """
        response = HttpResponse()
        response.delete_cookie("c", partitioned=True)
        self.assertIs(response.cookies["c"]["partitioned"], True)
        self.assertIs(response.cookies["c"]["secure"], True)


class DeleteCookieCounterpartTests(SimpleTestCase):
    def test_unpartitioned_counterpart(self):
        response = HttpResponse()
        response.set_cookie("c", "value", secure=True, partitioned=True)
        response._delete_cookie_counterpart("c", partitioned=True)
        self.assertEqual(response.cookies["c"].value, "value")
        self.assertEqual(
            [morsel.OutputString() for morsel in response._cookie_morsels()],
            [
                'c=""; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Path=/',
                "c=value; Partitioned; Path=/; Secure",
            ],
        )

    def test_partitioned_counterpart(self):
        """
        The partitioned counterpart is expired with the secure flag (without
        that, browsers ignore partitioned cookies).
        """
        response = HttpResponse()
        response.set_cookie("c", "value")
        response._delete_cookie_counterpart(
            "c", path="/p/", domain="example.com", samesite="lax"
        )
        counterpart, cookie = response._cookie_morsels()
        self.assertIs(cookie, response.cookies["c"])
        self.assertEqual(counterpart.key, "c")
        self.assertEqual(counterpart.value, "")
        self.assertEqual(counterpart["expires"], "Thu, 01 Jan 1970 00:00:00 GMT")
        self.assertEqual(counterpart["max-age"], 0)
        self.assertEqual(counterpart["path"], "/p/")
        self.assertEqual(counterpart["domain"], "example.com")
        self.assertEqual(counterpart["samesite"], "lax")
        self.assertIs(counterpart["partitioned"], True)
        self.assertIs(counterpart["secure"], True)

    def test_repeated(self):
        response = HttpResponse()
        response._delete_cookie_counterpart("c", partitioned=True)
        response._delete_cookie_counterpart("c", partitioned=False)
        response._delete_cookie_counterpart("d")
        self.assertEqual(
            [
                (morsel.key, morsel["partitioned"])
                for morsel in response._counterpart_cookies
            ],
            [("c", True), ("d", True)],
        )

    def test_not_shared_between_responses(self):
        response = HttpResponse()
        response._delete_cookie_counterpart("c")
        self.assertEqual(HttpResponse()._cookie_morsels(), [])
