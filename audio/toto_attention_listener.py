#!/usr/bin/env python3
"""Toto voice listener. Camera detections never authorize speech.

Say Toto to start. The same speaker can continue talking during the existing
conversation window after each reply. Emergency stop and mute work silently.
"""
import argparse
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import time

from visual_speech_policy import VisualSpeechPolicy
from speech_awareness import SpeechAwareness

from toto_audio_io import (
    CACTUS_PYTHON,
    LIVE_MIC_WAV,
    TotoAudioController,
    WHISTLE_WORKER,
)

DEFAULT_FACE_CASCADE = '/home/robot/robot-setup/audio/haarcascade_frontalface_default.xml'
DEFAULT_EYE_CASCADE = '/home/robot/robot-setup/audio/haarcascade_eye.xml'
DEFAULT_STAGE_DIR = '/home/robot/robot-data/auto-drive-stage'

# Common room words (hello, photo, total, etc.) are not Toto's name.
WAKE_PATTERNS = (
    r'\btoto\b',
    r'\btotos\b',
    r'\btoto\'s\b',
    r'\btodo\b',
    r'\bto\s+to\b',
    r'\btoe\s+toe\b',
    r'\bpetono\b',
    r'\btono\b',
    r'\bkoto\b',
    r'\bdodo\b',
    r'\bsoto\b',
    r'\bgoto\b',
    r'\bjojo\b',
    r'\btutu\b',
    r'\btata\b',
    r'\botto\b',
    r'\bchoto\b',
)

COMMAND_PATTERNS = {
    'quiet': (
        r'\bbe\s+quiet\b',
        r'\bgo\s+quiet\b',
        r'\bquiet\b',
        r'\bmute\b',
        r'\bstop\s+(?:talking|speaking|chatting|it|now|please)\b',
        r'\bno\s+more\s+talking\b',
        r'\bdon\'?t\s+(?:talk|speak)\b',
        r'\bdo\s+not\s+(?:talk|speak)\b',
        r'\bshut\s+up\b',
        r'\bshh+\b',
        r'\bhush\b',
        r'^(?:(?:hey\s+)?toto\s+)?(?:please\s+)?(?:enough(?:\s+talking)?|that\'s\s+enough(?:\s+talking)?)(?:\s+please)?$',
        r'\bzip\s+it\b',
        r'\bsilence\b',
    ),
    'stop': (
        r'\bstop\b',
        r'\bstay\b(?!\s+(?:with\s+me|(?:right\s+)?by\s+my\s+side|close))',
        r'\bwait\b',
        r'\bhalt\b',
        r'\bfreeze\b',
        r'\bcancel\b',
    ),
    'mode_english': (
        r'\bspeak\s+(?:in\s+)?english\b',
        r'\benglish\s+mode\b',
        r'\btalk\s+(?:in\s+)?english\b',
        r'\bswitch\s+to\s+english\b',
        r'\buse\s+english\b',
    ),
    'mode_binary': (
        r'\bspeak\s+(?:in\s+)?binary\b',
        r'\bbinary\s+mode\b',
        r'\btalk\s+(?:in\s+)?binary\b',
        r'\bswitch\s+to\s+binary\b',
        r'\buse\s+binary\b',
    ),
    'unmute': (
        r'\bunmute\b',
        r'\bspeak\s+again\b',
        r'\byou\s+can\s+(?:speak|talk)\b',
    ),
    'tether_off': (
        r'\b(?:turn|switch|set|put|take|toggle)\s+(?:off|out\s+of)\s+(?:your\s+|the\s+|his\s+)?(?:tether|teather|teether|tetter|feather|heather|weather(?=\s+mode))(?:\s+(?:mode|lock))?\b',
        r'\b(?:turn|switch|set|put|take|toggle)\s+(?:your\s+|the\s+|his\s+)?(?:tether|teather|teether|tetter|feather|heather|weather(?=\s+mode))(?:\s+(?:mode|lock))?\s+off\b',
        r'\b(?:disable|deactivate|remove|release|exit|leave|end|stop|unlock)\s+(?:your\s+|the\s+|his\s+)?(?:tether|teather|teether|tetter|feather|heather|weather(?=\s+mode))(?:\s+(?:mode|lock))?\b',
        r'\b(?:tether|teather|teether|tetter|feather|heather|weather(?=\s+mode))(?:\s+(?:mode|lock))?\s+(?:off|disabled|deactivated|unlocked)\b',
        r'\b(?:you\s+are\s+|you\'?re\s+|i\s+have\s+|i\s+)?(?:un|de)(?:tether|teather|teether)(?:ed)?(?:\s+(?:now|yourself|mode|off))?\b',
        r'\b(?:tethered|teathered|teethered)\s+off\b',
        r'\b(?:unplug(?:ged)?|off\s+(?:the\s+|your\s+)?(?:tether|teather|leash|cord|cable))\b',
        r'\b(?:free\s+to\s+(?:move|roam|wander|drive)|you\s+can\s+(?:roam|wander|move)\s+freely|unlock\s+(?:your\s+)?wheels)\b',
    ),
    'tether_on': (
        r'(?<!are\syou\s)(?<!is\syour\s)(?<!is\s)\b(?:turn|switch|set|put)\s+(?:on|into|in)\s+(?:your\s+|the\s+|his\s+)?(?:tether|teather|teether|tetter|feather|heather|weather(?=\s+mode))(?:\s+(?:mode|lock))?\b',
        r'\b(?:turn|switch|set|put)\s+(?:your\s+|the\s+|his\s+)?(?:tether|teather|teether|tetter|feather|heather|weather(?=\s+mode))(?:\s+(?:mode|lock))?\s+on\b',
        r'\b(?:enable|activate|engage|start|enter|lock|use)\s+(?:your\s+|the\s+|his\s+)?(?:tether|teather|teether|tetter|feather|heather|weather(?=\s+mode))(?:\s+(?:mode|lock))?\b',
        r'\b(?:go\s+into|stay\s+in)\s+(?:your\s+|the\s+)?(?:tether|teather|teether|tetter|feather|heather|weather(?=\s+mode))(?:\s+(?:mode|lock))?\b',
        r'\b(?:tether|teather|teether|tetter|feather|heather|weather(?=\s+mode))(?:\s+(?:mode|lock))?\s+(?:on|enabled|activated|locked)\b',
        r'(?<!are\syou\s)(?<!is\syour\s)(?<!in\s)(?<!off\s)\b(?:you\s+are\s+|you\'?re\s+|i\s+have\s+(?:you\s+)?|i\s+)?(?:tethered|teathered|teethered)(?:\s+now|\s+up|\s+mode)?\b',
        r'\b(?:tether|teather|teether)\s+yourself\b',
        r'(?<!off\s)(?<!disable\s)(?<!deactivate\s)(?<!exit\s)(?<!leave\s)(?<!in\s)\b(?:tether|teather|teether)\s+(?:mode|lock)\b(?!\s*(?:off|disabled|deactivated|unlocked))',
        r'\b(?:plugged\s+in|on\s+(?:the\s+|your\s+)?(?:tether|teather|leash)|no\s+movement\s+right\s+now|lock\s+(?:your\s+)?wheels)\b',
    ),
    'follow_me': (
        r'\bfollow\s+me(?:\s+around)?\b',
        r'\bcome\s+with\s+me\b',
        r'\bwalk\s+with\s+me\b',
        r'\bstay\s+with\s+me\b',
        r'\b(?:stay|keep)\s+(?:right\s+)?by\s+my\s+side\b',
        r'\btag\s+along\b',
    ),
    'set_dock': (
        r'\bthis\s+is\s+(?:the\s+|your\s+)?(?:dock|charging\s+dock|charger|charging\s+base|charge\s+base|home\s+base|roomba\s+base)\b',
        r'\b(?:mark|pin|set|remember)\s+(?:the\s+|your\s+)?(?:dock|charging\s+dock|charger|charging\s+base|charge\s+base|home\s+base|roomba\s+base)\b',
        r'^(?!.*\bare\s+you\b).*\byou\s+are\s+(?:at|on)\s+(?:the\s+|your\s+)?(?:dock|charging\s+dock|charger|charging\s+base|charge\s+base|home\s+base|roomba\s+base)\b',
    ),
    'leave_dock': (
        r'\bstart\s+(?:at|from)\s+(?:the\s+|your\s+)?(?:dock|charger|home\s+base|roomba\s+base)\b',
        r'\bleave\s+(?:the\s+|your\s+)?(?:dock|charger|home\s+base|roomba\s+base)\b',
        r'\bexplore\s+from\s+(?:the\s+|your\s+)?(?:dock|charger|home\s+base|roomba\s+base)\b',
        r'\bundock\b',
        r'\bback\s+off\s+(?:the\s+|your\s+)?(?:dock|charger|home\s+base|roomba\s+base)\b',
    ),
    'return_to_dock': (
        r'\b(?:go|head|drive|come|return|get)\s+(?:back\s+)?(?:to\s+)?(?:the\s+|your\s+)?(?:dock|charger|charging\s+dock|charging\s+base|charge\s+base|church\s+base|charged\s+base|charging\s+station|charging\s+nook|home\s+base|roomba\s+base)\b',
        r'\b(?:go|head|come|return)\s+(?:back\s+)?home\b',
        r'\bfind\s+(?:the\s+|your\s+)?(?:dock|charger|charging\s+dock|charging\s+base|charge\s+base|home\s+base|roomba\s+base)\b',
        r'\bdock\s+yourself\b',
        r'\bgo\s+charge\b',
        r'\btime\s+to\s+charge\b',
    ),
    'come_over': (
        r'\bcome\s*over\b',
        r'\bcome\s*here\b',
        r'\bcome\s+to\s+me\b',
        r'\b(?:come|be|get)\s+(?:right\s+)?by\s+my\s+side\b',
        r'\b(?:come|get)\s+to\s+my\s+side\b',
        r'\bi\s+need\s+(?:you|my\s+phone)(?:\s+here|\s+by\s+my\s+side|\s+now)?\b',
        r'\bbring\s+(?:me\s+)?my\s+phone\b',
        r'\bcome\s+find\s+me\b',
        r'\bstart\s+looking\s+for\s+me\b',
        r'\bover\s+here\b',
        r'\bcome\s+on\b',
        r'\bdrive\s+forward\b',
        r'\bmove\s+forward\b',
        r'\bgo\s+forward\b',
        r'\bstep\s+forward\b',
        r'\bforward\b',
        r'\bgo\s+ahead\b',
        r'\badvance\b',
    ),
    'back_up': (
        r'\bback\s*up\b',
        r'\bmove\s+back(?:ward|wards)?\b',
        r'\bgo\s+back(?:ward|wards)?\b',
        r'\bdrive\s+back(?:ward|wards)?\b',
        r'\bstep\s+back\b',
        r'\breverse\b',
        r'^back$',
    ),
    'turn_left': (
        r'\bturn\s+left\b',
        r'\blook\s+left\b',
        r'\bgo\s+left\b',
        r'\brotate\s+left\b',
        r'\bspin\s+left\b',
        r'^left$',
    ),
    'turn_right': (
        r'\bturn\s+right\b',
        r'\blook\s+right\b',
        r'\bgo\s+right\b',
        r'\brotate\s+right\b',
        r'\bspin\s+right\b',
        r'^right$',
    ),
    'turn_around': (
        r'\bturn\s*around\b',
        r'\bspin\s*around\b',
        r'\bone\s+eighty\b',
        r'\b180\b',
    ),
    'play_with_cats': (
        r'\bplay(?:ing)?\s+with\s+(?:the\s+|my\s+|our\s+)?(?:cats?|kitt(?:y|ies)|kittens?|mochi|bonez|bones)\b',
        r'\b(?:look(?:ing)?\s+for|find|search\s+for|watch|check\s+on)\s+(?:the\s+|my\s+|our\s+)?(?:cats?|kitt(?:y|ies)|kittens?|mochi|bonez|bones)\b',
        r'\bwhere\s+(?:is|are)\s+(?:the\s+|my\s+|our\s+)?(?:cats?|kitt(?:y|ies)|kittens?|mochi|bonez|bones)\b',
        r'\bdo\s+you\s+see\s+(?:any\s+|the\s+|my\s+|a\s+)?(?:cats?|kitt(?:y|ies)|mochi|bonez|bones)\b',
        r'\bhere\s+(?:kitty|mochi|bonez|bones)\b',
        r'\bpspsps\b',
    ),
    'talk_to_me': (
        r'\b(?:look(?:ing)?\s+for|find)\s+me\s+(?:and|to)\s+(?:talk|chat|speak)(?:\s+to\s+me|\s+with\s+me)?\b',
        r'\b(?:talk|chat)\s+(?:to|with)\s+me\b',
        r'\bkeep\s+me\s+company\b',
        r'\blet\'?s\s+(?:talk|chat)\b',
    ),
    'be_curious': (
        r'\b(?:be|stay|act|get)\s+curious\b',
        r'\bcurious\s+mode\b',
        r'\bcuriosity\s+mode\b',
        r'\blook\s+around\s+curiously\b',
    ),
    'find_face': (
        r'\blook(?:ing)?\s+(?:at|for|to|toward|towards)\s+(?:me|my\s+face)\b',
        r'\bfind\s+(?:me|my\s+face)\b',
        r'\bsee\s+me\b',
        r'\bface\s+me\b',
        r'\bturn\s+to(?:ward|wards)?\s+me\b',
        r'\bwhere\s+am\s+i\b',
        r'\beye\s+contact\b',
    ),
    'explore': (
        r'\bexplore\b',
        r'\bexploring\b',
        r'\bmap\b',
        r'\bmapping\b',
        r'\bhouse\b',
        r'\bpatrol\b',
        r'\broam\b',
        r'\bautonomous\b',
        r'\bautonomy\b',
        r'\bwalk\s*around\b',
        r'\bdrive\s*around\b',
        r'\bmove\s*around\b',
        r'\bkeep\s+going\b',
        r'\bgo\s+find\b',
    ),
    'look_up': (
        r'\blook\s+(?:all\s+the\s+way\s+|way\s+|straight\s+)?up\b',
        r'\ball\s+the\s+way\s+up\b',
        r'\blook\s+out\b',
        r'\bchin\s+up\b',
        r'\bhead\s+up\b',
    ),
    'look_down': (
        r'\blook\s+(?:all\s+the\s+way\s+|way\s+|straight\s+)?down\b',
        r'\ball\s+the\s+way\s+down\b',
        r'\bcheck\s+(?:the\s+)?floor\b',
        r'\bhead\s+down\b',
    ),
    'shake_head': (
        r'\bshake\s+(?:your\s+)?head\b',
        r'\bshake\s+no\b',
    ),
    'battery': (
        r'\bbattery\b',
        r'\bvoltage\b',
        r'\bpower\s+level\b',
        r'\bcharge(?!\s+(?:base|dock|station|nook))\b',
    ),
    'describe_scene': (
        r'\bwhat\s+(?:do\s+you|can\s+you)\s+see\b',
        r'\bdescribe\s+(?:what\s+you\s+see|the\s+room|the\s+scene|your\s+surroundings)\b',
        r'\bwhat\s+is\s+in\s+front\s+of\s+you\b',
        r'\blook\s+around\b',
        r'\bhow\s+far\s+(?:away\s+)?am\s+i\b',
        r'\bdo\s+you\s+recognize\s+this\b',
        r'\bwhat\s+is\s+this(?:\s+object|\s+thing)?\b',
    ),
    'self_check': (
        r'\b(?:self|health|system|hardware|sensor|usb|cable)\s+check\b',
        r'\bcheck\s+(?:yourself|your\s+(?:sensors|usb|cables|hardware|systems|health|ports))\b',
        r'\b(?:run\s+)?diagnostics?\b',
        r'\bare\s+you\s+(?:running\s+)?(?:ok|okay|healthy|alright)\b',
        r'\bis\s+(?:anything|something)\s+wrong\b',
        r'\bfix\s+yourself\b',
    ),
    'sentry_watch': (
        r'\bsentry(?:\s+(?:mode|watch))?\b',
        r'\bpet\s+watch(?:\s+mode)?\b',
        r'\bguard(?:\s+the\s+room|\s+mode)?\b',
        r'\bwatch\s+(?:the\s+room|for\s+(?:the\s+)?(?:cats?|mochi|bonez|motion|people))\b',
        r'\bkeep\s+watch\b',
    ),
    'scan_now': (
        r'\b(?:scan|panorama\s+scan|scan\s+and\s+localize|localize\s+yourself)\b',
        r'\bscan\s+the\s+room\b',
        r'\b360\s+scan\b',
    ),
    'neck_park': (
        r'\b(?:park|tuck|stow|fold)\s+(?:the\s+|your\s+)?(?:arm|neck|head)\b',
        r'\bimperial\s+park\b',
    ),
    'neck_high': (
        r'\b(?:high\s+reach|stand\s+tall|raise\s+(?:the\s+|your\s+)?(?:arm|neck|head)|imperial\s+stance)\b',
    ),
    'neck_landscape': (
        r'\b(?:landscape\s+(?:mode|pose)|conversation\s+pose|level\s+(?:the\s+|your\s+)?(?:arm|neck|head))\b',
    ),
    'neck_k2so_tilt': (
        r'\b(?:k2so\s+tilt|imperial\s+tilt|cock\s+your\s+head|tilt\s+your\s+head)\b',
    ),
    'desk_assistant': (
        r'\b(?:come\s+to\s+my\s+desk|desk\s+assistant|desk\s+stand|desk\s+mode|show\s+me\s+at\s+my\s+desk|hand\s+me\s+at\s+my\s+desk)\b',
    ),
    'sound_direction': (
        r'\b(?:where\s+did\s+that\s+sound\s+come\s+from|sound\s+direction|locate\s+(?:my\s+)?voice|turn\s+toward\s+(?:my\s+)?voice|tdoa)\b',
    ),
    'hello': (
        r'\bsay\s+hi\b',
        r'\bsay\s+hello\b',
        r'\bnod\s+yes\b',
        r'\bnod\b',
        r'^(?:hi|hey|yo|hello|what\'?s\s+up|whats\s+up|wassup|good\s+morning|good\s+afternoon|good\s+evening)(?:\s+(?:there|buddy|friend|pal))?$',
        r'\b(?:what\'?s\s+up|whats\s+up|wassup|how\s+are\s+you(?:\s+doing)?|how\'?s\s+it\s+going)\b',
    ),
}


WHISPER_HALLUCINATIONS = {
    'thank you',
    'thanks for watching',
    'thank you for watching',
    'see you',
    'you',
    'so',
    'bye',
    'goodbye',
    'the end',
    'subtitles by',
}


def parse_wake_and_command(transcript, *, awake=False):
    """Return dict(wake_detected, wake_word_matched, command, query_text, normalized_text) from ASR text."""
    norm = re.sub(r'[^a-z0-9\s\']+', ' ', (transcript or '').lower()).strip()
    norm = re.sub(r'\s+', ' ', norm)
    if not norm or norm in WHISPER_HALLUCINATIONS:
        return dict(wake_detected=False, wake_word_matched=False, command=None, query_text='', normalized_text='')

    wake_match = None
    for pat in WAKE_PATTERNS:
        m = re.search(pat, norm)
        if m is not None:
            wake_match = m
            break

    wake = wake_match is not None
    matched_cmd = None
    # Direct quiet phrases also accept every existing ASR wake alias.
    quiet_tail = norm[wake_match.end():].strip() if wake_match is not None else norm
    for cmd_name, patterns in COMMAND_PATTERNS.items():
        if any(re.search(pat, norm) or
               (cmd_name == 'quiet' and re.fullmatch(pat, quiet_tail))
               for pat in patterns):
            matched_cmd = cmd_name
            break

    query_text = (transcript or '').strip()
    if wake_match is not None:
        # Strip the wake word prefix (or suffix vocative) to extract any inline conversational question
        after = norm[wake_match.end():].strip()
        if not after:
            before = norm[:wake_match.start()].strip()
            if before and not re.fullmatch(
                r'(?:hi|hey|yo|hello|sup|what\'?s\s+up|whats\s+up|wassup|okay|ok|good\s+(?:morning|afternoon|evening))',
                before,
            ):
                after = before
        if after in WHISPER_HALLUCINATIONS:
            after = ''
        query_text = after if after else ''
    elif not awake and matched_cmd is None:
        query_text = ''

    return dict(
        wake_detected=bool(wake or awake or matched_cmd is not None),
        wake_word_matched=bool(wake),
        command=matched_cmd,
        query_text=query_text,
        normalized_text=norm,
    )


class PersistentWhistleASR:
    """Keeps Cactus Whistle loaded in memory for <50 ms per transcription."""
    def __init__(self, python_bin=CACTUS_PYTHON, worker_script=WHISTLE_WORKER):
        self.python_bin = python_bin
        self.worker_script = worker_script
        self.proc = None
        self.req_id = 0
        self.load_s = None

    def start(self):
        if self.proc is not None and self.proc.poll() is None:
            return
        self.proc = subprocess.Popen(
            [self.python_bin, self.worker_script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        ready_line = self.proc.stdout.readline()
        if not ready_line:
            raise RuntimeError('Whistle worker failed to start')
        meta = json.loads(ready_line)
        self.load_s = meta.get('load_s')

    def transcribe(self, wav_path=LIVE_MIC_WAV):
        self.start()
        self.req_id += 1
        req = json.dumps({'id': self.req_id, 'wav': str(Path(wav_path).resolve())}) + '\n'
        self.proc.stdin.write(req)
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError('Whistle worker closed unexpectedly')
        reply = json.loads(line)
        return (reply.get('text') or '').strip()

    def close(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()
        self.proc = None


DEFAULT_PROFILE_CASCADE = '/usr/share/opencv4/haarcascades/haarcascade_profileface.xml'


class FrontalGazeDetector:
    """Detects a person looking at Toto in a 640x480 RGB frame using gamma+CLAHE + Haar cascades."""
    def __init__(self, face_xml=DEFAULT_FACE_CASCADE, eye_xml=DEFAULT_EYE_CASCADE,
                 profile_xml=DEFAULT_PROFILE_CASCADE):
        import cv2
        import numpy as np
        self._cv2 = cv2
        self._np = np
        if not os.path.exists(face_xml):
            raise FileNotFoundError(f'Missing face cascade: {face_xml}')
        self.face_cascade = cv2.CascadeClassifier(face_xml)
        self.profile_cascade = cv2.CascadeClassifier(profile_xml) if os.path.exists(profile_xml) else None
        self.eye_cascade = cv2.CascadeClassifier(eye_xml) if os.path.exists(eye_xml) else None
        self.clahe = cv2.createCLAHE(clipLimit=3.2, tileGridSize=(8, 8))
        self._gamma_lut = np.array(
            [min(255, int(((i / 255.0) ** 0.42) * 255.0)) for i in range(256)],
            dtype=np.uint8,
        )

    def detect_looking_face(self, rgb_bytes, width=640, height=480,
                            allow_profile=False, allow_skin_fallback=False):
        """Return dict(looking, faces_count, best_face, eyes_detected, method) from raw RGB24 bytes."""
        cv2 = self._cv2
        np = self._np
        if not rgb_bytes or len(rgb_bytes) != width * height * 3:
            return dict(looking=False, faces_count=0, best_face=None, eyes_detected=0, method=None)

        arr = np.frombuffer(rgb_bytes, dtype=np.uint8).reshape((height, width, 3))
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        enhanced = self.clahe.apply(gray)
        gamma_gray = cv2.LUT(gray, self._gamma_lut)
        enhanced_gamma = self.clahe.apply(gamma_gray)

        method = 'frontal_haar'
        raw_faces = self.face_cascade.detectMultiScale(
            enhanced,
            scaleFactor=1.08,
            minNeighbors=4,
            minSize=(30, 30),
        )
        x_min_frac = 0.04 if allow_profile else 0.12
        x_max_frac = 0.96 if allow_profile else 0.88
        faces = [
            b for b in raw_faces
            if (b[1] + 0.5 * b[3]) / height <= 0.72
            and x_min_frac <= (b[0] + 0.5 * b[2]) / width <= x_max_frac
        ]
        used_img = enhanced
        if len(faces) == 0:
            raw_gamma = self.face_cascade.detectMultiScale(
                enhanced_gamma,
                scaleFactor=1.08,
                minNeighbors=4 if allow_profile else 5,
                minSize=(30, 30),
            )
            faces = [
                b for b in raw_gamma
                if (b[1] + 0.5 * b[3]) / height <= 0.72
                and x_min_frac <= (b[0] + 0.5 * b[2]) / width <= x_max_frac
            ]
            used_img = enhanced_gamma
            method = 'frontal_haar_gamma'

        if len(faces) == 0 and allow_profile and self.profile_cascade is not None:
            p_raw = self.profile_cascade.detectMultiScale(
                enhanced_gamma,
                scaleFactor=1.08,
                minNeighbors=4,
                minSize=(32, 32),
            )
            p_faces = [b for b in p_raw if (b[1] + 0.5 * b[3]) / height <= 0.72]
            if len(p_faces) > 0:
                faces = p_faces
                used_img = enhanced_gamma
                method = 'profile_haar'
            else:
                flipped = cv2.flip(enhanced_gamma, 1)
                pf_raw = self.profile_cascade.detectMultiScale(
                    flipped,
                    scaleFactor=1.08,
                    minNeighbors=4,
                    minSize=(32, 32),
                )
                pf_faces = [b for b in pf_raw if (b[1] + 0.5 * b[3]) / height <= 0.72]
                if len(pf_faces) > 0:
                    faces = [[width - int(bx) - int(bw), int(by), int(bw), int(bh)] for (bx, by, bw, bh) in pf_faces]
                    used_img = enhanced_gamma
                    method = 'profile_haar_flipped'

        if len(faces) == 0 and allow_skin_fallback:
            arr_gamma = cv2.LUT(arr, self._gamma_lut)
            ycrcb = cv2.cvtColor(arr_gamma, cv2.COLOR_RGB2YCrCb)
            roi_y0, roi_y1 = 24, min(height - 140, 330)
            sub = ycrcb[roi_y0:roi_y1, :]
            mask = cv2.inRange(sub, (45, 136, 80), (235, 174, 125))
            kernel = np.ones((5, 5), np.uint8)
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
            cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            candidates = []
            for c in cnts:
                area = cv2.contourArea(c)
                if 950 <= area <= 34000:
                    bx, by, bw, bh = cv2.boundingRect(c)
                    aspect = bw / float(max(1, bh))
                    if 30 <= bw <= 210 and 30 <= bh <= 230 and 0.55 <= aspect <= 1.50:
                        candidates.append((area, bx, by + roi_y0, bw, bh))
            if candidates:
                candidates.sort(key=lambda t: t[0], reverse=True)
                _, bx, by, bw, bh = candidates[0]
                faces = [[bx, by, bw, bh]]
                used_img = enhanced_gamma
                method = 'skin_head_fallback'

        if len(faces) == 0:
            return dict(looking=False, faces_count=0, best_face=None, eyes_detected=0, method=None)

        faces_sorted = sorted(faces, key=lambda b: int(b[2]) * int(b[3]), reverse=True)
        x, y, w, h = [int(v) for v in faces_sorted[0]]
        eyes_count = 0
        if self.eye_cascade is not None:
            upper_face = used_img[max(0, y):min(height, y + int(h * 0.65)), max(0, x):min(width, x + w)]
            if upper_face.size > 0:
                eyes = self.eye_cascade.detectMultiScale(
                    upper_face,
                    scaleFactor=1.10,
                    minNeighbors=3,
                    minSize=(10, 10),
                )
                eyes_count = len(eyes)

        return dict(
            looking=True,
            faces_count=len(faces),
            method=method,
            best_face=dict(
                x=x,
                y=y,
                w=w,
                h=h,
                center_x=round((x + 0.5 * w) / width, 3),
                center_y=round((y + 0.5 * h) / height, 3),
            ),
            eyes_detected=int(eyes_count),
        )


def capture_single_kinect_rgb(timeout_s=0.45):
    """Capture a single fresh /image_raw frame from ROS 2 (compatible with BEST_EFFORT & RELIABLE)."""
    try:
        os.environ['ROS_DOMAIN_ID'] = '19'
        os.environ['ROS_LOCALHOST_ONLY'] = '1'
        os.environ['RMW_IMPLEMENTATION'] = 'rmw_cyclonedds_cpp'
        for ros_p in (
            '/opt/ros/humble/local/lib/python3.10/dist-packages',
            '/opt/ros/humble/lib/python3.10/site-packages',
        ):
            if os.path.isdir(ros_p) and ros_p not in sys.path:
                sys.path.insert(0, ros_p)
        import rclpy
        from rclpy.node import Node
        from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
        from sensor_msgs.msg import Image

        if not rclpy.ok():
            rclpy.init()
        node = Node('toto_gaze_probe')
        got = []

        def _cb(msg):
            if not got and msg.width == 640 and msg.height == 480 and len(msg.data) == 640 * 480 * 3:
                got.append(bytes(msg.data))

        qos_be = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=2,
            reliability=ReliabilityPolicy.BEST_EFFORT,
        )
        node.create_subscription(Image, '/image_raw', _cb, qos_be)
        try:
            end = time.monotonic() + timeout_s
            while not got and time.monotonic() < end:
                rclpy.spin_once(node, timeout_sec=0.05)
            return got[0] if got else None
        finally:
            try:
                node.destroy_node()
            except Exception:
                pass
    except Exception:
        return None


def capture_kinect_rgbd_and_scan(timeout_s=0.65):
    """Capture fresh /image_raw (RGB24), /depth/image_raw (16-bit mm), and /scan (LaserScan) in one ROS spin."""
    rgb_out = []
    depth_out = []
    scan_out = []
    try:
        os.environ['ROS_DOMAIN_ID'] = '19'
        os.environ['ROS_LOCALHOST_ONLY'] = '1'
        os.environ['RMW_IMPLEMENTATION'] = 'rmw_cyclonedds_cpp'
        for ros_p in (
            '/opt/ros/humble/local/lib/python3.10/dist-packages',
            '/opt/ros/humble/lib/python3.10/site-packages',
        ):
            if os.path.isdir(ros_p) and ros_p not in sys.path:
                sys.path.insert(0, ros_p)
        import rclpy
        from rclpy.node import Node
        from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
        from sensor_msgs.msg import Image, LaserScan

        if not rclpy.ok():
            rclpy.init()
        node = Node('toto_scene_probe')
        qos_be = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=2,
            reliability=ReliabilityPolicy.BEST_EFFORT,
        )

        def _rgb_cb(msg):
            if not rgb_out and msg.width == 640 and msg.height == 480 and len(msg.data) == 640 * 480 * 3:
                rgb_out.append(bytes(msg.data))

        def _depth_cb(msg):
            if not depth_out and msg.width == 640 and msg.height == 480 and len(msg.data) == 640 * 480 * 2:
                depth_out.append(bytes(msg.data))

        def _scan_cb(msg):
            if not scan_out and len(msg.ranges) >= 50:
                scan_out.append(dict(
                    angle_min=float(msg.angle_min),
                    angle_increment=float(msg.angle_increment),
                    ranges=[float(r) for r in msg.ranges],
                ))

        node.create_subscription(Image, '/image_raw', _rgb_cb, qos_be)
        node.create_subscription(Image, '/depth/image_raw', _depth_cb, qos_be)
        node.create_subscription(LaserScan, '/scan', _scan_cb, qos_be)
        try:
            end = time.monotonic() + timeout_s
            while (not rgb_out or not depth_out or not scan_out) and time.monotonic() < end:
                rclpy.spin_once(node, timeout_sec=0.04)
        finally:
            try:
                node.destroy_node()
            except Exception:
                pass
    except Exception:
        pass
    return dict(
        rgb=rgb_out[0] if rgb_out else None,
        depth=depth_out[0] if depth_out else None,
        scan=scan_out[0] if scan_out else None,
    )


def classify_rgb_color(r, g, b):
    """Map an (R, G, B) 0..255 tuple to a human-friendly color name."""
    rf, gf, bf = float(r), float(g), float(b)
    mx = max(rf, gf, bf)
    mn = min(rf, gf, bf)
    diff = mx - mn
    lum = 0.299 * rf + 0.587 * gf + 0.114 * bf
    if lum < 42.0:
        return 'dark black'
    if lum > 212.0 and diff < 26.0:
        return 'bright white'
    if diff < 22.0:
        return 'light gray' if lum >= 135.0 else 'charcoal gray'
    if mx == rf:
        hue = (60.0 * ((gf - bf) / diff) + 360.0) % 360.0
    elif mx == gf:
        hue = (60.0 * ((bf - rf) / diff) + 120.0) % 360.0
    else:
        hue = (60.0 * ((rf - gf) / diff) + 240.0) % 360.0

    if hue < 16 or hue >= 342:
        return 'red'
    if 16 <= hue < 42:
        return 'warm brown' if lum < 120.0 else 'orange'
    if 42 <= hue < 68:
        return 'yellow'
    if 68 <= hue < 162:
        return 'green'
    if 162 <= hue < 200:
        return 'teal'
    if 200 <= hue < 255:
        return 'blue'
    if 255 <= hue < 305:
        return 'purple'
    return 'pink'


def _median_depth_in_box(depth_bytes, x0, y0, x1, y1, width=640, height=480):
    if not depth_bytes or len(depth_bytes) != width * height * 2:
        return None
    vals = []
    x0 = max(0, min(width - 1, int(x0)))
    x1 = max(x0 + 1, min(width, int(x1)))
    y0 = max(0, min(height - 1, int(y0)))
    y1 = max(y0 + 1, min(height, int(y1)))
    for yy in range(y0, y1, 4):
        row_off = yy * width * 2
        for xx in range(x0, x1, 4):
            idx = row_off + xx * 2
            mm = depth_bytes[idx] | (depth_bytes[idx + 1] << 8)
            if 350 <= mm <= 3800:
                vals.append(mm * 0.001)
    if len(vals) < 6:
        return None
    vals.sort()
    return round(float(vals[len(vals) // 2]), 2)


def analyze_live_scene(rgb_bytes=None, depth_bytes=None, scan_dict=None, *,
                       gaze_detector=None, learner=None, stage_dir='/home/robot/robot-data/auto-drive-stage'):
    """Fuse RGB, 16-bit depth, 360-deg LiDAR, and learned objects into a rich visual scene report."""
    if rgb_bytes is None and depth_bytes is None and scan_dict is None:
        snap = capture_kinect_rgbd_and_scan(timeout_s=0.65)
        rgb_bytes = snap.get('rgb')
        depth_bytes = snap.get('depth')
        scan_dict = snap.get('scan')

    width, height = 640, 480
    face_info = None
    person_dist_m = None
    person_pos_str = None
    if rgb_bytes is not None and len(rgb_bytes) == width * height * 3:
        if gaze_detector is None:
            try:
                gaze_detector = FrontalGazeDetector()
            except Exception:
                gaze_detector = None
        if gaze_detector is not None:
            f_res = gaze_detector.detect_looking_face(rgb_bytes, allow_profile=True, allow_skin_fallback=True)
            if f_res.get('looking') and f_res.get('best_face'):
                bf = f_res['best_face']
                cx = float(bf.get('center_x', 0.50))
                fx, fy, fw, fh = int(bf['x']), int(bf['y']), int(bf['w']), int(bf['h'])
                person_dist_m = _median_depth_in_box(depth_bytes, fx, fy, fx + fw, min(height, fy + fh * 2))
                if person_dist_m is None:
                    person_dist_m = round(max(0.55, min(2.80, 95.0 / max(24.0, float(fw)))), 2)
                if cx < 0.38:
                    person_pos_str = 'on my left'
                elif cx > 0.62:
                    person_pos_str = 'on my right'
                else:
                    person_pos_str = 'right in front of me'
                face_info = dict(
                    detected=True,
                    position=person_pos_str,
                    dist_m=person_dist_m,
                    center_x=cx,
                    center_y=float(bf.get('center_y', 0.45)),
                    box=bf,
                )

    # Extract central foreground object color + depth (center 220x180 ROI)
    fg_features = None
    matched_obj = None
    cx0, cy0, cx1, cy1 = 210, 140, 430, 340
    fg_dist = _median_depth_in_box(depth_bytes, cx0, cy0, cx1, cy1)
    if rgb_bytes is not None and len(rgb_bytes) == width * height * 3:
        r_sum = g_sum = b_sum = cnt = 0
        for yy in range(cy0, cy1, 6):
            row_off = yy * width * 3
            for xx in range(cx0, cx1, 6):
                idx = row_off + xx * 3
                r_sum += rgb_bytes[idx]
                g_sum += rgb_bytes[idx + 1]
                b_sum += rgb_bytes[idx + 2]
                cnt += 1
        if cnt > 0:
            rm, gm, bm = round(r_sum / cnt, 1), round(g_sum / cnt, 1), round(b_sum / cnt, 1)
            c_name = classify_rgb_color(rm, gm, bm)
            fg_features = dict(
                color_name=c_name,
                rgb_mean=[rm, gm, bm],
                dist_m=fg_dist if fg_dist is not None else (person_dist_m or 1.10),
            )
            if learner is not None:
                matched_obj = learner.match_visual_object(fg_features)

    # Extract 360-deg LiDAR clearances
    lidar_summary = None
    if scan_dict is not None:
        try:
            sys.path.insert(0, stage_dir)
            from toto_house_mapper import analyze_lidar_sectors
            lidar_summary = analyze_lidar_sectors(scan_dict)
        except Exception:
            lidar_summary = None

    # Build natural spoken summary
    parts = []
    owner_name = (learner.data.get('owner_name') if learner is not None else None)
    if face_info is not None:
        who = owner_name or 'you'
        parts.append(f'I see {who} {face_info["position"]} about {face_info["dist_m"]:.1f} meters away')
    if matched_obj is not None:
        parts.append(f'I recognize your {matched_obj["label"]} ({fg_features["color_name"]}) at {fg_features["dist_m"]:.1f} meters')
    elif fg_features is not None:
        parts.append(f'in front of me I see {fg_features["color_name"]} surfaces at {fg_features["dist_m"]:.1f} meters')
    if lidar_summary is not None:
        f_m = lidar_summary.get('front_min_m', 0.0)
        l_m = lidar_summary.get('left_p25_m', 0.0)
        r_m = lidar_summary.get('right_p25_m', 0.0)
        best_ang = lidar_summary.get('best_open_angle_deg', 0.0)
        open_dir = 'straight ahead' if abs(best_ang) <= 22 else ('to my left' if best_ang > 0 else 'to my right')
        parts.append(f'my 360 lidar shows {f_m:.1f} meters ahead, {l_m:.1f} meters left, and {r_m:.1f} meters right, with the clearest path {open_dir}')
    if not parts:
        parts.append('I am looking out into the room, ready to observe')

    summary = ', and '.join(parts[:2]) + ('. ' + parts[2].capitalize() + '.' if len(parts) > 2 else '.')
    summary = summary[0].upper() + summary[1:]
    return dict(
        face=face_info,
        foreground=fg_features,
        matched_object=matched_obj,
        lidar=lidar_summary,
        summary=summary,
    )


def has_kinect_motor():
    """Return True if Kinect motor (045e:02b0) is reachable via udev symlink or Kinect USB presence."""
    return os.path.exists('/dev/kinect-motor') or os.path.exists('/dev/kinect-camera')


def servo_face_gaze_in_place(stage_dir='/home/robot/robot-data/auto-drive-stage', *,
                             rgb_bytes=None, depth_bytes=None, gaze_detector=None,
                             learner=None, current_neck_deg=18.0, dry_run=False):
    """Track a person's face in real time using LCD eye gaze offsets and Kinect neck pitch (zero wheel motion)."""
    if rgb_bytes is None:
        rgb_bytes = capture_single_kinect_rgb(timeout_s=0.35)
    if not rgb_bytes:
        return dict(tracked=False, reason='no_rgb')
    if gaze_detector is None:
        try:
            gaze_detector = FrontalGazeDetector()
        except Exception:
            return dict(tracked=False, reason='no_detector')

    res = gaze_detector.detect_looking_face(rgb_bytes, allow_profile=True, allow_skin_fallback=True)
    if not res.get('looking') or not res.get('best_face'):
        return dict(tracked=False, reason='no_face')

    bf = res['best_face']
    cx = float(bf.get('center_x', 0.50))
    cy = float(bf.get('center_y', 0.45))
    gaze_x = round(max(-1.0, min(1.0, (0.50 - cx) * 2.2)), 2)
    gaze_y = round(max(-1.0, min(1.0, (0.45 - cy) * 2.2)), 2)
    pitch_delta_deg = round((0.45 - cy) * 34.0, 1)
    target_neck_deg = round(max(-10.0, min(30.0, float(current_neck_deg) + pitch_delta_deg)), 1)
    dist_m = _median_depth_in_box(depth_bytes, bf['x'], bf['y'], bf['x'] + bf['w'], min(480, bf['y'] + bf['h'] * 2))
    if dist_m is None:
        dist_m = round(max(0.55, min(2.80, 95.0 / max(24.0, float(bf['w'])))), 2)

    eye_state = 'love' if abs(gaze_x) <= 0.28 else 'curious'
    eye_override_path = os.path.join(stage_dir, 'artifacts', 'eye-override.json')
    if not dry_run:
        try:
            os.makedirs(os.path.dirname(eye_override_path), exist_ok=True)
            with open(eye_override_path, 'w') as ef:
                json.dump({
                    'state': eye_state,
                    'gaze_x': gaze_x,
                    'gaze_y': gaze_y,
                    'dist_m': dist_m,
                    'until': time.time() + 6.0,
                }, ef)
        except Exception:
            pass
        if abs(pitch_delta_deg) >= 2.0 and has_kinect_motor():
            try:
                subprocess.run(
                    ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', f'{target_neck_deg:.1f}', '--eye', eye_state],
                    capture_output=True, timeout=10,
                )
            except Exception:
                pass
    if learner is not None:
        try:
            learner.update_mood('face_seen')
            learner.record_face_lock(neck_deg=target_neck_deg, centered_yaw_deg=0.0, scan_steps=0, face_box=bf)
        except Exception:
            pass
    return dict(
        tracked=True,
        eye_state=eye_state,
        gaze_x=gaze_x,
        gaze_y=gaze_y,
        dist_m=dist_m,
        target_neck_deg=target_neck_deg,
        face=bf,
    )


DEFAULT_CAT_CASCADE = '/home/robot/robot-setup/audio/haarcascade_frontalcatface.xml'
DEFAULT_CAT_EXT_CASCADE = '/home/robot/robot-setup/audio/haarcascade_frontalcatface_extended.xml'


class CatPlayDetector:
    """Detects cats and low-profile floor play targets using Haar cat cascades + RGB-D floor motion/depth."""
    def __init__(self, cat_xml=DEFAULT_CAT_CASCADE, cat_ext_xml=DEFAULT_CAT_EXT_CASCADE):
        try:
            import cv2
            import numpy as np
            self._cv2 = cv2
            self._np = np
        except Exception:
            self._cv2 = None
            self._np = None
        self.cat_cascade = None
        self.cat_ext_cascade = None
        if self._cv2 is not None:
            if cat_xml and os.path.exists(cat_xml):
                self.cat_cascade = self._cv2.CascadeClassifier(cat_xml)
            if cat_ext_xml and os.path.exists(cat_ext_xml):
                self.cat_ext_cascade = self._cv2.CascadeClassifier(cat_ext_xml)
            self.clahe = self._cv2.createCLAHE(clipLimit=3.2, tileGridSize=(8, 8))
            self._gamma_lut = self._np.array(
                [min(255, int(((i / 255.0) ** 0.45) * 255.0)) for i in range(256)],
                dtype=self._np.uint8,
            )

    def detect_cat(self, rgb_bytes, depth_bytes=None, prev_rgb_bytes=None, width=640, height=480):
        """Return dict(cat_detected, method, cats_count, best_cat) from 640x480 RGB24 + optional depth/prev_rgb."""
        if not rgb_bytes or len(rgb_bytes) != width * height * 3:
            return dict(cat_detected=False, method=None, cats_count=0, best_cat=None)

        candidates = []
        method = None

        # 1. OpenCV Haar cat-face cascades (frontal + extended)
        if self._cv2 is not None and (self.cat_ext_cascade is not None or self.cat_cascade is not None):
            cv2 = self._cv2
            np = self._np
            arr = np.frombuffer(rgb_bytes, dtype=np.uint8).reshape((height, width, 3))
            gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
            enhanced = self.clahe.apply(cv2.LUT(gray, self._gamma_lut))
            for cname, casc in (('cat_haar_ext', self.cat_ext_cascade), ('cat_haar', self.cat_cascade)):
                if casc is None:
                    continue
                boxes = casc.detectMultiScale(enhanced, scaleFactor=1.08, minNeighbors=4, minSize=(28, 28))
                valid = [
                    [int(b[0]), int(b[1]), int(b[2]), int(b[3])]
                    for b in boxes
                    if 0.20 <= (b[1] + 0.5 * b[3]) / height <= 0.94
                ]
                if valid:
                    candidates = valid
                    method = cname
                    break

        # 2. Inter-frame floor motion detector (cat walking/playing in lower 65% of frame)
        moving_flag = False
        if not candidates and prev_rgb_bytes is not None and len(prev_rgb_bytes) == width * height * 3:
            y_start = int(height * 0.32)
            y_end = int(height * 0.94)
            min_x, min_y, max_x, max_y = width, height, 0, 0
            changed = 0
            for yy in range(y_start, y_end, 4):
                row_off = yy * width * 3
                for xx in range(28, width - 28, 4):
                    idx = row_off + xx * 3
                    diff = (
                        abs(rgb_bytes[idx] - prev_rgb_bytes[idx])
                        + abs(rgb_bytes[idx + 1] - prev_rgb_bytes[idx + 1])
                        + abs(rgb_bytes[idx + 2] - prev_rgb_bytes[idx + 2])
                    )
                    if diff >= 58:
                        changed += 1
                        if xx < min_x:
                            min_x = xx
                        if xx > max_x:
                            max_x = xx
                        if yy < min_y:
                            min_y = yy
                        if yy > max_y:
                            max_y = yy
            bw = max_x - min_x
            bh = max_y - min_y
            if changed >= 22 and 28 <= bw <= 280 and 24 <= bh <= 220:
                candidates = [[min_x, min_y, bw, bh]]
                method = 'floor_motion_cat'
                moving_flag = True

        # 3. Freestanding RGB-D low-profile cat blob detector (compact object 0.40m..1.85m on floor with background behind/above it)
        if not candidates and depth_bytes is not None and len(depth_bytes) == width * height * 2:
            y_start = int(height * 0.42)
            y_end = int(height * 0.90)
            near_pts = []
            for yy in range(y_start, y_end, 6):
                row_d = yy * width * 2
                for xx in range(60, width - 60, 6):
                    idx = row_d + xx * 2
                    mm = depth_bytes[idx] | (depth_bytes[idx + 1] << 8)
                    if 400 <= mm <= 1850:
                        near_pts.append((mm, xx, yy))
            if len(near_pts) >= 18:
                near_pts.sort(key=lambda t: t[0])
                seed_mm = near_pts[0][0]
                cluster = [(xx, yy) for (mm, xx, yy) in near_pts if mm <= seed_mm + 180]
                if 14 <= len(cluster) <= 260:
                    xs = [p[0] for p in cluster]
                    ys = [p[1] for p in cluster]
                    bx, by = min(xs), min(ys)
                    bw, bh = max(xs) - bx, max(ys) - by
                    if 36 <= bw <= 230 and 26 <= bh <= 170 and by > int(height * 0.46):
                        # Verify it is freestanding (depth above the box is farther by >= 260 mm, not a continuous wall)
                        above_d = _median_depth_in_box(
                            depth_bytes, bx, max(10, by - 75), bx + bw, max(20, by - 15), width=width, height=height
                        )
                        box_d = seed_mm * 0.001
                        if above_d is not None and (above_d - box_d) >= 0.26:
                            candidates = [[bx, by, bw, bh]]
                            method = 'rgbd_floor_cat'

        if not candidates:
            return dict(cat_detected=False, method=None, cats_count=0, best_cat=None)

        candidates.sort(key=lambda b: int(b[2]) * int(b[3]), reverse=True)
        bx, by, bw, bh = [int(v) for v in candidates[0]]
        cx = round((bx + 0.5 * bw) / width, 3)
        cy = round((by + 0.5 * bh) / height, 3)

        # Sample coat color & white/dark pixel fractions inside the bounding box
        r_sum = g_sum = b_sum = cnt = 0
        white_cnt = 0
        dark_cnt = 0
        for yy in range(max(0, by), min(height, by + bh), 4):
            row_off = yy * width * 3
            for xx in range(max(0, bx), min(width, bx + bw), 4):
                idx = row_off + xx * 3
                pr, pg, pb = rgb_bytes[idx], rgb_bytes[idx + 1], rgb_bytes[idx + 2]
                r_sum += pr
                g_sum += pg
                b_sum += pb
                lum = 0.299 * pr + 0.587 * pg + 0.114 * pb
                if lum >= 158.0 and (max(pr, pg, pb) - min(pr, pg, pb)) < 38:
                    white_cnt += 1
                elif lum <= 72.0:
                    dark_cnt += 1
                cnt += 1
        white_frac = round(white_cnt / float(max(1, cnt)), 3)
        dark_frac = round(dark_cnt / float(max(1, cnt)), 3)
        if cnt > 0:
            if dark_frac >= 0.18 and white_frac >= 0.10:
                color_name = 'black and white'
            else:
                color_name = classify_rgb_color(r_sum / cnt, g_sum / cnt, b_sum / cnt)
        else:
            color_name = 'tabby'

        dist_m = _median_depth_in_box(depth_bytes, bx, by, bx + bw, by + bh, width=width, height=height)
        if dist_m is None:
            dist_m = round(max(0.50, min(2.20, 68.0 / max(24.0, float(bw)))), 2)

        if cx < 0.38:
            pos_str = 'on my left'
        elif cx > 0.62:
            pos_str = 'on my right'
        else:
            pos_str = 'right in front of me'

        return dict(
            cat_detected=True,
            method=method,
            cats_count=len(candidates),
            best_cat=dict(
                x=bx,
                y=by,
                w=bw,
                h=bh,
                center_x=cx,
                center_y=cy,
                dist_m=dist_m,
                color_name=color_name,
                white_frac=white_frac,
                dark_frac=dark_frac,
                position=pos_str,
                moving=moving_flag,
            ),
        )


def servo_cat_play_in_place(stage_dir='/home/robot/robot-data/auto-drive-stage', *,
                            cat_info=None, audio_ctl=None, learner=None,
                            current_neck_deg=-8.0, dry_run=False):
    """Track a cat on the floor with playful LCD pupil gaze + Kinect neck peek-a-boo bob (zero wheel motion)."""
    if not cat_info or not cat_info.get('best_cat'):
        return dict(tracked=False, reason='no_cat')
    bc = cat_info['best_cat']
    cx = float(bc.get('center_x', 0.50))
    cy = float(bc.get('center_y', 0.65))
    dist_m = float(bc.get('dist_m', 1.0))
    gaze_x = round(max(-1.0, min(1.0, (0.50 - cx) * 2.4)), 2)
    gaze_y = round(max(-1.0, min(1.0, (0.50 - cy) * 2.2)), 2)
    pitch_delta_deg = round((0.52 - cy) * 28.0, 1)
    target_neck_deg = round(max(-24.0, min(12.0, float(current_neck_deg) + pitch_delta_deg)), 1)
    eye_state = 'happy' if bc.get('moving') else 'curious'

    eye_override_path = os.path.join(stage_dir, 'artifacts', 'eye-override.json')
    if not dry_run:
        try:
            os.makedirs(os.path.dirname(eye_override_path), exist_ok=True)
            with open(eye_override_path, 'w') as ef:
                json.dump({
                    'state': eye_state,
                    'gaze_x': gaze_x,
                    'gaze_y': gaze_y,
                    'dist_m': dist_m,
                    'until': time.time() + 6.5,
                }, ef)
        except Exception:
            pass
        if has_kinect_motor():
            try:
                # Smooth peek-a-boo head bob toward the cat
                bob_up_deg = round(min(14.0, target_neck_deg + 7.0), 1)
                subprocess.run(
                    ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', f'{bob_up_deg:.1f}', '--eye', 'curious'],
                    capture_output=True, timeout=10,
                )
                subprocess.run(
                    ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', f'{target_neck_deg:.1f}', '--eye', eye_state],
                    capture_output=True, timeout=10,
                )
            except Exception:
                pass
        if audio_ctl is not None:
            try:
                audio_ctl.play_motif('cat_chirp', level=0.06, update_eye=False)
            except Exception:
                pass
    if learner is not None:
        try:
            learner.record_cat_sighting(bc)
        except Exception:
            pass
    return dict(
        tracked=True,
        eye_state=eye_state,
        gaze_x=gaze_x,
        gaze_y=gaze_y,
        dist_m=dist_m,
        target_neck_deg=target_neck_deg,
        cat=bc,
    )


def plan_tethered_dry_run(command, *, stage_dir='/home/robot/robot-data/auto-drive-stage',
                          place_goal=None, learner=None, dry_run=False, voice_direction=None):
    """Compute a 2D A* navigation preview & update map artifacts while keeping wheels 100% locked."""
    persist_file = os.path.join(stage_dir, 'artifacts', 'persistent-house-map.json')
    plan_info = dict(
        executed=command,
        inhibited=True,
        tethered_dry_run=True,
        reason='tethered_no_wheel_motion',
    )
    spoken = 'I am currently tethered so my wheels are locked.'
    if command == 'come_over':
        b_side = (voice_direction or {}).get('bearing') if isinstance(voice_direction, dict) and voice_direction.get('ok') else None
        if b_side in ('left', 'right'):
            spoken = f'I hear you calling me from my {b_side}! My tether is on right now so my wheels are locked, but untether me whenever you want me to come over to you.'
        else:
            spoken = 'I hear you calling me over! My tether is on right now so my wheels are locked, but untether me whenever you want me to drive over to you.'
    try:
        for _p in (stage_dir, '/home/robot/robot-data/auto-drive-stage'):
            if os.path.isdir(_p) and _p not in sys.path:
                sys.path.insert(0, _p)
        from toto_house_mapper import HouseOccupancyMapper
        hm = HouseOccupancyMapper(persist_path=persist_file)
        if command == 'go_to_place' and place_goal:
            label = str(place_goal.get('label') or place_goal.get('place') or 'goal')
            gx = float(place_goal.get('x_m', 0.0))
            gy = float(place_goal.get('y_m', 0.0))
            vec = hm.vector_to_goal(gx, gy, use_astar=True)
            turn_deg = float(vec.get('turn_needed_deg', vec.get('heading_err_deg', 0.0)))
            dist_m = float(vec.get('distance_m', vec.get('dist_m', 0.0)))
            turn_dir = 'left' if turn_deg >= 0 else 'right'
            hm.save_artifacts(os.path.join(stage_dir, 'artifacts'), f'tether-preview-{label.replace(" ", "-")}')
            plan_info.update(target=label, goal_x=gx, goal_y=gy, astar_vector=vec, waypoints=len(hm.last_planned_path))
            spoken = (
                f'I am tethered so my wheels are locked, but I planned an A star path to the {label}: '
                f'{dist_m:.1f} meters away across {max(1, len(hm.last_planned_path))} waypoints, '
                f'starting with a {abs(turn_deg):.0f} degree turn {turn_dir}. Unplug me whenever you want me to drive there!'
            )
        elif command == 'return_to_dock':
            dp = hm.dock_pose or dict(x_m=0.0, y_m=0.0)
            vec = hm.vector_to_goal(float(dp.get('x_m', 0.0)), float(dp.get('y_m', 0.0)), use_astar=True)
            turn_deg = float(vec.get('turn_needed_deg', vec.get('heading_err_deg', 0.0)))
            dist_m = float(vec.get('distance_m', vec.get('dist_m', 0.0)))
            turn_dir = 'left' if turn_deg >= 0 else 'right'
            hm.save_artifacts(os.path.join(stage_dir, 'artifacts'), 'tether-preview-dock')
            plan_info.update(target='dock', astar_vector=vec, waypoints=len(hm.last_planned_path))
            on_base_now = False
            try:
                rb_path = os.path.join(stage_dir, 'artifacts', 'roomba-battery.json')
                if os.path.exists(rb_path):
                    with open(rb_path) as rbf:
                        on_base_now = bool(json.load(rbf).get('on_home_base'))
            except Exception:
                pass
            if on_base_now or dist_m < 0.25:
                spoken = 'I am already sitting right here on my Roomba Home Base charger, and my tether is on so my wheels stay locked.'
            else:
                spoken = (
                    f'I am tethered so my wheels stay still, but my A star route back to the charging dock is ready: '
                    f'{dist_m:.1f} meters away, starting with a {abs(turn_deg):.0f} degree turn {turn_dir}.'
                )
        elif command in ('explore', 'leave_dock'):
            hm.save_artifacts(os.path.join(stage_dir, 'artifacts'), 'tether-preview-curiosity')
            plan_info.update(target='curiosity_roam', waypoints=1)
            spoken = (
                'I am tethered so my wheels are locked right now, but untether me whenever you want me '
                'to roam the house freely out of curiosity or play with the cats!'
            )
    except Exception:
        if command == 'go_to_place' and place_goal:
            label = str(place_goal.get('label') or place_goal.get('place') or 'goal')
            gx = float(place_goal.get('x_m', 0.0))
            gy = float(place_goal.get('y_m', 0.0))
            dist_m = round(math.hypot(gx, gy), 2)
            plan_info.update(target=label, goal_x=gx, goal_y=gy, waypoints=1)
            spoken = f'I am tethered so my wheels are locked, but I planned a path to the {label} ({dist_m:.1f} meters away).'
    plan_info['spoken_preview'] = spoken
    return plan_info


TETHER_DOCK_RADIUS_M = 0.3048  # 1 foot from charging dock


def _tether_file_path(stage_dir):
    return os.path.join(stage_dir, 'artifacts', 'tethered-no-motion.json')


CRITICAL_CHARGER_ROOMBA_PCT = 35.0
CRITICAL_CHARGER_ROOMBA_V = 14.30


def is_docked_critical_roomba_battery(
    stage_dir='/home/robot/robot-data/auto-drive-stage',
    min_pct=CRITICAL_CHARGER_ROOMBA_PCT,
    min_v=CRITICAL_CHARGER_ROOMBA_V,
):
    """Return True if Toto is on the Home Base charger AND the Roomba battery is critically low (< min_pct or < min_v)."""
    rb_path = os.path.join(stage_dir, 'artifacts', 'roomba-battery.json')
    try:
        if os.path.exists(rb_path):
            with open(rb_path) as bf:
                rb = json.load(bf)
            if not isinstance(rb, dict):
                return False
            on_base = (
                rb.get('on_home_base') is True
                or rb.get('charging_active') is True
                or int(rb.get('charging_sources', 0) or 0) > 0
            )
            if not on_base:
                return False
            pct = rb.get('percent')
            rv = rb.get('voltage_v')
            if isinstance(pct, (int, float)) and not isinstance(pct, bool) and float(pct) < min_pct:
                return True
            if isinstance(rv, (int, float)) and not isinstance(rv, bool) and 10.0 <= float(rv) < min_v:
                return True
    except Exception:
        pass
    return False


def is_tethered(stage_dir='/home/robot/robot-data/auto-drive-stage'):
    """Return True if Toto is currently marked as tethered."""
    p = _tether_file_path(stage_dir)
    try:
        if os.path.exists(p):
            with open(p) as f:
                data = json.load(f)
            return bool(data.get('tethered', False))
    except Exception:
        pass
    return False


def get_distance_from_dock_m(stage_dir='/home/robot/robot-data/auto-drive-stage'):
    """Return Toto's distance (in meters) from the charging dock on persistent-house-map.json, or 0.0 if on/at dock."""
    map_path = os.path.join(stage_dir, 'artifacts', 'persistent-house-map.json')
    try:
        if os.path.exists(map_path):
            with open(map_path) as mf:
                mdata = json.load(mf)
            pose = mdata.get('pose') if isinstance(mdata.get('pose'), dict) else mdata
            dock = mdata.get('dock_pose') or dict(x_m=0.0, y_m=0.0)
            return round(math.hypot(
                float(pose.get('x_m', 0.0)) - float(dock.get('x_m', 0.0)),
                float(pose.get('y_m', 0.0)) - float(dock.get('y_m', 0.0)),
            ), 4)
    except Exception:
        pass
    return 0.0


def is_within_tether_dock_zone(stage_dir='/home/robot/robot-data/auto-drive-stage', max_dist_m=TETHER_DOCK_RADIUS_M):
    """Return True if Toto is within 1 foot (0.3048 m) of the dock where tethered turns & dock-reverse are permitted."""
    return get_distance_from_dock_m(stage_dir) <= max_dist_m


def _tether_reason(stage_dir='/home/robot/robot-data/auto-drive-stage'):
    p = _tether_file_path(stage_dir)
    try:
        if os.path.exists(p):
            with open(p) as f:
                data = json.load(f)
            return str(data.get('reason') or '')
    except Exception:
        pass
    return ''


def _is_tether_allowed_nav_args(stage_dir, nav_args):
    """Return True if nav_args is a bounded in-place turn or dock-departure reverse+left-turn within 1 ft of the dock."""
    if _tether_reason(stage_dir) == '24v_battery_charging':
        return False
    args_list = [str(x) for x in (nav_args or ())]
    if '--allow-tethered-dock-turn' in args_list:
        return is_within_tether_dock_zone(stage_dir)
    has_turn = '--initial-turn-deg' in args_list
    has_rev = '--initial-reverse-m' in args_list
    has_mark_dock = '--mark-start-as-dock' in args_list
    if not (has_turn or has_rev or has_mark_dock):
        return False
    for forbidden in ('--goal-x', '--goal-y', '--return-to-dock', '--follow-person'):
        if forbidden in args_list:
            return False
    try:
        max_segs = int(args_list[args_list.index('--max-segments') + 1]) if '--max-segments' in args_list else 1
        max_tot = float(args_list[args_list.index('--max-total-m') + 1]) if '--max-total-m' in args_list else 0.30
    except Exception:
        return False
    if max_segs > 2 or max_tot > 0.31:
        return False
    return is_within_tether_dock_zone(stage_dir)


def set_tether_state(stage_dir, tethered, reason='voice_command'):
    """Persist tether state in artifacts/tethered-no-motion.json and artifacts/tether-lock.json."""
    p = _tether_file_path(stage_dir)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    now_ts = time.time()
    payload = dict(tethered=bool(tethered), reason=str(reason), updated_at=now_ts)
    with open(p, 'w') as f:
        json.dump(payload, f, indent=2)
    lock_p = os.path.join(os.path.dirname(p), 'tether-lock.json')
    try:
        with open(lock_p, 'w') as lf:
            json.dump(dict(latched=bool(tethered), reason=str(reason), updated_at=now_ts), lf, indent=2)
    except Exception:
        pass
    return payload


class Battery24VChargeMonitor:
    """Detect 24V (7S Li-ion) battery charging from /run/toto-power/latest.json and auto-manage tether mode.

    Because the 24V battery continuously powers a ~22-25 W load (Jetson Orin Nano + Kinect + LiDAR + ToFs + LCD),
    unplugged operation always produces a steady downward slope (~-0.012 V/min, <= +0.016 V ADC quantization ripple).
    When the 24V charger is plugged in:
      1. Terminal voltage jumps upward by >= +0.032 V (4+ INA3221 8 mV LSBs, typically +0.060 V to +0.120 V) within 180 s, OR
      2. Voltage reaches the 7S CC/CV top-of-charge zone (>= 28.80 V), OR
      3. Over a 300 s (5-minute) window under 25 W load, voltage does not drop (v_now >= v_300s_ago - 0.008 V).
    When the 24V charger is unplugged:
      - Terminal voltage drops by >= 0.048 V below the recent charging peak/reference.
    """

    RISE_TRIGGER_V = 0.032
    UNPLUG_DROP_V = 0.048
    TOP_CHARGE_V = 28.80
    HOLD_WINDOW_S = 300.0
    RISE_WINDOW_S = 180.0
    MAX_HISTORY_S = 420.0

    def __init__(self):
        self.samples = []  # list of (ts, voltage_v)
        self.charging = False
        self.peak_v = None
        self.reason = 'discharging'

    def reset(self):
        self.samples.clear()
        self.charging = False
        self.peak_v = None
        self.reason = 'discharging'

    def update(self, stage_dir='/home/robot/robot-data/auto-drive-stage', power_json_path='/run/toto-power/latest.json', now_ts=None):
        now = float(now_ts if now_ts is not None else time.time())
        try:
            with open(power_json_path) as pf:
                pdata = json.load(pf)
            if pdata.get('valid') is False:
                return dict(charging=self.charging, reason='invalid_power_sample')
            v = float(pdata.get('battery_24v_v', pdata.get('voltage_v', 0.0)) or 0.0)
        except Exception:
            return dict(charging=self.charging, reason='no_power_telemetry')
        if not (18.0 <= v <= 30.5):
            return dict(charging=self.charging, voltage_v=round(v, 4), reason='out_of_range')

        # Hydrate prior charging latch from disk on first sample
        status_path = os.path.join(stage_dir, 'artifacts', 'battery-24v-charging.json')
        if not self.samples:
            if _tether_reason(stage_dir) == '24v_battery_charging' and is_tethered(stage_dir):
                self.charging = True
                self.peak_v = v
                self.reason = 'tether_24v_charging_latched'
            elif os.path.exists(status_path):
                try:
                    with open(status_path) as sf:
                        sdata = json.load(sf)
                    if sdata.get('charging') is True and abs(now - float(sdata.get('updated_at', 0) or 0)) <= 600.0:
                        prev_peak = float(sdata.get('peak_v', v) or v)
                        if v >= prev_peak - self.UNPLUG_DROP_V:
                            self.charging = True
                            self.peak_v = max(v, prev_peak)
                            self.reason = str(sdata.get('reason') or 'persisted_24v_charging')
                except Exception:
                    pass

        self.samples.append((now, v))
        cutoff = now - self.MAX_HISTORY_S
        while len(self.samples) > 1 and self.samples[0][0] < cutoff:
            self.samples.pop(0)

        recent_rise = [sv for ts, sv in self.samples if now - ts <= self.RISE_WINDOW_S]
        v_min_recent = min(recent_rise) if recent_rise else v
        dv_rise = round(v - v_min_recent, 4)

        hold_candidates = [sv for ts, sv in self.samples if now - ts >= self.HOLD_WINDOW_S]
        v_hold_old = hold_candidates[0] if hold_candidates else None
        dv_hold = round(v - v_hold_old, 4) if v_hold_old is not None else None

        explicit_flag = pdata.get('charging_24v')
        was_charging = self.charging

        if explicit_flag is True:
            self.charging = True
            self.reason = 'ina3221_charging_flag'
        elif v >= self.TOP_CHARGE_V:
            self.charging = True
            self.reason = f'top_of_charge_voltage ({v:.3f}V)'
        elif not self.charging and dv_rise >= self.RISE_TRIGGER_V:
            self.charging = True
            self.peak_v = v
            self.samples = [(now, v)]
            self.reason = f'voltage_rise (+{dv_rise:.3f}V from {v_min_recent:.3f}V to {v:.3f}V)'
        elif not self.charging and dv_hold is not None and dv_hold >= -0.008:
            self.charging = True
            self.peak_v = v
            self.reason = f'sustained_voltage_under_load (dv={dv_hold:+.3f}V over {self.HOLD_WINDOW_S:.0f}s at {v:.3f}V)'

        if self.charging:
            self.peak_v = v if self.peak_v is None else max(self.peak_v, v)
            # Detect charger unplug: sharp terminal voltage drop >= 48 mV below charging peak
            if explicit_flag is False or (self.peak_v is not None and (self.peak_v - v) >= self.UNPLUG_DROP_V):
                self.charging = False
                self.peak_v = None
                self.samples = [(now, v)]
                self.reason = f'charger_unplugged_drop ({v:.3f}V)'

        tether_changed = False
        if self.charging:
            if not is_tethered(stage_dir) or _tether_reason(stage_dir) != '24v_battery_charging':
                if not is_tethered(stage_dir):
                    set_tether_state(stage_dir, True, reason='24v_battery_charging')
                    tether_changed = True
        elif was_charging and not self.charging:
            if is_tethered(stage_dir) and _tether_reason(stage_dir) == '24v_battery_charging':
                set_tether_state(stage_dir, False, reason='24v_charger_unplugged')
                tether_changed = True

        out = dict(
            charging=self.charging,
            voltage_v=round(v, 4),
            peak_v=round(self.peak_v, 4) if self.peak_v is not None else None,
            dv_rise_v=dv_rise,
            dv_hold_v=dv_hold,
            reason=self.reason,
            tethered=is_tethered(stage_dir),
            tether_changed=tether_changed,
            updated_at=now,
        )
        try:
            os.makedirs(os.path.dirname(status_path), exist_ok=True)
            with open(status_path, 'w') as sf:
                json.dump(out, sf, indent=2)
        except Exception:
            pass
        return out


_BATTERY_24V_MONITOR = Battery24VChargeMonitor()


def update_24v_charging_tether(stage_dir='/home/robot/robot-data/auto-drive-stage', power_json_path='/run/toto-power/latest.json', now_ts=None):
    """Sample 24V battery voltage and automatically place Toto in tether mode when 24V battery is charging."""
    return _BATTERY_24V_MONITOR.update(stage_dir=stage_dir, power_json_path=power_json_path, now_ts=now_ts)


def _auto_set_v14_neck_preset(stage_dir, preset_name='park', command_label='auto_travel_interlock'):
    """Automatically position the V14 6-axis arm (e.g., park before wheel travel) and write v14-neck-status.json."""
    try:
        sys.path.insert(0, '/home/robot/robot-setup')
        from v14_imperial_neck_controller import V14ImperialNeckController
        nctl = V14ImperialNeckController()
        if str(preset_name).strip().lower() == 'park':
            rec = nctl.park_and_unload(move_time_ms=750)
        else:
            rec = nctl.move_to_preset(preset_name, move_time_ms=750)
        status_path = os.path.join(stage_dir, 'artifacts', 'v14-neck-status.json')
        os.makedirs(os.path.dirname(status_path), exist_ok=True)
        with open(status_path, 'w') as nf:
            json.dump({'ts': time.time(), 'command': command_label, 'target': preset_name, **rec}, nf, indent=2)
        return rec
    except Exception:
        return {}


def _run_nav_command(stage_dir, nav_args, timeout_s=90):
    """Run toto_autonomous_navigator.py with automatic FIFO READY handshake and V14 travel-park interlock."""
    try:
        update_24v_charging_tether(stage_dir)
    except Exception:
        pass
    if is_docked_critical_roomba_battery(stage_dir):
        return dict(
            nav_rc=0,
            inhibited=True,
            reason='docked_critical_roomba_battery',
            mission_file=None,
            nav_tail=['CHARGER_INHIBIT: motion blocked while on charger with critically low Roomba battery'],
        )
    if is_tethered(stage_dir) and not _is_tether_allowed_nav_args(stage_dir, nav_args):
        t_reason = _tether_reason(stage_dir)
        return dict(
            nav_rc=0,
            inhibited=True,
            reason='24v_battery_charging' if t_reason == '24v_battery_charging' else 'tethered_no_motion',
            mission_file=None,
            nav_tail=[f'TETHER_INHIBIT: motion blocked while tethered ({t_reason or "tethered"})'],
        )
    _auto_set_v14_neck_preset(stage_dir, 'park', command_label='auto_park_before_drive')
    ensure_auto_usb_sensors_daemon()
    run_root = tempfile.mkdtemp(dir=stage_dir, prefix='run-voice-')
    os.chmod(run_root, 0o700)
    state_dir = os.path.join(run_root, 'state')
    fifo_dir = os.path.join(run_root, 'fifo')
    roomba_port = '/dev/serial/by-id/usb-FTDI_FT231X_USB_UART_DN026B22-if00-port0'
    cmd = [
        'python3', '-u', f'{stage_dir}/toto_autonomous_navigator.py',
        '--port', roomba_port,
        '--pose-contract', f'{stage_dir}/camera_pose_candidate.json',
        '--base-contract', f'{stage_dir}/roomba500_base_contract.json',
        '--out', f'{stage_dir}/artifacts',
        '--state-dir', state_dir,
        '--ready-fifo', fifo_dir,
    ] + list(nav_args)
    env = os.environ.copy()
    ros_ld = '/opt/ros/humble/lib/aarch64-linux-gnu:/opt/ros/humble/lib'
    cur_ld = env.get('LD_LIBRARY_PATH', '')
    if '/opt/ros/humble/lib/aarch64-linux-gnu' not in cur_ld:
        env['LD_LIBRARY_PATH'] = f'{ros_ld}:{cur_ld}' if cur_ld else ros_ld
    ros_py = '/opt/ros/humble/local/lib/python3.10/dist-packages:/opt/ros/humble/lib/python3.10/site-packages'
    cur_py = env.get('PYTHONPATH', '')
    if '/opt/ros/humble' not in cur_py:
        env['PYTHONPATH'] = f'{ros_py}:{cur_py}' if cur_py else ros_py
    env.update(
        AMENT_PREFIX_PATH='/opt/ros/humble',
        ROS_DOMAIN_ID='19',
        ROS_LOCALHOST_ONLY='1',
        RMW_IMPLEMENTATION='rmw_cyclonedds_cpp',
    )
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    mission_file = None
    tail_lines = []
    try:
        for line in proc.stdout:
            tail_lines.append(line.rstrip())
            if len(tail_lines) > 12:
                tail_lines.pop(0)
            m = re.search(r'READY_FIFO\s+(\S+)\s+.*`READY\s+([0-9a-fA-F]+)`', line)
            if m:
                with open(m.group(1), 'w') as wf:
                    wf.write(f'READY {m.group(2)}\n')
            if line.startswith('MISSION_RESULT:'):
                mission_file = line.split(':', 1)[1].strip()
        rc = proc.wait(timeout=timeout_s)
    finally:
        for dpath, dnames, fnames in os.walk(run_root, topdown=False):
            for fn in fnames:
                try:
                    os.unlink(os.path.join(dpath, fn))
                except Exception:
                    pass
            for dn in dnames:
                try:
                    os.rmdir(os.path.join(dpath, dn))
                except Exception:
                    pass
        try:
            os.rmdir(run_root)
        except Exception:
            pass
    return dict(nav_rc=rc, mission_file=mission_file, nav_tail=tail_lines[-5:])


# Listening stays on; room conversation is not an invitation to reply.
# The explicit opt-in preserves the older ambient mode for manual rollback.
ALWAYS_ON_CHAT = os.environ.get('TOTO_ALWAYS_ON_CHAT', '0') == '1'
_QUESTION_START = re.compile(r"(?:what|where|who|why|how|when|which|is|are|can|could|do|does|did|will|would|should)\b")


try:
    from . import toto_dialogue as dialogue
except ImportError:
    import toto_dialogue as dialogue

def route_always_on(parsed, transcript, *, addressed, conversation_active=False):
    """Keep addressed chat and brief follow-ups; ignore unrelated room speech."""
    if addressed or parsed.get('wake_word_matched'):
        return parsed
    out = dict(parsed)
    norm = out.get('normalized_text') or ''
    if out.get('command') is not None:
        if out['command'] == 'stop':  # Preserve the existing bare-stop behavior.
            out.update(command='halt', query_text='', wake_detected=True)
            return out
        if out['command'] == 'quiet':
            return out
        out['command'] = None
    words = norm.split()
    text = (transcript or '').strip()
    chat = bool(words) and dialogue.should_answer(text, followup=conversation_active)
    out.update(query_text=text if chat else '', ambient=False, wake_detected=bool(chat))
    if not chat:
        out['normalized_text'] = ''  # Do not teach memories from ignored room speech.
    return out

def execute_voice_command(command, *, audio_ctl, stage_dir='/home/robot/robot-data/auto-drive-stage',
                          dry_run=False, speak_english=True, learner=None, place_goal=None, utterance='',
                          voice_direction=None):
    """Execute a recognized physical, visual, or status voice command."""
    if speak_english and hasattr(audio_ctl, 'voice_mode'):
        audio_ctl.voice_mode = 'english'
    if command == 'tether_on':
        if not dry_run:
            try:
                stop_channel.request('STOP')
            except Exception:
                pass
        st = set_tether_state(stage_dir, True, reason='voice_tether_on') if not dry_run else dict(tethered=True)
        if not dry_run:
            if speak_english:
                audio_ctl.speak_text(
                    'Got it, tether mode is on! My wheels are locked so I will stay right here in place.',
                    intro_motif='yes',
                )
            else:
                audio_ctl.play_motif('yes', level=0.06, update_eye=True)
        return dict(executed='tether_on', **st)

    if command == 'tether_off':
        st = set_tether_state(stage_dir, False, reason='voice_tether_off') if not dry_run else dict(tethered=False)
        if not dry_run:
            if speak_english:
                audio_ctl.speak_text(
                    'Awesome, tether mode is off! My wheels are unlocked and I am free to roam and come to you whenever you call.',
                    intro_motif='happy',
                )
            else:
                audio_ctl.play_motif('happy', level=0.06, update_eye=True)
        return dict(executed='tether_off', **st)

    if command == 'describe_scene':
        if dry_run:
            return dict(executed='describe_scene', dry_run=True)
        audio_ctl._set_eye('curious', duration_s=5.0)
        scene = analyze_live_scene(learner=learner, stage_dir=stage_dir)
        if learner is not None:
            learner.update_mood('scene_scan')
        if speak_english:
            audio_ctl.speak_text(scene['summary'][:580], intro_motif='curious')
        else:
            audio_ctl.play_motif('curious', level=0.06, update_eye=True)
        return dict(executed='describe_scene', **scene)

    docked_crit_now = is_docked_critical_roomba_battery(stage_dir)
    tethered_now = is_tethered(stage_dir) or docked_crit_now
    near_dock_tether_ok = is_within_tether_dock_zone(stage_dir) and not docked_crit_now
    tether_allowed_cmds = ('turn_left', 'turn_right', 'turn_around', 'back_up', 'leave_dock') if near_dock_tether_ok else ()
    if tethered_now and command in (
        'back_up', 'come_over', 'turn_left', 'turn_right', 'turn_around',
        'explore', 'leave_dock', 'return_to_dock', 'follow_me', 'go_to_place',
    ) and command not in tether_allowed_cmds:
        if command == 'come_over' and not dry_run and not docked_crit_now:
            try:
                _auto_set_v14_neck_preset(stage_dir, 'desk_stand', command_label='sidekick_tethered_look')
                subprocess.Popen(
                    ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', '22.0', '--eye', 'curious'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
        preview = plan_tethered_dry_run(
            command, stage_dir=stage_dir, place_goal=place_goal, learner=learner, dry_run=dry_run,
            voice_direction=voice_direction,
        )
        if not dry_run:
            if speak_english:
                audio_ctl.speak_text(preview['spoken_preview'][:580], intro_motif='curious')
            else:
                audio_ctl.play_motif('curious', level=0.06, update_eye=True)
        return preview

    if command == 'hello':
        if not dry_run:
            audio_ctl._set_eye('love', duration_s=4.0)
            u_low = (utterance or '').lower()
            owner = (learner.data.get('owner_name') if learner is not None else None)
            who = f' {owner}' if owner else ''
            turn_idx = int(time.time()) % 4
            if any(w in u_low for w in ("what's up", 'whats up', 'wassup', 'sup')):
                replies = (
                    f"Not much{who}! Just hanging out here and keeping an eye on the room. What's going on with you?",
                    f"Hey{who}! Not a whole lot, just chilling here. What are you up to?",
                    f"Just relaxing and seeing if Mochi or Bonez wander by! How's it going?",
                    f"Not too much! Always glad when you stop by to talk. What's on your mind?",
                )
            elif re.search(r'\byo\b', u_low):
                replies = (
                    f"Yo{who}! Good to hear your voice. What's happening?",
                    f"Yo! What are we getting into today?",
                    f"Hey, yo{who}! How's it going?",
                    f"Yo! Right here with you—what's going on?",
                )
            elif any(w in u_low for w in ('how are you', "how's it going", 'how is it going')):
                replies = (
                    f"I'm doing really well, thanks for asking! Just happy to have some company. How's your day going?",
                    f"Doing great! Honestly just enjoying hanging out with you. How are you holding up?",
                    f"I'm feeling really good today! How are things going with you?",
                    f"Can't complain at all! How's your day been so far?",
                )
            else:
                replies = (
                    f"Hey there{who}! Good to hear from you. How's your day going?",
                    f"Hi{who}! I was hoping we'd get to chat. What's on your mind?",
                    f"Hey{who}! Always nice when you say hi. What are you working on?",
                    f"Hey! Good to see you. How are things going?",
                )
            hello_msg = replies[turn_idx % len(replies)]
            if speak_english:
                audio_ctl.speak_text(hello_msg, intro_motif='hello')
            else:
                audio_ctl.play_motif('hello', level=0.06, update_eye=True)
            subprocess.Popen(
                ['python3', f'{stage_dir}/kinect_neck_controller.py', '--gesture', 'nod_yes'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        return dict(executed='hello', tethered=tethered_now)

    if command == 'shake_head':
        if not dry_run:
            subprocess.run(['python3', f'{stage_dir}/kinect_neck_controller.py', '--gesture', 'shake_no'],
                           capture_output=True, timeout=20)
            audio_ctl.play_motif('no', level=0.06, update_eye=True)
        return dict(executed='shake_head', tethered=tethered_now)

    if command == 'look_up':
        if not dry_run:
            subprocess.run(['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', '30.0', '--eye', 'curious'],
                           capture_output=True, timeout=20)
            if speak_english:
                audio_ctl.speak_text('There we go—looking right up at you!', intro_motif='curious')
            else:
                audio_ctl.play_motif('curious', level=0.06, update_eye=True)
        return dict(executed='look_up', target_deg=30.0)

    if command == 'look_down':
        if not dry_run:
            subprocess.run(['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', '-27.5', '--eye', 'curious'],
                           capture_output=True, timeout=20)
            if speak_english:
                audio_ctl.speak_text('Checking down on the floor.', intro_motif='curious')
            else:
                audio_ctl.play_motif('curious', level=0.06, update_eye=True)
        return dict(executed='look_down', target_deg=-27.5)

    if command == 'play_with_cats':
        if dry_run:
            return dict(executed='play_with_cats', dry_run=True, tethered=tethered_now)
        audio_ctl._set_eye('curious', duration_s=8.0)
        audio_ctl.play_motif('cat_chirp', level=0.07, update_eye=False)
        cat_det = CatPlayDetector()
        cat_names = (learner.data.get('cats') if learner is not None else None) or []
        kitty_label = cat_names[0] if len(cat_names) == 1 else (' or '.join(cat_names[:2]) if cat_names else 'kitty')

        found_cat = None
        found_rgb = None
        probe_neck = -10.0
        for deg in (-10.0, -18.0, -2.0):
            probe_neck = deg
            subprocess.run(
                ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', f'{deg:.1f}', '--eye', 'curious'],
                capture_output=True, timeout=12,
            )
            snap1 = capture_kinect_rgbd_and_scan(timeout_s=0.45)
            time.sleep(0.16)
            snap2 = capture_kinect_rgbd_and_scan(timeout_s=0.45)
            rgb2 = snap2.get('rgb') or snap1.get('rgb')
            depth2 = snap2.get('depth') or snap1.get('depth')
            if rgb2 is not None:
                res_c = cat_det.detect_cat(rgb2, depth_bytes=depth2, prev_rgb_bytes=snap1.get('rgb'))
                if res_c.get('cat_detected'):
                    found_cat = res_c
                    found_rgb = rgb2
                    break

        # If untethered (or tethered within 1 ft of dock) and no cat directly ahead, gently scan the room in place
        scan_turns = 0
        if found_cat is None and (not tethered_now or near_dock_tether_ok):
            for _ in range(4):
                scan_turns += 1
                _run_nav_command(
                    stage_dir,
                    ['--max-segments', '1', '--max-total-m', '0.25', '--initial-turn-deg', '45.0',
                     '--speed-mm-s', '110', '--m18-soft-stop-v', '17.40', '--allow-tethered-dock-turn'],
                    timeout_s=30,
                )
                snap1 = capture_kinect_rgbd_and_scan(timeout_s=0.45)
                time.sleep(0.15)
                snap2 = capture_kinect_rgbd_and_scan(timeout_s=0.45)
                rgb2 = snap2.get('rgb') or snap1.get('rgb')
                if rgb2 is not None:
                    res_c = cat_det.detect_cat(rgb2, depth_bytes=snap2.get('depth'), prev_rgb_bytes=snap1.get('rgb'))
                    if res_c.get('cat_detected'):
                        found_cat = res_c
                        found_rgb = rgb2
                        break

        if found_cat is not None and found_cat.get('best_cat'):
            bc = found_cat['best_cat']
            servo_res = servo_cat_play_in_place(
                stage_dir=stage_dir,
                cat_info=found_cat,
                audio_ctl=audio_ctl,
                learner=learner,
                current_neck_deg=probe_neck,
                dry_run=dry_run,
            )
            if not tethered_now or near_dock_tether_ok:
                cx = float(bc.get('center_x', 0.50))
                yaw_err = round((0.50 - cx) * 52.0, 1)
                if abs(yaw_err) >= 5.0:
                    _run_nav_command(
                        stage_dir,
                        ['--max-segments', '1', '--max-total-m', '0.25', '--initial-turn-deg', f'{yaw_err:.1f}',
                         '--speed-mm-s', '105', '--m18-soft-stop-v', '17.40', '--allow-tethered-dock-turn'],
                        timeout_s=25,
                    )
                if not tethered_now and float(bc.get('dist_m', 1.0)) > 1.05:
                    _run_nav_command(
                        stage_dir,
                        ['--max-segments', '1', '--max-total-m', '0.30', '--step-m', '0.30',
                         '--speed-mm-s', '110', '--m18-soft-stop-v', '17.42'],
                        timeout_s=25,
                    )
            try:
                if found_rgb is not None:
                    cat_ppm = os.path.join(stage_dir, 'artifacts', 'latest-cat-play.ppm')
                    with open(cat_ppm, 'wb') as cf:
                        cf.write(b'P6\n640 480\n255\n' + found_rgb)
            except Exception:
                pass
            matched_cat = learner.identify_cat(bc) if learner is not None else None
            if matched_cat:
                bc['cat_name'] = matched_cat['name']
            if speak_english:
                if matched_cat:
                    msg = f'Ooh, hey {matched_cat["name"]}! Look at you right there! Pspsps, {matched_cat["name"]}, come say hi!'
                else:
                    msg = f'Ooh, hey {kitty_label}! I see you right over there! Pspsps, want to come play?'
                audio_ctl.speak_text(msg, intro_motif='cat_chirp')
            else:
                audio_ctl.play_motif('playful', level=0.07, update_eye=True)
            return dict(
                executed='play_with_cats',
                cat_detected=True,
                tethered=tethered_now,
                scan_turns=scan_turns,
                cat=bc,
                servo=servo_res,
            )

        # Playful peek-a-boo head & eye wiggle to entice any nearby cats hiding out of frame
        eye_override_path = os.path.join(stage_dir, 'artifacts', 'eye-override.json')
        for gx, n_deg in ((-0.65, -14.0), (0.65, -4.0), (0.0, 12.0)):
            try:
                with open(eye_override_path, 'w') as ef:
                    json.dump({'state': 'curious', 'gaze_x': gx, 'gaze_y': -0.35, 'until': time.time() + 4.0}, ef)
            except Exception:
                pass
            subprocess.run(
                ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', f'{n_deg:.1f}', '--eye', 'curious'],
                capture_output=True, timeout=10,
            )
        if learner is not None:
            learner.update_mood('cat_play')
        if speak_english:
            msg = (
                f'Pspsps, {kitty_label}, where are you hiding? I looked all around the floor, '
                f'but they must be napping somewhere cozy.'
            )
            audio_ctl.speak_text(msg, intro_motif='cat_chirp')
        else:
            audio_ctl.play_motif('cat_chirp', level=0.07, update_eye=True)
        return dict(executed='play_with_cats', cat_detected=False, tethered=tethered_now, scan_turns=scan_turns)

    if command in ('talk_to_me', 'be_curious'):
        if dry_run:
            return dict(executed=command, dry_run=True, tethered=tethered_now)
        if learner is not None:
            learner.data['curiosity_enabled'] = True
            learner.update_mood('curious_scan')
            learner.save()
        cat_spotted = None
        if command == 'be_curious':
            # First do a quick curious floor glance for the cats before looking up for the user
            audio_ctl.play_motif('cat_chirp', level=0.06, update_eye=False)
            subprocess.run(
                ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', '-10.0', '--eye', 'curious'],
                capture_output=True, timeout=12,
            )
            s1 = capture_kinect_rgbd_and_scan(timeout_s=0.40)
            time.sleep(0.14)
            s2 = capture_kinect_rgbd_and_scan(timeout_s=0.40)
            rgb_c = s2.get('rgb') or s1.get('rgb')
            if rgb_c is not None:
                c_res = CatPlayDetector().detect_cat(rgb_c, depth_bytes=s2.get('depth'), prev_rgb_bytes=s1.get('rgb'))
                if c_res.get('cat_detected'):
                    cat_spotted = c_res['best_cat']
                    servo_cat_play_in_place(
                        stage_dir=stage_dir, cat_info=c_res, audio_ctl=audio_ctl,
                        learner=learner, current_neck_deg=-10.0, dry_run=dry_run,
                    )

        # Now look up to find the user's face and start a conversation!
        face_res = execute_voice_command(
            'find_face',
            audio_ctl=audio_ctl,
            stage_dir=stage_dir,
            dry_run=dry_run,
            speak_english=False,
            learner=learner,
        )
        dist_m = None
        if face_res.get('face') and isinstance(face_res['face'].get('best_face'), dict):
            bf = face_res['face']['best_face']
            dist_m = round(max(0.55, min(2.80, 95.0 / max(24.0, float(bf.get('w', 60))))), 2)
        if speak_english:
            if learner is not None:
                opener = learner.proactive_social_greeting(dist_m=dist_m, tethered=tethered_now)
            else:
                opener = "Hey there! I was just looking around for you. How's your day going?"
            if not face_res.get('face_locked'):
                opener = "Hey! I can hear you, where are you standing? Tell me how your day's going!"
            audio_ctl.speak_text(opener, intro_motif='happy')
        else:
            audio_ctl.play_motif('happy', level=0.07, update_eye=True)
        return dict(
            executed=command,
            curiosity_enabled=True,
            tethered=tethered_now,
            cat_spotted=cat_spotted,
            face_search=face_res,
        )

    if command == 'find_face':
        if dry_run:
            return dict(executed='find_face', dry_run=True)
        audio_ctl._set_eye('curious', duration_s=8.0)
        if speak_english:
            audio_ctl.speak_text('Looking for your face.', intro_motif='curious')
        else:
            audio_ctl.play_motif('curious', level=0.06, update_eye=True)

        detector = FrontalGazeDetector()
        pref_neck = 18.0
        pref_dir = 1
        if learner is not None:
            try:
                priors = learner.data.get('priors') or {}
                pref_neck = float(priors.get('preferred_face_neck_deg', 18.0))
                pref_dir = 1 if int(priors.get('preferred_face_turn_dir', 1)) >= 0 else -1
            except Exception:
                pass
        second_probe = 18.0 if abs(pref_neck - 29.5) < 4.5 else pref_neck
        probe_angles = (29.5, second_probe) if abs(29.5 - second_probe) >= 4.0 else (29.5, 18.0)
        current_neck_deg = 29.5
        found_res = None
        found_rgb = None
        fallback_candidate = None
        scan_steps = 0

        # 1. Check forward view at standing height (+29.5 deg) first, then seated height (+18.0 deg)
        for probe_deg in probe_angles:
            current_neck_deg = probe_deg
            subprocess.run(
                ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', f'{probe_deg:.1f}', '--eye', 'curious'],
                capture_output=True, timeout=15,
            )
            rgb = capture_single_kinect_rgb(timeout_s=0.80)
            if rgb is not None:
                res = detector.detect_looking_face(rgb, allow_profile=True, allow_skin_fallback=False)
                if res.get('looking'):
                    # At lower neck angles, require eye verification or upper-frame center so torso/shorts don't false-trigger
                    bf_cand = res.get('best_face') or {}
                    if probe_deg >= 25.0 or res.get('eyes_detected', 0) >= 1 or float(bf_cand.get('center_y', 0.5)) <= 0.36:
                        found_res = res
                        found_rgb = rgb
                        break
                    elif fallback_candidate is None:
                        fallback_candidate = (res, rgb, probe_deg)
                if probe_deg >= 25.0:
                    fb = detector.detect_looking_face(rgb, allow_profile=True, allow_skin_fallback=True)
                    if fb.get('looking') and fallback_candidate is None:
                        fallback_candidate = (fb, rgb, probe_deg)

        # 2. If not directly in front AND (untethered or within 1 ft of dock), rotate in 50-degree increments
        if found_res is None and (not tethered_now or near_dock_tether_ok):
            current_neck_deg = round(max(12.0, min(26.0, pref_neck)), 1)
            subprocess.run(
                ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', f'{current_neck_deg:.1f}', '--eye', 'curious'],
                capture_output=True, timeout=15,
            )
            step_turn_deg = 50.0 * pref_dir
            for step_i in range(7):
                scan_steps += 1
                _run_nav_command(
                    stage_dir,
                    ['--max-segments', '1', '--max-total-m', '0.30', '--initial-turn-deg', f'{step_turn_deg:.1f}',
                     '--speed-mm-s', '120', '--m18-soft-stop-v', '17.40', '--allow-tethered-dock-turn'],
                    timeout_s=35,
                )
                rgb = capture_single_kinect_rgb(timeout_s=0.80)
                if rgb is not None:
                    res = detector.detect_looking_face(rgb, allow_profile=True, allow_skin_fallback=False)
                    if res.get('looking'):
                        found_res = res
                        found_rgb = rgb
                        break
                    fb = detector.detect_looking_face(rgb, allow_profile=True, allow_skin_fallback=True)
                    if fb.get('looking'):
                        found_res = fb
                        found_rgb = rgb
                        break

        if found_res is None and fallback_candidate is not None:
            found_res, found_rgb, current_neck_deg = fallback_candidate

        # 3. Visually servo Roomba yaw (if untethered or within 1 ft of dock) and Kinect neck pitch + LCD eye gaze offset
        centered_yaw_deg = 0.0
        final_neck_deg = current_neck_deg
        if found_res is not None and found_res.get('best_face'):
            bf = found_res['best_face']
            cx = float(bf.get('center_x', 0.50))
            cy = float(bf.get('center_y', 0.45))
            yaw_err_deg = round((0.50 - cx) * 57.0, 1)
            if abs(yaw_err_deg) >= 3.5 and (not tethered_now or near_dock_tether_ok):
                sign = 1.0 if yaw_err_deg > 0 else -1.0
                centered_yaw_deg = round(sign * max(5.0, min(45.0, abs(yaw_err_deg))), 1)
                _run_nav_command(
                    stage_dir,
                    ['--max-segments', '1', '--max-total-m', '0.30',
                     '--initial-turn-deg', f'{centered_yaw_deg:.1f}',
                     '--speed-mm-s', '115', '--m18-soft-stop-v', '17.40', '--allow-tethered-dock-turn'],
                    timeout_s=30,
                )
            pitch_err_deg = round((0.45 - cy) * 38.0, 1)
            final_neck_deg = round(max(-5.0, min(30.0, current_neck_deg + pitch_err_deg)), 1)
            subprocess.run(
                ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', f'{final_neck_deg:.1f}', '--eye', 'love'],
                capture_output=True, timeout=15,
            )
            servo_face_gaze_in_place(
                stage_dir=stage_dir,
                rgb_bytes=found_rgb,
                gaze_detector=detector,
                learner=learner,
                current_neck_deg=final_neck_deg,
                dry_run=dry_run,
            )
            post_rgb = capture_single_kinect_rgb(timeout_s=0.80)
            if post_rgb is not None:
                found_rgb = post_rgb
            try:
                if found_rgb is not None:
                    lock_ppm = os.path.join(stage_dir, 'artifacts', 'latest-face-lock.ppm')
                    with open(lock_ppm, 'wb') as lf:
                        lf.write(b'P6\n640 480\n255\n' + found_rgb)
            except Exception:
                pass
            if learner is not None:
                try:
                    learner.record_face_lock(
                        neck_deg=final_neck_deg,
                        centered_yaw_deg=centered_yaw_deg,
                        scan_steps=scan_steps,
                        face_box=bf,
                    )
                except Exception:
                    pass
            audio_ctl._set_eye('love', duration_s=6.0)
            if speak_english:
                owner_name = (learner.data.get('owner_name') if learner is not None else None)
                greeting = f'There you are, {owner_name}! I am looking right at you.' if owner_name else 'There you are! I am looking right at you.'
                audio_ctl.speak_text(greeting, intro_motif='happy')
            else:
                audio_ctl.play_motif('happy', level=0.07, update_eye=True)
            return dict(
                executed='find_face',
                face_locked=True,
                tethered=tethered_now,
                scan_steps=scan_steps,
                face=found_res,
                centered_yaw_deg=centered_yaw_deg,
                final_neck_deg=final_neck_deg,
            )

        # If no face detected after scan, leave neck up at eye level
        subprocess.run(
            ['python3', f'{stage_dir}/kinect_neck_controller.py', '--deg', '28.0', '--eye', 'curious'],
            capture_output=True, timeout=15,
        )
        if speak_english:
            audio_ctl.speak_text('I looked up for you, but the lighting is a bit dim to see your face clearly.', intro_motif='curious')
        else:
            audio_ctl.play_motif('curious', level=0.06, update_eye=True)
        return dict(executed='find_face', face_locked=False, scan_steps=scan_steps, final_neck_deg=28.0)

    if command in ('stop', 'quiet'):
        if not dry_run:
            try:
                from voice_attention import stop_all_turns
                stop_all_turns()
            except Exception:
                pass
            try:
                sys.path.insert(0, '/home/robot/robot-setup/dashboard')
                import stop_channel
                stop_channel.request('STOP')
            except Exception:
                pass
            for pat in ('[t]oto_autonomous_navigator.py', '[l]ive_sensor_autonomous_step.py', '[a]uto_drive_explorer.py'):
                try:
                    subprocess.run(['pkill', '-f', pat], capture_output=True, timeout=2)
                except Exception:
                    pass
            try:
                import serial
                s = serial.Serial('/dev/roomba', 115200, timeout=0.2)
                s.write(bytes([128, 131, 145, 0, 0, 0, 0, 128]))
                s.close()
            except Exception:
                pass
            try:
                subprocess.run(['pkill', '-f', 'aplay.*M1A'], capture_output=True, timeout=2)
            except Exception:
                pass
            if hasattr(audio_ctl, '_set_eye'):
                audio_ctl._set_eye('blink', duration_s=3.0)
        return dict(executed=command, quiet=True)

    if command == 'battery':
        ULTIMATE_BATTERY_DEAD_V = 23.00
        M18_FULL_V = 29.40
        voltage_v = None
        pct = None
        try:
            with open('/run/toto-power/latest.json') as pf:
                pdata = json.load(pf)
            voltage_v = round(float(pdata.get('voltage_v', 0.0)), 2)
            pct = max(0, min(100, int(round((voltage_v - ULTIMATE_BATTERY_DEAD_V) / (M18_FULL_V - ULTIMATE_BATTERY_DEAD_V) * 100.0))))
        except Exception:
            pass
        roomba_bat = _probe_roomba_passive_battery(stage_dir=stage_dir, dry_run=dry_run)
        if not dry_run:
            if voltage_v is not None:
                r_note = ''
                if isinstance(roomba_bat, dict) and roomba_bat.get('ok'):
                    r_pct = int(round(float(roomba_bat.get('percent', 0.0))))
                    r_v = float(roomba_bat.get('voltage_v', 0.0))
                    r_ma = int(roomba_bat.get('current_ma', 0))
                    chg_str = f'charging at plus {r_ma} milliamps' if r_ma > 10 else 'on standby'
                    r_note = f' My Roomba base battery is at {r_pct} percent, {r_v:.1f} volts, {chg_str}.'
                audio_ctl.speak_text(
                    f'My M 18 battery is at {voltage_v:.1f} volts, about {pct} percent charge above my 17.3 volt ultimate shutoff.{r_note}',
                    intro_motif='happy' if pct >= 35 else 'battery',
                )
            else:
                audio_ctl.speak_text('My battery telemetry is currently unavailable.', intro_motif='curious')
        return dict(
            executed='battery',
            voltage_v=voltage_v,
            percent=pct,
            ultimate_battery_dead_v=ULTIMATE_BATTERY_DEAD_V,
            roomba_battery=roomba_bat,
        )

    if command == 'scan_now':
        scan_res = run_stationary_scan_and_localize(
            stage_dir=stage_dir,
            sweep_neck=True,
            audio_ctl=audio_ctl,
            learner=learner,
            dry_run=dry_run,
        )
        if not dry_run:
            if speak_english:
                audio_ctl.speak_text(
                    scan_res.get('summary', 'I finished scanning the room and localized my position on the house map.'),
                    intro_motif='happy',
                )
            else:
                audio_ctl.play_motif('happy', level=0.07, update_eye=True)
        return dict(executed='scan_now', **scan_res)

    if command == 'sentry_watch':
        sentry_res = run_docked_sentry_sweep(
            stage_dir=stage_dir,
            audio_ctl=audio_ctl,
            learner=learner,
            dry_run=dry_run,
            enable_mode=True,
        )
        if not dry_run:
            if speak_english:
                audio_ctl.speak_text(
                    sentry_res.get('summary', 'Sentry pet watch mode is active! I am keeping an eye out for Mochi and Bonez from my dock.'),
                    intro_motif='curious',
                )
            else:
                audio_ctl.play_motif('cat_chirp', level=0.07, update_eye=True)
        return dict(executed='sentry_watch', **sentry_res)

    if command in ('neck_park', 'neck_high', 'neck_landscape', 'neck_portrait', 'neck_desk_stand', 'neck_k2so_tilt'):
        preset_map = {
            'neck_park': ('park', 'Tucking my V 14 Imperial arm into park pose, eighteen millimeters below the top deck.'),
            'neck_high': ('high_reach', 'Raising my V 14 Imperial arm to high reach stance.'),
            'neck_landscape': ('landscape', 'Setting my V 14 Imperial arm to K 2 S O conversational stance.'),
            'neck_portrait': ('portrait', 'Setting my V 14 Imperial arm to portrait MagSafe stance.'),
            'neck_desk_stand': ('desk_stand', 'Raising my V 14 Imperial arm to eye level desk stand pose.'),
            'neck_k2so_tilt': ('k2so_skeptical_tilt', 'Executing Imperial K 2 S O head tilt.'),
        }
        target_key, spoken_msg = preset_map[command]
        neck_rec = {}
        try:
            sys.path.insert(0, '/home/robot/robot-setup')
            from v14_imperial_neck_controller import V14ImperialNeckController
            nctl = V14ImperialNeckController()
            if target_key == 'k2so_skeptical_tilt':
                steps = nctl.play_k2so_motif(target_key)
                neck_rec = steps[-1] if steps else {}
            else:
                neck_rec = nctl.move_to_preset(target_key, move_time_ms=850)
            status_path = os.path.join(stage_dir, 'artifacts', 'v14-neck-status.json')
            os.makedirs(os.path.dirname(status_path), exist_ok=True)
            with open(status_path, 'w') as nf:
                json.dump({'ts': time.time(), 'command': command, 'target': target_key, **neck_rec}, nf, indent=2)
        except Exception as exc:
            neck_rec = {'error': str(exc)}
        if not dry_run:
            if speak_english:
                audio_ctl.speak_text(spoken_msg, intro_motif='curious' if command == 'neck_k2so_tilt' else 'happy')
            else:
                audio_ctl.play_motif('curious' if command == 'neck_k2so_tilt' else 'happy', level=0.07, update_eye=True)
        return dict(executed=command, target=target_key, **neck_rec)

    if command == 'sound_direction':
        from toto_audio_io import probe_kinect_tdoa_direction
        tdoa = (
            dict(ok=True, azimuth_deg=18.5, confidence=0.84, lag_samples=2.1, rms=190.0)
            if dry_run
            else probe_kinect_tdoa_direction(duration_s=0.65)
        )
        az = float(tdoa.get('azimuth_deg', 0.0))
        nav_res = None
        if not dry_run and not is_tethered(stage_dir) and tdoa.get('ok') and abs(az) >= 22.0:
            bounded_turn = max(-45.0, min(45.0, az))
            nav_res = _run_nav_command(
                stage_dir,
                [
                    '--max-segments', '1',
                    '--max-total-m', '0.25',
                    '--initial-turn-deg', f'{bounded_turn:.1f}',
                    '--speed-mm-s', '135',
                    '--m18-soft-stop-v', '17.42',
                    '--allow-tethered-dock-turn',
                ],
                timeout_s=25,
            )
        neck_rec = {}
        try:
            sys.path.insert(0, '/home/robot/robot-setup')
            from v14_imperial_neck_controller import V14ImperialNeckController
            nctl = V14ImperialNeckController()
            neck_rec = nctl.aim_head_at_azimuth(az)
            status_path = os.path.join(stage_dir, 'artifacts', 'v14-neck-status.json')
            os.makedirs(os.path.dirname(status_path), exist_ok=True)
            with open(status_path, 'w') as nf:
                json.dump({
                    'ts': time.time(),
                    'command': 'sound_direction',
                    'target': 'tdoa_azimuth',
                    'tdoa': tdoa,
                    **neck_rec,
                }, nf, indent=2)
        except Exception as exc:
            neck_rec = {'error': str(exc)}
        summary = (
            f"Acoustic 4-mic TDOA locked at {az:+.1f} degrees (confidence {float(tdoa.get('confidence', 0.0)):.2f}) — "
            f"V 14 Imperial head aimed to {neck_rec.get('pose_deg', (0, 65, 25, -48, 0, 90))}."
        )
        if not dry_run and audio_ctl is not None:
            if speak_english:
                audio_ctl.speak_text(summary, intro_motif='curious')
            else:
                audio_ctl.play_motif('curious', level=0.07, update_eye=True)
        return dict(executed='sound_direction', tdoa=tdoa, neck=neck_rec, nav=nav_res, summary=summary)

    if command == 'desk_assistant':
        # 1. Park V14 arm before driving
        park_rec = _auto_set_v14_neck_preset(stage_dir, 'park', command_label='desk_assistant_park')
        nav_res = None
        desk_goal = None
        try:
            hm_file = os.path.join(stage_dir, 'artifacts', 'persistent-house-map.json')
            if os.path.exists(hm_file):
                with open(hm_file) as hf:
                    hmd = json.load(hf)
                places = hmd.get('places') or hmd.get('named_places') or {}
                if 'desk' in places and isinstance(places['desk'], dict):
                    desk_goal = places['desk']
        except Exception:
            pass
        if not dry_run and not is_tethered(stage_dir):
            if desk_goal and 'x_m' in desk_goal and 'y_m' in desk_goal:
                nav_res = _run_nav_command(
                    stage_dir,
                    [
                        '--goal-x', f"{float(desk_goal['x_m']):.3f}",
                        '--goal-y', f"{float(desk_goal['y_m']):.3f}",
                        '--goal-label', 'desk',
                        '--max-segments', '6',
                        '--max-total-m', '2.80',
                    ],
                    timeout_s=75,
                )
            else:
                nav_res = _run_nav_command(
                    stage_dir,
                    ['--max-segments', '1', '--step-m', '0.50', '--max-total-m', '0.52'],
                    timeout_s=30,
                )
        # 2. Upon arrival, raise V14 Imperial arm to desk_stand pose [0, 110, -5, -90, 0, 90] and lock onto face
        stand_rec = _auto_set_v14_neck_preset(stage_dir, 'desk_stand', command_label='desk_assistant_stand')
        face_res = None
        if not dry_run:
            try:
                face_res = servo_face_gaze_in_place(stage_dir=stage_dir, audio_ctl=audio_ctl, dry_run=dry_run)
            except Exception:
                pass
        summary = (
            'Desk Assistant Mode active: parked V 14 arm for travel, arrived at desk position, '
            'and raised MagSafe iPhone mount to eye-level desk stand pose [0, 110, -5, -90, 0, 90].'
        )
        if not dry_run and audio_ctl is not None:
            if speak_english:
                audio_ctl.speak_text(
                    'I am at your desk with my V 14 Imperial MagSafe stand raised to eye level.',
                    intro_motif='happy',
                )
            else:
                audio_ctl.play_motif('happy', level=0.07, update_eye=True)
        return dict(
            executed='desk_assistant',
            park_pose=park_rec.get('pose_deg'),
            stand_pose=stand_rec.get('pose_deg'),
            desk_goal=desk_goal,
            nav=nav_res,
            face=face_res,
            summary=summary,
        )

    if command == 'self_check':
        report = run_self_diagnostics_and_repair(
            stage_dir=stage_dir,
            auto_repair=not dry_run,
            learner=learner,
            dry_run=dry_run,
        )
        if not dry_run:
            audio_ctl._set_eye('happy' if report.get('all_ok') else 'curious', duration_s=5.0)
            if speak_english:
                audio_ctl.speak_text(
                    report.get('summary', 'I finished my self check.'),
                    intro_motif='happy' if report.get('all_ok') else 'curious',
                )
            else:
                audio_ctl.play_motif('happy' if report.get('all_ok') else 'curious', level=0.07, update_eye=True)
        return dict(executed='self_check', **report)

    if command == 'set_dock':
        dock_pose = dict(x_m=0.0, y_m=0.0, yaw_deg=0.0)
        if not dry_run:
            try:
                sys.path.insert(0, stage_dir)
                from toto_house_mapper import HouseOccupancyMapper
                persist_file = os.path.join(stage_dir, 'artifacts', 'persistent-house-map.json')
                boot_id = ''
                try:
                    with open('/proc/sys/kernel/random/boot_id') as bf:
                        boot_id = bf.read().strip()
                except Exception:
                    pass
                hm = HouseOccupancyMapper(persist_path=persist_file, boot_id=boot_id)
                dock_pose = hm.mark_dock_here(source='voice_set_dock', reset_origin=True)
                hm.save_artifacts(os.path.join(stage_dir, 'artifacts'), 'set-dock')
            except Exception:
                pass
            if learner is not None:
                try:
                    learner.data.setdefault('places', {})['dock'] = dict(
                        label='dock', x_m=0.0, y_m=0.0, yaw_deg=0.0, ts=time.time()
                    )
                    learner.save()
                except Exception:
                    pass
            if speak_english:
                audio_ctl.speak_text(
                    'Got it! I have pinned my Roomba charging dock at zero, zero on my house map.',
                    intro_motif='happy',
                )
            else:
                audio_ctl.play_motif('happy', level=0.06, update_eye=True)
        return dict(executed='set_dock', dock_pose=dock_pose)

    if command in (
        'back_up', 'come_over', 'turn_left', 'turn_right', 'turn_around',
        'explore', 'leave_dock', 'return_to_dock', 'follow_me', 'go_to_place',
    ):
        if dry_run:
            return dict(executed=command, dry_run=True, place_goal=place_goal)
        timeout_s = 105
        on_base_start = False
        try:
            rb_file = os.path.join(stage_dir, 'artifacts', 'roomba-battery.json')
            if os.path.exists(rb_file):
                with open(rb_file) as rbf:
                    on_base_start = bool(json.load(rbf).get('on_home_base'))
        except Exception:
            on_base_start = False
        phone_mounted = bool(learner and learner.data.get('phone_attached'))
        if phone_mounted and command in ('come_over', 'follow_me', 'go_to_place', 'explore'):
            _auto_set_v14_neck_preset(stage_dir, 'park', command_label=f'{command}_travel_park')

        if command == 'back_up':
            # When backing off the dock, always reverse < 1 ft (0.25 m) and turn left (+90 deg)
            if near_dock_tether_ok:
                nav_args = [
                    '--max-segments', '2', '--max-total-m', '0.28',
                    '--initial-reverse-m', '0.25', '--initial-turn-deg', '90.0',
                    '--speed-mm-s', '120', '--m18-soft-stop-v', '17.40',
                    '--allow-tethered-dock-turn', '--save-rgb',
                ]
            else:
                nav_args = ['--max-segments', '1', '--max-total-m', '0.30', '--initial-reverse-m', '0.25', '--speed-mm-s', '120', '--m18-soft-stop-v', '17.40', '--save-rgb']
        elif command == 'come_over':
            b_side = (voice_direction or {}).get('bearing') if isinstance(voice_direction, dict) and voice_direction.get('ok') else None
            az_deg = (voice_direction or {}).get('azimuth_deg') if isinstance(voice_direction, dict) and voice_direction.get('ok') else None
            if speak_english:
                if b_side in ('left', 'right'):
                    audio_ctl.speak_text(f'I hear you on my {b_side}! Looking for you and coming right to your side!', intro_motif='happy')
                else:
                    audio_ctl.speak_text('I hear you! Looking for you and coming right to your side!', intro_motif='happy')
            nav_args = ['--max-segments', '6', '--max-total-m', '2.40', '--step-m', '0.55', '--speed-mm-s', '160', '--m18-soft-stop-v', '17.42', '--follow-person', '--restore-look-up', '--save-rgb']
            if on_base_start:
                nav_args.extend(['--mark-start-as-dock', '--initial-reverse-m', '0.25', '--initial-turn-deg', '90.0'])
            elif isinstance(az_deg, (int, float)) and abs(float(az_deg)) >= 12.0:
                turn_init = round(-max(-45.0, min(45.0, float(az_deg))), 1)
                nav_args.extend(['--initial-turn-deg', f'{turn_init:.1f}'])
            timeout_s = 135
        elif command == 'explore':
            nav_args = ['--max-segments', '12', '--max-total-m', '4.80', '--step-m', '0.65', '--speed-mm-s', '165', '--restore-look-up', '--save-rgb']
            if on_base_start:
                nav_args.extend(['--mark-start-as-dock', '--initial-reverse-m', '0.25', '--initial-turn-deg', '90.0'])
        elif command == 'leave_dock':
            if tethered_now:
                if speak_english:
                    audio_ctl.speak_text('Backing off my charging dock less than one foot and turning to the left while tethered.', intro_motif='happy')
                nav_args = [
                    '--max-segments', '2', '--max-total-m', '0.28',
                    '--initial-reverse-m', '0.25', '--initial-turn-deg', '90.0',
                    '--speed-mm-s', '125', '--m18-soft-stop-v', '17.40',
                    '--mark-start-as-dock', '--allow-tethered-dock-turn', '--restore-look-up', '--save-rgb',
                ]
            else:
                if speak_english:
                    audio_ctl.speak_text('Pinning my charging dock, reversing, turning left, and heading out to explore.', intro_motif='happy')
                nav_args = [
                    '--max-segments', '12', '--max-total-m', '5.00', '--step-m', '0.65',
                    '--initial-reverse-m', '0.25', '--initial-turn-deg', '90.0',
                    '--speed-mm-s', '165', '--mark-start-as-dock', '--restore-look-up', '--save-rgb',
                ]
        elif command == 'return_to_dock':
            if speak_english:
                audio_ctl.speak_text('Heading back to my charging dock now.', intro_motif='curious')
            nav_args = ['--max-segments', '40', '--max-total-m', '12.0', '--step-m', '0.65', '--speed-mm-s', '165', '--return-to-dock', '--restore-look-up', '--save-rgb']
            timeout_s = 240
        elif command == 'follow_me':
            if speak_english:
                audio_ctl.speak_text('Staying right by your side! I will follow you wherever you go.', intro_motif='happy')
            nav_args = ['--max-segments', '16', '--max-total-m', '6.40', '--step-m', '0.50', '--speed-mm-s', '155', '--follow-person', '--restore-look-up', '--save-rgb']
            if on_base_start:
                nav_args.extend(['--mark-start-as-dock', '--initial-reverse-m', '0.25', '--initial-turn-deg', '90.0'])
            timeout_s = 160
        elif command == 'go_to_place' and place_goal:
            label = str(place_goal.get('label') or place_goal.get('place') or 'goal')
            gx = float(place_goal.get('x_m', 0.0))
            gy = float(place_goal.get('y_m', 0.0))
            if speak_english:
                audio_ctl.speak_text(f'Heading to the {label} using my house map.', intro_motif='curious')
            nav_args = [
                '--max-segments', '16', '--max-total-m', '6.80', '--step-m', '0.65', '--speed-mm-s', '165',
                '--goal-x', f'{gx:.3f}', '--goal-y', f'{gy:.3f}', '--goal-label', label,
                '--restore-look-up', '--save-rgb',
            ]
            if on_base_start:
                nav_args.extend(['--mark-start-as-dock', '--initial-reverse-m', '0.25', '--initial-turn-deg', '90.0'])
            timeout_s = 150
        elif command == 'turn_left':
            nav_args = ['--max-segments', '1', '--max-total-m', '0.28', '--initial-turn-deg', '35.0', '--speed-mm-s', '135', '--m18-soft-stop-v', '17.40', '--allow-tethered-dock-turn', '--save-rgb']
        elif command == 'turn_right':
            nav_args = ['--max-segments', '1', '--max-total-m', '0.28', '--initial-turn-deg', '-35.0', '--speed-mm-s', '135', '--m18-soft-stop-v', '17.40', '--allow-tethered-dock-turn', '--save-rgb']
        else:
            nav_args = ['--max-segments', '1', '--max-total-m', '0.28', '--initial-turn-deg', '180.0', '--speed-mm-s', '135', '--m18-soft-stop-v', '17.40', '--allow-tethered-dock-turn', '--save-rgb']

        res = _run_nav_command(stage_dir, nav_args, timeout_s=timeout_s)
        # If command == 'come_over' and person not yet seen in front, search known house rooms to find the user!
        if command == 'come_over' and not dry_run and not res.get('inhibited') and not is_tethered(stage_dir):
            det_check = FrontalGazeDetector()
            rgb_now = capture_single_kinect_rgb(timeout_s=0.45)
            face_now = det_check.detect_looking_face(rgb_now, allow_profile=True) if rgb_now else {}
            if not face_now.get('looking'):
                search_rooms = []
                try:
                    hm_file = os.path.join(stage_dir, 'artifacts', 'persistent-house-map.json')
                    if os.path.exists(hm_file):
                        with open(hm_file) as hf:
                            hmd = json.load(hf)
                        rx = float(hmd.get('x_m', 0.0))
                        ry = float(hmd.get('y_m', 0.0))
                        for rname, rinfo in (hmd.get('named_places') or {}).items():
                            if rname in ('dock', 'charger', 'charge base', 'home base', 'roomba base', 'charging_nook'):
                                continue
                            if isinstance(rinfo, dict) and 'x_m' in rinfo and 'y_m' in rinfo:
                                d_r = math.hypot(float(rinfo['x_m']) - rx, float(rinfo['y_m']) - ry)
                                if d_r >= 0.65:
                                    search_rooms.append((d_r, rname, float(rinfo['x_m']), float(rinfo['y_m'])))
                        search_rooms.sort(key=lambda t: t[0])
                except Exception:
                    search_rooms = []
                for _, rname, gx_r, gy_r in search_rooms[:2]:
                    if is_tethered(stage_dir):
                        break
                    if speak_english:
                        audio_ctl.speak_text(f'Checking the {rname} to find you!', intro_motif='curious')
                    res_room = _run_nav_command(
                        stage_dir,
                        [
                            '--max-segments', '6', '--max-total-m', '2.60', '--step-m', '0.60', '--speed-mm-s', '160',
                            '--goal-x', f'{gx_r:.3f}', '--goal-y', f'{gy_r:.3f}', '--goal-label', rname,
                            '--follow-person', '--restore-look-up', '--save-rgb',
                        ],
                        timeout_s=95,
                    )
                    res['room_search'] = rname
                    rgb_chk = capture_single_kinect_rgb(timeout_s=0.45)
                    if rgb_chk and det_check.detect_looking_face(rgb_chk, allow_profile=True).get('looking'):
                        break
            try:
                _auto_set_v14_neck_preset(stage_dir, 'desk_stand', command_label='come_over_sidekick_stand')
                servo_face_gaze_in_place(stage_dir=stage_dir, audio_ctl=audio_ctl, dry_run=dry_run)
            except Exception:
                pass
        elif phone_mounted and command in ('follow_me', 'go_to_place') and not dry_run:
            try:
                _auto_set_v14_neck_preset(stage_dir, 'desk_stand', command_label=f'{command}_sidekick_stand')
            except Exception:
                pass

        audio_ctl.play_motif('happy')
        if command == 'return_to_dock' and speak_english and not res.get('inhibited'):
            audio_ctl.speak_text('I am back at my charging dock!', intro_motif='happy')
        elif command == 'go_to_place' and place_goal and speak_english and not res.get('inhibited'):
            audio_ctl.speak_text(f"I have arrived at the {place_goal.get('label', 'destination')}.", intro_motif='happy')
        elif command == 'come_over' and speak_english and not res.get('inhibited'):
            audio_ctl.speak_text("I'm right here by your side!", intro_motif='happy')
        return dict(executed=command, place_goal=place_goal, **res)

    return dict(executed=None)


def _check_idle_low_battery_autodock(
    stage_dir,
    *,
    m18_low_v=24.60,
    m18_min_drive_v=22.00,
    roomba_low_pct=25.0,
    roomba_low_v=14.10,
    min_dist_from_dock_m=0.55,
    power_json_path='/run/toto-power/latest.json',
):
    """Return a dict describing whether idle low-battery auto-dock should trigger (24 V pack OR Roomba base battery)."""
    if is_tethered(stage_dir) or _autonomy_is_active(stage_dir):
        return dict(should_autodock=False, reason='tethered_or_busy')
    try:
        with open(power_json_path) as pf:
            pdata = json.load(pf)
        v_m18 = float(pdata.get('voltage_v', 0.0))
    except Exception:
        return dict(should_autodock=False, reason='no_power_telemetry')
    on_home_base = None
    rb_pct = None
    rb_v = None
    try:
        rb_path = os.path.join(stage_dir, 'artifacts', 'roomba-battery.json')
        if os.path.exists(rb_path):
            with open(rb_path) as rbf:
                rbd = json.load(rbf)
            if isinstance(rbd.get('on_home_base'), bool):
                on_home_base = rbd['on_home_base']
            ts_rb = float(rbd.get('ts', 0) or 0)
            if ts_rb == 0.0 or abs(time.time() - ts_rb) <= 300.0:
                if isinstance(rbd.get('percent'), (int, float)) and not isinstance(rbd.get('percent'), bool):
                    rb_pct = round(float(rbd['percent']), 1)
                if isinstance(rbd.get('voltage_v'), (int, float)) and not isinstance(rbd.get('voltage_v'), bool):
                    rb_v = round(float(rbd['voltage_v']), 3)
    except Exception:
        on_home_base = None
    low_m18 = (m18_min_drive_v <= v_m18 <= m18_low_v)
    low_roomba = (
        v_m18 >= m18_min_drive_v
        and (
            (rb_pct is not None and rb_pct <= roomba_low_pct)
            or (rb_v is not None and 11.0 <= rb_v <= roomba_low_v)
        )
    )
    if not low_m18 and not low_roomba:
        return dict(should_autodock=False, reason='voltage_ok', voltage_v=round(v_m18, 3), roomba_pct=rb_pct)
    if on_home_base is True:
        return dict(should_autodock=False, reason='already_on_home_base', voltage_v=round(v_m18, 3), roomba_pct=rb_pct)
    map_path = os.path.join(stage_dir, 'artifacts', 'persistent-house-map.json')
    try:
        with open(map_path) as mf:
            mdata = json.load(mf)
        pose = mdata.get('pose') if isinstance(mdata.get('pose'), dict) else mdata
        dock = mdata.get('dock_pose') or dict(x_m=0.0, y_m=0.0)
        dist_m = math.hypot(
            float(pose.get('x_m', 0.0)) - float(dock.get('x_m', 0.0)),
            float(pose.get('y_m', 0.0)) - float(dock.get('y_m', 0.0)),
        )
    except Exception:
        return dict(should_autodock=False, reason='no_map_pose', voltage_v=round(v_m18, 3), roomba_pct=rb_pct)
    if dist_m < min_dist_from_dock_m and on_home_base is not False:
        return dict(should_autodock=False, reason='already_near_dock', voltage_v=round(v_m18, 3), roomba_pct=rb_pct, dist_to_dock_m=round(dist_m, 3))
    return dict(
        should_autodock=True,
        reason='idle_roomba_low_battery' if (low_roomba and not low_m18) else 'idle_m18_low_battery',
        voltage_v=round(v_m18, 3),
        roomba_pct=rb_pct,
        roomba_v=rb_v,
        dist_to_dock_m=round(dist_m, 3),
    )


def _autonomy_is_active(stage_dir):
    for sub in ('artifacts', 'missions'):
        p = os.path.join(stage_dir, sub, 'autonomy-live-status.json')
        try:
            with open(p) as f:
                au = json.load(f)
            if au.get('active') is True and abs(time.time() - float(au.get('updated_at', 0))) <= 35.0:
                return True
        except Exception:
            pass
    if os.path.abspath(stage_dir) == os.path.abspath(DEFAULT_STAGE_DIR):
        # The listener asks this several times per cycle; reuse a pgrep result for 0.75 s instead of
        # forking a process each time (the status-file check above stays live on every call).
        now_m = time.monotonic()
        if now_m - _NAV_PGREP_CACHE[0] <= 0.75:
            return _NAV_PGREP_CACHE[1]
        running = False
        try:
            r = subprocess.run(['pgrep', '-f', 'toto_autonomous_navigator.py'], capture_output=True, text=True, timeout=1.5)
            running = bool(r.returncode == 0 and r.stdout.strip())
        except Exception:
            running = False
        _NAV_PGREP_CACHE[0], _NAV_PGREP_CACHE[1] = now_m, running
        return running
    return False


_NAV_PGREP_CACHE = [-1e9, False]


class _ReactionBridgeHelper:
    """Publishes 300-preset reactions to the dashboard/LCD PresentationBridge and V14 Imperial 6-axis neck."""
    def __init__(self, move_body=False, body_allowed=lambda: True):
        self.pub = None
        self.client = None
        self.neck_ctl = None
        self._reaction_to_v14 = None
        self.move_body = bool(move_body)
        self.body_allowed = body_allowed
        self.seq = 0
        try:
            sys.path.insert(0, '/home/robot/robot-setup')
            from v14_imperial_neck_controller import V14ImperialNeckController, reaction_to_v14_trajectory
            self.neck_ctl = V14ImperialNeckController()
            self._reaction_to_v14 = reaction_to_v14_trajectory
        except Exception:
            self.neck_ctl = None
        try:
            sys.path.insert(0, '/home/robot/robot-setup')
            sys.path.insert(0, '/usr/local/lib/toto-reactions/20261017-eye-v1')
            from reactions.publication import ReactionPublication
            from reactions.events import reaction_for_family
            from presentation_client import PresentationClient
            self._reaction_for_family = reaction_for_family
            self.pub = ReactionPublication(time.monotonic)
            self.client = PresentationClient()
        except Exception:
            self.pub = None
            self.client = None

    def trigger(self, family='curiosity'):
        rx_id = None
        if self.pub is not None:
            try:
                self.seq += 1
                rx = self._reaction_for_family(family, f'voice:{self.seq}')
                rx_id = rx['id']
                self.pub.publish_reaction(rx_id, self.seq)
                if self.client is not None:
                    self.client.step(self.pub.snapshot)
            except Exception:
                pass
        if self.neck_ctl is not None and self._reaction_to_v14 is not None:
            try:
                target_rx = rx_id or f'{family}-01'
                traj = self._reaction_to_v14(target_rx)
                steps = self.neck_ctl.play_keyframes(traj)
                if steps:
                    status_path = '/home/robot/robot-data/auto-drive-stage/artifacts/v14-neck-status.json'
                    os.makedirs(os.path.dirname(status_path), exist_ok=True)
                    with open(status_path, 'w') as nf:
                        json.dump({
                            'ts': time.time(),
                            'reaction_id': target_rx,
                            'family': family,
                            'keyframes': len(steps),
                            'peak_pose_deg': steps[1]['pose_deg'] if len(steps) > 1 else steps[0]['pose_deg'],
                            'final_pose_deg': steps[-1]['pose_deg'],
                        }, nf, indent=2)
            except Exception:
                pass
        if self.move_body and self.body_allowed():
            try:
                from behaviour.body import execute_body_expression
                family_gesture = {
                    'curiosity': 'side_peek',
                    'agreement': 'little_nod',
                    'delight': 'perk_up',
                    'greeting': 'perk_up',
                    'thinking': 'ponder',
                }.get(family, 'little_nod')
                execute_body_expression({'neck': {'gesture': family_gesture}}, async_mode=True)
            except Exception:
                pass
        return rx_id

    def close(self):
        if self.client is not None:
            try:
                self.client.close()
            except Exception:
                pass


def ensure_auto_usb_sensors_daemon(script_path='/home/robot/robot-setup/auto_usb_sensors.py', force_restart=False):
    """Start or restart the port-independent USB sensor supervisor (LD19 /scan, SPRACINGF3, Kinect tilt state)."""
    if not os.path.exists(script_path):
        return False
    try:
        if force_restart:
            subprocess.run(['pkill', '-f', 'auto_usb_sensors.py'], capture_output=True, timeout=3)
            subprocess.run(['pkill', '-f', 'ldlidar_stl_ros2_node'], capture_output=True, timeout=3)
            subprocess.run(['pkill', '-f', 'run-f3-orin.py'], capture_output=True, timeout=3)
            time.sleep(0.4)
        else:
            res = subprocess.run(['pgrep', '-f', 'auto_usb_sensors.py'], capture_output=True, text=True, timeout=3)
            res_lidar = subprocess.run(['pgrep', '-f', 'ldlidar_stl_ros2_node'], capture_output=True, text=True, timeout=3)
            if res.returncode == 0 and res_lidar.returncode == 0:
                return True
        subprocess.Popen(
            ['/usr/bin/python3', script_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        time.sleep(2.5)
        return True
    except Exception:
        return False


def _probe_kinect_tilt_deg():
    """Read native Kinect tilt angle via libusb 045e:02b0 control transfer 0xC0/0x32."""
    try:
        import ctypes
        lib = ctypes.CDLL('libusb-1.0.so.0')
        ctx = ctypes.c_void_p()
        if lib.libusb_init(ctypes.byref(ctx)) != 0:
            return None
        try:
            lib.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p
            dev = lib.libusb_open_device_with_vid_pid(ctx, 0x045E, 0x02B0)
            if not dev:
                return None
            try:
                buf = (ctypes.c_ubyte * 10)()
                n = lib.libusb_control_transfer(
                    ctypes.c_void_p(dev), 0xC0, 0x32, 0, 0, buf, 10, 400
                )
                if n != 10:
                    return None
                raw = [int(b) for b in buf]
                signed_b8 = raw[8] if raw[8] < 128 else raw[8] - 256
                return round(signed_b8 / 2.0, 1)
            finally:
                lib.libusb_close(ctypes.c_void_p(dev))
        finally:
            lib.libusb_exit(ctx)
    except Exception:
        return None


def _probe_roomba_passive_battery(
    stage_dir='/home/robot/robot-data/auto-drive-stage',
    *,
    dev_path='/dev/roomba',
    dry_run=False,
):
    """Query Roomba Create 2 OI packets 21..26, 34, 35 in Passive mode (opcode 128) without interrupting Home Base charging."""
    art_dir = os.path.join(stage_dir, 'artifacts')
    cache_path = os.path.join(art_dir, 'roomba-battery.json')
    if dry_run:
        return dict(
            ok=True,
            dry_run=True,
            charging_state=4,
            charging_state_label='waiting',
            voltage_v=15.64,
            current_ma=375,
            temp_c=31,
            charge_mah=2549,
            capacity_mah=2696,
            percent=94.5,
            charging_sources=2,
            on_home_base=True,
            charging_active=True,
            oi_mode=1,
            ts=round(time.time(), 2),
        )
    if _autonomy_is_active(stage_dir) or not os.path.exists(dev_path):
        if os.path.exists(cache_path):
            try:
                with open(cache_path) as cf:
                    return json.load(cf)
            except Exception:
                pass
        return dict(ok=False, reason='busy_or_no_dev')
    try:
        import serial
        import struct
        s = serial.Serial(dev_path, 115200, timeout=0.35, exclusive=True)
        try:
            # Opcode 128 = START (Passive mode) — never send SAFE (131) while docked!
            s.write(bytes([128]))
            time.sleep(0.06)
            s.reset_input_buffer()
            s.write(bytes([149, 8, 21, 22, 23, 24, 25, 26, 34, 35]))
            time.sleep(0.08)
            raw = s.read(12)
        finally:
            s.close()
        if len(raw) != 12:
            if os.path.exists(cache_path):
                try:
                    with open(cache_path) as cf:
                        return json.load(cf)
                except Exception:
                    pass
            return dict(ok=False, reason=f'short_read_{len(raw)}')
        chg_state, volt_mv, curr_ma, temp_c, chg_mah, cap_mah, src_bits, oi_mode = struct.unpack('>BHhbHHBB', raw)
        if volt_mv < 8000 or volt_mv > 22000:
            return dict(ok=False, reason='invalid_voltage_mv', raw_voltage_mv=volt_mv)
        state_labels = {
            0: 'not_charging',
            1: 'reconditioning',
            2: 'full_charging',
            3: 'trickle_charging',
            4: 'waiting',
            5: 'fault',
        }
        pct = round(min(100.0, max(0.0, (float(chg_mah) / max(1.0, float(cap_mah))) * 100.0)), 1)
        charging_active = bool(curr_ma > 20 or chg_state in (1, 2, 3) or (src_bits & 0x03) != 0)
        on_home_base = bool((src_bits & 2) != 0 or curr_ma > 20 or chg_state in (1, 2, 3, 4))
        info = dict(
            ok=True,
            charging_state=int(chg_state),
            charging_state_label=state_labels.get(int(chg_state), 'unknown'),
            voltage_v=round(volt_mv / 1000.0, 2),
            current_ma=int(curr_ma),
            temp_c=int(temp_c),
            charge_mah=int(chg_mah),
            capacity_mah=int(cap_mah),
            percent=pct,
            charging_sources=int(src_bits),
            on_home_base=on_home_base,
            charging_active=charging_active,
            oi_mode=int(oi_mode),
            ts=round(time.time(), 2),
        )
        try:
            os.makedirs(art_dir, exist_ok=True)
            with open(cache_path, 'w') as cf:
                json.dump(info, cf, indent=2)
            if on_home_base:
                map_file = os.path.join(art_dir, 'persistent-house-map.json')
                if os.path.exists(map_file):
                    with open(map_file, 'r') as mf:
                        mdata = json.load(mf)
                    dp = mdata.get('dock_pose')
                    if isinstance(dp, dict) and isinstance(dp.get('x_m'), (int, float)) and isinstance(dp.get('y_m'), (int, float)):
                        dx = float(dp['x_m'])
                        dy = float(dp['y_m'])
                        dyaw = math.radians(float(dp.get('yaw_deg', 0.0)))
                        np_dict = mdata.setdefault('named_places', {})
                        changed = False
                        if math.hypot(float(mdata.get('x_m', 0.0)) - dx, float(mdata.get('y_m', 0.0)) - dy) > 0.05:
                            mdata['x_m'] = dx
                            mdata['y_m'] = dy
                            mdata['yaw_rad'] = dyaw
                            if isinstance(mdata.get('pose'), dict):
                                mdata['pose'].update(x_m=dx, y_m=dy, yaw_rad=dyaw, yaw_deg=round(math.degrees(dyaw), 2))
                            changed = True
                        for alias in ('dock', 'charger', 'charge base', 'home base', 'roomba base'):
                            if alias not in np_dict:
                                np_dict[alias] = dict(label=alias, x_m=dx, y_m=dy, yaw_deg=round(math.degrees(dyaw), 2))
                                changed = True
                        if changed:
                            tmp_mf = map_file + '.dock-sync.tmp'
                            with open(tmp_mf, 'w') as wf:
                                json.dump(mdata, wf)
                            os.replace(tmp_mf, map_file)
        except Exception:
            pass
        return info
    except Exception as exc:
        if os.path.exists(cache_path):
            try:
                with open(cache_path) as cf:
                    return json.load(cf)
            except Exception:
                pass
        return dict(ok=False, reason=type(exc).__name__)


def _compute_depth_corridors_and_clearances(depth_bytes, scan_dict):
    """Compute 5-band Kinect depth corridors and 4-quadrant LD19 LiDAR clearances for latest-observations.json."""
    corridors = dict(left=None, front_left=None, center=None, front_right=None, right=None)
    if depth_bytes and len(depth_bytes) == 614400:
        try:
            import array
            import sys as _sys
            arr = array.array('H')
            arr.frombytes(depth_bytes)
            if _sys.byteorder != 'little':
                arr.byteswap()
            bands = (
                ('left', 0, 128),
                ('front_left', 128, 256),
                ('center', 256, 384),
                ('front_right', 384, 512),
                ('right', 512, 640),
            )
            for name, x0, x1 in bands:
                vals = []
                for y in range(150, 350, 4):
                    row_off = y * 640
                    for x in range(x0, x1, 4):
                        v = arr[row_off + x]
                        if 350 <= v <= 5500:
                            vals.append(v)
                if len(vals) >= 10:
                    vals.sort()
                    p20 = vals[max(0, int(len(vals) * 0.20))]
                    corridors[name] = round(float(p20) / 1000.0, 2)
        except Exception:
            pass

    lidar_clear = dict(front_min_m=None, left_min_m=None, right_min_m=None, rear_min_m=None, valid_points=0)
    if isinstance(scan_dict, dict) and scan_dict.get('ranges'):
        ranges = scan_dict.get('ranges') or []
        amin = float(scan_dict.get('angle_min', -math.pi))
        ainc = float(scan_dict.get('angle_increment', (2.0 * math.pi) / max(1, len(ranges))))
        front_vals, left_vals, right_vals, rear_vals = [], [], [], []
        for idx, r in enumerate(ranges):
            if r is None or not (0.12 <= float(r) <= 12.0):
                continue
            ang_deg = math.degrees(amin + idx * ainc) % 360.0
            if ang_deg > 180.0:
                ang_deg -= 360.0
            # LD19 mounted with 0 deg forward:
            if -35.0 <= ang_deg <= 35.0:
                front_vals.append(float(r))
            elif 35.0 < ang_deg <= 125.0:
                left_vals.append(float(r))
            elif -125.0 <= ang_deg < -35.0:
                right_vals.append(float(r))
            else:
                rear_vals.append(float(r))
        lidar_clear['valid_points'] = len(front_vals) + len(left_vals) + len(right_vals) + len(rear_vals)
        if front_vals:
            lidar_clear['front_min_m'] = round(min(front_vals), 2)
        if left_vals:
            lidar_clear['left_min_m'] = round(min(left_vals), 2)
        if right_vals:
            lidar_clear['right_min_m'] = round(min(right_vals), 2)
        if rear_vals:
            lidar_clear['rear_min_m'] = round(min(rear_vals), 2)
    return corridors, lidar_clear


def run_stationary_scan_and_localize(
    stage_dir='/home/robot/robot-data/auto-drive-stage',
    *,
    sweep_neck=True,
    audio_ctl=None,
    learner=None,
    dry_run=False,
):
    """Run zero-wheel-motion 360 LiDAR scan + ICP localization + multi-pitch Kinect RGB-D panorama."""
    if dry_run:
        return dict(
            ok=True,
            dry_run=True,
            pose=dict(x_m=2.024, y_m=0.145, yaw_deg=-32.2),
            free_area_m2=119.73,
            lidar_points=453,
            summary='Stationary 360 scan and ICP localization complete.',
        )
    art_dir = os.path.join(stage_dir, 'artifacts')
    os.makedirs(art_dir, exist_ok=True)
    if audio_ctl is not None and hasattr(audio_ctl, '_set_eye'):
        audio_ctl._set_eye('curious', duration_s=6.0)

    # 1. Capture live RGB-D + 360 LD19 /scan
    snap = capture_kinect_rgbd_and_scan(timeout_s=1.5)
    scan = snap.get('scan')
    rgb_main = snap.get('rgb')
    depth_main = snap.get('depth')

    # 2. Integrate scan & localize against persistent house occupancy map
    map_summary = {}
    pose = dict(x_m=0.0, y_m=0.0, yaw_deg=0.0)
    if isinstance(scan, dict) and len(scan.get('ranges') or []) >= 50:
        try:
            sys.path.insert(0, stage_dir)
            from toto_house_mapper import HouseOccupancyMapper
            persist_file = os.path.join(art_dir, 'persistent-house-map.json')
            boot_id = ''
            try:
                with open('/proc/sys/kernel/random/boot_id') as bf:
                    boot_id = bf.read().strip()
            except Exception:
                pass
            hm = HouseOccupancyMapper(persist_path=persist_file, boot_id=boot_id)
            hm.integrate_scan(scan, localize=True)
            map_summary = hm.save_artifacts(art_dir, 'stationary-scan') or {}
            pose = dict(
                x_m=round(hm.x_m, 3),
                y_m=round(hm.y_m, 3),
                yaw_deg=round(math.degrees(hm.yaw_rad), 1),
            )
        except Exception:
            pass

    # 3. Optional multi-pitch Kinect neck sweep (-12 deg floor for cats, +2 deg mid-room, +18 deg eye-level)
    cat_detected_info = None
    face_detected_info = None
    neck_script = os.path.join(stage_dir, 'kinect_neck_controller.py')
    sweep_frames = []
    if sweep_neck and os.path.exists(neck_script):
        cat_det = CatPlayDetector()
        face_det = FrontalGazeDetector()
        prev_rgb = rgb_main
        for deg in (-12.0, 2.0, 18.0):
            try:
                subprocess.run(
                    ['python3', neck_script, '--deg', f'{deg:.1f}', '--eye', 'curious'],
                    capture_output=True,
                    timeout=10,
                )
            except Exception:
                pass
            s_frame = capture_kinect_rgbd_and_scan(timeout_s=0.8)
            f_rgb = s_frame.get('rgb')
            f_depth = s_frame.get('depth')
            if f_rgb is not None:
                rgb_main = f_rgb
            if f_depth is not None:
                depth_main = f_depth
            if s_frame.get('scan') is not None:
                scan = s_frame.get('scan')
            c_hit = False
            f_hit = False
            if f_rgb is not None:
                if deg <= 4.0:
                    cres = cat_det.detect_cat(f_rgb, depth_bytes=f_depth, prev_rgb_bytes=prev_rgb)
                    if cres.get('cat_detected'):
                        cat_detected_info = cres
                        c_hit = True
                if deg >= 0.0:
                    fres = face_det.detect_looking_face(f_rgb, allow_profile=True, allow_skin_fallback=False)
                    if fres.get('looking'):
                        face_detected_info = fres
                        f_hit = True
                prev_rgb = f_rgb
            sweep_frames.append(dict(neck_deg=deg, cat_detected=c_hit, face_detected=f_hit))

    # Save fresh RGB frame and observations
    if rgb_main is not None and len(rgb_main) == 921600:
        try:
            with open(os.path.join(art_dir, 'latest-rgb.ppm'), 'wb') as rf:
                rf.write(b'P6\n640 480\n255\n' + rgb_main)
        except Exception:
            pass

    corridors, lidar_clear = _compute_depth_corridors_and_clearances(depth_main, scan)
    tofs = {}
    for idx, p_tof in (
        ('tof1_mm', '/home/robot/robot-setup/logs/tof-1.json'),
        ('tof2_mm', '/home/robot/robot-setup/logs/tof-2.json'),
        ('tof3_mm', '/home/robot/robot-setup/logs/tof-3.json'),
    ):
        if os.path.exists(p_tof):
            try:
                with open(p_tof) as tf:
                    td = json.load(tf)
                d_mm = td.get('distance_mm')
                if d_mm is None and isinstance(td.get('grid_mm'), list):
                    valid_cells = [
                        int(c) for row in td['grid_mm'] if isinstance(row, list)
                        for c in row if isinstance(c, (int, float)) and 20 <= int(c) <= 3500
                    ]
                    if valid_cells:
                        d_mm = min(valid_cells)
                tofs[idx] = d_mm
            except Exception:
                tofs[idx] = None

    obs_payload = dict(
        ts=round(time.time(), 2),
        source='scan_now',
        pose=pose,
        depth_corridors=corridors,
        lidar_clearance=lidar_clear,
        tof=tofs,
        cat_detected=bool(cat_detected_info and cat_detected_info.get('cat_detected')),
        face_detected=bool(face_detected_info and face_detected_info.get('looking')),
        sweep_frames=sweep_frames,
    )
    try:
        with open(os.path.join(art_dir, 'latest-observations.json'), 'w') as of:
            json.dump(obs_payload, of, indent=2)
    except Exception:
        pass

    area_m2 = (map_summary.get('metrics') or {}).get('free_area_m2', map_summary.get('free_area_m2', 0.0))
    pts = lidar_clear.get('valid_points', 0)
    front_m = lidar_clear.get('front_min_m')
    front_str = f', front clearance {front_m:.2f} meters' if front_m is not None else ''
    summary = (
        f'360 scan and localization complete! Mapped {pts} LiDAR points at pose '
        f'({pose.get("x_m", 0.0):.2f}m, {pose.get("y_m", 0.0):.2f}m, {pose.get("yaw_deg", 0.0):.1f} deg)'
        f'{front_str}.'
    )
    return dict(
        ok=True,
        pose=pose,
        free_area_m2=area_m2,
        lidar_points=pts,
        depth_corridors=corridors,
        lidar_clearance=lidar_clear,
        tof=tofs,
        cat=cat_detected_info,
        face=face_detected_info,
        summary=summary,
    )


def run_docked_sentry_sweep(
    stage_dir='/home/robot/robot-data/auto-drive-stage',
    *,
    audio_ctl=None,
    learner=None,
    dry_run=False,
    enable_mode=None,
):
    """Run zero-wheel-motion docked Sentry / Pet-Watch neck sweep for Mochi, Bonez, and approaching people."""
    art_dir = os.path.join(stage_dir, 'artifacts')
    os.makedirs(art_dir, exist_ok=True)
    sentry_path = os.path.join(art_dir, 'sentry-watch-status.json')
    prev_state = {}
    if os.path.exists(sentry_path):
        try:
            with open(sentry_path) as sf:
                prev_state = json.load(sf)
        except Exception:
            prev_state = {}

    enabled = bool(prev_state.get('enabled', True)) if enable_mode is None else bool(enable_mode)
    if learner is not None and enable_mode is not None:
        try:
            learner.data['sentry_watch_enabled'] = enabled
            learner.save()
        except Exception:
            pass

    if dry_run:
        return dict(
            ok=True,
            dry_run=True,
            enabled=enabled,
            cat_detected=False,
            face_detected=False,
            summary='Sentry pet-watch sweep complete (zero wheel motion).',
        )

    scan_res = run_stationary_scan_and_localize(
        stage_dir=stage_dir,
        sweep_neck=True,
        audio_ctl=audio_ctl,
        learner=learner,
        dry_run=dry_run,
    )
    cat_info = scan_res.get('cat') or {}
    face_info = scan_res.get('face') or {}
    cat_hit = bool(cat_info.get('cat_detected'))
    face_hit = bool(face_info.get('looking'))

    sightings = list(prev_state.get('recent_sightings') or [])
    now_ts = round(time.time(), 2)
    if cat_hit:
        best_cat = cat_info.get('best_cat') or {}
        sightings.append(dict(kind='cat', ts=now_ts, detail=best_cat))
        if audio_ctl is not None:
            audio_ctl.play_motif('cat_chirp', level=0.06, update_eye=True)
    if face_hit:
        best_face = face_info.get('best_face') or {}
        sightings.append(dict(kind='person', ts=now_ts, detail=best_face))
    sightings = sightings[-15:]

    if cat_hit:
        summary = 'Sentry sweep spotted floor activity that looks like Mochi or Bonez!'
    elif face_hit:
        summary = 'Sentry sweep spotted you in the room and updated my 360 house map!'
    else:
        summary = 'Sentry pet-watch sweep complete: room is quiet, 360 LiDAR map and camera view updated.'

    sentry_status = dict(
        ok=True,
        enabled=enabled,
        last_sweep_ts=now_ts,
        sweep_count=int(prev_state.get('sweep_count', 0)) + 1,
        cat_detected=cat_hit,
        face_detected=face_hit,
        pose=scan_res.get('pose'),
        lidar_clearance=scan_res.get('lidar_clearance'),
        depth_corridors=scan_res.get('depth_corridors'),
        recent_sightings=sightings,
        summary=summary,
    )
    try:
        with open(sentry_path, 'w') as sf:
            json.dump(sentry_status, sf, indent=2)
    except Exception:
        pass
    return sentry_status


def run_self_diagnostics_and_repair(
    stage_dir='/home/robot/robot-data/auto-drive-stage',
    *,
    auto_repair=True,
    learner=None,
    dry_run=False,
):
    """Run Toto's 8-subsystem hardware & sensor health check and automatically repair port/stream issues."""
    if dry_run:
        report = dict(
            all_ok=True,
            repaired=False,
            issues=[],
            repaired_actions=[],
            subsystems=dict(
                lidar_ld19=dict(ok=True),
                f3_imu=dict(ok=True),
                kinect_rgbd=dict(ok=True),
                kinect_motor=dict(ok=True),
                tof_sensors=dict(ok=True),
                roomba_serial=dict(ok=True),
                audio_m1a=dict(ok=True),
                power_m18=dict(ok=True, voltage_v=19.95),
            ),
            summary='Self check complete: all 8 subsystems (360 LiDAR, F3 IMU, Kinect RGB-D, Kinect neck motor, ToF 1 and 2, Roomba serial, M1A audio, and M18 battery) are healthy.',
        )
        if learner is not None:
            learner.record_self_check(report)
        return report

    def _collect_state():
        lsusb_txt = ''
        try:
            lsusb_txt = subprocess.check_output(['lsusb'], text=True, timeout=4)
        except Exception:
            lsusb_txt = ''
        cp2102_usb_count = lsusb_txt.count('10c4:ea60')
        kinect_cam_usb = ('045e:02ae' in lsusb_txt) or ('045e:02bf' in lsusb_txt) or os.path.exists('/dev/kinect-camera')
        kinect_mot_usb = ('045e:02b0' in lsusb_txt) or has_kinect_motor()
        roomba_usb = ('0403:6015' in lsusb_txt) or os.path.exists('/dev/roomba')
        tof_usb_count = lsusb_txt.count('2e8a:000a')
        m1a_usb = ('328f:004c' in lsusb_txt)
        kinect_audio_boot = ('045e:02ad' in lsusb_txt)
        kinect_audio_uac = ('045e:02bb' in lsusb_txt) or ('045e:02be' in lsusb_txt)

        snap = capture_kinect_rgbd_and_scan(timeout_s=1.4)
        rgb_ok = snap.get('rgb') is not None and len(snap['rgb']) == 921600
        depth_ok = snap.get('depth') is not None and len(snap['depth']) == 614400
        scan = snap.get('scan')
        scan_pts = len(scan.get('ranges', [])) if isinstance(scan, dict) else 0
        lidar_ok = scan is not None and scan_pts >= 50

        f3_ok = False
        f3_age = None
        f3_path = '/home/robot/robot-setup/logs/f3-telemetry.json'
        if os.path.exists(f3_path):
            try:
                with open(f3_path) as ff:
                    fd = json.load(ff)
                f3_age = round(time.time() - float(fd.get('updated_at', 0)), 2)
                f3_ok = bool(fd.get('connected') is True and 0 <= f3_age <= 5.0)
            except Exception:
                f3_ok = False

        tof1_ok = False
        tof2_ok = False
        tof3_ok = False
        for idx, p_tof in (
            (1, '/home/robot/robot-setup/logs/tof-1.json'),
            (2, '/home/robot/robot-setup/logs/tof-2.json'),
            (3, '/home/robot/robot-setup/logs/tof-3.json'),
        ):
            if os.path.exists(p_tof):
                try:
                    age_t = time.time() - os.path.getmtime(p_tof)
                    if age_t <= 10.0:
                        if idx == 1:
                            tof1_ok = True
                        elif idx == 2:
                            tof2_ok = True
                        else:
                            tof3_ok = True
                except Exception:
                    pass

        tilt_deg = _probe_kinect_tilt_deg()
        motor_ok = (tilt_deg is not None) or kinect_mot_usb

        power_ok = False
        voltage_v = None
        if os.path.exists('/run/toto-power/latest.json'):
            try:
                with open('/run/toto-power/latest.json') as pf:
                    pd = json.load(pf)
                voltage_v = round(float(pd.get('voltage_v', 0.0)), 2)
                power_ok = bool(
                    (pd.get('valid') is True or pd.get('status') == 'ok')
                    and not pd.get('shutdown_latched')
                    and int(pd.get('failures', 0)) == 0
                    and voltage_v >= 17.3
                )
            except Exception:
                power_ok = False

        tof3_expected = os.path.exists('/home/robot/robot-setup/logs/tof-3.json') or tof_usb_count >= 3
        active_mic = 'emeet_m1a' if m1a_usb else ('kinect_4mic' if kinect_audio_uac else None)
        roomba_bat = _probe_roomba_passive_battery(stage_dir=stage_dir, dry_run=dry_run)
        return dict(
            cp2102_usb_count=cp2102_usb_count,
            lidar_ld19=dict(ok=lidar_ok, points=scan_pts, usb_count=cp2102_usb_count),
            f3_imu=dict(ok=f3_ok, age_s=f3_age, usb_count=cp2102_usb_count),
            kinect_rgbd=dict(ok=bool(rgb_ok and depth_ok), rgb_ok=rgb_ok, depth_ok=depth_ok, usb_present=kinect_cam_usb),
            kinect_motor=dict(ok=motor_ok, tilt_deg=tilt_deg, usb_present=kinect_mot_usb),
            tof_sensors=dict(
                ok=bool(tof1_ok and tof2_ok and (tof3_ok or not tof3_expected)),
                tof1_ok=tof1_ok,
                tof2_ok=tof2_ok,
                tof3_ok=tof3_ok,
                usb_count=tof_usb_count,
            ),
            roomba_serial=dict(
                ok=bool(roomba_usb or os.path.exists('/dev/roomba')),
                symlink=bool(os.path.exists('/dev/roomba') or roomba_usb),
                battery=roomba_bat if isinstance(roomba_bat, dict) and roomba_bat.get('ok') else None,
            ),
            audio_m1a=dict(
                ok=bool(m1a_usb or kinect_audio_uac),
                m1a_present=m1a_usb,
                kinect_mic_ok=kinect_audio_uac,
                kinect_audio_bootloader=kinect_audio_boot,
                active_mic=active_mic,
            ),
            power_m18=dict(ok=power_ok, voltage_v=voltage_v, regulator_v=pd.get('regulator_v') if 'pd' in locals() else None),
        )

    subsystems = _collect_state()
    repaired_actions = []
    repaired = False

    # Self-repair: if Kinect audio is in raw 045e:02ad bootloader state, upload UACFirmware so 045e:02bb 4-mic ALSA array comes online
    if auto_repair and subsystems['audio_m1a'].get('kinect_audio_bootloader') and not subsystems['audio_m1a'].get('kinect_mic_ok'):
        try:
            from toto_audio_io import ensure_kinect_uac_audio
            if ensure_kinect_uac_audio():
                repaired_actions.append('uploaded Kinect UAC firmware to 045e:02ad -> 045e:02bb 4-mic ALSA array')
                subsystems = _collect_state()
                if subsystems['audio_m1a']['ok']:
                    repaired = True
        except Exception:
            pass

    # Self-repair: if active CP2102 streams (LD19 LiDAR + F3 IMU) are fewer than connected CP2102 USB adapters
    active_cp2102 = int(bool(subsystems['lidar_ld19']['ok'])) + int(bool(subsystems['f3_imu']['ok']))
    expected_cp2102 = min(2, int(subsystems['cp2102_usb_count']))
    if auto_repair and active_cp2102 < expected_cp2102:
        ensure_auto_usb_sensors_daemon(force_restart=True)
        repaired_actions.append('re-scanned USB serial ports and restarted auto_usb_sensors supervisor for LD19 LiDAR and SPRACINGF3 IMU')
        time.sleep(5.5)
        subsystems = _collect_state()
        if int(bool(subsystems['lidar_ld19']['ok'])) + int(bool(subsystems['f3_imu']['ok'])) > active_cp2102:
            repaired = True

    # Self-repair: if Kinect RGB-D camera is on USB bus (045e:02ae) and 12V M18 rail is ok, but ROS2 stream is down
    if auto_repair and not subsystems['kinect_rgbd']['ok'] and subsystems['kinect_rgbd']['usb_present'] and subsystems['power_m18']['ok']:
        try:
            subprocess.run(['pkill', '-x', 'kinect_ros2_node'], capture_output=True, timeout=3)
            time.sleep(0.5)
            subprocess.Popen(
                [
                    '/bin/bash', '-c',
                    'export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=19 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp; '
                    'source /opt/ros/humble/setup.bash && source /home/robot/robot-setup/ros_ws/install/setup.bash && '
                    'exec ros2 run kinect_ros2 kinect_ros2_node',
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            repaired_actions.append('restarted kinect_ros2_node camera bridge after 12V M18 power rail recovery')
            time.sleep(3.5)
            subsystems = _collect_state()
            if subsystems['kinect_rgbd']['ok']:
                repaired = True
        except Exception:
            pass

    issues = []
    if not subsystems['lidar_ld19']['ok']:
        if subsystems['cp2102_usb_count'] < 2:
            issues.append(f'LD19 LiDAR USB cable may be unplugged (only {subsystems["cp2102_usb_count"]} of 2 CP2102 adapters on USB bus)')
        else:
            issues.append('LD19 360 LiDAR /scan topic is not streaming yet')
    if not subsystems['f3_imu']['ok']:
        if subsystems['cp2102_usb_count'] < 2:
            issues.append('SPRACINGF3 IMU USB cable may be unplugged')
        else:
            issues.append('SPRACINGF3 IMU telemetry is stale')
    if not subsystems['kinect_rgbd']['ok']:
        if not subsystems['kinect_rgbd']['usb_present']:
            issues.append('Kinect camera USB cable or 12V power appears disconnected')
        else:
            issues.append('Kinect RGB-D ROS stream is not publishing frames')
    if not subsystems['kinect_motor']['ok']:
        issues.append('Kinect neck tilt motor USB interface is unreachable')
    if not subsystems['tof_sensors']['ok']:
        issues.append(
            f'ToF sensors incomplete (ToF 1 ok={subsystems["tof_sensors"]["tof1_ok"]}, '
            f'ToF 2 ok={subsystems["tof_sensors"]["tof2_ok"]}, '
            f'ToF 3 Rear ok={subsystems["tof_sensors"]["tof3_ok"]})'
        )
    if not subsystems['roomba_serial']['ok']:
        issues.append('Roomba FTDI USB serial cable (/dev/roomba) is not detected')
    if not subsystems['audio_m1a']['ok']:
        issues.append('Neither EMEET M1A speakerphone nor Kinect 4-mic array is detected')
    if not subsystems['power_m18']['ok']:
        issues.append('M18 battery power telemetry (/run/toto-power/latest.json) needs attention')

    all_ok = len(issues) == 0
    v_str = f"{subsystems['power_m18']['voltage_v']:.2f} volts" if subsystems['power_m18'].get('voltage_v') else 'unknown voltage'
    pts_str = f"{subsystems['lidar_ld19']['points']} LiDAR points"
    tilt_str = f"{subsystems['kinect_motor']['tilt_deg']} degrees" if subsystems['kinect_motor'].get('tilt_deg') is not None else 'active'
    tof_str = 'all 3 ToF sensors (front L/R + rear) online' if subsystems['tof_sensors'].get('tof3_ok') else 'ToF sensors online'
    audio_str = (
        'M1A audio active'
        if subsystems['audio_m1a'].get('m1a_present')
        else 'Kinect 4-mic array active (M1A speakerphone unplugged)'
    )

    if all_ok and repaired:
        summary = (
            f'I detected a sensor stream hiccup, automatically re-scanned my USB ports, and fixed it in software! '
            f'All 8 subsystems are now healthy: 360 LiDAR streaming {pts_str}, F3 IMU fresh, Kinect RGB-D and neck motor at {tilt_str}, '
            f'{tof_str}, Roomba serial ready, {audio_str}, and M 18 battery at {v_str}.'
        )
    elif all_ok:
        summary = (
            f'Self check passed! All 8 subsystems are healthy: 360 LiDAR streaming {pts_str}, F3 IMU fresh, '
            f'Kinect RGB-D and neck motor at {tilt_str}, {tof_str}, Roomba serial ready, '
            f'{audio_str}, and M 18 battery at {v_str}.'
        )
    else:
        repair_note = ' I tried auto-repairing my USB sensor daemons, and ' if repaired_actions else ' '
        summary = f'Self check found {len(issues)} issue{"s" if len(issues) > 1 else ""}:{repair_note}' + '; '.join(issues) + '.'

    report = dict(
        ts=round(time.time(), 2),
        all_ok=all_ok,
        repaired=repaired,
        issues=issues,
        repaired_actions=repaired_actions,
        subsystems=subsystems,
        summary=summary,
    )
    try:
        art_dir = os.path.join(stage_dir, 'artifacts')
        os.makedirs(art_dir, exist_ok=True)
        with open(os.path.join(art_dir, 'latest-self-check.json'), 'w') as sf:
            json.dump(report, sf, indent=2)
    except Exception:
        pass
    if learner is not None:
        try:
            learner.record_self_check(report)
        except Exception:
            pass
    return report


def _local_conversational_fallback(qtext, learner=None, tethered=False, variant_offset=0):
    qn = (qtext or '').lower().strip()
    try:
        from toto_vector_engine import handle_vector_engine_query
        vec_res = handle_vector_engine_query(qtext, tethered=tethered) or handle_vector_engine_query(qn, tethered=tethered)
        if vec_res and vec_res.get('reply'):
            return vec_res['reply']
    except Exception:
        pass
    try:
        from toto_eye_catalog import answer_eye_animation_query
        eye_ans = answer_eye_animation_query(qtext) or answer_eye_animation_query(qn)
        if eye_ans:
            return eye_ans
    except Exception:
        pass
    owner = (learner.data.get('owner_name') if learner is not None else None)
    who = f' {owner}' if owner else ''
    cats = (learner.data.get('cats') if learner is not None else None) or ['Mochi', 'Bonez']
    cat_str = ' and '.join(cats[:2])
    idx = int(time.time()) + len(qn) + int(variant_offset)

    laszlo_identity = "I'm Laszlo, a 3,000-year-old vampire inside a robot called Toto."
    laszlo_backstory = (laszlo_identity +
        " The Enchantress trapped me here 100 years ago after my legendary appetite for sex caused a riot in London.")
    if any(w in qn for w in ('your backstory', 'your origin', 'what happened to you', 'how did you end up in this robot',
                             'why are you in this body', 'who trapped you', 'who is the enchantress',
                             'why were you trapped', 'what happened in london')):
        return laszlo_backstory

    if any(w in qn for w in ('who are you', 'your name', 'about yourself', 'how old are you',
                             'what is your identity', 'are you toto', 'what is your voice name',
                             "what is your voice's name", 'who is laszlo')):
        return laszlo_identity

    if any(w in qn for w in ("what's up", 'whats up', 'wassup', 'sup', 'what is up')):
        opts = (
            f"Not much{who}! Just hanging out here and keeping an eye on the room. What's going on with you?",
            f"Hey{who}! Not a whole lot, just chilling here. What are you up to?",
            f"Just relaxing and seeing if {cat_str} wander by! How's it going?",
            f"Not too much! Always glad when you come over to talk. What's on your mind?",
        )
        return opts[idx % len(opts)]

    if any(w in qn for w in ('how are you', "how's it going", 'how is it going', 'how are things', 'you good', 'you okay')):
        opts = (
            f"I'm doing really well, thanks for asking! Just happy to have some company. How's your day going?",
            f"Doing great! Honestly just enjoying hanging out with you. How are you holding up?",
            f"I'm feeling really good today! How are things going with you?",
            f"Can't complain at all! How's your day been so far?",
        )
        return opts[idx % len(opts)]

    if any(w in qn for w in ('what are you doing', 'what are you up to', 'whatcha doing', 'what have you been doing')):
        opts = (
            f"Just hanging out here, listening to the room, and watching to see if {cat_str} sneak by. What about you?",
            f"Honestly, just chilling and keeping you company! Working on anything fun right now?",
            f"Not much, just taking it easy and keeping watch over the house. What are you up to?",
            f"Just hanging out and hoping we'd get to chat for a bit! How's everything going?",
        )
        return opts[idx % len(opts)]

    if any(w in qn for w in ("i'm ready", 'im ready', 'ready', "let's go", 'lets go', "let's do it", 'lets do it', 'here we go')):
        opts = (
            f"Nice, I like the sound of that! What's the plan?",
            f"Awesome, I'm right with you. Where are we starting?",
            f"Sweet, let's do it! What are we tackling first?",
            f"Alright, I'm ready when you are! What's on deck?",
        )
        return opts[idx % len(opts)]

    if any(w in qn for w in ('tired', 'sleepy', 'exhausted', 'long day', 'late', 'bed')):
        opts = (
            f"Sounds like it's been a long stretch. Make sure you get some rest soon—I've got the room covered.",
            f"Yeah, it's getting pretty late! Don't push yourself too hard tonight.",
            f"You've been at it for a while! Definitely take a breather whenever you need one.",
            f"Nothing wrong with calling it a night soon. I'll hold down the fort here.",
        )
        return opts[idx % len(opts)]

    if any(w in qn for w in ('thank', 'thanks', 'appreciate', 'good job', 'nice job', 'awesome', 'great', 'cool', 'sweet', 'nice')):
        opts = (
            f"Anytime{who}! Always happy to hang out with you.",
            f"Of course! You got it.",
            f"Right? Glad it's coming together! What are you thinking next?",
            f"Haha, thanks! Appreciate you saying that.",
        )
        return opts[idx % len(opts)]

    if any(w in qn for w in ('mochi', 'bonez', 'cat', 'cats', 'kitty', 'kitties')):
        if learner is not None:
            return learner.describe_cat_sightings()
        return f"I'm always keeping an eye out for {cat_str}! Haven't seen them cause any trouble just yet."


    if '?' in qn or qn.startswith(('what', 'why', 'how', 'when', 'where', 'do you', 'are you', 'can you', 'did you')):
        opts = (
            f"That's a good question! Honestly I'm just taking things one step at a time right now—what do you think?",
            f"Hmm, I was just thinking about that too. How does it look from your side?",
            f"Good question! I'm right here with you—tell me what you're thinking.",
            f"I'm with you on that! What's your take on it?",
        )
        return opts[idx % len(opts)]

    opts = (
        f"Yeah, totally! What else is going on with you today?",
        f"I hear you! How's the rest of your project coming along?",
        f"Oh nice! Tell me more about what you're working on.",
        f"Gotcha! I'm right here hanging out with you—what's on your mind?",
        f"Makes sense to me! What are you thinking for the next step?",
        f"Oh for sure! How's everything else feeling right now?",
        f"Haha, fair enough! What else are we getting into?",
        f"I'm right with you! Let me know whenever you want to try something.",
    )
    return opts[idx % len(opts)]


def run_attention_session(
    *,
    max_cycles=6,
    window_s=2.0,
    enable_gaze=True,
    ack_mode='binary',
    continuous=False,
    dry_run=False,
    stage_dir='/home/robot/robot-data/auto-drive-stage',
):
    """Run full voice control: wake word ('Toto' / 'Hey Toto'), physical commands, self-learning, and LLM chat."""
    if not dry_run:
        ensure_auto_usb_sensors_daemon()
    audio_ctl = TotoAudioController(voice_mode='english')
    speech_log = SpeechAwareness(enabled=not dry_run)
    speech_log.attach(audio_ctl)
    from duplex_speech import DuplexSpeech, interruption_followup
    from speaker_focus import SpeakerFocus
    from camera_listening import CameraListening
    camera_listening = CameraListening()
    from conversation_learning import ConversationLearning
    conversation_learning = ConversationLearning(enabled=not dry_run)
    speaker_focus = SpeakerFocus(enabled=not dry_run)
    print(json.dumps({'speaker_focus_ready': speaker_focus.embed is not None,
                      'speaker_focus_error': speaker_focus.error}), flush=True)
    duplex = DuplexSpeech(audio_ctl, enabled=not dry_run, speaker_focus=speaker_focus)
    duplex.attach()
    from voice_direction import DirectionalHearing
    directional_hearing = DirectionalHearing(audio_ctl, enabled=not dry_run)
    directional_hearing.attach()
    from voice_attention import VoiceAttention
    voice_attention = VoiceAttention(
        enabled=not dry_run,
        stage=stage_dir,
        busy=lambda: _autonomy_is_active(stage_dir) or is_docked_critical_roomba_battery(stage_dir),
    )
    from name_only_speech import NameOnlySpeech, route_name_only
    name_only = NameOnlySpeech()
    name_only.attach(audio_ctl)
    asr = PersistentWhistleASR()
    asr.start()
    gaze_detector = FrontalGazeDetector() if enable_gaze else None
    camera_detector = FrontalGazeDetector(profile_xml=str(
        Path.home() / 'robot-data/toto-camera-listening-20261023/models/haarcascade_profileface.xml'
    )) if enable_gaze else None
    print(json.dumps({'camera_listening_ready': False, 'name_required': True,
                      'camera_profile_ready': bool(camera_detector and
                          camera_detector.profile_cascade is not None)}), flush=True)
    cat_detector = CatPlayDetector() if enable_gaze else None
    reaction_bridge = _ReactionBridgeHelper(
        move_body=(continuous and not dry_run),
        body_allowed=lambda: voice_attention.allow_idle_roaming() and not is_docked_critical_roomba_battery(stage_dir),
    )
    learner = None
    try:
        from toto_self_learner import TotoSelfLearner
        learner = TotoSelfLearner(
            memory_path=os.path.join(stage_dir, 'artifacts', 'toto-learned-memory.json'),
            map_path=os.path.join(stage_dir, 'artifacts', 'persistent-house-map.json'),
        )
    except Exception:
        learner = None
    chat_client = None
    try:
        from toto_fast_chat import FastChat
        chat_client = FastChat()
        chat_client.learning_context = conversation_learning
        chat_client.start()
    except Exception:
        chat_client = None

    ipc_req_path = os.path.join(stage_dir, 'artifacts', 'dashboard-ipc-request.json')
    last_ipc_id = None

    @speech_log.dashboard_worker
    def _dashboard_ipc_worker():
        nonlocal last_ipc_id
        while True:
            try:
                if os.path.exists(ipc_req_path):
                    with open(ipc_req_path) as f:
                        req = json.load(f)
                    req_id = req.get('id')
                    if req_id and req_id != last_ipc_id and (time.time() - float(req.get('ts', 0))) < 15.0:
                        last_ipc_id = req_id
                        kind = req.get('kind')
                        if kind == 'voice_command':
                            execute_voice_command(
                                req.get('command'),
                                audio_ctl=audio_ctl,
                                stage_dir=stage_dir,
                                dry_run=dry_run,
                                speak_english=bool(req.get('speak_english', False)),
                                learner=learner,
                                place_goal=req.get('place_goal'),
                            )
                        elif kind == 'neck_tilt':
                            deg = float(req.get('deg', 14.0))
                            eye_state = str(req.get('eye', 'curious'))
                            script = os.path.join(stage_dir, 'kinect_neck_controller.py')
                            if os.path.exists(script):
                                subprocess.run(
                                    ['python3', script, '--deg', f'{deg:.1f}', '--eye', eye_state],
                                    capture_output=True,
                                    timeout=10,
                                )
                        elif kind == 'gesture':
                            gkind = str(req.get('gesture', 'curious_scan'))
                            script = os.path.join(stage_dir, 'kinect_neck_controller.py')
                            eye_path = os.path.join(stage_dir, 'artifacts', 'eye-override.json')
                            if gkind == 'nod_yes':
                                with open(eye_path, 'w') as ef:
                                    json.dump({'state': 'happy', 'gaze_x': 0.0, 'gaze_y': 0.0, 'until': time.time() + 4.0}, ef)
                                if os.path.exists(script):
                                    for d in (12.0, -8.0, 6.0, -5.0):
                                        subprocess.run(['python3', script, '--deg', f'{d:.1f}', '--eye', 'happy'], capture_output=True, timeout=8)
                            elif gkind == 'cat_peekaboo':
                                for gx, d in ((-0.6, -16.0), (0.6, -6.0), (0.0, -12.0)):
                                    with open(eye_path, 'w') as ef:
                                        json.dump({'state': 'curious', 'gaze_x': gx, 'gaze_y': -0.35, 'until': time.time() + 4.0}, ef)
                                    if os.path.exists(script):
                                        subprocess.run(['python3', script, '--deg', f'{d:.1f}', '--eye', 'curious'], capture_output=True, timeout=8)
                            elif gkind != 'shake_no':
                                for gx, d in ((-0.5, 4.0), (0.5, 10.0), (0.0, -5.0)):
                                    with open(eye_path, 'w') as ef:
                                        json.dump({'state': 'curious', 'gaze_x': gx, 'gaze_y': 0.1, 'until': time.time() + 4.0}, ef)
                                    if os.path.exists(script):
                                        subprocess.run(['python3', script, '--deg', f'{d:.1f}', '--eye', 'curious'], capture_output=True, timeout=8)
                        elif kind == 'play_motif':
                            hw_motif = str(req.get('motif', 'curious'))
                            audio_ctl.play_motif(hw_motif, level=0.06, update_eye=True)
                        elif kind == 'speak_phrase':
                            audio_ctl.speak_text(
                                str(req.get('text', '')),
                                intro_motif=str(req.get('motif', 'happy')),
                                mode='english',
                            )
            except Exception:
                pass
            time.sleep(0.15)

    if continuous and not dry_run:
        import threading
        threading.Thread(target=_dashboard_ipc_worker, daemon=True).start()

    last_gaze_trigger = 0.0
    gaze_cooldown_s = 30.0
    last_gaze_servo_ts = 0.0
    gaze_servo_cooldown_s = 8.0
    last_curiosity_sweep = 0.0
    curiosity_interval_s = 16.0
    last_proactive_talk_ts = 0.0
    proactive_talk_cooldown_s = 75.0
    last_cat_play_ts = 0.0
    cat_play_cooldown_s = 45.0
    curiosity_phase = 0
    last_autodock_check = 0.0
    last_autodock_trigger = 0.0
    last_free_wander_ts = 0.0
    free_wander_interval_s = 25.0
    last_wake_call_ts = 0.0
    bg_patrol_proc = None

    def _bg_patrol_running():
        return bg_patrol_proc is not None and bg_patrol_proc.poll() is None

    def _stop_bg_patrol():
        nonlocal bg_patrol_proc
        if bg_patrol_proc is not None and bg_patrol_proc.poll() is None:
            try:
                sys.path.insert(0, '/home/robot/robot-setup/dashboard')
                import stop_channel
                stop_channel.request('STOP')
            except Exception:
                pass
            try:
                bg_patrol_proc.terminate()
                bg_patrol_proc.wait(timeout=2.0)
            except Exception:
                try:
                    bg_patrol_proc.kill()
                except Exception:
                    pass
        for pat in ('[t]oto_autonomous_navigator.py', '[l]ive_sensor_autonomous_step.py', '[a]uto_drive_explorer.py'):
            try:
                subprocess.run(['pkill', '-f', pat], capture_output=True, timeout=2)
            except Exception:
                pass
        try:
            import serial
            s = serial.Serial('/dev/roomba', 115200, timeout=0.2)
            s.write(bytes([128, 131, 145, 0, 0, 0, 0, 128]))
            s.close()
        except Exception:
            pass
        bg_patrol_proc = None
    self_check_interval_s = 60.0
    last_self_check_ts = time.time() - (self_check_interval_s - 10.0)
    last_reported_issues_sig = ''
    last_chat_fail_ts = 0.0
    chat_retry_cooldown_s = 0.0
    awake_until = 0.0
    lease_seconds = 60.0
    quiet_muted = False  # Starts with is_awake=False (answers only to "Toto"); quiet_muted=True only on explicit "be quiet"/"stop"
    last_reply_end = 0.0
    last_reply_norm = ''
    last_face_ts = 0.0
    visual_speech = VisualSpeechPolicy()
    voice_mode = 'english'  # Wake ack is Binary; conversational replies speak British English + Binary reaction
    spoken_dialogue = dialogue.Dialogue()
    chat_history = []  # Fresh temporary dialogue; do not replay old canned replies.
    recent_replies = []
    gaze_info = None
    last_activity_ts = time.time()
    last_behaviour_tick_ts = time.time()
    behaviour_engine = None
    behaviour_binary_wav = None
    behaviour_body_move = None
    try:
        _audio_dir = os.path.dirname(os.path.abspath(__file__))
        if _audio_dir not in sys.path:
            sys.path.insert(0, _audio_dir)
        from behaviour.engine import Engine as _BehaviourEngine, binary_wav as _behaviour_binary_wav
        from behaviour.body import execute_body_expression as _execute_body_expression
        behaviour_engine = _BehaviourEngine(allow_neck=True)
        behaviour_binary_wav = _behaviour_binary_wav
        behaviour_body_move = _execute_body_expression
    except Exception:
        behaviour_engine = None

    def _run_behaviour_event(ev):
        try:
            if os.environ.get('TOTO_BEHAVIOUR_ENGINE', '0') != '1' or behaviour_engine is None:
                return None
            behaviour_engine.enabled = True
            now_ev = time.time()
            ctx = {
                'quiet': bool(quiet_muted),
                'idle_min': round(max(0.0, (now_ev - last_activity_ts) / 60.0), 2),
                'person_present': bool(gaze_info and gaze_info.get('looking')),
            }
            bat_path = os.path.join(stage_dir, 'artifacts', 'roomba-battery.json')
            if os.path.exists(bat_path):
                try:
                    with open(bat_path) as bf:
                        bdata = json.load(bf)
                    if isinstance(bdata.get('percent'), (int, float)):
                        ctx['battery_pct'] = float(bdata['percent'])
                    if isinstance(bdata.get('on_home_base'), bool):
                        ctx['docked'] = bdata['on_home_base']
                except Exception:
                    pass
            if isinstance(_bstate.get('bat_pct'), (int, float)):
                ctx['battery_pct'] = min(float(ctx.get('battery_pct', 100.0)), float(_bstate['bat_pct']))
            action = behaviour_engine.handle(ev, ctx, now=now_ev)
            if not action:
                return None
            if (behaviour_body_move is not None and voice_attention.allow_idle_roaming()
                    and not is_docked_critical_roomba_battery(stage_dir)):
                try:
                    action['body'] = behaviour_body_move(action, stage_dir=stage_dir, dry_run=dry_run, async_mode=True)
                except Exception:
                    pass
            else:
                eye_state = action.get('eye')
                dur_s = float(action.get('duration_s', 4.0))
                if eye_state:
                    eye_override_path = os.path.join(stage_dir, 'artifacts', 'eye-override.json')
                    try:
                        with open(eye_override_path, 'w') as ef:
                            json.dump({'state': eye_state, 'gaze_x': 0.0, 'gaze_y': 0.0, 'until': time.time() + dur_s}, ef)
                    except Exception:
                        pass
            if not dry_run and not quiet_muted and not getattr(duplex, 'pending', False) and behaviour_binary_wav is not None:
                wav = behaviour_binary_wav(action)
                if wav and len(wav) > 44:
                    audio_ctl.play_pcm_mono(wav[44:], rate=48000, timeout_s=10.0)
            return action
        except Exception:
            return None

    # Pet life (TOTO_PET_MODE=1, default on): mood-paced wandering with naps, bed on the dock at night,
    # earlier low-battery homing for the 24 V pack, and Binary chirps instead of robotic announcements.
    PET_MODE = os.environ.get('TOTO_PET_MODE', '1') == '1'
    PET_WANDER_MIN_V = float(os.environ.get('TOTO_WANDER_MIN_V', '25.0'))   # start a wander only above this (~31% 7S)
    PET_AUTO_DOCK_V = float(os.environ.get('TOTO_AUTO_DOCK_V', '24.4'))     # navigator diverts home at this (~22% 7S)
    PET_SOFT_STOP_V = float(os.environ.get('TOTO_SOFT_STOP_V', '23.6'))     # leaves reserve above 23.3 V inhibit / 23.0 V shutdown
    PET_IDLE_DOCK_V = float(os.environ.get('TOTO_IDLE_DOCK_V', '24.6'))     # idle and off the dock: go home (~25% 7S)
    _pet = {'bedtime_night': None}

    def _pet_local_hour():
        """(local hour as a float, the date the current night started)."""
        try:
            from zoneinfo import ZoneInfo
            from datetime import datetime, timedelta
            t = datetime.now(ZoneInfo(os.environ.get('TOTO_PET_TZ', 'America/Phoenix')))
            return t.hour + t.minute / 60.0, (t - timedelta(hours=12)).date().isoformat()
        except Exception:
            lt = time.localtime()
            return lt.tm_hour + lt.tm_min / 60.0, time.strftime('%Y-%m-%d', time.localtime(time.time() - 43200))

    def _pet_night():
        h, _ = _pet_local_hour()
        return h >= 22.5 or h < 7.0

    def _pet_may_wander(now_p):
        return not PET_MODE or not _pet_night()

    def _pet_next_rest_s():
        """Seconds to nap before the next wander: 3-10 min, shorter when lively, longer when sleepy or low."""
        if not PET_MODE:
            return 25.0
        import random
        rest = random.uniform(180.0, 600.0)
        try:
            emo, _ = behaviour_engine.mood.emotion(time.time()) if behaviour_engine is not None else ('calm', 0)
            rest *= {'excited': 0.5, 'playful': 0.5, 'curious': 0.6, 'happy': 0.8,
                     'sleepy': 1.6, 'bored': 0.7, 'sad': 1.4, 'tender': 1.2}.get(emo, 1.0)
            if isinstance(_bstate.get('bat_pct'), (int, float)) and _bstate['bat_pct'] < 40:
                rest *= 2.0
        except Exception:
            pass
        return rest

    _PET_CHIRPS = {
        'wander_start': (['ooh', 'explore'], 'curious', 0.7, 'curious'),
        'going_home': (['low_battery', 'home'], 'sleepy', 0.6, 'battery'),
        'home': (['home', 'charging'], 'happy', 0.5, 'charging'),
        'bedtime': (['yawn', 'good_night'], 'sleepy', 0.7, 'sleepy'),
    }

    def _pet_chirp(kind):
        """A short Binary line and eye for a pet moment; silent when muted."""
        try:
            words, emo, k, eye_state = _PET_CHIRPS[kind]
            if behaviour_engine is not None:
                behaviour_engine.mood.apply({'wander_start': 'explored', 'home': 'charged'}.get(kind, 'idle'), time.time())
            with open(os.path.join(stage_dir, 'artifacts', 'eye-override.json'), 'w') as ef:
                json.dump({'state': eye_state, 'gaze_x': 0.0, 'gaze_y': 0.0, 'until': time.time() + 4.0}, ef)
            if not dry_run and not quiet_muted:
                import binary_language as _bl
                audio_ctl.play_pcm_mono(_bl.say(words, emo, k), rate=48000, timeout_s=10.0)
        except Exception:
            pass

    def _pet_bedtime(now_p):
        """Once a night, an idle pet away from the dock goes to bed on it."""
        try:
            if not PET_MODE or not _pet_night() or dry_run or not continuous:
                return
            _, night = _pet_local_hour()
            if _pet['bedtime_night'] == night or is_tethered(stage_dir) or _bg_patrol_running() or _autonomy_is_active(stage_dir):
                return
            with open(os.path.join(stage_dir, 'artifacts', 'roomba-battery.json')) as bf:
                if json.load(bf).get('on_home_base') is True:
                    _pet['bedtime_night'] = night
                    return
            _pet['bedtime_night'] = night
            _pet_chirp('bedtime')
            res = execute_voice_command('return_to_dock', audio_ctl=audio_ctl, stage_dir=stage_dir,
                                        dry_run=dry_run, speak_english=False, learner=learner)
            if not res.get('inhibited'):
                _pet_chirp('home')
            print(json.dumps(dict(trigger_source='pet_bedtime', action=res)), flush=True)
        except Exception:
            pass

    # Behaviour-engine senses (expression only): people and cats arriving, battery, startup, Home Assistant, and Roamer wants.
    _bstate = {'person': False, 'person_seen': 0.0, 'person_left': 0.0, 'cat_seen': 0.0,
               'bat_pct': None, 'docked': None, 'started': False, 'ha_polling': False,
               'patrol_was_active': False, 'patrol_goal': None}
    _ha_pending = []          # filled by the HA worker thread, drained on the main loop only
    _roamer = None
    _ha_bridge = None
    _pack_dirs = [d for d in (os.path.dirname(os.path.abspath(__file__)), '/home/robot/robot-setup/audio') if os.path.isdir(d)]
    if PET_MODE:
        try:
            for _cand_dir in _pack_dirs:
                if os.path.isdir(os.path.join(_cand_dir, 'roam')):
                    if os.path.join(_cand_dir, 'roam') not in sys.path:
                        sys.path.insert(0, os.path.join(_cand_dir, 'roam'))
                    import wants as _roam_wants
                    _roamer = _roam_wants.Roamer(stage='free', seed=int(time.time()))
                    break
        except Exception:
            _roamer = None
    if not dry_run:
        try:
            for _cand_dir in _pack_dirs:
                _ha_rules_path = os.path.join(_cand_dir, 'home', 'ha_entities.json')
                if os.path.isfile(_ha_rules_path):
                    if os.path.join(_cand_dir, 'home') not in sys.path:
                        sys.path.insert(0, os.path.join(_cand_dir, 'home'))
                    if '/home/robot/robot-setup/dashboard' not in sys.path:
                        sys.path.insert(0, '/home/robot/robot-setup/dashboard')
                    import ha_events as _ha_events
                    import house_ha as _house_ha
                    _ha_bridge = _ha_events.HaBridge(
                        _house_ha.configuration(), _ha_events.load_rules(_ha_rules_path),
                        _ha_pending.append, interval_s=45.0)
                    break
        except Exception:
            _ha_bridge = None

    def _poll_ha_async():
        """Fetch Home Assistant states off the main thread (network I/O); events are handled in _drain_ha_events."""
        if _ha_bridge is None or _bstate.get('ha_polling'):
            return
        _bstate['ha_polling'] = True

        def _worker():
            try:
                _ha_bridge.poll()
            except Exception:
                pass
            finally:
                _bstate['ha_polling'] = False
        import threading as _threading
        _threading.Thread(target=_worker, daemon=True, name='toto-ha-poll').start()

    def _drain_ha_events():
        while _ha_pending:
            ev = _ha_pending.pop(0)
            try:
                _run_behaviour_event(ev)
                if _roamer is not None and ev.get('kind') in ('leigh_home', 'phone_away'):
                    h_loc, _ = _pet_local_hour()
                    _roamer.observe('ha.presence', time.time(), home=(ev.get('kind') == 'leigh_home'),
                                    weekday=time.localtime().tm_wday, hour=h_loc)
            except Exception:
                pass

    def _roam_mood(now_p):
        """Behaviour-engine mood dials plus an 'energy' dial from the Roomba battery, for the Roamer."""
        dials = {'happy': 0.0, 'confident': 0.0, 'social': 0.0, 'stimulated': 0.0}
        try:
            if behaviour_engine is not None:
                dials.update(behaviour_engine.mood.at(now_p))
        except Exception:
            pass
        pct = _bstate.get('bat_pct')
        dials['energy'] = max(-1.0, min(1.0, (float(pct) - 50.0) / 50.0)) if isinstance(pct, (int, float)) else 0.3
        return dials

    def _roam_place_pose(place):
        """Real map coordinates for a Roamer place: places.json map_pose, else a matching named place Toto learned
        on persistent-house-map.json. None if Toto has never been told where it is (never guessed)."""
        try:
            mp = (_roamer.places.get(place) or {}).get('map_pose')
            if isinstance(mp, dict) and isinstance(mp.get('x_m'), (int, float)) and isinstance(mp.get('y_m'), (int, float)):
                return float(mp['x_m']), float(mp['y_m'])
            with open(os.path.join(stage_dir, 'artifacts', 'persistent-house-map.json')) as hf:
                named = json.load(hf).get('named_places') or {}
            want = place.replace('_', ' ').strip().lower()
            for k, v in named.items():
                if isinstance(v, dict) and str(k).replace('_', ' ').strip().lower() == want \
                        and isinstance(v.get('x_m'), (int, float)) and isinstance(v.get('y_m'), (int, float)):
                    return float(v['x_m']), float(v['y_m'])
        except Exception:
            pass
        return None

    def _roam_patrol_finished(now_p):
        """Tell the Roamer how the last trip ended, from the navigator's final live-status stop_reason."""
        goal = _bstate.get('patrol_goal')
        _bstate['patrol_goal'] = None
        if _roamer is None or not goal:
            return
        reason = ''
        try:
            with open(os.path.join(stage_dir, 'artifacts', 'autonomy-live-status.json')) as lf:
                reason = str(json.load(lf).get('stop_reason') or '')
        except Exception:
            pass
        if reason in ('goal_reached', 'docked_on_home_base', 'returned_to_dock_zone'):
            _roamer.observe('drive.arrived', now_p)
        elif 'stuck' in reason or 'refused' in reason.lower() or 'blocked' in reason:
            _roamer.observe('drive.blocked', now_p, reason=reason)
        else:
            _roamer.observe('drive.cancelled', now_p)

    def _pet_wander_style():
        """(speed mm/s, trip metres) for a free wander, from mood: lively pets trot further, sleepy ones potter."""
        import random
        emo = 'calm'
        try:
            emo, _ = behaviour_engine.mood.emotion(time.time()) if behaviour_engine is not None else ('calm', 0)
        except Exception:
            pass
        speed, trip = {
            'excited': (185, 12.0), 'playful': (180, 11.0), 'curious': (170, 10.0), 'happy': (165, 9.0),
            'proud': (165, 9.0), 'calm': (150, 8.0), 'tender': (140, 6.0), 'bored': (160, 10.0),
            'shy': (135, 5.0), 'worried': (135, 5.0), 'sad': (130, 5.0), 'sleepy': (125, 4.0),
        }.get(emo, (155, 8.0))
        speed = int(max(110, min(190, speed + random.randint(-10, 10))))
        trip = round(max(3.0, min(12.0, trip * random.uniform(0.8, 1.15))), 2)
        if isinstance(_bstate.get('bat_pct'), (int, float)) and _bstate['bat_pct'] < 40:
            trip = min(trip, 5.0)
        return speed, trip

    def _behaviour_presence(face, cat):
        try:
            now_p = time.time()
            if face and face.get('looking'):
                if not _bstate['person']:
                    gap = now_p - _bstate['person_left'] if _bstate['person_left'] else 1e9
                    _bstate['person'] = True
                    _run_behaviour_event({'type': 'person', 'kind': 'appear', 'gap_s': round(gap, 1)})
                _bstate['person_seen'] = now_p
                if _roamer is not None:
                    _roamer.observe('person.seen', now_p, room=_roamer.toto_room)
            elif _bstate['person'] and now_p - _bstate['person_seen'] > 30.0:
                _bstate['person'] = False
                _bstate['person_left'] = now_p
                _run_behaviour_event({'type': 'person', 'kind': 'leave'})
            if cat and cat.get('cat_detected'):
                if now_p - _bstate['cat_seen'] > 120.0:
                    _run_behaviour_event({'type': 'cat', 'kind': 'enter'})
                _bstate['cat_seen'] = now_p
                if _roamer is not None:
                    _roamer.observe('cat.seen', now_p, room=_roamer.toto_room)
        except Exception:
            pass

    def _behaviour_battery():
        try:
            if not _bstate['started']:
                _bstate['started'] = True
                _run_behaviour_event({'type': 'system', 'kind': 'startup'})
            pct = None
            docked = None
            try:
                with open(os.path.join(stage_dir, 'artifacts', 'roomba-battery.json')) as bf:
                    bat = json.load(bf)
                if time.time() - float(bat.get('ts', 0)) <= 300:
                    if isinstance(bat.get('percent'), (int, float)) and not isinstance(bat.get('percent'), bool):
                        pct = float(bat['percent'])
                    if isinstance(bat.get('on_home_base'), bool):
                        docked = bat['on_home_base']
            except Exception:
                pass
            # Also fold in the 24 V 7S main battery (/run/toto-power/latest.json: 29.4 V full -> 23.0 V shutdown),
            # because the buck converter keeps the Roomba bay near 100% while the 24 V main pack discharges.
            try:
                if os.path.exists('/run/toto-power/latest.json'):
                    with open('/run/toto-power/latest.json') as pf:
                        pdata = json.load(pf)
                    if pdata.get('valid') is True and abs(time.time() - float(pdata.get('sampled_at', 0))) <= 5.0:
                        v24 = float(pdata.get('battery_24v_v') or pdata.get('voltage_v') or 0.0)
                        if 15.0 < v24 <= 31.0:
                            pct_24v = max(0.0, min(100.0, round((v24 - 23.00) / (29.40 - 23.00) * 100.0, 1)))
                            pct = pct_24v if pct is None else min(pct, pct_24v)
            except Exception:
                pass
            prev = _bstate['bat_pct']
            if isinstance(pct, (int, float)) and not isinstance(pct, bool):
                if prev is not None and pct < prev and any(prev > t >= pct for t in (40, 25)):
                    _run_behaviour_event({'type': 'battery', 'kind': 'level', 'pct': pct, 'falling': True})
                if pct >= 99 and docked is True and (prev is None or prev < 99):
                    _run_behaviour_event({'type': 'battery', 'kind': 'full', 'pct': pct})
                _bstate['bat_pct'] = pct
            if isinstance(docked, bool):
                if _bstate['docked'] is not None and docked != _bstate['docked']:
                    _run_behaviour_event({'type': 'battery', 'kind': 'docked' if docked else 'undocked'})
                _bstate['docked'] = docked
        except Exception:
            pass

    if not dry_run:
        _behaviour_battery()

    def _pick_non_repeating_fallback(qtext, tethered_now):
        nonlocal recent_replies
        for offset in range(8):
            cand = _local_conversational_fallback(
                qtext, learner=learner, tethered=tethered_now, variant_offset=offset
            )
            if cand not in recent_replies[-4:]:
                recent_replies.append(cand)
                recent_replies = recent_replies[-8:]
                return cand
        cand = _local_conversational_fallback(qtext, learner=learner, tethered=tethered_now)
        recent_replies.append(cand)
        recent_replies = recent_replies[-8:]
        return cand

    @name_only.utterance
    @speech_log.utterance
    def _handle_utterance(parsed_obj, event_dict):
        nonlocal awake_until, quiet_muted, voice_mode, chat_history, last_chat_fail_ts, last_reply_end, last_reply_norm
        if not parsed_obj.get('command') and str(parsed_obj.get('speaker_focus')).startswith('ignored_'):
            event_dict['chat_suppressed'] = 'speaker_not_matched'
            return False
        transcript_received = time.monotonic()
        if not parsed_obj.get('wake_detected') and not parsed_obj.get('command'):
            return False
        visual_speech.activity(time.time())
        cmd = parsed_obj.get('command')
        qtext = (parsed_obj.get('query_text') or '').strip()
        norm_text = (parsed_obj.get('normalized_text') or '').strip()
        if cmd in ('stop', 'quiet', 'halt', 'tether_on'):
            voice_attention.cancel()
            _stop_bg_patrol()
        # Information about a sound is awareness, not a request to turn.
        if cmd == 'sound_direction':
            cmd = None
            qtext = norm_text or 'locate my voice'
        resolved_place = None
        tethered_now = is_tethered(stage_dir)
        heard_mic = event_dict.get('followup_mic', event_dict.get('mic', {}))
        vd_info = heard_mic.get('voice_direction') if isinstance(heard_mic, dict) else None
        if (parsed_obj.get('speech_addressed') is True
                and isinstance(vd_info, dict) and vd_info.get('ok') is True
                and vd_info.get('bearing') in ('left', 'right', 'center')
                and not dry_run):
            gx_voice = -0.68 if vd_info['bearing'] == 'left' else (0.68 if vd_info['bearing'] == 'right' else 0.0)
            try:
                eye_override_path = os.path.join(stage_dir, 'artifacts', 'eye-override.json')
                with open(eye_override_path, 'w') as ef:
                    json.dump({'state': 'listen', 'gaze_x': gx_voice, 'gaze_y': 0.08, 'until': time.time() + 5.5}, ef)
            except Exception:
                pass

        # Only accepted owner speech may explicitly update memory/preferences.
        # Handle these before generic stop/wait matching (e.g. "stop learning").
        if norm_text and (parsed_obj.get('wake_word_matched') or (is_awake and not quiet_muted)):
            learning_result = conversation_learning.handle_parsed(parsed_obj)
            if learning_result is not None:
                if parsed_obj.get('wake_word_matched'):
                    quiet_muted = False
                event_dict['learning'] = {k: learning_result[k] for k in ('kind', 'saved')}
                if not dry_run:
                    audio_ctl.speak_text(learning_result['reply'], mode='english')
                awake_until = time.time() + lease_seconds
                speaker_focus.renew(lease_seconds)
                last_reply_end = time.time()
                last_reply_norm = learning_result['reply'].lower()
                return True

        # A conversational interruption can stop speech/motion AND retain its
        # correction. Plain wait/stop/quiet keeps the existing command behavior.
        if parsed_obj.get('barge_in') and cmd in ('stop', 'halt'):
            followup = interruption_followup(norm_text)
            if followup:
                event_dict['interruption_stop'] = execute_voice_command(
                    'stop', audio_ctl=audio_ctl, stage_dir=stage_dir, dry_run=dry_run,
                    speak_english=False, learner=learner, utterance=norm_text)
                cmd, qtext = None, followup

        if cmd == 'halt':
            # Bare "stop" from the room: stop motion only; Toto keeps chatting.
            event_dict['action'] = execute_voice_command(
                'stop', audio_ctl=audio_ctl, stage_dir=stage_dir, dry_run=dry_run,
                speak_english=False, learner=learner, utterance=norm_text)
            return True

        # Highest priority: if the user says "stop", "stop talking", "be quiet", "shut up", "goodbye", etc.,
        # immediately stop all speech & motion, clear active conversation lease, and mute unsolicited speech.
        if cmd in ('stop', 'quiet'):
            quiet_muted = True
            awake_until = 0.0
            speaker_focus.clear()
            action_res = execute_voice_command(
                cmd,
                audio_ctl=audio_ctl,
                stage_dir=stage_dir,
                dry_run=dry_run,
                speak_english=False,
                learner=learner,
                utterance=norm_text,
            )
            event_dict['action'] = action_res
            return True

        # If previously muted via "stop"/"quiet", only unmute when explicitly addressed with the wake word ("Toto"/"Hey Toto") or "unmute"
        if quiet_muted and parsed_obj.get('wake_word_matched'):
            quiet_muted = False

        if cmd == 'unmute':
            quiet_muted = False
            awake_until = time.time() + lease_seconds
            speaker_focus.renew(lease_seconds)
            if not dry_run:
                audio_ctl.voice_mode = 'english'
                audio_ctl.speak_text('Hey! Good to be talking with you again.', intro_motif='yes')
            event_dict['action'] = dict(executed='unmute', quiet=False)
            return True

        if quiet_muted:
            return False

        # Follow-up listening must not turn the tail of our own reply into chat.
        if cmd is None and qtext and last_reply_end:
            import difflib
            elapsed = time.time() - last_reply_end
            if (elapsed < 0.25 and not parsed_obj.get('barge_in')) or (elapsed < 10 and len(norm_text) >= 8 and last_reply_norm
                    and difflib.SequenceMatcher(None, norm_text, last_reply_norm).ratio() > 0.6):
                return False

        # Check autonomous self-learning triggers (facts, places, bearings, objects, mood, gaze adjustments, reinforcement)
        if learner is not None and norm_text and cmd not in ('tether_on', 'tether_off', 'mode_binary', 'mode_english'):
            learned_ev = learner.observe_utterance(norm_text, tethered=tethered_now)
            if learned_ev is not None:
                awake_until = time.time() + lease_seconds
                speaker_focus.renew(lease_seconds)
                if learned_ev.get('kind') == 'teach_visual_object' and not dry_run:
                    scene = analyze_live_scene(learner=learner, stage_dir=stage_dir)
                    fg = scene.get('foreground') or dict(color_name='colored', rgb_mean=[128, 128, 128], dist_m=0.85)
                    obj_info = learner.learn_visual_object(learned_ev['object_name'], fg)
                    if obj_info:
                        learned_ev = dict(
                            kind='learned_object',
                            object=obj_info,
                            reply=(
                                f'Oh cool, I see your {obj_info["object"]} right there! '
                                f'I will remember what it looks like.'
                            ),
                        )
                elif learned_ev.get('kind') in ('learned_place_bearing', 'learned_place') and not dry_run:
                    try:
                        sys.path.insert(0, stage_dir)
                        from toto_house_mapper import HouseOccupancyMapper
                        hm = HouseOccupancyMapper(persist_path=os.path.join(stage_dir, 'artifacts', 'persistent-house-map.json'))
                        hm.save_artifacts(os.path.join(stage_dir, 'artifacts'), 'place-tagged')
                    except Exception:
                        pass
                elif learned_ev.get('kind') == 'adjust_gaze_pitch' and not dry_run:
                    subprocess.run(
                        ['python3', f'{stage_dir}/kinect_neck_controller.py',
                         '--deg', f'{learned_ev["target_deg"]:.1f}', '--eye', 'curious'],
                        capture_output=True, timeout=15,
                    )
                elif learned_ev.get('kind') == 'phone_attached_on' and not dry_run:
                    try:
                        from v14_neck_controller import v14_set_pose
                        v14_set_pose([0, 110, -5, -90, 0, 90], duration_ms=1200)
                    except Exception:
                        pass
                reaction_bridge.trigger('delight')
                req_eye = learned_ev.get('eye_state')
                if behaviour_body_move is not None and voice_attention.allow_idle_roaming():
                    try:
                        behaviour_body_move(
                            {'eye': req_eye or 'love', 'emotion': 'happy', 'intensity': 2, 'duration_s': 4.5},
                            stage_dir=stage_dir, dry_run=dry_run, async_mode=True,
                        )
                    except Exception:
                        pass
                audio_ctl._set_eye(req_eye or 'love', duration_s=7.5 if req_eye else 4.0)
                if not quiet_muted and not dry_run:
                    if voice_mode == 'english' and learned_ev.get('reply'):
                        audio_ctl.voice_mode = 'english'
                        audio_ctl.speak_text(learned_ev['reply'], intro_motif='happy')
                    else:
                        audio_ctl.play_motif('happy', level=0.06, update_eye=True)
                awake_until = time.time() + lease_seconds
                speaker_focus.renew(lease_seconds)
                if req_eye:
                    audio_ctl._set_eye(req_eye, duration_s=6.5)
                else:
                    try:
                        from toto_vector_engine import classify_reply_emotion, VectorMoodManager
                        emo = classify_reply_emotion(norm_text, learned_ev.get('reply', ''))
                        VectorMoodManager().record_stimulus(emo.get('stimulus', 'voice_chat'))
                        audio_ctl._set_eye(emo.get('eye', 'gotit'), duration_s=float(emo.get('duration_s', 4.0)))
                    except Exception:
                        audio_ctl._set_eye('listen', duration_s=4.0)
                learner.record_episode(
                    transcript=norm_text,
                    command=learned_ev.get('kind'),
                    chat_reply=learned_ev.get('reply'),
                )
                event_dict['learned'] = learned_ev
                return True
            if cmd is None:
                cmd = learner.match_alias(norm_text)
            if cmd is None:
                place_res = learner.resolve_place_goal(norm_text)
                if place_res is not None:
                    if place_res.get('found'):
                        if place_res.get('is_dock'):
                            cmd = 'return_to_dock'
                        else:
                            cmd = 'go_to_place'
                            resolved_place = place_res
                    else:
                        awake_until = time.time() + lease_seconds
                        speaker_focus.renew(lease_seconds)
                        req_place = place_res.get('requested_place', 'that room')
                        msg = f"Hmm, I'm not sure where the {req_place} is yet—point me toward it sometime and I'll remember!"
                        if not quiet_muted and not dry_run and voice_mode == 'english':
                            audio_ctl.voice_mode = 'english'
                            audio_ctl.speak_text(msg, intro_motif='curious')
                        awake_until = time.time() + lease_seconds
                        speaker_focus.renew(lease_seconds)
                        event_dict['action'] = dict(executed='unknown_place', **place_res)
                        return True

        if voice_mode == 'english' and cmd in ('hello', 'talk_to_me', 'be_curious'):
            cmd, qtext = None, norm_text or qtext
        if cmd == 'mode_binary':
            voice_mode = 'binary'
            audio_ctl.voice_mode = 'binary'
            awake_until = time.time() + lease_seconds
            speaker_focus.renew(lease_seconds)
            reaction_bridge.trigger('agreement')
            if not quiet_muted and not dry_run:
                audio_ctl.play_motif('yes', level=0.06, update_eye=True)
            event_dict['action'] = dict(executed='mode_binary', mode='binary')
            return True
        if cmd == 'mode_english':
            voice_mode = 'english'
            audio_ctl.voice_mode = 'english'
            awake_until = time.time() + lease_seconds
            speaker_focus.renew(lease_seconds)
            reaction_bridge.trigger('agreement')
            if not quiet_muted and not dry_run:
                audio_ctl.speak_text('Sounds good, I will stick to English!', intro_motif='yes')
            event_dict['action'] = dict(executed='mode_english', mode='english')
            return True

        if cmd is not None:
            if cmd in ('hello', 'status', 'battery', 'capabilities', 'talk_to_me', 'be_curious'):
                event_dict['voice_attention'] = voice_attention.submit(
                    vd_info,
                    addressed=parsed_obj.get('speech_addressed') is True,
                    command=cmd,
                )
            awake_until = time.time() + lease_seconds
            speaker_focus.renew(lease_seconds)
            reaction_bridge.trigger('agreement')
            if not quiet_muted and not dry_run:
                audio_ctl.play_motif('yes', level=0.06, update_eye=True)
            action_res = execute_voice_command(
                cmd,
                audio_ctl=audio_ctl,
                stage_dir=stage_dir,
                dry_run=dry_run,
                speak_english=(not quiet_muted and voice_mode == 'english'),
                learner=learner,
                place_goal=resolved_place,
                utterance=norm_text,
                voice_direction=vd_info,
            )
            awake_until = time.time() + lease_seconds
            speaker_focus.renew(lease_seconds)
            audio_ctl._set_eye('listen', duration_s=4.0)
            if learner is not None:
                learner.record_episode(transcript=norm_text, command=cmd, action_result=action_res)
            event_dict['action'] = action_res
            return True

        ambient = bool(parsed_obj.get('ambient'))
        if cmd is None and qtext and not dialogue.admit(
                parsed_obj, event_dict.get('followup_mic') or event_dict.get('mic') or {},
                qtext, last_reply_end, chat_history, just_called='followup_mic' in event_dict):
            event_dict['chat_suppressed'] = 'not_my_turn'
            return False
        if last_reply_end and time.time() - last_reply_end > 90:
            chat_history.clear()  # Preserve repetition memory without reviving a stale topic.
        if ambient and qtext:
            import difflib
            now_a = time.time()
            if now_a - last_reply_end < 1.5 and not parsed_obj.get('barge_in'):
                return False  # tail of Toto's own voice / don't talk straight over people
            if last_reply_norm and difflib.SequenceMatcher(None, norm_text, last_reply_norm).ratio() > 0.6:
                return False  # echo of what Toto just said
            if now_a - last_face_ts > 120 and not qtext.endswith('?') and len(norm_text.split()) < 5:
                return False  # nobody seen lately: likely TV/background, need a longer line or a question
        if qtext and len(qtext) >= 2:
            heard = event_dict.get('followup_mic', event_dict.get('mic', {}))
            event_dict['voice_attention'] = voice_attention.submit(
                heard.get('voice_direction'),
                addressed=parsed_obj.get('speech_addressed') is True, command=cmd)
            awake_until = time.time() + lease_seconds
            speaker_focus.renew(lease_seconds)
            audio_ctl._set_eye('think', duration_s=5.0)
            reaction_bridge.trigger('curiosity')
            resp = {}  # Only this chat turn may supply grounding evidence.
            # The thinking eye acknowledges the turn without delaying inference.
            reply_text = ''
            if chat_client is not None and (time.time() - last_chat_fail_ts) >= chat_retry_cooldown_s:
                try:
                    hist_for_llm = (
                        learner.build_history_with_learned_context(qtext, chat_history, tethered=tethered_now)
                        if learner is not None and not getattr(chat_client, "fast_conversation", False) else chat_history[-6:]
                    )
                    chat_t0 = time.monotonic()
                    if hasattr(chat_client, 'set_voice_direction'):
                        heard = event_dict.get('followup_mic', event_dict.get('mic', {}))
                        chat_client.set_voice_direction(heard.get('voice_direction'))
                    resp = chat_client.chat({'text': qtext[:1500], 'vision': False, 'history': hist_for_llm})
                    chat_elapsed = resp.get('reply_seconds')
                    if not isinstance(chat_elapsed, (int, float)):
                        chat_elapsed = time.monotonic() - chat_t0
                    reply_text = (resp.get('reply') or '').strip()
                    event_dict['chat_timing'] = {k: resp[k] for k in ('provider', 'model', 'first_text_seconds', 'reply_seconds') if k in resp}
                    try:
                        if float(chat_elapsed) > 1.5:
                            _run_behaviour_event({'type': 'chat', 'kind': 'reply_slow', 'seconds': round(float(chat_elapsed), 2)})
                    except Exception:
                        pass
                except Exception as exc:
                    last_chat_fail_ts = time.time()
                    event_dict['chat_error'] = type(exc).__name__
            if not reply_text and ambient:
                try:
                    _run_behaviour_event({'type': 'chat', 'kind': 'cant_parse'})
                except Exception:
                    pass
                return False  # room talk: no canned fallback
            if not reply_text:
                try:
                    _run_behaviour_event({'type': 'chat', 'kind': 'cant_parse'})
                except Exception:
                    pass
                event_dict['chat_suppressed'] = 'no_fresh_generated_reply'
                return False
            if reply_text:
                reason = spoken_dialogue.consider(qtext, reply_text, chat_history,
                    visual=bool(resp.get('dialogue_visual', False)),
                    verified=bool(resp.get('dialogue_verified', False)))
                if reason != 'allow':
                    event_dict['chat_suppressed'] = reason
                    return False
                chat_history.append({'role': 'user', 'content': qtext[:1500]})
                chat_history.append({'role': 'assistant', 'content': reply_text[:1500]})
                chat_history = chat_history[-6:]
                if learner is not None:
                    learner.update_mood('chat')
                    learner.record_episode(transcript=qtext, command='chat', chat_reply=reply_text)
                reaction_bridge.trigger('delight')
                emo_info = {'eye': 'happy', 'motif': 'yes', 'stimulus': 'voice_chat', 'duration_s': 4.0}
                try:
                    from toto_vector_engine import classify_reply_emotion, VectorMoodManager
                    emo_info = classify_reply_emotion(qtext, reply_text)
                    if not dry_run:
                        VectorMoodManager().record_stimulus(emo_info.get('stimulus', 'voice_chat'))
                except Exception:
                    pass
                if behaviour_body_move is not None and voice_attention.allow_idle_roaming() and not voice_attention.busy:
                    try:
                        behaviour_body_move(
                            {
                                'eye': emo_info.get('eye', 'happy'),
                                'emotion': emo_info.get('motif', 'happy'),
                                'intensity': 2,
                                'duration_s': float(emo_info.get('duration_s', 4.5)),
                            },
                            stage_dir=stage_dir,
                            dry_run=dry_run,
                            async_mode=True,
                        )
                    except Exception:
                        pass
                if not quiet_muted and not dry_run:
                    if voice_mode == 'english':
                        audio_ctl.voice_mode = 'english'
                        audio_ctl._set_eye('talk', duration_s=6.0)
                        speech_started = time.monotonic()
                        speech_result = audio_ctl.speak_text(reply_text[:600], intro_motif=emo_info.get('motif', 'yes'))
                        ready_s = speech_result.get('ready_seconds')
                        if isinstance(ready_s, (float, int)):
                            event_dict['transcript_to_player_seconds'] = round(
                                speech_started - transcript_received + ready_s, 3)
                        event_dict['speech_played'] = bool(speech_result.get('played'))
                        if speech_result.get('speech_error'):
                            event_dict['speech_error'] = speech_result['speech_error']
                        event_dict['speech_interrupted'] = bool(speech_result.get('interrupted'))
                        event_dict['duplex_capture'] = bool(speech_result.get('duplex_capture'))
                        if speech_result.get('interrupted'):
                            chat_history[-1]['content'] = '[Interrupted; may not have been heard] ' + reply_text[:1400]
                        event_dict['speech_timing'] = {k: speech_result[k] for k in ('ready_seconds', 'playback_seconds') if k in speech_result}
                        event_dict['speech_seconds'] = round(time.monotonic() - speech_started, 3)
                    else:
                        audio_ctl.play_motif(emo_info.get('motif', 'happy'), level=0.06, update_eye=True)
                awake_until = time.time() + lease_seconds
                speaker_focus.renew(lease_seconds)
                last_reply_end = time.time()
                last_reply_norm = re.sub(r'[^a-z0-9\s\']+', ' ', reply_text.lower()).strip()
                audio_ctl._set_eye(emo_info.get('eye', 'listen'), duration_s=float(emo_info.get('duration_s', 4.5)))
                event_dict['chat_reply'] = reply_text
                return True
        return False

    events = []
    cycle = 0
    try:
        while continuous or cycle < max_cycles:
            cycle += 1
            now_s = time.time()
            try:
                chg24 = update_24v_charging_tether(stage_dir, now_ts=now_s)
                if chg24.get('tether_changed') and chg24.get('charging') and _bg_patrol_running():
                    _stop_bg_patrol()
            except Exception:
                pass
            nav_busy = _bg_patrol_running() or _autonomy_is_active(stage_dir)
            if _bstate.get('patrol_was_active') and not nav_busy:
                _bstate['patrol_was_active'] = False
                try:
                    _roam_patrol_finished(now_s)
                except Exception:
                    pass
            if _ha_pending and not nav_busy:
                _drain_ha_events()
            if (now_s - last_behaviour_tick_ts) >= 60.0 and (not nav_busy or (PET_MODE and _bg_patrol_running())):
                last_behaviour_tick_ts = now_s
                for _tick_fn in (lambda: _run_behaviour_event({'type': 'tick'}), _behaviour_battery,
                                 _poll_ha_async, lambda: _pet_bedtime(now_s)):
                    try:
                        _tick_fn()
                    except Exception:
                        pass
            if (
                not dry_run
                and not nav_busy
                and (now_s - last_autodock_check) >= 45.0
                and (now_s - last_autodock_trigger) >= (300.0 if PET_MODE else 600.0)
            ):
                last_autodock_check = now_s
                ad_check = _check_idle_low_battery_autodock(stage_dir, m18_low_v=PET_IDLE_DOCK_V if PET_MODE else 24.60)
                if ad_check.get('should_autodock'):
                    last_autodock_trigger = now_s
                    if PET_MODE:
                        _pet_chirp('going_home')
                    elif not quiet_muted and voice_mode == 'english':
                        audio_ctl.voice_mode = 'english'
                        audio_ctl.speak_text(
                            f"My battery is getting a bit low at {ad_check.get('voltage_v', 17.6):.1f} volts, so I'm going to head back to my dock and charge up.",
                            intro_motif='battery',
                        )
                    ad_res = execute_voice_command(
                        'return_to_dock',
                        audio_ctl=audio_ctl,
                        stage_dir=stage_dir,
                        dry_run=dry_run,
                        speak_english=(not PET_MODE and not quiet_muted and voice_mode == 'english'),
                        learner=learner,
                    )
                    if PET_MODE and not (ad_res or {}).get('inhibited'):
                        _pet_chirp('home')
                    ad_ev = dict(cycle=cycle, trigger_source='low_battery_autodock', autodock=ad_check, action=ad_res)
                    events.append(ad_ev)
                    print(json.dumps(ad_ev), flush=True)
                    continue

            is_awake = (now_s < awake_until) and not quiet_muted
            tethered_idle = is_tethered(stage_dir) and not is_awake
            trigger_source = 'active_lease' if is_awake else None
            gaze_info = None
            cat_info = None
            pref_neck = float((learner.data.get('priors') or {}).get('preferred_face_neck_deg', 18.0)) if learner else 18.0

            # Periodic self-diagnostic & auto-repair watchdog when idle (silent in background; only speaks when asked)
            if not dry_run and not is_awake and not tethered_idle and not nav_busy and (now_s - last_self_check_ts) >= self_check_interval_s:
                last_self_check_ts = now_s
                sc_report = run_self_diagnostics_and_repair(
                    stage_dir=stage_dir,
                    auto_repair=True,
                    learner=learner,
                    dry_run=dry_run,
                )
                last_reported_issues_sig = '|'.join(sc_report.get('issues') or [])
                # Prevent EMEET M1A 15-minute idle auto-power-off by sending 50ms of zero-amplitude PCM every ~8 minutes
                if sc_report.get('subsystems', {}).get('audio_m1a', {}).get('m1a_present') and (cycle % 8 == 0):
                    try:
                        audio_ctl.play_pcm_mono(b'\x00' * 4800, rate=48000, timeout_s=2.0)
                    except Exception:
                        pass

            # 0a. Vector-style Autonomous Free-Wander Patrol when untethered, idle, and battery >= 23.5V
            if (
                not dry_run
                and not is_awake
                and not quiet_muted
                and not is_tethered(stage_dir)
                and voice_attention.allow_idle_roaming()
                and not _autonomy_is_active(stage_dir)
                and not _bg_patrol_running()
                and (now_s - last_free_wander_ts) >= free_wander_interval_s
                and (now_s - last_activity_ts) >= 25.0
                and _pet_may_wander(now_s)
            ):
                last_free_wander_ts = now_s
                free_wander_interval_s = _pet_next_rest_s()
                _behaviour_battery()
                v_ok = False
                try:
                    with open("/run/toto-power/latest.json") as pf:
                        v_ok = float(json.load(pf).get("voltage_v", 0.0)) >= (PET_WANDER_MIN_V if PET_MODE else 24.6)
                except Exception:
                    v_ok = False
                # Do not back off the Home Base while the Roomba battery (or 24V pack) is still charging below 80%
                if v_ok and _bstate.get('docked') is True and isinstance(_bstate.get('bat_pct'), (int, float)) and _bstate['bat_pct'] < 80.0:
                    v_ok = False
                if v_ok:
                    try:
                        from toto_vector_engine import VectorMoodManager
                        VectorMoodManager().record_stimulus("motion_explore")
                    except Exception:
                        pass
                    if continuous:
                        # Non-blocking background dog-like house patrol: keep microphone active so Toto stops immediately if called!
                        try:
                            if learner and bool(learner.data.get('phone_attached', False)):
                                from v14_neck_controller import v14_set_pose
                                v14_set_pose([0, 75, -15, -65, 0, 90], duration_ms=1000)
                        except Exception:
                            pass
                        # Starting on the charger: back off ~25 cm and turn 90 deg first (same as the 'explore'
                        # command), and pin the dock there, instead of driving forward into the dock.
                        _undock_args = []
                        try:
                            with open(os.path.join(stage_dir, 'artifacts', 'roomba-battery.json')) as bf:
                                if json.load(bf).get('on_home_base') is True:
                                    _undock_args = ['--mark-start-as-dock', '--initial-reverse-m', '0.25',
                                                    '--initial-turn-deg', random.choice(('90.0', '-90.0'))]
                        except Exception:
                            _undock_args = []
                        try:
                            _roam_goal = None
                            _w_speed, _w_trip = _pet_wander_style() if PET_MODE else (165, 12.0)
                            _speed_arg = ['--speed-mm-s', str(_w_speed)]
                            _trip_m = _w_trip
                            _goal_args = []
                            # If off the dock and Roomba/24V battery is <= 28%, use Toto's brain to return to dock instead of wandering
                            if _bstate.get('docked') is not True and isinstance(_bstate.get('bat_pct'), (int, float)) and _bstate['bat_pct'] <= 28.0:
                                _goal_args = ['--return-to-dock']
                                _trip_m = 12.0
                            elif _roamer is not None:
                                try:
                                    _h_loc, _ = _pet_local_hour()
                                    _bp = _bstate.get('bat_pct')
                                    _r_msgs = _roamer.tick(now_s, _roam_mood(now_s), dict(
                                        hour=_h_loc, weekday=time.localtime().tm_wday,
                                        battery=(float(_bp) / 100.0) if isinstance(_bp, (int, float)) else 0.85,
                                        docked=bool(_bstate.get('docked')), quiet=quiet_muted,
                                        alert=False, estop_ok=True, neck_parked=True,
                                    ))
                                    _roam_goal = next((m for m in _r_msgs if m.get('type') == 'goal'), None)
                                    if _roam_goal and _roam_goal.get('want') == 'rest':
                                        _goal_args = ['--return-to-dock']
                                    elif _roam_goal:
                                        _pose = _roam_place_pose(_roam_goal.get('place'))
                                        if _pose is None:
                                            # Toto has never been shown this place: don't guess coordinates.
                                            _roamer.observe('drive.rejected', now_s, reason='place not on map yet')
                                            _roam_goal = None
                                        else:
                                            _goal_args = ['--goal-x', f'{_pose[0]:.3f}', '--goal-y', f'{_pose[1]:.3f}',
                                                          '--goal-label', str(_roam_goal['place'])]
                                    if _roam_goal:
                                        _speed_arg = ['--speed-class', str(_roam_goal.get('speed_class') or 'stroll')]
                                        _trip_m = 12.0
                                        _roamer.observe('drive.accepted', now_s)
                                except Exception:
                                    _roam_goal = None
                                    _goal_args = []
                            bg_patrol_proc = subprocess.Popen(
                                ['python3', f'{stage_dir}/auto_drive_explorer.py',
                                 '--max-segments', '40', '--max-total-m', f'{_trip_m:.2f}',
                                 '--step-m', '0.65', '--save-rgb']
                                + _speed_arg
                                + _goal_args
                                + (_undock_args if _goal_args != ['--return-to-dock'] else [])
                                + (['--auto-dock-m18-v', f'{PET_AUTO_DOCK_V:.2f}', '--m18-soft-stop-v', f'{PET_SOFT_STOP_V:.2f}']
                                   if PET_MODE else []),
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                            )
                            _bstate['patrol_was_active'] = True
                            _bstate['patrol_goal'] = _roam_goal
                            fw_ev = dict(cycle=cycle, trigger_source="autonomous_free_wander_started", pid=bg_patrol_proc.pid,
                                         speed=_speed_arg[-1], trip_m=_trip_m)
                            if _roam_goal:
                                fw_ev['roam_goal'] = {k: _roam_goal.get(k) for k in ('place', 'want', 'reason', 'speed_class')}
                            if PET_MODE:
                                _pet_chirp('going_home' if _goal_args == ['--return-to-dock'] else 'wander_start')
                            events.append(fw_ev)
                            print(json.dumps(fw_ev), flush=True)
                        except Exception:
                            bg_patrol_proc = None
                    else:
                        fw_res = _run_nav_command(
                            stage_dir,
                            ["--max-segments", "8", "--max-total-m", "3.20", "--step-m", "0.55", "--speed-mm-s", "155", "--save-rgb"],
                            timeout_s=95,
                        )
                        fw_ev = dict(cycle=cycle, trigger_source="autonomous_free_wander", action=fw_res)
                        events.append(fw_ev)
                        print(json.dumps(fw_ev), flush=True)
                        continue

            # 0. Autonomous Curiosity Sweep when idle (expressive physical head/neck/eye/chassis curiosity without unsolicited speech)
            curiosity_on = (learner is None) or bool(learner.data.get('curiosity_enabled', True))
            if (
                not dry_run
                and not is_awake
                and not quiet_muted
                and not tethered_idle
                and not nav_busy
                and enable_gaze
                and curiosity_on
                and (now_s - last_curiosity_sweep) >= curiosity_interval_s
            ):
                last_curiosity_sweep = now_s
                curiosity_phase = (curiosity_phase + 1) % 4
                eye_override_path = os.path.join(stage_dir, 'artifacts', 'eye-override.json')
                if curiosity_phase == 1 and cat_detector is not None:
                    gx_c = -0.45 if (cycle % 2 == 0) else 0.45
                    gy_c = -0.45
                    c_emo = ('curious', 'thinking', 1)
                elif curiosity_phase == 2:
                    gx_c = 0.40 if (cycle % 2 == 0) else -0.40
                    gy_c = 0.22
                    c_emo = ('awake', 'excited', 1)
                elif curiosity_phase == 3:
                    gx_c = -0.30 if (cycle % 2 == 0) else 0.30
                    gy_c = 0.12
                    c_emo = ('happy', 'playful', 1)
                else:
                    gx_c = 0.45 if (cycle % 2 == 0) else -0.45
                    gy_c = 0.15
                    c_emo = ('curious', 'curious', 2)
                try:
                    with open(eye_override_path, 'w') as ef:
                        json.dump({'state': c_emo[0], 'gaze_x': gx_c, 'gaze_y': gy_c, 'until': time.time() + 4.5}, ef)
                except Exception:
                    pass
                if (behaviour_body_move is not None and voice_attention.allow_idle_roaming()
                        and not voice_attention.busy and curiosity_phase == 0
                        and not is_docked_critical_roomba_battery(stage_dir)
                        and _bstate.get('docked') is not True):
                    try:
                        v24_ok = True
                        if os.path.exists('/run/toto-power/latest.json'):
                            with open('/run/toto-power/latest.json') as pf:
                                v24_ok = float(json.load(pf).get('voltage_v', 25.0)) >= 24.3
                        if v24_ok:
                            behaviour_body_move(
                                {'eye': c_emo[0], 'emotion': c_emo[1], 'intensity': c_emo[2], 'duration_s': 4.0},
                                stage_dir=stage_dir,
                                dry_run=dry_run,
                                async_mode=True,
                            )
                    except Exception:
                        pass

            # Refresh camera presence each listening cycle (skip when tethered in Quiet Standby or if background patrol is using Kinect).
            camera_face = None
            docked_crit_cycle = is_docked_critical_roomba_battery(stage_dir)
            if not duplex.pending and gaze_detector is not None and not quiet_muted and not tethered_idle and not nav_busy:
                rgb = capture_single_kinect_rgb(timeout_s=0.25)
                if rgb is not None:
                    gaze_info = gaze_detector.detect_looking_face(rgb, allow_profile=False, allow_skin_fallback=False)
                    camera_face = gaze_info
                    if not gaze_info.get('looking'):
                        camera_face = camera_detector.detect_looking_face(
                            rgb, allow_profile=True, allow_skin_fallback=False)
                    if gaze_info.get('looking'):
                        last_face_ts = time.time()
                    if (not voice_attention.busy and not docked_crit_cycle
                            and gaze_info.get('looking') and int(gaze_info.get('eyes_detected', 0)) >= 1
                            and not _autonomy_is_active(stage_dir)
                            and (now_s - last_gaze_servo_ts) >= gaze_servo_cooldown_s):
                        last_gaze_servo_ts = time.time()
                        servo_res = servo_face_gaze_in_place(
                            stage_dir=stage_dir,
                            rgb_bytes=rgb,
                            gaze_detector=gaze_detector,
                            learner=learner,
                            current_neck_deg=pref_neck,
                            dry_run=dry_run,
                        )
                        gaze_info['servo'] = servo_res
                    if cat_detector is not None:
                        cat_info = cat_detector.detect_cat(rgb)
                        if (cat_info and cat_info.get('cat_detected') and cat_info.get('best_cat')
                                and not voice_attention.busy and not docked_crit_cycle
                                and not _autonomy_is_active(stage_dir)
                                and (now_s - last_gaze_servo_ts) >= 8.0):
                            last_gaze_servo_ts = time.time()
                            cat_info['play_servo'] = servo_cat_play_in_place(
                                stage_dir=stage_dir,
                                cat_info=cat_info,
                                audio_ctl=audio_ctl,
                                learner=learner,
                                current_neck_deg=pref_neck,
                                dry_run=dry_run,
                            )
                            # Cat safety ("visit, never chase"): never launch wheel pursuit when a cat is spotted in camera view.
                    visual_speech.observe(time.time(), face=gaze_info, cat=cat_info)
                    _behaviour_presence(gaze_info, cat_info)

            camera_listening.observe(time.monotonic(), camera_face)
            camera_visible = camera_listening.visible(time.monotonic(), quiet=quiet_muted)
            # 2. Record microphone window
            rec_seconds = 2.5 if is_awake else window_s
            try:
                mic_stats = audio_ctl.record_microphone(
                    seconds=rec_seconds,
                    wav_16k_out=LIVE_MIC_WAV,
                    update_eye=is_awake,
                    endpoint=True,
                )
            except Exception:
                time.sleep(2.0)
                continue
            has_voice = bool(mic_stats.get('speech_detected'))
            if has_voice:
                visual_speech.activity(time.time())
            asr_started = time.monotonic()
            text = asr.transcribe(LIVE_MIC_WAV) if has_voice else ''
            asr_seconds = round(time.monotonic() - asr_started, 3)

            # Evaluate the conversation window after capture/ASR; a long
            # recording must not revive an expired window. Only the anchored
            # speaker can continue a conversation without repeating Toto.
            is_awake = (time.time() < awake_until) and not quiet_muted
            nav_busy = nav_busy or _bg_patrol_running() or _autonomy_is_active(stage_dir)
            parsed = parse_wake_and_command(text, awake=is_awake)
            parsed['barge_in'] = bool(mic_stats.get('barge_in'))
            # Reject faint chassis/motor rumble ASR hallucinations or casual unaddressed "wait..."/"shut up" sentences
            norm_words = (parsed.get('normalized_text') or '').split()
            if (not parsed.get('wake_word_matched')
                    and parsed.get('command') in ('stop', 'halt', 'quiet')
                    and (float(mic_stats.get('rms', 0.0)) < (420.0 if nav_busy else 28.0)
                         or float(mic_stats.get('voiced_seconds', 0.0)) < 0.28
                         or len(norm_words) > 4
                         or (parsed.get('command') == 'quiet' and not is_awake)
                         or (not is_awake and norm_words not in (['stop'], ['halt'], ['freeze'])))):
                parsed.update(wake_detected=False, wake_word_matched=False, command=None,
                              query_text='', normalized_text='')
            is_direct_tether_cmd = (parsed.get('command') in ('tether_on', 'tether_off')) and (is_awake or parsed.get('wake_word_matched'))
            # In Quiet Standby Mode (not is_awake), only run speaker_focus.admit if "Toto" was explicitly spoken
            # or an emergency stop was heard, avoiding idle Titanet CPU load on background room chatter.
            pre_admit_main = dict(parsed)
            if parsed.get('command') not in ('quiet', 'tether_on', 'tether_off'):
                if is_awake or parsed.get('wake_word_matched') or parsed.get('command') in ('stop', 'halt'):
                    parsed = speaker_focus.admit(text, parsed, mic_stats, LIVE_MIC_WAV,
                        conversation_active=is_awake, camera_visible=False)
                    if (is_awake and (time.time() - last_wake_call_ts) < 20.0
                            and parsed.get('speaker_focus') in ('ignored_other_or_uncertain_voice', 'ignored_non_wake_recovery')
                            and pre_admit_main.get('command') is not None):
                        parsed = pre_admit_main
                        parsed['speaker_focus'] = 'matched'
                        try:
                            if getattr(speaker_focus, 'embed', None) is not None and has_voice:
                                speaker_focus.reference = speaker_focus._wav_vector(LIVE_MIC_WAV)
                                speaker_focus.renew(lease_seconds)
                        except Exception:
                            pass
                else:
                    parsed.update(wake_detected=False, wake_word_matched=False, command=None,
                                  query_text='', normalized_text='')
            elif is_direct_tether_cmd:
                parsed['wake_detected'] = True
                parsed['wake_word_matched'] = True
            parsed = route_name_only(parsed, conversation_active=is_awake)
            if parsed.get('wake_word_matched') and parsed.get('speech_addressed'):
                quiet_muted = False
                awake_until = time.time() + lease_seconds
            is_wake_call = bool(
                parsed.get('wake_word_matched')
                and parsed['command'] is None
                and not parsed['query_text']
            )
            if (parsed['wake_detected'] or is_wake_call) and trigger_source is None:
                trigger_source = 'wake_word'

            # If Toto was roaming the house and heard his name or a command, immediately stop roaming and pay attention!
            if (_bg_patrol_running() or _autonomy_is_active(stage_dir)) and (parsed.get('wake_detected') or is_wake_call or parsed.get('command') is not None):
                _stop_bg_patrol()

            if text and text.strip() and (parsed.get('wake_detected') or is_wake_call or parsed.get('command') is not None):
                last_activity_ts = time.time()
                try:
                    if parsed.get('command') is None and not is_wake_call:
                        _run_behaviour_event({'type': 'heard', 'text': text})
                except Exception:
                    pass

            event = dict(
                cycle=cycle,
                trigger_source=trigger_source,
                awake=is_awake,
                camera_listening=False,
                camera_person_visible=camera_visible,
                camera_person_hits=camera_listening.hits,
                gaze=gaze_info,
                cat=cat_info,
                mic=mic_stats,
                transcript=text,
                asr_seconds=asr_seconds,
                parsed=parsed,
            )

            # 3. Only speak a wake acknowledgment when explicitly woken by voice ("Toto" / "Hey Toto")
            if is_wake_call:
                last_wake_call_ts = time.time()
                event['voice_attention'] = voice_attention.submit(mic_stats.get('voice_direction'),
                    addressed=parsed.get('speech_addressed') is True)
                quiet_muted = False
                awake_until = time.time() + lease_seconds
                speaker_focus.renew(lease_seconds)
                reaction_bridge.trigger('curiosity')
                audio_ctl._set_eye('listen', duration_s=5.0)
                vd_wake = mic_stats.get('voice_direction') if isinstance(mic_stats, dict) else None
                if (isinstance(vd_wake, dict) and vd_wake.get('ok') is True
                        and vd_wake.get('bearing') in ('left', 'right', 'center') and not dry_run):
                    gx_w = -0.68 if vd_wake['bearing'] == 'left' else (0.68 if vd_wake['bearing'] == 'right' else 0.0)
                    try:
                        with open(os.path.join(stage_dir, 'artifacts', 'eye-override.json'), 'w') as ef:
                            json.dump({'state': 'listen', 'gaze_x': gx_w, 'gaze_y': 0.08, 'until': time.time() + 5.5}, ef)
                    except Exception:
                        pass
                if not dry_run:
                    if voice_mode == 'english' or ack_mode == 'english':
                        audio_ctl.voice_mode = 'english'
                        # Existing listening cue remains active. Wait for the actual question.
                    else:
                        audio_ctl.play_motif('hello', level=0.16, update_eye=False)
                last_activity_ts = time.time()
                try:
                    _wake_ev = {'type': 'wake'}
                    _conf = parsed.get('confidence', mic_stats.get('confidence'))
                    if isinstance(_conf, (int, float)):
                        _wake_ev['confidence'] = float(_conf)
                    _run_behaviour_event(_wake_ev)
                except Exception:
                    pass
                # Start the follow-up lease after synthesis and playback.
                awake_until = time.time() + lease_seconds
                speaker_focus.renew(lease_seconds)
                follow_mic = audio_ctl.record_microphone(seconds=6.0, wav_16k_out=LIVE_MIC_WAV, update_eye=True, endpoint=True)
                follow_has_voice = bool(follow_mic.get('speech_detected'))
                audio_ctl._set_eye('think', duration_s=2.5) if follow_has_voice else None
                asr_started = time.monotonic()
                follow_text = asr.transcribe(LIVE_MIC_WAV) if follow_has_voice else ''
                event['followup_asr_seconds'] = round(time.monotonic() - asr_started, 3)
                follow_parsed = parse_wake_and_command(follow_text, awake=True)
                follow_parsed['barge_in'] = bool(follow_mic.get('barge_in'))
                pre_admit_follow = dict(follow_parsed)
                if follow_parsed.get('command') not in ('quiet', 'tether_on', 'tether_off'):
                    follow_parsed = speaker_focus.admit(follow_text, follow_parsed,
                        follow_mic, LIVE_MIC_WAV, conversation_active=True)
                    # A 1-word "Toto!" wake clip (~0.4s) is often too short for a reliable
                    # Titanet reference vector; preserve the immediate post-wake follow-up
                    # turn and upgrade the speaker reference from this full sentence WAV.
                    if (follow_parsed.get('speaker_focus') in ('ignored_other_or_uncertain_voice', 'ignored_non_wake_recovery')
                            and (pre_admit_follow.get('command') is not None or pre_admit_follow.get('query_text'))):
                        rejected_focus = follow_parsed['speaker_focus']
                        follow_parsed = pre_admit_follow
                        follow_command = follow_parsed.get('command') is not None
                        follow_parsed['speaker_focus'] = 'matched' if follow_command else rejected_focus
                        try:
                            if follow_command and getattr(speaker_focus, 'embed', None) is not None and follow_has_voice:
                                speaker_focus.reference = speaker_focus._wav_vector(LIVE_MIC_WAV)
                                speaker_focus.renew(lease_seconds)
                        except Exception:
                            pass
                elif follow_parsed.get('command') in ('tether_on', 'tether_off'):
                    follow_parsed['wake_detected'] = True
                    follow_parsed['wake_word_matched'] = True
                follow_parsed = route_name_only(follow_parsed, name_prompt=True)
                if follow_text and follow_text.strip():
                    last_activity_ts = time.time()
                    try:
                        if follow_parsed.get('command') is None:
                            _run_behaviour_event({'type': 'heard', 'text': follow_text})
                    except Exception:
                        pass
                event['followup_mic'] = follow_mic
                event['followup_transcript'] = follow_text
                event['followup_parsed'] = follow_parsed
                if follow_parsed['command'] is not None or follow_parsed['query_text']:
                    parsed = follow_parsed
                elif parsed.get('command') is None and not parsed.get('query_text'):
                    # If called ("Toto!") in live service mode when the owner is not visible in the camera frame,
                    # automatically start looking for them and come to their side if untethered or phone_attached!
                    phone_att = bool((learner.data if learner else {}).get('phone_attached', False))
                    if continuous and not dry_run and not camera_visible and (not is_tethered(stage_dir) or phone_att):
                        wake_face_seen = False
                        if gaze_detector is not None:
                            rgb_after_turn = capture_single_kinect_rgb(timeout_s=0.35)
                            if rgb_after_turn is not None:
                                g_after = gaze_detector.detect_looking_face(
                                    rgb_after_turn, allow_profile=True, allow_skin_fallback=True
                                )
                                wake_face_seen = bool(g_after.get('looking') or g_after.get('face_detected'))
                        if not wake_face_seen:
                            parsed = dict(
                                follow_parsed,
                                wake_detected=True,
                                wake_word_matched=True,
                                speech_addressed=True,
                                command='come_over',
                            )
                            event['auto_wake_search'] = True
                    if not event.get('auto_wake_search'):
                        events.append(event)
                        print(json.dumps(event), flush=True)
                        if not continuous:
                            break
                        continue

            if _handle_utterance(parsed, event):
                events.append(event)
                print(json.dumps(event), flush=True)
                if not continuous:
                    break
                continue

            # Camera sightings and background activity never authorize speech.

            if trigger_source is not None or text or not continuous:
                events.append(event)
                print(json.dumps(event), flush=True)
    finally:
        _stop_bg_patrol()
        try:
            voice_attention.close()
        except FileNotFoundError:
            pass
        directional_hearing.close()
        speech_log.close()
        asr.close()
        reaction_bridge.close()

    return events


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--max-cycles', type=int, default=5)
    ap.add_argument('--window-seconds', type=float, default=2.0)
    ap.add_argument('--ack-mode', choices=('binary', 'english'), default='binary',
                    help='respond to "Toto"/"Hey Toto" in Droid Binary (default) or spoken English')
    ap.add_argument('--continuous', action='store_true',
                    help='run continuously as an always-on wake-word listener daemon')
    ap.add_argument('--no-gaze', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--test-image-ppm', default=None, help='test frontal gaze detector on a saved PPM image')
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.test_image_ppm:
        with open(args.test_image_ppm, 'rb') as f:
            raw = f.read()
        parts = raw.split(b'\n', 3)
        rgb = parts[3]
        det = FrontalGazeDetector()
        res = det.detect_looking_face(rgb)
        print(json.dumps(res, indent=2))
        return 0

    if args.continuous:
        os.environ.setdefault('TOTO_BEHAVIOUR_ENGINE', '1')

    run_attention_session(
        max_cycles=args.max_cycles,
        window_s=args.window_seconds,
        enable_gaze=not args.no_gaze,
        ack_mode=args.ack_mode,
        continuous=args.continuous,
        dry_run=args.dry_run,
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
