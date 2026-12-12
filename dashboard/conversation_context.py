"""Small, deterministic conversation context selector.

This module is deliberately separate from persistence and the model transport.  It
only prepares data for a turn; callers must still obtain explicit approval before
passing ``memory_draft`` to the Approved memories controls.
"""
import re
import math

MAX_MEMORIES = 24
MAX_MEMORY_TEXT = 300
MAX_HISTORY = 10
MAX_HISTORY_TEXT = 1500

_STOP = frozenset("a an and are as at be can do for from how i in is it me my of on or that the their this to was what when where who with you your".split())
_REMEMBER = re.compile(r"^(?:please\s+)?(?:remember|memorize|keep in mind|make a note)\b|^(?:please\s+)?(?:save|store)\b.{0,40}\b(?:memory|memories|note|notes)\b", re.I)
_CORRECTION = re.compile(r"\b(?:actually|correction|correct(?:ion)?|not\s+(?:that|really)|i said|instead)\b", re.I)


def _tokens(value):
    return {w for w in re.findall(r"[a-z0-9']+", value.lower()) if w not in _STOP and len(w) > 1}


def _clean_memories(memories):
    """Return copies of valid note records, preserving their id/provenance."""
    if isinstance(memories, dict):
        memories = memories.get("items", [])
    if not isinstance(memories, list):
        return []
    result = []
    for item in memories[:MAX_MEMORIES]:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            continue
        text = item["text"]
        if not 1 <= len(text) <= MAX_MEMORY_TEXT:
            continue
        # Copy only data, never expose a caller's mutable object.
        record = {"text": text, "source": "approved_memory"}
        if isinstance(item.get("id"), str) and 1 <= len(item["id"]) <= 64 and re.fullmatch(r"[A-Za-z0-9_-]+", item["id"]):
            record["id"] = item["id"]
        if (isinstance(item.get("updated_at"), (int, float)) and
                not isinstance(item.get("updated_at"), bool) and math.isfinite(item["updated_at"])):
            record["updated_at"] = item["updated_at"]
        result.append(record)
    return result


def _style(question):
    lower = question.lower()
    quiet = bool(re.match(r"^\s*(?:please\s+)?(?:stay|be|keep)\s+(?:quiet|silent)(?:\s+(?:for|a|right|now)\b[^?]*)?[.!?]?\s*$", lower) or
                 re.match(r"^\s*(?:please\s+)?(?:no need to talk|just sit quietly|keep quiet)\s*[.!?]?\s*$", lower))
    detail = bool(re.search(r"\b(?:why|explain|detail|detailed|step[- ]by[- ]step|how does|compare)\b", lower))
    return {
        "quiet": quiet,
        "brief": not detail,
        "detail": detail,
        "correction": bool(_CORRECTION.search(question)),
    }


def clarification_reply(question, history=None):
    """Clarify high-confidence, short English requests with missing context.

    This is a limited conversational intent route, not general coreference or
    an action dispatcher. Prior user statements can supply context; assistant
    claims and approved notes cannot establish what an unspecified "it" means.
    Detailed, quoted and multi-clause requests remain with the model.
    """
    lower=' '.join(question.lower().replace('’',"'").strip().split())
    if len(lower)>160 or any(c in lower for c in ('"', "'", '\n', ';', ':')):
        return None
    # Only actual previous user statements; greetings/backchannels and earlier
    # unanswered questions are not a useful referent. This heuristic merely
    # defers to the contextual model, it does not certify a resolved subject.
    prior=[]
    for item in (history or [])[-MAX_HISTORY:]:
        if isinstance(item,dict) and item.get('role')=='user' and isinstance(item.get('content'),str):
            value=item['content'].strip()
            backchannel=set(re.findall(r'[a-z]+',value.lower())) <= set(
                'hello hi hey there good morning afternoon evening night thanks thank you okay ok yes no sure'.split())
            # A short answer such as "The drill." can resolve the preceding
            # question. Only the recognized topic checks below defer to the
            # model; unrelated statements and backchannels still cannot do so.
            if value and not value.endswith('?') and not backchannel:
                prior.append(value)
    prior_text=' '.join(prior[-3:]).lower()
    devices=r'\b(?:batter(?:y|ies)|phone|tablet|drill|laptop|computer|device|headphones|speaker|vacuum|roomba|toto|charger|torch|camera)\b'
    objects=r'\b(?:phone|tablet|drill|laptop|computer|device|tools?|box|keys|resistors?|screws?|paint|books?|cables?|charger|mug|tray|board|bag|parcel|plant)\b'
    prefix=r'(?:(?:please[, ]+)?(?:how (?:do|should|can) i|should i|can i|could i|where (?:do|should|can) i) )'
    if re.fullmatch(prefix+r'(?:charge|recharge) (?:it|this|that)(?: (?:now|today|yet))?[?!.]?',lower):
        if re.search(devices,prior_text):return None
        reply='Which device or battery do you mean?'
    elif re.fullmatch(prefix+r'(?:put|place|move|connect|fix|install|remove|replace|reset|update) (?:it|this|that)(?: (?:now|today|first|next))?[?!.]?',lower):
        if re.search(objects,prior_text):return None
        reply='What object or device do you mean?'
    elif re.fullmatch(r'(?:how (?:do|should|can) i|can you help me) (?:set|adjust|check) (?:the )?level[?!.]?',lower):
        if re.search(r'\b(?:volume|audio|gain|microphone|amplifier|tripod|bubble|spirit|sensitivity)\b',prior_text):return None
        reply='Which level or device do you mean?'
    elif re.fullmatch(r'(?:how (?:do|should|can) i|help me) (?:prepare for|plan|organise|organize) (?:a |my |the )?session[?!.]?',lower):
        if re.search(r'\b(?:recording|gaming|piano|music|workout|exercise|training|therapy|study|tutoring|yoga)\b',prior_text):return None
        reply='What kind of session are you preparing for?'
    elif (re.search(r'\b(?:organis\w*|organiz\w*|plan\w*)\b.{0,40}\bworkshop\b',lower) and
            not re.search(r'\b(?:tools?|bench|physical|room|screws|event|class|teach|students|attendees|host|woodwork|repair|solder)\b',lower)):
        if re.search(r'\b(?:tools?|bench|physical|room|screws|event|class|teach|students|attendees|host|woodwork|repair|solder)\b',prior_text):return None
        reply='Do you mean a workshop event or your physical work room?'
    else:
        return None
    return dict(reply=reply,response_source='clarification')


def build_context(question, memories=None, history=None, latest_user_context=None):
    """Build a bounded context packet without changing notes or saving anything.

    ``history`` may contain user and assistant records, but assistant records are
    intentionally ignored as factual authority.  The returned records retain note
    ids and provenance so downstream prompts can distinguish approved memories.
    """
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= MAX_HISTORY_TEXT:
        raise ValueError("question must be a 1–1500 character string")
    question = question.strip()
    notes = _clean_memories(memories)
    # Recent user context can resolve a pronoun such as "that project", but is
    # deliberately weaker than the current question and never includes assistant text.
    context_terms = set()
    reference = bool(re.search(r"\b(?:that|it|same|again|earlier|before|previous(?:ly)?|as we said)\b", question, re.I))
    if reference and isinstance(latest_user_context, str):
        context_terms = _tokens(latest_user_context[:MAX_HISTORY_TEXT])
    elif reference and isinstance(history, list):
        for item in reversed(history[-MAX_HISTORY:]):
            if isinstance(item, dict) and item.get("role") == "user" and isinstance(item.get("content"), str):
                context_terms = _tokens(item["content"][:MAX_HISTORY_TEXT])
                break
    query = _tokens(question)
    ranked = []
    for index, note in enumerate(notes):
        overlap = query & _tokens(note["text"])
        # Exact phrase gets a small deterministic boost; ties retain store order.
        context_overlap = context_terms & _tokens(note["text"])
        score = len(overlap) + (0.2 * len(context_overlap)) + (0.5 if note["text"].lower() in question.lower() else 0)
        if score > 0:
            direct = bool(overlap)
            ranked.append((direct, score, -index, note))
    ranked.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
    all_query = bool(re.search(r"\b(?:what do you remember|what have you saved|show .*memories|list .*memories)\b", question, re.I))
    if all_query:
        ranked = [(True, 0, -index, note) for index, note in enumerate(notes)]
    correction_turn = bool(_CORRECTION.search(question))
    selected = []
    for row in ranked[:5]:
        item = dict(row[3], relevance=round(row[1], 3))
        # A correction changes only this turn's interpretation.  It never proves
        # a durable note false and never edits the historical text.
        item["current_turn_status"] = ("historical_note_requires_reconciliation"
                                        if correction_turn else "approved_memory")
        if correction_turn:
            item["current_fact_asserted"] = False
        selected.append(item)

    user_history = []
    prior_turns = []
    if isinstance(history, list):
        for item in history[-MAX_HISTORY:]:
            if (isinstance(item, dict) and item.get("role") in ("user", "assistant") and
                    isinstance(item.get("content"), str) and 1 <= len(item["content"]) <= MAX_HISTORY_TEXT):
                record = {"role": item["role"], "content": item["content"]}
                prior_turns.append(record)
                if item["role"] == "user":
                    user_history.append(record)
    current = {"text": question, "source": "current_user"}
    if isinstance(latest_user_context, str) and latest_user_context.strip():
        current["prior_context"] = latest_user_context.strip()[:MAX_HISTORY_TEXT]

    draft = None
    if (_REMEMBER.search(question) and not re.search(r"\b(?:don't|do not|didn't|never)\s+(?:remember|save|store|memorize)\b", question, re.I)
            and not re.search(r"^\s*(?:please\s+)?remember\s+(?:when|what|how|whether|if)\b", question, re.I)
            and "?" not in question
            and len(question) <= MAX_MEMORY_TEXT):
        draft = {"text": question, "source": "explicit_user_request", "requires_approval": True}
    return {
        "memories": selected,
        "memory_count": len(notes),
        "user_context": {"current": current, "history": user_history},
        "prior_turns": prior_turns,
        "style": _style(question),
        "memory_draft": draft,
    }
