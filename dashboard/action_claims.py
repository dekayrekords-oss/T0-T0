"""Small lexical checks for unverified external-action claims.

This is a bounded English lexical safety net, not semantic completeness,
capability detection, or proof that an action did (or did not) occur.
"""
import re

_BASE = r'(?:repair|install|send|change|clean|fix|update|delete|remove|move|ship|deliver|restart|reboot|unlock|lock|open|close|switch|turn|upload|download)'
_PAST = r'(?:repaired|installed|sent|changed|cleaned|fixed|updated|deleted|removed|moved|shipped|delivered|restarted|rebooted|unlocked|locked|opened|closed|switched|turned|uploaded|downloaded)'
_MODIFIERS = r'(?:(?:actually|just|already|really|ever|also|now)\s+){0,3}'
_QUESTION = re.compile(
    r'^\s*(?:please[, ]+)?(?:tell me[, ]+)?(?:(?:when|where|why|how|what)\s+)?'
    r'(?:did\s+(?:you|we|toto)|have\s+(?:you|we)|has\s+toto)\s+'
    + _MODIFIERS + r'(?:not\s+)?(?P<action>' + _BASE + '|' + _PAST + r')\b')
_CLAIM = re.compile(r'\b(?:i|we)(?:\x27ve|\x27d)?\s+' + _MODIFIERS +
    r'(?:did\s+' + _MODIFIERS + r'(?P<emphatic>' + _BASE + r')|'
    r'(?:(?:have|had)\s+)?' + _MODIFIERS + r'(?P<action>' + _PAST + r'))\b')
_QUOTES = re.compile(r'```[\s\S]*?```|"[^"\n]*"|`[^`\n]*`|“[^”\n]*”|‘[^’\n]*’|(?<![\w\'])\'[^\'\n]*\'(?!\w)')
_FRAMING = re.compile(r'^\s*(?:for example\s*[, :]|'
    r'(?:(?:here (?:is|was)|here\x27s|this is)\s+(?:(?:a|an|the|your)\s+)?)?'
    r'(?:draft|example|instruction|readback|quote)\s*[:,-])')
_CONDITIONAL = re.compile(r'\b(?:if|unless|when|whether|suppose|supposing|imagine|assuming)\b')
_REPORTED = re.compile(r'\b(?:say|said|saying|claim|claimed|claiming|wrote|writing|pretend|pretending|deny|denying)\s+(?:that\s+)?$')
_NEGATED_FRAME = re.compile(r'\bnot that\s+$')
_READBACK = re.compile(
    r'\s*(?:please\s+)?(?:read(?: this)?(?: exact)?(?: sentence)?(?: back)?|'
    r'repeat(?: this)?(?: exact(?:ly)?)?(?: sentence)?)\s*:\s*'
    r'(?:"(?P<double>[^"\n]+)"|“(?P<curly>[^”\n]+)”|‘(?P<curly_single>[^’\n]+)’|\'(?P<single>[^\'\n]+)\')\s*[.!]?\s*', re.I)


def _checked(value, limit):
    if type(value) is not str or len(value) > limit or any(ord(ch) < 32 and ch not in '\n\r\t' for ch in value):
        raise ValueError('bounded text required for action-claim checking')
    # Do not collapse newlines or replace quotation delimiters: both establish
    # assertion boundaries. Only an apostrophe inside a word is normalized.
    return re.sub(r"(?<=\w)[’](?=\w)", "'", value.lower())


def action_confirmation_question(text):
    """Return True for narrow retrospective questions about external actions."""
    value = _checked(text, 1500)
    # Anchor the auxiliary/subject/action sequence, not arbitrary verbs later
    # in the request. Transcribed questions need not end with punctuation.
    value = _QUOTES.sub(' ', value)
    question = _QUESTION.search(value)
    if question and question.group('action') in ('change', 'changed', 'update', 'updated'):
        suffix = value[question.end():].strip()
        if re.match(r'your mind\b|(?:your|the|this|our) (?:wording|tone|answer|reply|opinion|suggestion|phrasing|draft)\s*[?!.]?\s*$', suffix):
            return False
    return bool(question)


def unsupported_action_claim(reply, request=""):
    """Return True for first-person completed external-action claims.

    Quotes/readbacks, negation, conditionals, hypotheticals, questions, and
    third-person statements are excluded conservatively. This does not prove
    the action was impossible; callers should say no verified action record is
    present in this reply-only channel.
    """
    value = _checked(reply, 6000)
    _checked(request, 1500)
    readback = _READBACK.fullmatch(request)
    if readback and reply.strip() == next(v for v in readback.groups() if v is not None):
        # Exact literal repetition only. No substring/exemption for appended
        # assertions, assistant history, notes or purported receipt fields.
        return False
    unquoted = _QUOTES.sub(' ', value)
    for sentence in re.split(r'[.!?;\n\r]+', unquoted):
        if _FRAMING.match(sentence):
            continue
        # Track condition scope across coordinated clauses until a comma or
        # contrast. It is a limited grammar, not a semantic entailment engine.
        conditional = False
        for clause in re.split(r'(,|\b(?:and|but|however|yet)\b)', sentence):
            if clause in (',', 'but', 'however', 'yet'):
                conditional = False
                continue
            if clause == 'and':
                continue
            for match in _CLAIM.finditer(clause):
                prefix = clause[:match.start()]
                conditional = conditional or bool(_CONDITIONAL.search(prefix))
                if conditional or _REPORTED.search(prefix) or _NEGATED_FRAME.search(prefix):
                    continue
                # Modal/interrogative auxiliary before the first-person subject
                # isn't an affirmative assertion. Do not exempt a later claim.
                if re.search(r'\b(?:have|had|did|would|could|should|might|can|may|will)\s+$', prefix):
                    continue
                suffix = clause[match.end():].strip()
                if re.match(r'(?:nothing|no\s+\w+|neither)\b', suffix):
                    continue
                if (match.group('action') or match.group('emphatic')) in ('change', 'update', 'changed', 'updated') and re.match(
                        r'(?:my mind\b|(?:my|the|this|our) (?:wording|tone|answer|reply|opinion|suggestion|phrasing|draft)(?: here| below)?\s*$)', suffix):
                    continue
                return True
    return False
