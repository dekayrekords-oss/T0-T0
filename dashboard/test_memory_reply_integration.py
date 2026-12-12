"""Stub reply regression routes; no model/network or production memory I/O."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import companion
from character import Character
import spoken_client


class MemoryReplyIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.actor=Character(Path(directory.name)/'character.json')
        self.actor.update_memory(dict(action='add',text='Owner project uses clay tools.',revision=0))
        self.saved=dict(companion.DEFAULTS,memory='Owner approved note stays unchanged.')
        for context in (patch.object(companion,'CHARACTER',self.actor),
                        patch.object(companion,'settings',return_value=self.saved),
                        patch.object(companion,'REACTIONS',None)):
            context.start();self.addCleanup(context.stop)

    def route(self,reply,spoken):
        before=self.actor.memories()
        target=spoken_client if spoken else companion
        with patch.object(target,'ask_model',return_value=dict(reply=reply,model_seconds=.1)) as model:
            data=dict(text='Correction: my project uses soldering tools now.',vision=False)
            result=companion.spoken_chat(data) if spoken else companion.chat(data,None)
        model.assert_called_once()
        self.assertEqual(self.actor.memories(),before)
        self.assertEqual(self.saved['memory'],'Owner approved note stays unchanged.')
        self.assertFalse(result['conversation']['durable_memories_changed'])
        self.assertFalse(result['motion_enabled'])
        return result

    def test_both_routes_reject_recorded_and_coordinate_false_write_claims(self):
        for spoken in (False,True):
            for reply in (
                'Your note has been updated. Soldering tools are now in use. Let me know if you need assistance with anything.',
                'I cannot drive but your note has been updated.',
                "I've just updated your preference.",
                'I have changed your memory.',
                "I haven't saved the draft since I updated your preference.",
            ):
                with self.subTest(spoken=spoken,reply=reply):
                    result=self.route(reply,spoken)
                    self.assertEqual(result['response_source'],'memory_confirmation_guard')
                    self.assertIn('haven’t changed any saved memories',result['reply'])

    def test_both_routes_preserve_denial_and_quoted_readback(self):
        for spoken in (False,True):
            for reply in ('I have not changed your saved note.',
                          'The note says: ‘Your note has been updated.’'):
                with self.subTest(spoken=spoken,reply=reply):
                    result=self.route(reply,spoken)
                    self.assertEqual(result['response_source'],'local_model')
                    self.assertEqual(result['reply'],reply)


if __name__=='__main__':unittest.main()
