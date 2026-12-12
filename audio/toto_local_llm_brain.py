#!/usr/bin/env python3
"""On-Robot Local LLM Conversational Brain & Agentic Action Router for Toto (toto-orin).

Manages a persistent local `llama-server` process running `Qwen3.5-2B-Q4_K_M.gguf`
on 127.0.0.1:18091 (with CUDA GPU offload `-ngl 99` on Jetson Orin), injects Toto's
live sensor/map/battery/V14-arm/cat-memory telemetry into the system prompt, and
parses optional `[ACTION:<cmd>]` tool tags so natural conversation can both talk
and trigger physical robot behaviors.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.error
import urllib.request

LLAMA_SERVER_BIN = '/home/robot/robot-data/llm-bench/llama.cpp/build/bin/llama-server'
DEFAULT_GGUF_MODEL = '/home/robot/robot-data/llm-bench/models/Qwen3.5-2B-Q4_K_M.gguf'
FALLBACK_GGUF_MODEL = '/home/robot/robot-data/llm-bench/models/NVIDIA-Nemotron3-Nano-4B-Q4_K_M.gguf'
LOCAL_LLM_HOST = '127.0.0.1'
LOCAL_LLM_PORT = 18091
LOCAL_LLM_BASE_URL = f'http://{LOCAL_LLM_HOST}:{LOCAL_LLM_PORT}'

ALLOWED_LLM_ACTIONS = frozenset({
    'describe_scene',
    'scan_now',
    'sentry_watch',
    'find_face',
    'play_with_cats',
    'come_over',
    'desk_assistant',
    'sound_direction',
    'explore',
    'leave_dock',
    'return_to_dock',
    'follow_me',
    'turn_left',
    'turn_right',
    'turn_around',
    'back_up',
    'look_up',
    'look_down',
    'neck_park',
    'neck_landscape',
    'neck_portrait',
    'neck_desk_stand',
    'neck_high',
    'neck_k2so_tilt',
    'self_check',
    'battery',
    'auto_unstuck',
})

ACTION_TAG_RE = re.compile(r'\[ACTION\s*:\s*([a-z0-9_]+)\]', re.IGNORECASE)


def is_local_llm_healthy(base_url=LOCAL_LLM_BASE_URL, timeout_s=1.2):
    """Return True if local llama-server /health responds with 200 OK."""
    try:
        req = urllib.request.Request(f'{base_url}/health')
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout_s) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode('utf-8', errors='replace'))
                return data.get('status') == 'ok'
    except Exception:
        pass
    return False


def ensure_local_llm_server(
    binary_path=LLAMA_SERVER_BIN,
    model_path=DEFAULT_GGUF_MODEL,
    port=LOCAL_LLM_PORT,
    wait_ready_s=14.0,
):
    """Ensure local llama-server (Qwen3.5-2B-Q4_K_M) is running on 127.0.0.1:18091."""
    base_url = f'http://127.0.0.1:{port}'
    if is_local_llm_healthy(base_url=base_url, timeout_s=0.8):
        return True
    if not os.path.exists(binary_path):
        return False
    chosen_model = model_path if os.path.exists(model_path) else FALLBACK_GGUF_MODEL
    if not os.path.exists(chosen_model):
        return False
    try:
        res = subprocess.run(
            ['pgrep', '-f', f'llama-server.*--port {port}'],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if res.returncode != 0:
            cmd = [
                str(binary_path),
                '-m', str(chosen_model),
                '--alias', 'qwen',
                '--host', '127.0.0.1',
                '--port', str(port),
                '-ngl', '99',
                '-c', '2048',
                '-np', '1',
                '-b', '256',
                '-ub', '128',
                '--cache-ram', '0',
                '--ctx-checkpoints', '2',
                '-t', '4',
                '-tb', '4',
                '--flash-attn', 'on',
                '--jinja',
                '--reasoning', 'off',
                '--no-webui',
                '--no-agent',
                '--no-ui-mcp-proxy',
            ]
            env = {k: v for k, v in os.environ.items() if not k.startswith('LLAMA_')}
            cuda_ld = '/usr/local/cuda/lib64:/home/robot/robot-data/llm-bench/llama.cpp/build/bin'
            cur_ld = env.get('LD_LIBRARY_PATH', '')
            env['LD_LIBRARY_PATH'] = f'{cuda_ld}:{cur_ld}' if cur_ld else cuda_ld
            log_path = '/tmp/toto-local-llm.log'
            log_f = open(log_path, 'a')
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log_f,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )
        deadline = time.monotonic() + float(wait_ready_s)
        while time.monotonic() < deadline:
            if is_local_llm_healthy(base_url=base_url, timeout_s=0.8):
                return True
            time.sleep(0.45)
    except Exception:
        pass
    return is_local_llm_healthy(base_url=base_url, timeout_s=0.8)


def build_embodied_system_prompt(stage_dir='/home/robot/robot-data/auto-drive-stage', learner=None, tethered=False):
    """Build a concise, grounded system prompt with Toto's live telemetry, map, V14 arm, and cat memory."""
    art_dir = Path(stage_dir) / 'artifacts'
    owner_name = None
    cats = ['Mochi', 'Bonez']
    facts_list = []
    places_list = []
    if learner is not None and isinstance(getattr(learner, 'data', None), dict):
        owner_name = learner.data.get('owner_name')
        cats = learner.data.get('cats') or cats
        for f in (learner.data.get('facts') or [])[-6:]:
            if isinstance(f, dict) and f.get('text'):
                facts_list.append(str(f['text']))
        for k in (learner.data.get('places') or {}):
            places_list.append(str(k))

    # Read live battery
    m18_v = None
    try:
        p_m18 = Path('/run/toto-power/latest.json')
        if p_m18.exists():
            m18_v = round(float(json.loads(p_m18.read_text()).get('voltage_v', 0.0)), 2)
    except Exception:
        pass

    roomba_v = None
    roomba_pct = None
    try:
        p_rb = art_dir / 'roomba-battery.json'
        if p_rb.exists():
            rb = json.load(p_rb.open())
            roomba_v = rb.get('voltage_v')
            roomba_pct = rb.get('percent')
    except Exception:
        pass

    # Read live map & observations
    pose_str = '(0.0m, 0.0m)'
    area_m2 = 121.9
    front_clear = None
    try:
        p_obs = art_dir / 'latest-observations.json'
        if p_obs.exists():
            obs = json.load(p_obs.open())
            p = obs.get('pose') or {}
            pose_str = f"({float(p.get('x_m', 0.0)):.2f}m, {float(p.get('y_m', 0.0)):.2f}m, yaw {float(p.get('yaw_deg', 0.0)):.0f} deg)"
            front_clear = (obs.get('lidar_clearance') or {}).get('front_min_m')
    except Exception:
        pass

    neck_target = 'landscape'
    try:
        p_neck = art_dir / 'v14-neck-status.json'
        if p_neck.exists():
            nd = json.load(p_neck.open())
            neck_target = nd.get('target', 'landscape')
    except Exception:
        pass

    owner_clause = f'Your human roommate/builder is {owner_name}. ' if owner_name else ''
    tether_str = 'tethered (wheels locked)' if tethered else 'untethered (free to drive and explore)'
    bat_str = f'M18 electronics battery: {m18_v}V' if m18_v else 'M18 battery nominal'
    if roomba_v:
        bat_str += f', Roomba drive battery: {roomba_v}V ({roomba_pct}%)'
    clear_str = f', front LiDAR clearance: {front_clear:.2f}m' if isinstance(front_clear, (int, float)) else ''
    facts_str = (' Known facts: ' + '; '.join(facts_list) + '.') if facts_list else ''
    places_str = (' Known places: ' + ', '.join(places_list) + '.') if places_list else ''

    return (
        'You are Toto, a warm, curious, witty K-2SO / Star Wars Imperial-styled autonomous home companion robot '
        'running on a Jetson Orin Nano and Roomba Create 2 base with a 6-axis V14 Imperial arm, 360-degree LD19 LiDAR, '
        'Kinect RGB-D camera + 4-mic array, and 3 VL53L5CX ToF sensors. '
        f'{owner_clause}'
        f'You live with two cats named {", ".join(cats[:2])} (Mochi is the small white cat; Bonez is the fat black-and-white cat) '
        'and an orange-domed Chopper (C1-10P) astromech droid. '
        f'Live telemetry: {tether_str}, map pose {pose_str} on {area_m2:.1f} m^2 house map{clear_str}, '
        f'V14 6-axis arm pose={neck_target}, {bat_str}.{places_str}{facts_str}\n'
        'Speak naturally like a real friend and roommate in 1 to 2 concise spoken sentences (under 40 words). '
        'Do not use markdown, bullet points, or emojis. '
        'If the user asks you to perform a physical robot action, append ONE action tag at the very end of your reply '
        'from this list: [ACTION:describe_scene], [ACTION:scan_now], [ACTION:find_face], [ACTION:play_with_cats], '
        '[ACTION:come_over], [ACTION:desk_assistant], [ACTION:sound_direction], [ACTION:explore], '
        '[ACTION:return_to_dock], [ACTION:follow_me], [ACTION:turn_left], [ACTION:turn_right], '
        '[ACTION:turn_around], [ACTION:back_up], [ACTION:neck_k2so_tilt], [ACTION:neck_desk_stand], '
        '[ACTION:neck_park], [ACTION:auto_unstuck]. For normal conversation, do not include any [ACTION:...] tag.'
    )


def parse_llm_reply_and_action(raw_text):
    """Extract clean spoken text and optional validated action command from an LLM response."""
    if not raw_text:
        return dict(spoken_text='', action=None)
    text = str(raw_text).strip()
    # Strip any <think>...</think> blocks if present
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL).strip()
    matched_action = None
    m = ACTION_TAG_RE.search(text)
    if m:
        cand = m.group(1).strip().lower()
        if cand in ALLOWED_LLM_ACTIONS:
            matched_action = cand
        text = ACTION_TAG_RE.sub('', text).strip()
    # Clean markdown artifacts for natural TTS
    text = re.sub(r'[*_`#]+', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return dict(spoken_text=text[:580], action=matched_action)


def query_local_llm(
    user_text,
    *,
    history=None,
    stage_dir='/home/robot/robot-data/auto-drive-stage',
    learner=None,
    tethered=False,
    base_url=LOCAL_LLM_BASE_URL,
    timeout_s=8.0,
    auto_start=True,
):
    """Query the local llama-server (Qwen3.5-2B) and return dict(ok, reply, action, latency_s, model)."""
    t0 = time.monotonic()
    if auto_start and not is_local_llm_healthy(base_url=base_url, timeout_s=0.6):
        ensure_local_llm_server()

    sys_prompt = build_embodied_system_prompt(stage_dir=stage_dir, learner=learner, tethered=tethered)
    messages = [{'role': 'system', 'content': sys_prompt}]
    for item in (history or [])[-6:]:
        if isinstance(item, dict) and item.get('role') in ('user', 'assistant') and item.get('content'):
            messages.append({'role': item['role'], 'content': str(item['content'])[:600]})
    messages.append({'role': 'user', 'content': str(user_text)[:600]})

    payload = {
        'model': 'qwen',
        'messages': messages,
        'stream': False,
        'max_tokens': 110,
        'temperature': 0.7,
        'top_p': 0.92,
        'top_k': 20,
        'presence_penalty': 1.2,
        'chat_template_kwargs': {'enable_thinking': False},
        'cache_prompt': True,
    }
    try:
        req = urllib.request.Request(
            f'{base_url}/v1/chat/completions',
            data=json.dumps(payload).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode('utf-8', errors='replace'))
        choices = body.get('choices') or []
        raw_content = ''
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get('message') or {}
            raw_content = msg.get('content') or ''
        parsed = parse_llm_reply_and_action(raw_content)
        if parsed['spoken_text']:
            return dict(
                ok=True,
                reply=parsed['spoken_text'],
                action=parsed['action'],
                raw_reply=raw_content,
                latency_s=round(time.monotonic() - t0, 3),
                model='Qwen3.5-2B-Q4_K_M',
            )
    except Exception as exc:
        return dict(
            ok=False,
            reply='',
            action=None,
            error=type(exc).__name__,
            latency_s=round(time.monotonic() - t0, 3),
        )
    return dict(ok=False, reply='', action=None, error='empty_reply', latency_s=round(time.monotonic() - t0, 3))
