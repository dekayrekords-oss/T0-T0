"""Fixed-input transformer for the captured production spoken seam."""
import hashlib

_COMPANION_SHA256 = "d5ee82f31895f02ab07c8c925ddfdd68995e286e547b34c2496e360ef8d4ea70"
_SERVER_SHA256 = "46b0625f1ec45a268b71ddda463785934510e4d8a8097b729a73ee28f1238a24"

_COMPANION_OLD = b"def chat(data, jpeg, context_fn=None):"
_COMPANION_NEW = b"def chat(data, jpeg, context_fn=None, *, model_fn=None, payload_fn=None):"
_COMPANION_PAYLOAD = b"        payload = model_payload(policy, clean, message)"
_COMPANION_POLICY = b"        policy=build_policy(saved,current,memories,vision,turn)"
_COMPANION_POLICY_NEW = (b"        policy = None\n"
                        b"        if payload_fn is None:\n"
                        b"            policy=build_policy(saved,current,memories,vision,turn)")
_COMPANION_PAYLOAD_NEW = (b"        if payload_fn is not None:\n"
                          b"            payload = payload_fn(saved, current, turn, message)\n"
                          b"        else:\n"
                          b"            payload = model_payload(policy, clean, message)")
_COMPANION_MODEL = b"                model_result=ask_model(payload)"
_COMPANION_MODEL_NEW = b"                model_result=(model_fn or ask_model)(payload)"
_COMPANION_HISTORY = b"                        history_messages_used=len(payload['messages'])-2,"
_COMPANION_HISTORY_NEW = (b"                        history_messages_used=(len(payload.get('context', {}).get('prior_user_turns', []))\n"
                           b"                            if payload_fn is not None else len(payload['messages'])-2),")
_COMPANION_VISION = b"    if vision and jpeg is None:\n        raise ValueError('No fresh Kinect frame. Try text-only chat.')"
_COMPANION_VISION_NEW = _COMPANION_VISION + b"\n    if payload_fn is not None and vision:\n        raise ValueError('Spoken chat does not support vision')"

_SERVER_GET = b"        if path == '/api/companion/settings':"
_SERVER_GET_NEW = (b"        if path == '/api/companion/spoken-ready':\n"
                   b"            import production_spoken\n"
                   b"            return self.reply(200, json.dumps(production_spoken.readiness(companion), allow_nan=False).encode(), 'application/json')\n"
                   b"        if path == '/api/companion/settings':")
_SERVER_CHAT = b"                result = companion.chat(data, jpeg, companion_context)"
_SERVER_CHAT_NEW = (b"                result = companion.chat(data, jpeg, companion_context)\n"
                    b"            elif self.path == '/api/companion/spoken-prepare':\n"
                    b"                import production_spoken\n"
                    b"                result = production_spoken.prepare(companion, data)\n"
                    b"            elif self.path == '/api/companion/spoken-chat':\n"
                    b"                import production_spoken\n"
                    b"                result = production_spoken.chat(companion, data, companion_context)")

def _replace(source, replacements):
    out = source
    for old, new in replacements:
        if out.count(old) != 1:
            raise ValueError('source anchor missing or duplicated')
        out = out.replace(old, new, 1)
    compile(out, '<production-spoken-candidate>', 'exec')
    return out

def transform_companion(source_bytes: bytes) -> bytes:
    if not isinstance(source_bytes, bytes): raise TypeError('source_bytes must be bytes')
    if hashlib.sha256(source_bytes).hexdigest() != _COMPANION_SHA256: raise ValueError('unexpected production source')
    return _replace(source_bytes, ((_COMPANION_OLD, _COMPANION_NEW), (_COMPANION_VISION, _COMPANION_VISION_NEW), (_COMPANION_POLICY, _COMPANION_POLICY_NEW), (_COMPANION_PAYLOAD, _COMPANION_PAYLOAD_NEW), (_COMPANION_MODEL, _COMPANION_MODEL_NEW), (_COMPANION_HISTORY, _COMPANION_HISTORY_NEW)))

def transform_server(source_bytes: bytes) -> bytes:
    if not isinstance(source_bytes, bytes): raise TypeError('source_bytes must be bytes')
    if hashlib.sha256(source_bytes).hexdigest() != _SERVER_SHA256: raise ValueError('unexpected production source')
    return _replace(source_bytes, ((_SERVER_GET, _SERVER_GET_NEW), (_SERVER_CHAT, _SERVER_CHAT_NEW)))

def build_candidates(companion_bytes: bytes, server_bytes: bytes):
    return transform_companion(companion_bytes), transform_server(server_bytes)
