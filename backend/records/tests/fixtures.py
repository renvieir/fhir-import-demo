import json

from requests import Response


def patient(fhir_id, name="Synthetic Patient"):
    return {
        "resourceType": "Patient",
        "id": fhir_id,
        "name": [{"use": "official", "text": name}],
        "birthDate": "1980-03",
    }


def observation(fhir_id, patient_id, **fields):
    return {
        "resourceType": "Observation",
        "id": fhir_id,
        "subject": {"reference": f"Patient/{patient_id}"},
        "status": "final",
        "code": {"text": "Test measurement"},
        "valueQuantity": {"value": 1, "unit": "mg"},
        **fields,
    }


def response(body=None, status=200, headers=None):
    result = Response()
    result.status_code = status
    result.encoding = "utf-8"
    result.headers.update(headers or {})
    result._content = json.dumps(body).encode("utf-8")
    return result


def bundle(*resources, next_url=None):
    return response(
        {
            "resourceType": "Bundle",
            "type": "searchset",
            "entry": [{"resource": resource} for resource in resources],
            "link": [{"relation": "next", "url": next_url}] if next_url else [],
        }
    )
