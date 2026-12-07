"""Map the FHIR fields the local reader displays."""

import re
from decimal import Decimal

from .fhir import FHIR_BASE_URL

FHIR_ID = re.compile(r"[A-Za-z0-9.-]{1,64}")
LOINC = "http://loinc.org"
OBSERVATION_STATUSES = frozenset(
    (
        "registered", "preliminary", "final", "amended",
        "corrected", "cancelled", "entered-in-error", "unknown",
    )
)


class MappingError(ValueError):
    """An individual resource is missing data needed for this import."""


def map_patient(resource):
    names = _objects(resource.get("name"))
    display_names = {"official": [], "usual": [], "other": []}
    for name in names:
        if name.get("use") == "old":
            continue
        given = name.get("given")
        parts = [_text(part) for part in given] if isinstance(given, list) else []
        parts.append(_text(name.get("family")))
        display = _text(name.get("text")) or " ".join(filter(None, parts))
        if display:
            use = name.get("use")
            display_names[use if use in ("official", "usual") else "other"].append(display)

    return {
        "fhir_id": _resource_id(resource),
        "name": next((group[0] for group in display_names.values() if group), ""),
        "birth_date": _text(resource.get("birthDate")),
        "gender": _text(resource.get("gender")),
    }


def map_observation(resource, patient_ids):
    reference = _text(_object(resource.get("subject")).get("reference"))
    target, history, version = reference.removeprefix(f"{FHIR_BASE_URL}/").partition(
        "/_history/"
    )
    resource_type, _, patient_id = target.partition("/")
    if (
        resource_type != "Patient"
        or patient_id not in patient_ids
        or (history and not FHIR_ID.fullmatch(version))
    ):
        raise MappingError("The observation does not reference the requested patient.")

    status = _text(resource.get("status"))
    if status not in OBSERVATION_STATUSES:
        raise MappingError("The observation is missing a valid FHIR R4 status.")

    observation = _measurement(resource)
    if not observation["label"]:
        raise MappingError("The observation is missing its code.")
    observation.update(
        fhir_id=_resource_id(resource),
        status=status,
        effective=(
            _text(resource.get("effectiveDateTime"))
            or _text(resource.get("effectiveInstant"))
            or _period(_object(resource.get("effectivePeriod")))
        ),
        components=[
            _measurement(component) for component in _objects(resource.get("component"))
        ],
    )
    return patient_id, observation


def _resource_id(resource):
    resource_id = _text(resource.get("id"))
    if not FHIR_ID.fullmatch(resource_id):
        raise MappingError("The resource is missing a valid FHIR ID.")
    return resource_id


def _measurement(resource):
    concept = _object(resource.get("code"))
    codings = [
        coding for coding in _objects(concept.get("coding")) if _text(coding.get("code"))
    ]
    coding = next(
        (coding for coding in codings if coding.get("system") == LOINC),
        codings[0] if codings else {},
    )
    value_type, value = _value(resource)
    return {
        "code": _text(coding.get("code")),
        "code_system": _text(coding.get("system")),
        "label": _concept_label(concept, preferred_coding=coding),
        "value_type": value_type,
        "value": value,
        "absent_reason": _concept_label(resource.get("dataAbsentReason")),
    }


def _value(resource):
    for key, value in resource.items():
        if len(key) > 5 and key.startswith("value") and key[5].isupper():
            value_type = key[5:]
            break
    else:
        return "", ""

    if value_type == "Quantity":
        display = _quantity(value)
    elif value_type == "CodeableConcept":
        display = _concept_label(value)
    elif value_type == "Range":
        range_value = _object(value)
        low = _quantity(range_value.get("low"))
        high = _quantity(range_value.get("high"))
        display = f"{low or '…'} – {high or '…'}" if low or high else ""
    elif value_type == "Ratio":
        ratio = _object(value)
        numerator = _quantity(ratio.get("numerator"))
        denominator = _quantity(ratio.get("denominator"))
        display = f"{numerator or '…'} / {denominator or '…'}" if numerator or denominator else ""
    elif value_type == "Period":
        display = _period(_object(value))
    elif isinstance(value, bool):
        display = "Yes" if value else "No"
    elif isinstance(value, int):
        display = str(value)
    else:
        display = _text(value)
    return value_type, display


def _quantity(value):
    quantity = _object(value)
    number = quantity.get("value")
    if isinstance(number, bool) or not isinstance(number, (int, float, Decimal)):
        return ""
    unit = _text(quantity.get("unit")) or _text(quantity.get("code"))
    return f"{_text(quantity.get('comparator'))}{number} {unit}".rstrip()


def _period(period):
    start, end = _text(period.get("start")), _text(period.get("end"))
    if start or end:
        return f"{start or '…'} – {end or '…'}"
    return ""


def _concept_label(value, preferred_coding=None):
    concept = _object(value)
    text = _text(concept.get("text"))
    if text:
        return text
    codings = [preferred_coding] if preferred_coding else _objects(concept.get("coding"))
    for coding in codings:
        label = _text(coding.get("display")) or _text(coding.get("code"))
        if label:
            return label
    return ""


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _object(value):
    return value if isinstance(value, dict) else {}


def _objects(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
