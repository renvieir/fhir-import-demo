from decimal import Decimal

from django.test import SimpleTestCase

from records.mapping import MappingError, map_observation, map_patient

from .fixtures import observation, patient


class MappingTests(SimpleTestCase):
    def test_prefers_official_name_and_preserves_partial_birth_date(self):
        resource = patient("p1")
        resource["name"] = [
            {"use": "usual", "text": "Synthetic Nickname"},
            {"use": "official", "given": ["Synthetic", "Middle"], "family": "Name"},
        ]

        mapped = map_patient(resource)
        self.assertEqual(mapped["name"], "Synthetic Middle Name")
        self.assertEqual(mapped["birth_date"], "1980-03")
        self.assertEqual(map_patient({"id": "p2"})["name"], "")

    def test_keeps_components_decimal_precision_and_effective_period(self):
        resource = observation("o1", "p1")
        del resource["valueQuantity"]
        resource.update(
            code={"coding": [
                {"system": "urn:local", "code": "panel"},
                {"system": "http://loinc.org", "code": "x", "display": "Synthetic panel"},
            ]},
            effectivePeriod={"start": "2020-01", "end": "2020-02"},
            component=[
                {
                    "code": {"text": "Synthetic component"},
                    "valueQuantity": {"value": Decimal("0.010"), "comparator": "<", "code": "mg"},
                },
                {
                    "code": {"text": "Unmeasured component"},
                    "dataAbsentReason": {"coding": [{"code": "not-performed"}]},
                },
            ],
        )

        _, mapped = map_observation(resource, {"p1"})
        self.assertEqual(mapped["label"], "Synthetic panel")
        self.assertEqual(mapped["effective"], "2020-01 – 2020-02")
        self.assertEqual(mapped["value"], "")
        self.assertEqual(mapped["components"][0]["value"], "<0.010 mg")
        self.assertEqual(mapped["components"][1]["absent_reason"], "not-performed")

    def test_rejects_clinical_data_for_a_different_subject(self):
        with self.assertRaises(MappingError):
            map_observation(observation("o1", "p2"), {"p1"})

    def test_uses_available_coding_when_first_entry_is_incomplete(self):
        resource = observation(
            "o1",
            "p1",
            code={"coding": [
                {"system": "urn:incomplete"},
                {"system": "urn:local", "code": "panel", "display": "Synthetic panel"},
            ]},
            dataAbsentReason={"coding": [{}, {"code": "not-performed"}]},
        )
        del resource["valueQuantity"]

        _, mapped = map_observation(resource, {"p1"})

        self.assertEqual(mapped["label"], "Synthetic panel")
        self.assertEqual(mapped["code"], "panel")
        self.assertEqual(mapped["absent_reason"], "not-performed")

    def test_status_uses_the_fhir_r4_value_set(self):
        for status in ("", "Entered-in-error", "invalid"):
            with self.subTest(status=status):
                with self.assertRaisesMessage(MappingError, "valid FHIR R4 status"):
                    map_observation(observation("o1", "p1", status=status), {"p1"})

        _, mapped = map_observation(observation("o1", "p1", status="entered-in-error"), {"p1"})
        self.assertEqual(mapped["status"], "entered-in-error")
