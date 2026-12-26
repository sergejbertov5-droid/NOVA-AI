"""Voice routing and recognition contracts; no microphone, credentials or network."""
import unittest
from unittest.mock import Mock, patch
from nova_studio import validate, system_dictation_action
from nova_studio_speech import Dictation


class VoiceActionTests(unittest.TestCase):
    def setUp(self):
        self.app, self.window = Mock(), Mock()
        self.window.isKeyWindow.return_value = True
        self.app.targetForAction_.return_value = object()
        self.app.sendAction_to_from_.return_value = True

    def test_only_allowlisted_system_dictation(self):
        self.assertEqual(validate({"type":"system_dictation","command":"ignored"}), {"type":"system_dictation"})
        self.assertIsNone(validate({"type":"execute","command":"x"}))

    def test_dispatch_only_to_current_responder(self):
        self.assertTrue(system_dictation_action(self.app,self.window,True))
        self.app.targetForAction_.assert_called_once_with("startDictation:")
        self.app.sendAction_to_from_.assert_called_once_with("startDictation:",None,None)

    def test_wrong_focus_never_dispatches(self):
        self.assertFalse(system_dictation_action(self.app,self.window,False))
        self.app.sendAction_to_from_.assert_not_called()

    def test_inactive_window_never_dispatches(self):
        self.window.isKeyWindow.return_value=False
        self.assertFalse(system_dictation_action(self.app,self.window,True))
        self.app.sendAction_to_from_.assert_not_called()

    def test_missing_target_never_dispatches(self):
        self.app.targetForAction_.return_value=None
        self.assertFalse(system_dictation_action(self.app,self.window,True))
        self.app.sendAction_to_from_.assert_not_called()

    def test_refused_or_failing_action_returns_false(self):
        self.app.sendAction_to_from_.return_value=False
        self.assertFalse(system_dictation_action(self.app,self.window,True))
        self.app.sendAction_to_from_.side_effect=RuntimeError("test")
        self.assertFalse(system_dictation_action(self.app,self.window,True))


class LocalDictationTests(unittest.TestCase):
    def setUp(self):
        self.events=[]
        self.recognizer=Mock()
        self.recognizer.supportsOnDeviceRecognition.return_value=True
        self.recognizer.isAvailable.return_value=True
        self.request=Mock()
        self.engine=Mock()
        self.engine.startAndReturnError_.return_value=(True,None)
        fmt=self.engine.inputNode().outputFormatForBus_()
        fmt.channelCount.return_value=1
        fmt.sampleRate.return_value=16000
        self.dictation=Dictation(self.recognizer,lambda:self.engine,lambda:self.request,self.events.append)

    def test_local_only_request_and_final_text(self):
        self.dictation.start()
        self.request.setRequiresOnDeviceRecognition_.assert_called_once_with(True)
        self.assertEqual(self.events[-1]["phase"],"listening")
        callback=self.recognizer.recognitionTaskWithRequest_resultHandler_.call_args.args[1]
        value=Mock()
        value.bestTranscription().formattedString.return_value="проверка"
        value.isFinal.return_value=False
        callback(value,None)
        self.dictation.stop(keep=True)
        self.assertEqual(self.events[-1]["text"],"проверка")
        callback(value,None)
        self.assertEqual(self.dictation.latest,"")  # late callback ignored

    def test_stale_audio_callback_does_not_append_after_stop(self):
        self.dictation.start()
        callback=self.engine.inputNode().installTapOnBus_bufferSize_format_block_.call_args.args[3]
        self.dictation.stop()
        callback(Mock(),None)
        self.request.appendAudioPCMBuffer_.assert_not_called()
    def test_unavailable_local_does_not_open_microphone(self):
        self.recognizer.supportsOnDeviceRecognition.return_value=False
        self.dictation.start()
        self.engine.startAndReturnError_.assert_not_called()
        self.assertEqual(self.events[-1]["type"],"speech_end")

if __name__=="__main__":
    unittest.main()
