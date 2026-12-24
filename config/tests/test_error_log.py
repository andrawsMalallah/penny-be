import logging
from io import StringIO
from unittest.mock import patch

from django.db import IntegrityError
from django.http import HttpRequest, HttpResponse
from django.test import SimpleTestCase, override_settings
from django.urls import path

# Kept apart from the raising lines, because the log shows those lines of code.
ROW_MESSAGE = 'null value in column "note"\nDETAIL:  Failing row contains (private@example.com).'
SAVE_MESSAGE = "Saving failed\nprivate second line"


def failing_view(request: HttpRequest) -> HttpResponse:
    try:
        raise IntegrityError(ROW_MESSAGE)
    except IntegrityError as database_error:
        raise RuntimeError(SAVE_MESSAGE) from database_error


def self_caused_view(request: HttpRequest) -> HttpResponse:
    error = RuntimeError("caused by itself")
    raise error from error


urlpatterns = [path("failing/", failing_view), path("self-caused/", self_caused_view)]


@override_settings(ROOT_URLCONF="config.tests.test_error_log")
class ErrorLogTests(SimpleTestCase):
    def logged_by(self, address: str, expected_status: int) -> str:
        self.client.raise_request_exception = False
        written = StringIO()
        with patch.object(logging.getHandlerByName("error_log"), "stream", written):
            response = self.client.get(address)
        self.assertEqual(response.status_code, expected_status)
        return written.getvalue()

    def test_server_error_is_written_with_its_place_and_cause(self) -> None:
        written = self.logged_by("/failing/", 500)
        self.assertIn("Internal Server Error: /failing/", written)
        self.assertIn("in failing_view", written)
        self.assertIn("RuntimeError: Saving failed", written)
        self.assertIn('IntegrityError: null value in column "note"', written)

    def test_row_values_in_database_errors_are_left_out(self) -> None:
        self.assertNotIn("private", self.logged_by("/failing/", 500))

    def test_error_that_names_itself_as_its_cause_is_written_once(self) -> None:
        written = self.logged_by("/self-caused/", 500)
        self.assertEqual(written.count("RuntimeError: caused by itself"), 1)

    def test_ordinary_refusals_are_not_written(self) -> None:
        self.assertEqual(self.logged_by("/missing/", 404), "")
