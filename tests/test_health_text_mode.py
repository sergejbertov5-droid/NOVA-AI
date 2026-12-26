"""Isolated health checks: no credentials, network or audio devices."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "core" / "health.py"


class HealthInputModeTests(unittest.TestCase):
    def run_checks(self, mode, mic_result=(True, "test mic")):
        config = types.ModuleType("config")
        config.ELEVENLABS_API_KEY = ""
        config.TELEGRAM_API_ID = ""
        config.TELEGRAM_API_HASH = ""
        config.INPUT_MODE = mode
        speech = types.ModuleType("voice.managed_tts")
        speech.voice_readiness = Mock(return_value=(True, "test voice"))
        voice = types.ModuleType("voice")
        voice.__path__ = []
        voice.managed_tts = speech
        requests = types.ModuleType("requests")
        requests.post = Mock(side_effect=AssertionError("unexpected network call"))
        requests.get = Mock(side_effect=AssertionError("unexpected network call"))
        with patch.dict(sys.modules, {"config": config, "voice": voice,
                                      "voice.managed_tts": speech, "requests": requests}):
            spec = importlib.util.spec_from_file_location("isolated_health", SOURCE)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            with patch.object(mod, "check_ai", return_value=(True, "test ai")), \
                 patch.object(mod, "check_telegram", return_value=(True, "test tg")), \
                 patch.object(mod, "check_chrome", return_value=(True, "test chrome")), \
                 patch.object(mod, "check_mic", return_value=mic_result) as mic:
                result = mod.run_all_checks()
            requests.post.assert_not_called()
            requests.get.assert_not_called()
        return result, mic

    def test_text_skips_mic_without_opening_hardware(self):
        result, mic = self.run_checks("text")
        mic.assert_not_called()
        self.assertTrue(result["mic"]["skipped"])
        self.assertTrue(result["_overall"])
        self.assertEqual(set(result), {"mic", "ai", "voice", "telegram", "chrome", "_overall"})

    def test_voice_keeps_mic_check(self):
        result, mic = self.run_checks("voice")
        mic.assert_called_once_with()
        self.assertEqual(result["mic"]["message"], "test mic")
        self.assertTrue(result["_overall"])
        self.assertNotIn("skipped", result["mic"])

    def test_failed_mic_is_critical_in_voice_mode(self):
        result, mic = self.run_checks("voice", (False, "no device"))
        mic.assert_called_once_with()
        self.assertFalse(result["mic"]["ok"])
        self.assertFalse(result["_overall"])

    def test_other_nonvoice_mode_does_not_open_mic(self):
        result, mic = self.run_checks("unknown")
        mic.assert_not_called()
        self.assertTrue(result["mic"]["skipped"])


if __name__ == "__main__":
    unittest.main()
