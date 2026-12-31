"""Terminal rendering and JSON output filtering."""

import json
import re
from textwrap import indent
from typing import Any

from .models import Adventure, JournalEntry, Model, Point, Stage

_PRIVATE = re.compile(
    r"authorization|password|answer|(?:access|refresh)[_-]?token|(?:x-)?consumer[_-]?key",
    re.IGNORECASE,
)


def _filtered(value: Any) -> Any:
    if isinstance(value, Model):
        value = value.wire()
    if isinstance(value, dict):
        return {k: _filtered(v) for k, v in value.items() if not _PRIVATE.fullmatch(k)}
    if isinstance(value, list):
        return [_filtered(v) for v in value]
    return value


def as_json(value: Any) -> str:
    return json.dumps(_filtered(value), ensure_ascii=False, indent=2, allow_nan=False)


def clean(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


def _lines(*parts) -> str:
    return "\n".join(filter(None, parts))


def _coordinates(point: Point | None) -> str:
    return f"{point.latitude}, {point.longitude}" if point else ""


def _status(stage: Stage) -> str:
    return {True: "[x]", False: "[ ]", None: "[?]"}[stage.is_complete]


def _hashes(s: Stage) -> str:
    single, multiple = s.find_code_hash_base16_v2, s.answer_code_hashes_base16_v2
    return _lines(
        single is not None and "findCodeHashBase16V2: " + single,
        multiple is not None and "answerCodeHashesBase16V2: " + json.dumps(multiple),
    )


def adventure(a: Adventure, *, include_hashes: bool = False) -> str:
    stages = []
    for i, s in enumerate(a.stage_summaries, 1):
        row = f"{_status(s)} {i}. {s.title or 'Untitled'}  {s.id}"
        if include_hashes:
            row += "\n" + indent(_hashes(s) or "No answer hashes available", "    ")
        stages.append(row)
    progress = [a.adventure_type, a.completion_status]
    if a.completed_stages_count is not None:
        progress.append(f"{a.completed_stages_count}/{len(stages)} complete")
    return _lines(
        a.title,
        a.adventure_guid,
        a.is_archived and "Archived",
        _coordinates(a.location),
        a.description,
        " · ".join(filter(None, progress)),
        *stages,
    )


def journal(entry: JournalEntry) -> str:
    video = entry.journal_video_you_tube_id
    return _lines(entry.journal_message, entry.journal_image_url, video and "YouTube ID: " + video)


def stage(s: Stage) -> str:
    return _lines(
        f"{_status(s)} {s.title or s.id}",
        s.id,
        s.description,
        _coordinates(s.location),
        s.geofencing_radius is not None and f"Radius: {s.geofencing_radius} m",
        s.challenge_type,
        s.question,
        _hashes(s),
        s.is_complete and journal(s),
    )
