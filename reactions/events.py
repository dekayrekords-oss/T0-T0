"""Inert adapter for existing character events and future approved integrations.

Input is a finite event name, not model-generated instructions. A reaction is
selected deterministically without changing identity, memory, speech or motion.
"""
import hashlib

from reactions.catalog import FAMILIES, get_reaction

EVENT_FAMILIES = {
    "greeting": "greeting", "engage": "curiosity", "replied": "quiet_company",
    "look": "intrigue", "appreciation": "gratitude", "settle": "patience",
    "model_error": "uncertainty", "thinking": "thinking", "task_complete": "pride",
    "play_invitation": "playfulness", "person_arrived": "greeting",
    "cat_nearby": "quiet_company", "clarification_needed": "confusion",
}
FAMILY_NAMES = frozenset(row[0] for row in FAMILIES)


def reaction_for_event(event: str, event_id: str) -> dict:
    if not isinstance(event, str) or event not in EVENT_FAMILIES:
        raise ValueError("unknown character event")
    return reaction_for_family(EVENT_FAMILIES[event], event_id)


def reaction_for_family(family: str, event_id: str) -> dict:
    if not isinstance(family, str) or family not in FAMILY_NAMES:
        raise ValueError("unknown reaction family")
    if not isinstance(event_id, str) or not 1 <= len(event_id) <= 128:
        raise ValueError("bounded event_id required")
    digest = hashlib.sha256((family + "\0" + event_id).encode("utf-8")).digest()
    variant = int.from_bytes(digest[:8], "big") % 10 + 1
    return get_reaction(f"{family}-{variant:02}")
