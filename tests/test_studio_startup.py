"""Pure worker-supervisor tests; no GUI, real subprocess or network."""
import unittest
from unittest.mock import Mock
from nova_studio import StudioProcess, validate


class FakeClock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now


class FakeWorker:
    def __init__(self):
        self.exit_code = None
        self.terminate = Mock()
        self.kill = Mock()

    def poll(self):
        return self.exit_code


class StudioStartupTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.worker = FakeWorker()
        self.factory = Mock(return_value=self.worker)
        self.supervisor = StudioProcess(clock=self.clock, factory=self.factory,
                                        timeout=45, grace=3)

    def start(self):
        event = self.supervisor.start(["fake"])
        self.assertEqual(event["phase"], "offline")
        self.assertFalse(event["ready"])
        self.assertFalse(event["retry_visible"])
        return self.supervisor.generation

    def test_popen_failure_is_retryable(self):
        self.factory.side_effect = OSError("fake failure")
        event = self.supervisor.start(["fake"])
        self.assertEqual(event["phase"], "error")
        self.assertTrue(event["retry"])
        self.assertFalse(event["ready"])

    def test_early_eof_stops_worker(self):
        generation = self.start()
        event = self.supervisor.receive(generation, None)
        self.assertEqual(event["phase"], "error")
        self.assertFalse(event["retry"])
        self.worker.terminate.assert_called_once_with()

    def test_ready_cancels_startup_timeout(self):
        generation = self.start()
        event = {"type": "state", "ready": True, "phase": "idle"}
        self.assertIs(self.supervisor.receive(generation, event), event)
        self.clock.now = 100
        self.assertIsNone(self.supervisor.tick())
        self.assertTrue(self.supervisor.ready)

    def test_startup_timeout_and_no_duplicate_before_exit(self):
        generation = self.start()
        self.clock.now = 44.9
        self.assertIsNone(self.supervisor.tick())
        self.clock.now = 45
        event = self.supervisor.tick()
        self.assertEqual(event["phase"], "error")
        self.assertFalse(event["retry"])
        self.assertFalse(event["ready"])
        self.assertIsNone(self.supervisor.receive(generation, {"type": "state", "ready": True}))
        self.worker.terminate.assert_called_once_with()
        self.assertIsNone(self.supervisor.start(["fake"]))
        self.factory.assert_called_once()
        self.clock.now = 48
        self.assertIsNone(self.supervisor.tick())
        self.worker.kill.assert_called_once_with()
        self.clock.now = 100
        self.assertIsNone(self.supervisor.tick())
        self.worker.kill.assert_called_once_with()

    def test_retry_after_exit_ignores_stale_generation(self):
        old = self.start()
        self.supervisor.receive(old, None)
        self.worker.exit_code = 0
        event = self.supervisor.tick()
        self.assertTrue(event["retry"])
        new_worker = FakeWorker()
        self.factory.return_value = new_worker
        new = self.start()
        self.assertGreater(new, old)
        self.assertIsNone(self.supervisor.receive(old, {"type": "state", "ready": True}))
        self.assertIsNone(self.supervisor.receive(old, None))
        self.assertFalse(self.supervisor.ready)
        event = {"type": "state", "phase": "idle", "ready": True}
        self.assertIs(self.supervisor.receive(new, event), event)
        self.assertTrue(self.supervisor.ready)

    def test_exit_after_ready_reports_error_and_allows_retry(self):
        generation = self.start()
        self.supervisor.receive(generation, {"type": "state", "ready": True})
        self.worker.exit_code = 1
        event = self.supervisor.tick()
        self.assertEqual(event["phase"], "error")
        self.assertTrue(event["retry"])
        self.assertFalse(self.supervisor.ready)

    def test_double_start_blocked_and_retry_routes(self):
        self.start()
        self.assertIsNone(self.supervisor.start(["fake"]))
        self.factory.assert_called_once()
        self.assertEqual(validate({"type": "retry"}), {"type": "retry"})
        self.assertIsNone(validate({"type": "shell", "command": "ignored"}))


if __name__ == "__main__":
    unittest.main()
