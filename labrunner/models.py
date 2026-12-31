"""Typed projections. Wire dumps distinguish omitted properties from explicit nulls."""

from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints, model_validator
from pydantic.alias_generators import to_camel

GUID = Annotated[
    str, StringConstraints(pattern=r"^[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}$")
]
Credential = Annotated[str, StringConstraints(pattern=r"^[!-~]+$")]
Number = int | float


class Model(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, strict=True, allow_inf_nan=False, hide_input_in_errors=True
    )

    def wire(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True, exclude_unset=True)


class Session(Model):
    access_token: Credential = Field(repr=False, exclude=True)
    refresh_token: Credential | None = Field(default=None, repr=False, exclude=True)
    expires_in: Number | None = None

    def for_storage(self) -> dict[str, Any]:
        """Include private credentials only when explicitly persisting a session."""
        data = {"accessToken": self.access_token}
        if self.refresh_token is not None:
            data["refreshToken"] = self.refresh_token
        if self.expires_in is not None:
            data["expiresIn"] = self.expires_in
        return data


class Account(Model):
    public_guid: GUID


class Point(Model):
    latitude: Number = Field(ge=-90, le=90)
    longitude: Number = Field(ge=-180, le=180)


class Coordinates(Point):
    accuracy: Number = Field(ge=0)


class Position(Model):
    coords: Coordinates
    timestamp: Number = Field(gt=0)


class Journal(Model):
    journal_message: str | None = None
    journal_image_url: str | None = None
    journal_video_you_tube_id: str | None = None


class JournalEntry(Journal):
    id: GUID
    title: str | None = None


_HASH_NAMES = {
    name.casefold(): name for name in ("findCodeHashBase16V2", "answerCodeHashesBase16V2")
}


class Stage(JournalEntry):
    description: str | None = None
    key_image_url: str | None = None
    is_complete: bool | None = None
    location: Point | None = None
    geofencing_radius: Number | None = None
    challenge_type: str | None = None
    question: str | None = None
    is_final: bool | None = None
    find_code_hash_base16_v2: str | None = None
    answer_code_hashes_base16_v2: list[str] | None = None

    _source_fields: tuple[str, ...] = PrivateAttr(default=())

    @property
    def source_fields(self) -> tuple[str, ...]:
        """Original stage field names for diagnostics, without retaining unknown values."""
        return self._source_fields

    @model_validator(mode="wrap")
    @classmethod
    def parse_stage(cls, data: Any, handler) -> Self:
        if not isinstance(data, dict):
            return handler(data)
        # Normalize casing only for the two V2 fields. Never treat another
        # hash version as V2, or overwrite an explicit canonical value.
        normalized = data.copy()
        for key in data:
            if isinstance(key, str) and (name := _HASH_NAMES.get(key.casefold())):
                normalized.setdefault(name, data[key])
        stage = handler(normalized)
        stage._source_fields = tuple(data)
        return stage


class Adventure(Model):
    adventure_guid: GUID
    title: str
    stage_summaries: list[Stage]
    description: str | None = None
    visibility: str | None = None
    is_archived: bool | None = None
    is_test: bool | None = None
    completed_stages_count: Number | None = None
    key_image_url: str | None = None
    location: Point | None = None
    journals_total_count: Number | None = None
    adventure_type: str | None = None
    completion_status: str | None = None
    ratings_average: Number | None = None
    ratings_total_count: Number | None = None
    reviews_total_count: Number | None = None
    adventure_themes: list[str] | None = None
    is_highly_recommended: bool | None = None
    recommended_count: Number | None = None
    completion_count: Number | None = None
    created_utc: str | None = None
    published_utc: str | None = None
    smart_link: str | None = None
    deep_link: str | None = None
    owner_public_guid: GUID | None = None
    owner_username: str | None = None


class Submission(Journal):
    result: Any = None
    adventure_complete: bool | None = None
    completed_adventure_properties: Any = None

    @model_validator(mode="after")
    def require_known_fields(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("No recognized submission fields")
        return self
