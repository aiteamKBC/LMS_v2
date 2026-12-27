"""Exact legacy MCM form exception for one imported programme timeline."""

from dataclasses import dataclass


@dataclass(frozen=True)
class NativeMcmIdentity:
    learner_id: str
    calendar_event_id: int
    event_key: str
    instance_id: str


CASE_IDENTITY = NativeMcmIdentity(
    learner_id="729",
    calendar_event_id=204,
    event_key="review:729:REV-20260911222203147494:1",
    instance_id="REVI-20260921102355655510DCAC23F18A49",
)


def matches_native_mcm_case(record, mirror, source_kind, event_key, identity=CASE_IDENTITY):
    return bool(
        record is not None and mirror is not None and source_kind == "aptem"
        and str(mirror.id) == identity.learner_id
        and record.pk == identity.calendar_event_id
        and event_key == identity.event_key
        and str(getattr(record, "review_instance_id", "") or "") == identity.instance_id
    )
