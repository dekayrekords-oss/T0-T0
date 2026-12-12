import unittest
from PIL import Image

from reactions.catalog import get_reaction
from reaction_adapter import CATALOG_REVISION, ReactionOverlay


class Clock:
    def __init__(self): self.value = 10.0
    def __call__(self): return self.value


def envelope(token="a" * 32 + ":1", age=0, remaining=None):
    duration = get_reaction("greeting-01")["duration_ms"]
    return {"schema": 1, "catalog_revision": CATALOG_REVISION, "event_token": token,
            "reaction_id": "greeting-01", "age_ms": age,
            "remaining_ms": duration - age if remaining is None else remaining,
            "expression_only": True, "motion_enabled": False}


class ReactionAdapterTests(unittest.TestCase):
    def test_schema_bool_rejected(self):
        with self.assertRaises(ValueError): ReactionOverlay(Clock()).receive({**envelope(), "schema": True})

    def test_bad_token_rejected(self):
        with self.assertRaises(ValueError): ReactionOverlay(Clock()).receive({**envelope(), "event_token": "x"})

    def test_unknown_reaction_rejected(self):
        with self.assertRaises(ValueError): ReactionOverlay(Clock()).receive({**envelope(), "reaction_id": "nope"})

    def test_bad_timing_rejected(self):
        with self.assertRaises(ValueError): ReactionOverlay(Clock()).receive({**envelope(), "age_ms": -1})

    def test_clock_bad_values_latch(self):
        for value in (float("nan"), float("inf"), -1, True, "x"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError): ReactionOverlay(lambda: value).receive(envelope())

    def test_transit_consumes_without_render(self):
        c = Clock(); a = ReactionOverlay(c); base = Image.new("RGB", (240, 240))
        duration = get_reaction("greeting-01")["duration_ms"]
        a.receive(envelope(age=0, remaining=duration), transit_ms=duration)
        self.assertIs(a.render(base), base)

    def test_lower_age_duplicate_rejected(self):
        c = Clock(); a = ReactionOverlay(c); a.receive(envelope(age=100))
        with self.assertRaises(ValueError): a.receive(envelope(age=50))

    def test_mutated_duplicate_rejected(self):
        c = Clock(); a = ReactionOverlay(c); a.receive(envelope())
        with self.assertRaises(ValueError): a.receive({**envelope(), "reaction_id": "delight-01"})

    def test_capacity_fail_closed(self):
        c = Clock(); a = ReactionOverlay(c, history_capacity=1); a.receive(envelope())
        with self.assertRaises(ValueError): a.receive(envelope("b" * 32 + ":1"))

    def test_clock_callable_required(self):
        with self.assertRaises(ValueError): ReactionOverlay(None)

    def test_old_session_duplicate_rejected(self):
        c = Clock(); a = ReactionOverlay(c); a.receive(envelope("a" * 32 + ":1")); a.receive(envelope("b" * 32 + ":1"))
        with self.assertRaises(ValueError): a.receive(envelope("a" * 32 + ":1"))

    def test_transit_does_not_extend_duplicate(self):
        c = Clock(); a = ReactionOverlay(c); base = Image.new("RGB", (240, 240)); a.receive(envelope())
        c.value += 1
        a.receive(envelope(age=1000), transit_ms=100)
        c.value += 1
        self.assertIs(a.render(base), base)

    def test_active_rgb_and_expiry(self):
        c = Clock(); adapter = ReactionOverlay(c); base = Image.new("RGBA", (240, 240), "white")
        adapter.receive(envelope(age=100))
        out = adapter.render(base)
        self.assertEqual(out.mode, "RGB"); self.assertEqual(out.size, base.size); self.assertIsNot(out, base)
        c.value += 2
        self.assertIs(adapter.render(base), base)

    def test_strict_validation_duplicate_and_cancellation(self):
        c = Clock(); adapter = ReactionOverlay(c); base = Image.new("RGB", (240, 240))
        with self.assertRaises(ValueError): adapter.receive({**envelope(), "extra": 1})
        adapter.receive(envelope()); self.assertIsNot(adapter.render(base), base)
        adapter.receive(envelope())
        adapter.receive(None); self.assertIs(adapter.render(base), base)

    def test_old_session_cannot_return(self):
        c = Clock(); adapter = ReactionOverlay(c)
        adapter.receive(envelope("a" * 32 + ":1"))
        adapter.receive(envelope("b" * 32 + ":1"))
        with self.assertRaises(ValueError): adapter.receive(envelope("a" * 32 + ":2"))

    def test_seen_older_event_cannot_change_newer_active_event(self):
        c = Clock(); a = ReactionOverlay(c); base = Image.new('RGB', (240, 240))
        a.receive(envelope())
        a.receive(envelope('a' * 32 + ':2'))
        with self.assertRaises(ValueError):
            a.receive(envelope())
        self.assertIs(a.render(base), base)

    def test_duplicate_transport_expiry_cancels_and_cannot_revive(self):
        c = Clock(); a = ReactionOverlay(c); base = Image.new('RGB', (240, 240))
        payload = envelope()
        a.receive(payload)
        a.receive(payload, transit_ms=payload['remaining_ms'] + 1)
        self.assertIs(a.render(base), base)
        a.receive(payload)
        self.assertIs(a.render(base), base)

    def test_inactive_render_latches_bad_clock(self):
        c = Clock(); a = ReactionOverlay(c); base = Image.new('RGB', (240, 240))
        self.assertIs(a.render(base), base)
        c.value = float('nan')
        self.assertIs(a.render(base), base)
        c.value = 20.
        with self.assertRaises(ValueError):
            a.receive(envelope())
        self.assertIs(a.render(base), base)

    def test_received_object_mutation_does_not_affect_render(self):
        c = Clock(); a = ReactionOverlay(c); base = Image.new('RGB', (240, 240))
        payload = envelope()
        a.receive(payload)
        original = a.render(base).tobytes()
        payload.update(age_ms=99999, reaction_id='not-a-reaction', motion_enabled=True)
        self.assertEqual(a.render(base).tobytes(), original)

    def test_non_square_base_size_is_preserved(self):
        c = Clock(); a = ReactionOverlay(c); base = Image.new('RGB', (64, 48))
        a.receive(envelope())
        out = a.render(base)
        self.assertEqual((out.size, out.mode), ((64, 48), 'RGB'))
        self.assertIsNot(out, base)


if __name__ == "__main__": unittest.main()
