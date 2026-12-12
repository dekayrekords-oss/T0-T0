"""Toto's Binary language: 300 words built from a small droid phonology.

Pure data and deterministic word formation. No I/O, devices or playback.
Binary sounds carry designed meaning and mood for the character; they are not
an encoding of English text, and the readable reply is always shown as well.

Phonology
---------
A word is a sequence of syllables written ``shape:level``. Shapes are the
twelve sound gestures in ``SHAPES``; levels are L/M/H pitch bands. Every
semantic field starts with its own root syllable, so related words sound
related (all cat words open with a trill, all questions end on a rising
chirp, all exclamations are one or two syllables).
"""
from __future__ import annotations

import copy
import hashlib

SCHEMA_VERSION = 1
WORD_COUNT = 300

# shape: (duration_ms, contour in semitones relative to the level, texture)
SHAPES = {
    "bip":    (60,  (0, 0),        "tone"),
    "boop":   (110, (0, -2),       "round"),
    "chirp":  (70,  (-3, 5),       "tone"),
    "dwee":   (130, (4, -4),       "tone"),
    "warble": (180, (0, 0),        "vibrato"),
    "trill":  (160, (0, 4),        "trill"),
    "whirr":  (200, (-12, -11),    "buzz"),
    "zip":    (45,  (-6, 9),       "tone"),
    "tweet":  (120, (0, 5, 0),     "tone"),
    "bloop":  (140, (3, -6),       "bubble"),
    "hum":    (220, (0, 0),        "round"),
    "tsk":    (30,  (0, 0),        "noise"),
}
LEVELS = {"L": -5, "M": 0, "H": 7}

# field: (root syllable, meaning of the field, glosses)
FIELDS = (
    ("greeting", "trill:M", "social greetings and manners", (
        "hello", "goodbye", "good_morning", "good_night", "welcome_back",
        "thank_you", "youre_welcome", "please", "sorry", "excuse_me",
        "nice_to_meet_you", "see_you_soon", "cheers", "how_are_you", "missed_you")),
    ("answer", "bip:M", "answers and simple replies", (
        "yes", "no", "maybe", "okay", "of_course", "never", "not_sure",
        "i_agree", "i_disagree", "absolutely", "nope", "done", "wait", "again", "stop")),
    ("feeling", "warble:M", "feelings", (
        "happy", "sad", "excited", "bored", "scared", "angry", "calm", "tired",
        "lonely", "proud", "embarrassed", "confused", "relieved", "love", "grumpy")),
    ("people", "tweet:M", "people and names", (
        "alex", "bonez", "mochi", "toto", "friend", "stranger", "guest",
        "family", "everyone", "you", "me", "us", "them", "kid", "neighbour")),
    ("cat", "trill:H", "cats and cat life", (
        "cat", "meow", "purr", "hiss", "kitten", "whiskers", "paws", "tail",
        "cat_nap", "zoomies", "litter_box", "cat_treat", "scratch", "fur", "cat_toy")),
    ("place", "boop:L", "places in the home", (
        "kitchen", "bedroom", "living_room", "door", "window", "couch", "bed",
        "floor", "stairs", "hallway", "bathroom", "outside", "garden", "garage",
        "charging_dock")),
    ("thing", "bloop:M", "household things", (
        "food", "water", "coffee", "light", "music", "tv", "phone", "ball",
        "box", "sock", "keys", "book", "plant", "blanket", "package")),
    ("action", "zip:M", "actions", (
        "come", "go", "follow", "look", "listen", "play", "sleep", "eat",
        "wake_up", "help", "find", "dance", "explore", "rest", "charge")),
    ("question", "chirp:M", "question words", (
        "what", "where", "who", "why", "when", "how", "which", "really",
        "is_it", "can_i", "shall_we", "ready", "are_you_ok", "what_is_that",
        "where_are_you")),
    ("time", "hum:M", "time", (
        "now", "later", "soon", "today", "tomorrow", "yesterday", "morning",
        "afternoon", "evening", "night", "always", "sometimes", "one_minute",
        "long_time", "bedtime")),
    ("status", "whirr:M", "robot status and sensing", (
        "battery_low", "battery_full", "charging", "hot", "cold", "dark",
        "bright", "loud", "quiet", "bump", "stuck", "lost", "found_it",
        "obstacle", "all_clear")),
    ("amount", "bip:L", "size, amount and distance", (
        "big", "small", "fast", "slow", "more", "less", "many", "one", "two",
        "three", "all", "none", "near", "far", "enough")),
    ("quality", "dwee:M", "qualities", (
        "good", "bad", "nice", "weird", "funny", "pretty", "messy", "clean",
        "new", "old", "broken", "fixed", "soft", "shiny", "smelly")),
    ("exclaim", "tsk:M", "exclamations", (
        "wow", "oops", "uh_oh", "yay", "hmm", "aha", "ouch", "phew", "eek",
        "hooray", "whoa", "huh", "ta_da", "meh", "bleh")),
    ("play", "tweet:H", "play and games", (
        "game", "hide", "seek", "tag", "catch", "win", "lose", "my_turn",
        "your_turn", "race", "peekaboo", "high_five", "joke", "trick", "surprise")),
    ("weather", "hum:H", "weather and the outside world", (
        "sun", "rain", "wind", "storm", "snow", "cloud", "warm", "chilly",
        "thunder", "rainbow", "moon", "stars", "bird", "car", "delivery")),
    ("self", "whirr:L", "Toto's own body and mind", (
        "sensor", "motor", "wheel", "eyes", "voice", "update", "dream",
        "memory", "error", "reboot", "learning", "binary", "sleep_mode",
        "awake", "wobble")),
    ("care", "boop:M", "care and comfort", (
        "hug", "gentle", "safe", "careful", "rest_now", "im_here", "its_ok",
        "dont_worry", "good_job", "well_done", "brave", "together", "stay",
        "cozy", "breathe")),
    ("attitude", "dwee:H", "cheek and attitude", (
        "obviously", "whatever", "show_off", "told_you", "sneaky", "lazy_bones",
        "bossy", "dramatic", "nonsense", "rubbish", "splendid", "indeed",
        "rather", "cheeky", "my_bad")),
    ("routine", "bloop:L", "household routines", (
        "breakfast", "lunch", "dinner", "snack", "bath", "laundry", "dishes",
        "tidy_up", "work", "workout", "shower", "walk", "alarm", "nap",
        "movie_night")),
)

# Hand-authored core words. Everything else is formed from the field root.
CORE = {
    "yes": "bip:M chirp:H",
    "no": "bip:M boop:L dwee:L",
    "maybe": "bip:M warble:M",
    "okay": "bip:M bip:H",
    "hello": "trill:M tweet:H",
    "goodbye": "trill:M dwee:M boop:L",
    "thank_you": "trill:M bip:H bloop:M",
    "sorry": "trill:M dwee:L boop:L",
    "alex": "tweet:M tweet:H trill:H",
    "bonez": "tweet:M boop:L trill:L",
    "mochi": "tweet:M zip:H trill:H",
    "toto": "tweet:M bip:H bip:M",
    "love": "warble:M tweet:H hum:M",
    "happy": "warble:M chirp:H tweet:H",
    "sad": "warble:M dwee:L hum:L",
    "meow": "trill:H dwee:H",
    "purr": "trill:H whirr:L",
    "wow": "tsk:M tweet:H",
    "oops": "tsk:M bloop:M",
    "uh_oh": "tsk:M dwee:M dwee:L",
    "yay": "tsk:M chirp:H zip:H",
    "hmm": "tsk:M hum:L",
    "what": "chirp:M chirp:H",
    "stop": "bip:M tsk:M tsk:M",
    "help": "zip:M chirp:H chirp:H",
    "battery_low": "whirr:M dwee:L bip:L",
    "stuck": "whirr:M tsk:M boop:L",
    "im_here": "boop:M hum:M tweet:M",
    "splendid": "dwee:H trill:H tweet:H",
    "obviously": "dwee:H dwee:M bip:M",
}

_BODY_SHAPES = ("bip", "boop", "chirp", "dwee", "warble", "zip", "tweet", "bloop", "hum")
MAX_WORD_MS = 900


def _parse(sounds: str) -> list[tuple[str, str]]:
    out = []
    for token in sounds.split():
        shape, level = token.split(":")
        if shape not in SHAPES or level not in LEVELS:
            raise ValueError(f"bad syllable {token!r}")
        out.append((shape, level))
    return out


def _duration(syllables) -> int:
    return sum(SHAPES[s][0] for s, _ in syllables)


def _form(field: str, root: str, gloss: str, salt: int) -> str:
    digest = hashlib.sha256(f"{field}/{gloss}/{salt}".encode()).digest()
    if field == "exclaim":
        count = 1
    else:
        count = 1 + digest[0] % 2 + (1 if len(gloss) > 9 and digest[1] % 2 else 0)
    body = []
    for i in range(count):
        shape = _BODY_SHAPES[digest[2 + i] % len(_BODY_SHAPES)]
        level = "LMH"[digest[6 + i] % 3]
        body.append(f"{shape}:{level}")
    if field == "question":
        body[-1] = "chirp:H"
    return " ".join([root] + body)


def _build() -> tuple[dict, ...]:
    rows, seen = [], set()
    for field, root, meaning, glosses in FIELDS:
        for index, gloss in enumerate(glosses):
            sounds = CORE.get(gloss)
            salt = 0
            while sounds is None or sounds in seen or _duration(_parse(sounds)) > MAX_WORD_MS:
                if gloss in CORE and salt == 0 and sounds is not None:
                    raise ValueError(f"core word {gloss} collides or is too long")
                sounds = _form(field, root, gloss, salt)
                salt += 1
            seen.add(sounds)
            syllables = _parse(sounds)
            rows.append({
                "schema_version": SCHEMA_VERSION,
                "id": gloss,
                "english": gloss.replace("_", " "),
                "field": field,
                "field_meaning": meaning,
                "index": index,
                "sounds": sounds,
                "syllables": [{"shape": s, "level": l} for s, l in syllables],
                "neutral_duration_ms": _duration(syllables),
                "hand_authored": gloss in CORE,
            })
    return tuple(rows)


_WORDS = _build()
_BY_ID = {w["id"]: w for w in _WORDS}


def all_words() -> list[dict]:
    return copy.deepcopy(list(_WORDS))


def get_word(word_id: str) -> dict:
    if not isinstance(word_id, str) or word_id not in _BY_ID:
        raise ValueError(f"unknown Binary word {word_id!r}")
    return copy.deepcopy(_BY_ID[word_id])


def has_word(word_id: str) -> bool:
    return isinstance(word_id, str) and word_id in _BY_ID
