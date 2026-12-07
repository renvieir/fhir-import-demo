"""Read synthetic records from the public HAPI FHIR R4 test server."""

from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from time import monotonic, sleep
from urllib.parse import urljoin, urlsplit

from requests import ConnectionError, RequestException, Session, Timeout

FHIR_BASE_URL = "https://hapi.fhir.org/baseR4"
MAX_SAMPLE_PATIENTS = 25
MAX_FULL_PATIENTS = 50_000
MAX_OBSERVATION_PAGES = 10
MAX_ATTEMPTS = 3
MAX_RETRY_DELAY = 15


class FHIRImportError(Exception):
    """A safe diagnostic that contains no response body, URL or patient data."""


class ObservationPageLimit(FHIRImportError):
    """This patient exceeds the scope of the local sample."""


class FHIRClient:
    def __init__(self, session: Session, requests_per_second: int | None = None):
        self.session = session
        self.request_interval = 1 / requests_per_second if requests_per_second else 0
        self.next_request_at = 0

    def patients(self, limit):
        bundle = self._get_bundle(
            f"{FHIR_BASE_URL}/Patient",
            {
                "_count": limit,
                "_sort": "-_lastUpdated,_id",
                "_has:Observation:patient:status": "final",
            },
        )
        return self._resources(bundle, "Patient")[:limit]

    def observations(self, patient_id):
        return self._search(
            "Observation",
            {"subject": f"Patient/{patient_id}", "_count": 100},
            page_limit=MAX_OBSERVATION_PAGES,
        )

    def patient_inventory(self, limit):
        return self._search(
            "Patient",
            {"_count": min(limit, 500), "_sort": "_id", "_elements": "id,name,birthDate,gender"},
        )

    def batch_observations(self, patient_ids):
        subjects = ",".join(f"Patient/{patient_id}" for patient_id in patient_ids)
        return self._search("Observation", {"subject": subjects, "_count": 500})

    def _search(self, resource_type, params, page_limit=None):
        url = f"{FHIR_BASE_URL}/{resource_type}"
        seen_links = set()
        pages = 0
        while True:
            bundle = self._get_bundle(url, params)
            pages += 1
            yield from self._resources(bundle, resource_type)
            next_url = self._next_url(bundle, url)
            if next_url is None:
                return
            if next_url in seen_links:
                raise FHIRImportError(f"The FHIR server repeated an {resource_type} page.")
            if page_limit is not None and pages >= page_limit:
                raise ObservationPageLimit("The Observation search exceeded its page limit.")
            seen_links.add(next_url)
            url, params = next_url, None

    def _get_bundle(self, url, params):
        for attempt in range(MAX_ATTEMPTS):
            delay = 2**attempt
            self._wait_for_request_slot()
            try:
                response = self.session.get(
                    url,
                    params=params,
                    headers={"Accept": "application/fhir+json"},
                    timeout=(5, 20),
                    allow_redirects=False,
                )
            except (ConnectionError, Timeout):
                error = "The FHIR server could not be reached."
            except RequestException:
                raise FHIRImportError("The FHIR request failed.") from None
            else:
                status = response.status_code
                if status == 200:
                    try:
                        bundle = response.json(parse_float=Decimal)
                    except ValueError:
                        raise FHIRImportError(
                            "The FHIR server returned invalid JSON."
                        ) from None
                    if (
                        not isinstance(bundle, dict)
                        or bundle.get("resourceType") != "Bundle"
                        or bundle.get("type") != "searchset"
                    ):
                        raise FHIRImportError("The FHIR response was not a search Bundle.")
                    return bundle
                error = f"The FHIR server returned HTTP {status}."
                if status != 429 and not 500 <= status < 600:
                    raise FHIRImportError(error)
                delay = max(delay, _retry_after_seconds(response.headers.get("Retry-After")))

            if attempt == MAX_ATTEMPTS - 1:
                raise FHIRImportError(f"{error} Retry limit reached.")
            if delay > MAX_RETRY_DELAY:
                raise FHIRImportError(f"{error} Retry later, after the server's requested wait.")
            sleep(delay)

    def _wait_for_request_slot(self):
        if self.request_interval:
            remaining = self.next_request_at - monotonic()
            if remaining > 0:
                sleep(remaining)
            self.next_request_at = monotonic() + self.request_interval

    @staticmethod
    def _resources(bundle, resource_type):
        entries = bundle.get("entry", [])
        if not isinstance(entries, list):
            raise FHIRImportError("The FHIR Bundle contains invalid entries.")
        resources = []
        for entry in entries:
            resource = entry.get("resource") if isinstance(entry, dict) else None
            if not isinstance(resource, dict):
                raise FHIRImportError("A FHIR Bundle entry is missing its resource.")
            if resource.get("resourceType") == resource_type:
                resources.append(resource)
            elif resource.get("resourceType") == "OperationOutcome":
                issues = resource.get("issue", [])
                if not isinstance(issues, list) or any(
                    not isinstance(issue, dict) or issue.get("severity") in ("error", "fatal")
                    for issue in issues
                ):
                    raise FHIRImportError("The FHIR search reported an error.")
            else:
                raise FHIRImportError("The FHIR search returned an unexpected resource type.")
        return resources

    @staticmethod
    def _next_url(bundle, current_url):
        links = bundle.get("link", [])
        if not isinstance(links, list) or any(not isinstance(link, dict) for link in links):
            raise FHIRImportError("The FHIR Bundle contains invalid links.")
        for link in links:
            if link.get("relation") != "next":
                continue
            target = link.get("url")
            if not isinstance(target, str) or not target:
                raise FHIRImportError("The FHIR Bundle is missing its next page URL.")
            try:
                url = urljoin(current_url, target)
                parsed = urlsplit(url)
            except ValueError:
                raise FHIRImportError("The FHIR next page URL is invalid.") from None
            origin = urlsplit(FHIR_BASE_URL)
            if (parsed.scheme, parsed.netloc) != (origin.scheme, origin.netloc) or not (
                parsed.path == origin.path or parsed.path.startswith(f"{origin.path}/")
            ):
                raise FHIRImportError("The FHIR next page URL is outside the sandbox.")
            return url
        return None


def _retry_after_seconds(value):
    if not value:
        return 0
    try:
        return max(0, int(value))
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
        except ValueError:
            return 0
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return max(0, (date - datetime.now(timezone.utc)).total_seconds())
