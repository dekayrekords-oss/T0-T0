"""Exercise the real listener routing prefix without importing robot drivers."""
import ast
from pathlib import Path
import re

import pytest
import voice_direction as vd


@pytest.mark.parametrize('phrase', ['locate my voice', 'where did that sound come from',
                                  'turn toward my voice'])
def test_sound_direction_cannot_reach_action_dispatch(phrase):
    tree = ast.parse(Path(__file__).with_name('toto_attention_listener.py').read_text())
    handler = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                   and n.name == '_handle_utterance')
    prefix = []
    for node in handler.body:
        name = (node.targets[0].id if isinstance(node, ast.Assign)
                and isinstance(node.targets[0], ast.Name) else None)
        if name == 'resolved_place':
            break
        if name == 'cmd' or prefix:
            prefix.append(node)
    namespace = {'re': re, 'parsed_obj': {'command': 'sound_direction',
                                         'normalized_text': phrase}}
    exec(compile(ast.Module(body=prefix, type_ignores=[]), '<listener routing>', 'exec'), namespace)
    assert namespace['cmd'] is None
    assert namespace['qtext'] == phrase
    receipt = dict(source='kinect_4mic_tdoa', speech_source='emeet_m1a',
                   bearing='left', ok=True, calibrated=True, confidence=.8,
                   front_back_ambiguous=True, observed_monotonic=100.)
    reply = vd.direction_reply(namespace['qtext'], receipt, now=101.)
    assert 'left' in reply
    if phrase.startswith('turn'):
        assert "doesn't move me" in reply
