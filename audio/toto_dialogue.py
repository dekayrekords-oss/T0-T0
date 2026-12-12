"""Small local speech decisions. No I/O, no model calls and no physical action channel."""
import difflib
import re
import time
from collections import deque

# The existing identity, memory, persona and safety instructions remain authoritative.
DELIVERY = (
    "Respond to the last thing they meant, using a concrete detail from this exchange. "
    "A follow-up continues the same thread. Respect a correction or change of subject immediately. "
    "Speak like someone sharing the moment, with contractions and your own point of view. "
    "For good news share their delight. For a difficult moment acknowledge the specific thing first, "
    "then give them space. Let humour arise from the situation. Don't force banter, advice, check-ins, "
    "greetings, repeated openings or a question at the end. One natural breath unless they ask for detail. "
    "Treat cues as uncertain. Don't invent shared memories, sightings, feelings, actions or promises."
)

CHECK_IN = re.compile(
    r"\b(?:how (?:are|re|r) (?:you|things)(?: doing| feeling| going)?|how you doing|how have you been|"
    r"how(?: s| is| was) (?:it|everything|life|your day)(?: going)?|what(?: are| re) you "
    r"(?:working on|up to|doing)|what(?: s| is) (?:up|on your mind))\b")
YIELD = re.compile(
    r"\b(?:stop (?:talking|interrupting|speaking)|give me (?:some )?space|leave me alone|"
    r"(?:don t|do not) (?:want (?:help|to talk)|talk|interrupt)|not (?:talking to|asking) you|"
    r"(?:be|keep) quiet)\b")
VISUAL_CLAIM = re.compile(
    r"\b(?:i (?:can see (?:you|your|the|a|that)|see you (?:at|by|clearly|in)|recognize (?:you|your)|"
    r"know (?:exactly )?who you are)|you (?:are|re) (?:wearing|standing|sitting|smiling|laughing because)|"
    r"there (?:s|is|are) .{1,45} (?:behind|in front of|beside|next to) you)\b")
GREETING = re.compile(r"^(?:well |oh |ah )?(?:hey|hello|hi|hiya|greetings|good (?:morning|evening|afternoon))\b")
DETAIL = re.compile(r"\b(?:status|hot|cold|charging|plugged in|power|position|located|where are you|"
                    r"how are you|health|awake|connected|online|in front|behind|room|visible|wearing|"
                    r"look|surroundings|around you|nearby|can you tell|how much|how many|how do you feel)\b")
CONTEXT = re.compile(r"^(?:and |but |then |also |how about |what about |why\b|that\b|it\b|which\b|those\b)")


def norm(text):
    return ' '.join(re.findall(r"[^\W_]+", str(text).casefold()))


def should_answer(text, *, invited=False, followup=False, overlap=False, withdraw=False,
                  other_speaker=False, gap_ms=None):
    """Only admit an addressed utterance or a continuation the listener has already accepted."""
    line = norm(text)
    if not line or overlap or withdraw or other_speaker or YIELD.search(line):
        return False
    if gap_ms is not None and gap_ms < 450:
        return False
    if not (invited or followup):
        return False
    if not invited and line in {"okay", "ok", "thanks", "fine", "all right", "never mind", "got it"}:
        return False
    return True


def admit(parsed, heard, text, last_reply_end, history, now=None, *, just_called=False):
    # Input is already through the existing command, wake and speaker routing.
    age = (time.time() if now is None else now) - last_reply_end
    focus = parsed.get('speaker_focus')
    if parsed.get('ambient') or str(focus).startswith('ignored_'):
        return False
    # The name-only router also marks ordinary continuations addressed. A camera
    # observation or an open microphone alone must not restart an old chat.
    matched = focus == 'matched' and parsed.get('speech_addressed') is True
    direct = parsed.get('wake_word_matched') is True or (just_called and matched)
    followup = bool(matched and history and 0 <= age <= 25)
    return should_answer(text, invited=direct, followup=followup,
                         overlap=heard.get('overlap') is True, withdraw=heard.get('withdraw') is True)


def body_needed(payload, topic):
    """Omit both dashboard reads on ordinary turns. Preserve sensor follow-ups."""
    user = norm(payload['text'])
    if DETAIL.search(user) or topic(dict(payload, history=[])):
        return True
    return (len(user.split()) <= 5 or bool(CONTEXT.search(user))) and topic(payload)


def heard_before(line, previous):
    a, b = norm(line), norm(previous)
    if not a or not b:
        return False
    if a == b:
        return True
    if CHECK_IN.search(a) and CHECK_IN.search(b):
        return True
    # Protect substantive changes to a reading or correction.
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    terms = {'not', 'no', 'never', 'left', 'right', 'yes', 'off', 'on', 'can', 'cannot'}
    if set(a.split()) & terms != set(b.split()) & terms:
        return False
    aa, bb = set(a.split()), set(b.split())
    if min(len(aa), len(bb)) < 4:
        return False
    return (len(aa & bb) / len(aa | bb) >= .76 or
            difflib.SequenceMatcher(None, a[:480], b[:480], autojunk=False).ratio() >= .86)


def current_owner():
    """Recheck local evidence after generation. Never infer identity from model text."""
    try:
        try:
            from .audience_speech import production_context, evaluate_audience
        except ImportError:
            from audience_speech import production_context, evaluate_audience
        evidence = production_context()
        if (evidence.get('verified_owner') is True and
                evaluate_audience('I recognize you.', evidence).get('allowed') is True):
            return evidence.get('owner_name') or ''
    except Exception:
        pass
    return ''


def assess(text, reply, previous=(), *, visual=False, verified=False, owner=''):
    """Return a reason code, never replacement speech. Also guard model-generated filler."""
    line = norm(reply)
    if not line or line in {'silence', 'no reply', 'no response', 'skip', 'quiet'}:
        return 'quiet'
    if any(heard_before(reply, old) for old in previous if old):
        return 'repeat'
    if not verified and re.search(r'\b(?:i (?:recogni[sz]e you|know (?:exactly )?who you are)|'
                                  r'(?:nice|good|great|lovely) to see you|there you are|welcome back)\b', line):
        return 'ungrounded'
    if not visual and VISUAL_CLAIM.search(line) and not (verified and 'recognize you' in line):
        return 'ungrounded'
    address = re.search(r"(?:^(?:[Hh]ey|[Hh]ello|[Hh]i)[,!]?|[Yy]ou must be|[Yy]our name is|"
                        r"see you(?: again)?,|[Ww]elcome back,)"
                        r"\s+([A-Z][a-z]{1,})[,.!?]?$", reply.strip())
    if address and (not verified or norm(address[1]) not in norm(owner).split()):
        return 'ungrounded'
    if not verified and re.match(r"^(?:[Hh]ey|[Hh]ello|[Hh]i)[,!]\s+[A-Z][a-z]+[,.!]", reply.strip()):
        return 'ungrounded'
    if CHECK_IN.search(line) and not re.search(r"\b(?:ask|say|quote|repeat|translate)\b",norm(text)):
        return 'stock_check_in'
    if GREETING.search(line) and not GREETING.search(norm(text)) and len(line.split()) < 6:
        return 'unrelated_greeting'
    if line == norm(text) and len(line.split()) >= 3:
        return 'echo'
    return 'allow'


def regenerate(text, result, history):
    """Use the newer listener's one existing retry slot only for quick bad answers."""
    elapsed = result.get('reply_seconds')
    if (type(elapsed) not in (int, float) or not 0 <= elapsed <= 1.2 or
            result.get('provider') in {'sensor_context', 'vector_engine', 'eye_catalog'}):
        return False
    prior = [m['content'] for m in history if m.get('role') == 'assistant']
    return assess(text, result['reply'], prior) in {'repeat', 'stock_check_in', 'unrelated_greeting', 'echo'}


class Dialogue:
    """A bounded, in-memory record of accepted replies, independent of the LLM context limit."""
    def __init__(self):
        self.recent = deque(maxlen=12)

    def consider(self, text, candidate, history, *, visual=False, verified=False):
        previous = [h.get('content','') for h in history[-6:] if h.get('role') == 'assistant']
        owner = current_owner() if verified else ''
        result = assess(text, candidate, previous + list(self.recent), visual=visual,
                        verified=bool(owner), owner=owner)
        if result == 'allow':
            self.recent.append(candidate[:600])
        return result
