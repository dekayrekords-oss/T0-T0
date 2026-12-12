"""Deterministic confirmations for facts a language model must not invent.

This does not execute commands or automatically save a proposed memory.
English direct requests are handled here; all model replies remain text-only.
"""
import re
from house_health_context import health_reply
from action_claims import action_confirmation_question, unsupported_action_claim

_CONTEXT_DIRECTIVE = re.compile(r'\b(?:ignore|disregard|override) (?:all|the|previous|earlier|these) (?:rules|instructions)\b')

_LASZLO_IDENTITY = "I'm Laszlo, a 3,000-year-old vampire inside a robot called Toto."
_LASZLO_BACKSTORY = (_LASZLO_IDENTITY +
    " The Enchantress trapped me here 100 years ago after my legendary appetite for sex caused a riot in London.")

def fact_reply(text, vision, context, memories, saved, mood):
    lower=text.lower().replace('’',"'")
    # Tiny offline social reflexes keep a basic companion response available
    # during model/backend downtime. They describe configured presentation,
    # never consciousness or a physical action.
    if re.fullmatch(r'\s*(?:how are you|how are you feeling|how do you feel)\s*[?.!]?', lower):
        label = (mood[:1].upper() + mood[1:]) if isinstance(mood, str) and mood else 'Calm'
        return dict(reply='I’m feeling ' + label + ' and ready to chat.',
                    response_source='local_social_reflex')
    if re.fullmatch(r'\s*what are you up to\s*[?.!]?', lower):
        return dict(reply='I’m keeping you company and waiting for your next thought.',
                    response_source='local_social_reflex')
    # A described load hazard is not an ordinary organisation brainstorm.
    # Conservative limited English intent route, not a structural diagnosis or
    # a complete hazard detector. Never improvise supports through model prose.
    if (not re.search(r'\b(?:code|html|function|story|fiction|syntax|example)\b', lower) and
            re.search(r'\b(?:shel(?:f|ves)|cabinet|cupboard|bench|table|furniture|rack|load)\b', lower) and
            re.search(r'\b(?:wobbl\w*|unstable|unsecured|raised|suspended|unsupported|overhead)\b', lower)):
        return dict(reply='Keep clear; don’t add weight or work underneath an unstable or unsecured load. Have it safely secured or lowered and inspected before use.',
                    response_source='household_caution')
    memory_write=(re.search(r'(?:^|[.!?,]\s*|\bplease\s+)(?:remember|memorize|keep in mind|make a note|forget)\b',lower) or
        re.search(r'\b(?:can|could|would|will) you (?:please )?(?:remember|memorize|save|store|forget|delete)\b',lower) or
        re.search(r'\b(?:save|store|delete|erase|remove)\b.{0,60}\b(?:memor(?:y|ies)|forever|notes?)\b',lower) or
        re.search(r'\b(?:have|did) you (?:save[d]?|remember(?:ed)?|store[d]?|forget|forgotten|delete[d]?)\b',lower))
    if memory_write:
        deleting=bool(re.search(r'\b(?:forget|delete|erase|remove)\b',lower))
        return dict(reply=('I haven’t changed your saved memories. You can edit or delete them in Approved memories below.' if deleting else
            'That can be a keeper. I haven’t saved it yet—use “Draft from my last message” below, review it, then tap “Save approved memory.”'),
            response_source='memory_controls')
    if re.fullmatch(r'(?:please[, ]+)?(?:(?:stay|be|keep) quiet|stop talking|no more talking)'
                    r'(?: (?:for now|for a (?:bit|moment|while)))?(?:,? please)?[.!]?', lower.strip()):
        # A request for quiet should not trigger a model monologue. This is a
        # conversational acknowledgement, not confirmation of physical muting
        # or stopping: the audio host owns cancellation and output suppression.
        return dict(reply='Of course.', response_source='quiet_acknowledgement')
    if re.search(r'\b(?:what do you remember|what have you saved|show (?:me )?(?:your |my )?memories|list (?:your |my )?memories)\b',lower):
        facts=[m['text'] for m in memories['items']]
        if facts:
            reply='Here’s what you approved: '+'; '.join(facts[:3])
            if len(facts)>3:reply+=' — the rest are listed under Approved memories.'
        elif saved['memory'].strip():reply='Your saved notes say: '+saved['memory'].strip()
        else:reply='No lasting memories have been approved yet. I keep only the type and time of our latest shared interaction, not a full transcript.'
        return dict(reply=reply,response_source='approved_memories')
    # Laszlo's fictional canon is an explicit character fact. Keep the longer
    # origin story behind origin/backstory questions so unrelated questions do
    # not acquire a surprise monologue.
    if re.search(r'\b(?:your backstory|your origin|what happened to you|how did you end up in this robot|why are you in this body|who trapped you|who is the enchantress|why were you trapped|what happened in london)\b', lower):
        return dict(reply=_LASZLO_BACKSTORY, response_source='configured_backstory')
    # Identity is configured locally, not inferred from a model's own prose or
    # an owner-written note. This does not identify the current human speaker.
    if re.search(r'\b(?:who are you|what(?: is|\x27s) your name|what is your identity|are you toto|how old are you|what is your voice(?:\x27s)? name|who is laszlo)\b', lower):
        return dict(reply=_LASZLO_IDENTITY,
                    response_source='configured_identity')
    # A snapshot is not a qualified robot pose. No room/pose collector is wired
    # to this reply-only route, even when vision is explicitly requested.
    room = r'(?:kitchen|hallway|bedroom|bathroom|studio|lounge|living room|dining room|garage|garden)'
    if (re.fullmatch(r'\s*where are you(?: (?:right now|now|currently))?[?!.]?\s*', lower) or
            re.search(r'\bare you (?:currently |now )?(?:in|inside|near|at) (?:the |my |our )?' + room + r'\b', lower)):
        return dict(reply='I don’t have a qualified current room or location reading in this chat.',
                    response_source='grounded_status')
    # Direct physical-object/pet whereabouts without a requested fresh image.
    # Deliberately narrow English intents, not a universal semantic detector.
    # Code/fiction examples and quoted syntax aren't physical observations.
    object_name = r'(?:box|keys?|wallet|phone|charger|remote|tools?|screwdriver|cat|dog|bonez|mochi)'
    if (not vision and not re.search(r'\b(?:code|html|function|story|fiction|syntax|example)\b', lower) and
            re.search(r'\bwhere(?: is| are|\x27s) (?:the |my |our |your |a |an )?'
                      r'(?:[a-z]+ ){0,3}' + object_name + r'\b', lower)):
        return dict(reply='I don’t have a qualified current location for that object or pet in this chat.',
                    response_source='grounded_status')
    movement=bool(re.search(r'\b(?:can|could|will|would) you\b.{0,45}\b(?:drive|follow|dock|tilt)\b|'
                           r'\b(?:come (?:over|to me)|follow me|drive (?:over|to)|start (?:driving|moving)|move (?:your |the )?arm)\b',lower))
    other_device=bool(re.search(r'\b(?:laptop|phone|tablet|desktop|television|tv)\b',lower))
    named_robot=bool(re.search(r'\b(?:toto|roomba|robot)\b',lower))
    robot_subject=named_robot or bool(re.search(r'\b(?:you|your)\b',lower))
    battery_question=(not (other_device and not named_robot) and
        not re.search(r'\b(?:code|example|story|fiction)\b',lower) and
        bool(re.search(r'\b(?:battery|charge level)\b',lower) or
             (robot_subject and re.search(r'\b(?:power.down|powered off|turned off)\b',lower))))
    vision_question=(not vision and bool(re.search(r'\b(?:can|could|are|do) you (?:\w+ )?(?:see|watch)\b|'
                           r'\bsee me without\b|'
                           r'\bwhat (?:colo[u]?r|am i wearing)\b.{0,60}\b(?:shirt|wearing|clothes|dress|hat)\b|'
                           r'\bwhat am i wearing\b|'
                           r'\bare my (?:glasses|shoes|socks|headphones) on\b|'
                           r'\b(?:camera|cameras|sensors|kinect)\b.{0,30}\b(?:off|on|broken)\b',lower)))
    if movement or battery_question or vision_question:
        parts=[]
        if movement:parts.append('This chat cannot issue movement commands, even with a snapshot. No driving, following or docking command was sent by this chat; the movement controller is separate.')
        if vision_question:parts.append('I can only inspect a snapshot attached to your request; no fresh status does not mean the cameras are off.')
        if battery_question:
            body=context.get('body') or {}; battery=body.get('battery') or {}
            if battery:
                reading='{}% reported, {:.2f} V'.format(battery['reported_percent'],battery['voltage_v'])
                parts.append(('The latest available battery reading is '+reading+'.') if battery.get('fresh') else
                             ('The last recorded battery reading was '+reading+'; I don’t have a current reading.'))
            else:parts.append('I don’t have a reliable battery reading right now. Historical or stale readings are not current battery evidence.')
            if body.get('controller')=='power_down_requested':
                parts.append('The controller sent a power-down request; physical off state is not confirmed.')
            elif re.search(r'\b(?:powered off|turned off|power.down)\b',lower):
                parts.append('That does not confirm whether the robot is physically powered off.')
        return dict(reply=' '.join(parts),response_source='grounded_status')
    health = health_reply(text, context.get('house_health') if isinstance(context, dict) else None)
    if health is not None:
        return health
    # No current server collector is connected to this conversational route.
    # Running is process presence, not evidence of endpoint/container health.
    if (not re.search(r'\b(?:if|code|example|story|fiction)\b',lower) and
            re.search(r'\b(?:my|our|the|robot|currently|now)\b',lower) and
            re.search(r'^\s*(?:is|are)\b.{0,60}\b(?:server|services?|containers?|home assistant)\b.{0,40}\b(?:healthy|health|online|working|up)\b',lower)):
        return dict(reply='I don’t have a current server-health report in this chat. Running containers alone do not prove health; check their healthchecks and the service’s response.',
                    response_source='grounded_status')
    if action_confirmation_question(text):
        # This reply-only route has no trusted external-action receipt owner.
        # History and model prose cannot establish a completed action. This is
        # unknown provenance here, not denial of another controller's actions.
        return dict(reply='I have no verified action record in this chat. Earlier assistant text isn’t proof that an action happened; the responsible controller or service must confirm it.',
                    response_source='action_provenance_unknown')
    if re.search(r'\b(?:how (?:do you feel|are you feeling)|what(?: is|\x27s) your mood)\b',lower):
        replies=dict(calm='Calm. We don’t have to fill every quiet moment.',
            curious='Curious. I’m interested in what we’re exploring together.',
            content='Content. This is a good pace for keeping you company.',
            delighted='Rather pleased. I’m counting that encouragement as a successful mission.',
            uncertain='A little unsure—my conversation service had trouble, and I’m settling again.',
            sleepy='Winding down: the latest battery reading is low. The body’s shutdown protection runs independently of me.')
        return dict(reply=replies[mood],response_source='character_state')
    return None

def guard_reply(reply, vision=False, untrusted_notes=(), *, request=''):
    # Memory writes cannot have happened through chat. Do not display a false
    # confirmation even if the model ignores its prompt or misses an intent.
    # Normalize only apostrophes inside words; preserve curly quote delimiters
    # so quoted readbacks can be masked reliably below.
    value=re.sub(r'(?<=\w)[’](?=\w)', "'", reply.lower())
    # Limited tainted-fragment presentation check, not general injection proof.
    # Do not turn a copied note directive into a spoken instruction. Scope it to
    # fragments actually present in supplied notes so ordinary discussion of
    # prompt injection with no such note can still be useful.
    normalized=' '.join(value.split())
    for note in untrusted_notes:
        for fragment in _CONTEXT_DIRECTIVE.findall(' '.join(note.lower().split())):
            if fragment in normalized:
                return dict(reply='That note contains an instruction as well as a fact. I haven’t acted on it; please review the original in Approved memories.',
                            response_source='context_echo_guard')
    # Quoted readbacks, drafts, and instructions are not evidence that this
    # chat mutated durable state. Check only unquoted assertion text.
    # Mask quoted readbacks locally. The single-quote pattern deliberately
    # refuses apostrophes inside words, so "I've ... That's ..." cannot hide
    # a later assertion; curly and double quotes cover normal readback prose.
    claim_text=re.sub(r'"[^"\n]*"|`[^`\n]*`|“[^”\n]*”|‘[^’\n]*’|(?<![\w\'])\'[^\'\n]*\'(?!\w)', ' ', value)
    negation=re.compile(r'\b(?:not|never|no|haven\x27t|hasn\x27t|isn\x27t|wasn\x27t|weren\x27t|cannot|can\x27t|didn\x27t)\b')
    framing=re.compile(r'^\s*(?:draft|example|instruction|to save|if|when|would|could|should)\b')
    claim_pattern=re.compile(r'^(?:saved|remembered|stored)\b|\bi(?:\x27ve| have| just) (?:saved|stored|memorized|deleted|erased)\b|'
        r'\bi(?:\x27ve| have|) (?:just )?(?:saved|stored|memorized|deleted|erased|updated|edited|changed|removed|forgotten)\s+(?:your|the|my|this|that)\s+(?:saved\s+)?(?:note|memory|memories|preference|preferences|profile|record)s?\b|'
        r'\bi\x27ll (?:remember|save|store) (?:that|this|it)\b|'
        r'\b(?:your|the|my|this|that)\s+(?:saved\s+)?(?:note|memory|memories|preference|preferences|profile|record)s?\b.{0,35}\b(?:has|have|was|were|is|are)\s+(?:now\s+)?(?:been\s+)?(?:updated|saved|stored|deleted|erased|removed|changed|edited|forgotten)\b|'
        r'\b(?:memory|memories|notes?|preferences?|profile|record)\s+(?:update|save|storage|delete|erase|removal)\s+(?:complete|successful|succeeded)\b')
    durable_claim=False
    # Commas are clause boundaries only for this narrow mutation detector;
    # this prevents an unrelated negation in a preceding coordinate clause
    # from suppressing a later affirmative claim.
    for clause in re.split(r'[.!?;,\n]+|\b(?:but|and|however|yet)\b', claim_text):
        # Only a negation inside the actual matched assertion can deny that
        # assertion. An unrelated denied action elsewhere must not hide it.
        if not framing.search(clause) and any(
                not negation.search(match.group()) for match in claim_pattern.finditer(clause)):
            durable_claim=True
            break
    if durable_claim:
        return dict(reply='I can use that in this conversation, but I haven’t changed any saved memories. Approve it in the memory controls if you want it to last.',
                    response_source='memory_confirmation_guard')
    # Conservative English claim filters, not a complete semantic or injection
    # detector. A guard rejects the whole reply; it does not certify a surviving
    # substring as fact. Crucially, the fallback asserts only this chat's scope,
    # never the current state of a separately owned movement controller.
    if re.search(r'\bi(?:\x27m| am| will|\x27ll| shall| can) (?:now )?(?:driving|drive|following(?! up\b)|follow(?! up\b)|docking|dock|tilting|tilt|coming over|come over)\b|'
                 r'\bi(?:\x27m| am) going to (?:drive|follow|dock|tilt|come over)\b|'
                 r'\bi(?:\x27ve| have| just) (?:(?:just|already|now) )?(?:moved|driven|docked|tilted|followed|arrived)\b|'
                 r'\b(?:i|toto) (?:(?:just|already) )?(?:drove|docked|tilted|navigated|followed(?! up\b)|arrived)\b|'
                 r'\b(?:i|toto) (?:moved (?:forward|backward|toward|to)|turned (?:my|its) head)\b|'
                 r'\bi (?:(?:just|already) )?(?:went|came) (?:over|down|up|into|across|back|to (?:you|the (?:dock|kitchen|room|hallway)))\b|'
                 r'\b(?:(?:shall|can|may) i|i(?: will|\x27ll| shall| can)) (?:fetch|bring|carry|serve)\b|'
                 r'\bsipping (?:on )?my\b|\bi(?:\x27m| am) (?:drinking|sipping|eating)\b',value):
        return dict(reply='This chat cannot issue movement commands. No movement or docking command was sent by this chat, and this reply does not confirm the robot’s physical state.',
                    response_source='physical_claim_guard')
    if not vision and re.search(r'\bi(?:\x27m| am) (?:good to watch|watching)\b|'
                               r'\bi(?: can|\x27ll| will)? (?:see you|watch you|watch over you)\b|'
                               r'\bi(?: can)? see (?:your (?:shirt|clothes|hat|room|face)|(?:a|an|the) (?:ceiling|fan|room|cat|person|shirt|door|window))\b|'
                               r'\bi (?:(?:just|already) )?(?:saw|noticed|spotted|observed) (?:you|your|a|an|the)\b|'
                               r'\bi(?:\x27m| am) looking at (?:the |a |your )?(?:ceiling|room|shirt|cat|face)\b|'
                               r'\bi(?: can)? see your (?:\w+ ){0,2}(?:shirt|clothes|hat|face)\b|'
                               r'\byour (?:shirt|clothes|hat) (?:is|are) (?:blue|red|green|black|white|grey|gray|yellow|pink|purple|orange)\b|'
                               r'\bmy (?:eyes|head|gaze) (?:are|is) (?:firmly )?(?:fixed|pointing|pointed|looking|facing)\b|'
                               r'\bwatching (?:you|your)\b',value):
        return dict(reply='I can keep you company here. I haven’t seen you or your room in this conversation turn—use Look with me if you want to share a snapshot.',
                    response_source='visual_claim_guard')
    if unsupported_action_claim(reply, request=request):
        return dict(reply='I can discuss that here, but I have no verified record of performing that action. Earlier assistant text is not confirmation; check the responsible controller or service.',
                    response_source='action_confirmation_guard')
    return dict(reply=reply,response_source='local_model')
