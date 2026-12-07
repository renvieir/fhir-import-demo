from unittest.mock import Mock, patch

from django.test import SimpleTestCase
from requests import Session

from records.fhir import FHIRClient, FHIRImportError

from .fixtures import bundle, observation, patient, response


class FHIRClientTests(SimpleTestCase):
    def setUp(self):
        self.session = Mock(spec=Session)
        self.client = FHIRClient(self.session)

    @patch("records.fhir.sleep")
    def test_throttle_honors_retry_after_before_recovering(self, sleep):
        self.session.get.side_effect = [
            response(status=429, headers={"Retry-After": "3"}),
            bundle(patient("p1")),
        ]

        self.assertEqual([item["id"] for item in self.client.patients(1)], ["p1"])
        self.assertEqual(
            self.session.get.call_args.kwargs["params"]["_has:Observation:patient:status"],
            "final",
        )
        sleep.assert_called_once_with(3)
        self.assertEqual(self.session.get.call_count, 2)

    @patch("records.fhir.sleep")
    def test_retry_after_outside_budget_stops_without_retrying_early(self, sleep):
        self.session.get.return_value = response(status=503, headers={"Retry-After": "60"})

        with self.assertRaisesMessage(FHIRImportError, "server's requested wait"):
            self.client.patients(1)

        self.session.get.assert_called_once()
        sleep.assert_not_called()

    @patch("records.fhir.sleep")
    def test_permanent_error_is_not_retried(self, sleep):
        self.session.get.return_value = response({"text": "private diagnostic"}, status=400)

        with self.assertRaisesMessage(FHIRImportError, "HTTP 400") as error:
            self.client.patients(1)

        self.assertNotIn("private diagnostic", str(error.exception))
        self.session.get.assert_called_once()
        sleep.assert_not_called()

    def test_non_search_bundle_cannot_be_treated_as_an_empty_result(self):
        self.session.get.return_value = response({"resourceType": "OperationOutcome"})

        with self.assertRaisesMessage(FHIRImportError, "not a search Bundle"):
            self.client.patients(1)

    def test_bundle_warnings_are_ignored_but_search_errors_are_reported(self):
        warning = {"resourceType": "OperationOutcome", "issue": [{"severity": "warning"}]}
        error = {"resourceType": "OperationOutcome", "issue": [{"severity": "error"}]}
        self.session.get.side_effect = [bundle(warning, patient("p1")), bundle(error)]

        self.assertEqual(len(self.client.patients(1)), 1)
        with self.assertRaisesMessage(FHIRImportError, "search reported an error"):
            self.client.patients(1)

    def test_external_next_url_is_not_followed(self):
        self.session.get.return_value = bundle(
            observation("o1", "p1"), next_url="https://example.test/baseR4?_getpages=one"
        )

        with self.assertRaisesMessage(FHIRImportError, "outside the sandbox"):
            list(self.client.observations("p1"))

        self.session.get.assert_called_once()

    def test_repeated_next_url_fails_without_looping(self):
        self.session.get.return_value = bundle(next_url="?_getpages=one")

        with self.assertRaisesMessage(FHIRImportError, "repeated an Observation page"):
            list(self.client.observations("p1"))

        self.assertEqual(self.session.get.call_count, 2)
