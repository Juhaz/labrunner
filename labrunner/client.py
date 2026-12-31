"""Per-caller, asynchronous API for the CLI and future web handlers."""

import math
from typing import Any, Literal, Self, TypeVar

import httpx
from pydantic import TypeAdapter, ValidationError

from .errors import LabError
from .gameplay import check_location, matches_answer, normalize_answer, stage_by_id
from .http_debug import Trace, format_http
from .models import (
    GUID,
    Account,
    Adventure,
    Credential,
    JournalEntry,
    Model,
    Number,
    Point,
    Position,
    Session,
    Stage,
    Submission,
)

_BASE = "https://api.groundspeak.com/adventuresmobile/v1"
_GUID = TypeAdapter(GUID)
_CREDENTIAL = TypeAdapter(Credential)
T = TypeVar("T", bound=Model)


def _parse(model: type[T], body: Any, message: str) -> T:
    try:
        return model.model_validate(body)
    except ValidationError:
        raise LabError("response", message) from None


def _validate(adapter: TypeAdapter, value: object, message: str) -> None:
    try:
        adapter.validate_python(value, strict=True)
    except ValidationError:
        raise LabError("input", message) from None


def _positive(value: object) -> bool:
    return type(value) in (float, int) and 0 < value < math.inf


def _area(latitude: Number, longitude: Number, radius_in_meters: Number) -> dict[str, Any]:
    try:
        origin = Point(latitude=latitude, longitude=longitude)
    except ValidationError:
        raise LabError("input", "Invalid latitude or longitude.") from None
    if not _positive(radius_in_meters):
        raise LabError("input", "Provide a positive radius.")
    return {
        "Origin": {"Latitude": origin.latitude, "Longitude": origin.longitude},
        "RadiusInMeters": radius_in_meters,
    }


class LabRunner:
    """Use one async context manager per user. Login and refresh return new credentials."""

    def __init__(
        self,
        consumer_key: str,
        access_token: str | None = None,
        *,
        timeout: float = 15,
        transport: httpx.AsyncBaseTransport | None = None,
        trace: Trace | None = None,
    ):
        _validate(_CREDENTIAL, consumer_key, "A valid application consumer key is required.")
        if access_token is not None:
            _validate(_CREDENTIAL, access_token, "Invalid access token.")
        if not _positive(timeout):
            raise LabError("input", "Invalid request timeout.")
        self._trace = trace
        self._key = consumer_key
        self._token = access_token
        self._http = httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False)

    @property
    def has_access_token(self) -> bool:
        """Whether this client sends a bearer token on adventure reads."""
        return self._token is not None

    async def __aenter__(self) -> Self:
        await self._http.__aenter__()
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self._http.__aexit__(*exc_info)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(
        self, path: str, auth: Literal["none", "optional", "required"], body: dict | None = None
    ) -> Any:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Consumer-Key": self._key,
            "Cache-Control": "no-store",
        }
        if auth == "required" and not self._token:
            raise LabError("auth", "Sign in first.")
        if auth != "none" and self._token:
            headers["Authorization"] = "Bearer " + self._token

        # A standalone request keeps cookies from earlier replies out of later requests.
        request = httpx.Request(
            "GET" if body is None else "POST", _BASE + path, headers=headers, json=body
        )
        if self._trace is not None:
            self._trace(format_http(request))
        try:
            response = await self._http.send(request)
        except httpx.TimeoutException:
            raise LabError("network", "Request timed out.") from None
        except httpx.HTTPError:
            raise LabError("network", "Unable to reach Adventure Lab.") from None
        if self._trace is not None:
            self._trace(format_http(response))
        if not response.is_success:
            status = response.status_code
            hint = (
                " Check application access and session credentials." if status in (401, 403) else ""
            )
            raise LabError("http", f"Adventure Lab returned HTTP {status}.{hint}", status)
        try:
            return response.json()
        except (ValueError, RecursionError):
            raise LabError("response", "Expected a JSON response from Adventure Lab.") from None

    async def login(self, username: str, password: str) -> Session:
        if (
            not isinstance(username, str)
            or not username.strip()
            or not isinstance(password, str)
            or not password
        ):
            raise LabError("input", "Username and password are required.")
        data = await self._request(
            "/public/accounts/login", "none", {"Username": username, "Password": password}
        )
        session = _parse(Session, data, "Unexpected login response.")
        if session.refresh_token is None or session.expires_in is None:
            raise LabError("response", "Unexpected login response.")
        return session

    async def refresh(self, refresh_token: str) -> Session:
        _validate(_CREDENTIAL, refresh_token, "A refresh token is required.")
        data = await self._request(
            "/public/accounts/refreshaccesstoken", "none", {"RefreshToken": refresh_token}
        )
        return _parse(Session, data, "Refresh response has no usable token set. Sign in again.")

    async def me(self) -> Account:
        data = await self._request("/public/accounts/me", "required")
        return _parse(Account, data, "Expected a top-level publicGuid in the account response.")

    async def adventure(self, adventure_guid: str) -> Adventure:
        _validate(_GUID, adventure_guid, "Invalid adventure GUID.")
        data = await self._request("/public/adventures/" + adventure_guid, "optional")
        detail = _parse(Adventure, data, "Unexpected mobile adventure response.")
        if detail.adventure_guid.lower() != adventure_guid.lower():
            raise LabError("response", "Adventure ID mismatch.")
        return detail

    async def stage(self, adventure_guid: str, stage_guid: str) -> Stage:
        _validate(_GUID, stage_guid, "Invalid stage GUID.")
        return stage_by_id(await self.adventure(adventure_guid), stage_guid)

    async def journals(self, adventure_guid: str) -> list[JournalEntry]:
        detail = await self.adventure(adventure_guid)
        return [
            JournalEntry.model_validate(s.wire())
            for s in detail.stage_summaries
            if s.is_complete
            and (s.journal_message or s.journal_image_url or s.journal_video_you_tube_id)
        ]

    async def search(
        self, *, latitude: Number, longitude: Number, radius_in_meters: Number, take: int = 25
    ) -> Any:
        """Return discovery JSON unchanged until the response schema is verified."""
        body = _area(latitude, longitude, radius_in_meters)
        if type(take) is not int or take <= 0:
            raise LabError("input", "Provide a positive integer take.")
        return await self._request("/public/adventures/search", "optional", {**body, "Take": take})

    async def nearby(
        self,
        exclude_adventure: str,
        *,
        latitude: Number,
        longitude: Number,
        radius_in_meters: Number,
    ) -> Any:
        _validate(_GUID, exclude_adventure, "Invalid adventure GUID.")
        body = _area(latitude, longitude, radius_in_meters)
        body["Origin"]["Altitude"] = 0
        body.update(
            Take=300,
            ExcludedAdventures=[exclude_adventure],
            ExcludeOwned=True,
            ExcludeCompleted=True,
            ExcludeUnplayable=True,
            AdventureTypes=[],
        )
        return await self._request("/stages/search", "required", body)

    async def _evaluate(
        self, adventure_guid: str, stage_guid: str, answer: str, position: Position | dict
    ):
        _validate(_GUID, adventure_guid, "Invalid adventure GUID.")
        _validate(_GUID, stage_guid, "Invalid stage GUID.")
        if not isinstance(answer, str) or not (normalized := normalize_answer(answer)):
            raise LabError("input", "Enter an answer.")
        try:
            fix = Position.model_validate(position)
        except ValidationError:
            raise LabError("input", "Invalid location reading.") from None
        account = await self.me()
        detail = await self.adventure(adventure_guid)
        stage = stage_by_id(detail, stage_guid)
        check_location(detail, stage, fix)
        matches = matches_answer(stage, account.public_guid, normalized)
        return matches, detail.adventure_guid, stage, normalized

    async def check_answer(
        self, adventure_guid: str, stage_guid: str, answer: str, position: Position | dict
    ) -> bool:
        """Compare a single answer locally after reading fresh account and adventure data."""
        matches, *_ = await self._evaluate(adventure_guid, stage_guid, answer, position)
        return matches

    async def submit_answer(
        self, adventure_guid: str, stage_guid: str, answer: str, position: Position | dict
    ) -> Submission:
        """Check and send one answer. A transport failure may leave progress uncertain."""
        matches, guid, stage, normalized = await self._evaluate(
            adventure_guid, stage_guid, answer, position
        )
        if not matches:
            raise LabError("incorrect", "Answer did not match. Nothing submitted.")
        data = await self._request(
            "/submitAnswer",
            "required",
            {
                "AdventureGuid": guid,
                "StageGuid": stage.id,
                "Answer": normalized,
                "ChallengeType": stage.challenge_type,
            },
        )
        return _parse(
            Submission, data, "Unexpected submission response. Check progress before trying again."
        )
