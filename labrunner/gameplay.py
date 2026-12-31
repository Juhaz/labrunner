"""Compatibility with the mobile app's normalization and single-answer check."""

import hashlib
import math
import re
import time

from .errors import LabError
from .models import Adventure, Point, Position, Stage

# ECMAScript whitespace differs from Python's str.isspace(), e.g. U+FEFF and U+0085.
_SPACE = re.compile(r"[\t-\r \xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]")
_PUNCTUATION = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "—": "-", "–": "-", "Σ": "σ"})


def normalize_answer(value: str) -> str:
    return _SPACE.sub("", value).translate(_PUNCTUATION).lower()


def stage_by_id(adventure: Adventure, stage_guid: str) -> Stage:
    for stage in adventure.stage_summaries:
        if stage.id.lower() == stage_guid.lower():
            return stage
    raise LabError("not-found", "Stage not found in this adventure.")


def distance_in_meters(a: Point, b: Point) -> float:
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    delta_lon = math.radians(b.longitude - a.longitude)
    h = math.sin((lat2 - lat1) / 2) ** 2 + (
        math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(math.sqrt(min(1, h)))


def check_location(adventure: Adventure, stage: Stage, fix: Position) -> None:
    """Conservative local policy pending verification of the original unlock rules."""
    if (
        adventure.is_archived is not False
        or adventure.adventure_type != "Nonsequential"
        or stage.is_complete is not False
        or stage.is_final is not False
    ):
        raise LabError(
            "unsupported",
            "Only unfinished, non-final stages of active Nonsequential adventures are supported.",
        )
    radius = stage.geofencing_radius
    if not stage.location or radius is None or radius <= 0:
        raise LabError("location", "Missing stage location or radius.")
    if not 0 <= time.time() * 1000 - fix.timestamp <= 30_000:
        raise LabError("location", "Provide a current location reading from the last 30 seconds.")
    if distance_in_meters(stage.location, fix.coords) + fix.coords.accuracy > radius:
        raise LabError(
            "location", "The location and its accuracy radius must fit inside the stage geofence."
        )


def matches_answer(stage: Stage, public_guid: str, normalized: str) -> bool:
    if stage.challenge_type == "SingleChoice":
        expected = [stage.find_code_hash_base16_v2] if stage.find_code_hash_base16_v2 else []
    elif stage.challenge_type == "MultiChoice":
        expected = stage.answer_code_hashes_base16_v2
    else:
        raise LabError(
            "unsupported", "Only SingleChoice and MultiChoice text answers are supported."
        )
    if not expected:
        raise LabError("response", "No answer hashes available for this stage.")
    # Preserve the exact GUID spelling and encode the concatenation once.
    digest = hashlib.md5((public_guid + normalized).encode("utf-8"), usedforsecurity=False)
    return digest.hexdigest() in expected
