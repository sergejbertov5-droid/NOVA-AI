"""Pure supervisor timing tests. No real process/provider, private data, or mic."""
import unittest
from unittest.mock import Mock
from nova_studio import StudioProcess

class Clock:
    now=0
    def __call__(self):return self.now
class Worker:
    def __init__(self):self.exit=None;self.terminate=Mock();self.kill=Mock()
    def poll(self):return self.exit

class Watchdog(unittest.TestCase):
    def setUp(self):
        self.clock=Clock();self.worker=Worker();self.factory=Mock(return_value=self.worker)
        self.s=StudioProcess(self.clock,self.factory,stream_idle=60,stream_total=180,cancel_grace=8)
        self.s.start(['fake']);self.g=self.s.generation;self.s.receive(self.g,{'type':'state','ready':True})
    def start_stream(self,kind='dialogue_send',id='request'):
        self.s.track_request({'type':kind,'id':id,'text':'synthetic NOT stored'})
        self.s.receive(self.g,{'type':'stream_start','id':id})
    def test_idle_deadline_stops_only_confirmed_text_stream(self):
        self.start_stream();self.assertNotIn('text',self.s.stream)
        self.clock.now=59.9;self.assertIsNone(self.s.tick())
        self.clock.now=60;event=self.s.tick();self.assertFalse(event['ready']);self.assertIn('поток завис',event['notice']);self.worker.terminate.assert_called_once()
        self.assertIsNone(self.s.start(['fake']));self.factory.assert_called_once()
    def test_partial_progress_resets_idle_not_absolute(self):
        self.start_stream();
        for t in (40,80,120,160):
            self.clock.now=t;self.s.receive(self.g,{'type':'stream_delta','id':'request','text':'x'});self.assertIsNone(self.s.tick())
        self.clock.now=180;self.assertIsNotNone(self.s.tick());self.worker.terminate.assert_called_once()
    def test_cancel_is_scoped_and_cannot_extend_grace(self):
        self.start_stream();self.s.track_request({'type':'dialogue_stop','id':'other'});self.assertIsNone(self.s.stream['cancel'])
        self.clock.now=10;self.s.track_request({'type':'dialogue_stop','id':'request'})
        self.clock.now=15;self.s.track_request({'type':'dialogue_stop','id':'request'});self.assertEqual(self.s.stream['cancel'],10)
        self.clock.now=18;self.assertIn('не подтвердил остановку',self.s.tick()['notice']);self.worker.terminate.assert_called_once()
    def test_normal_terminal_event_clears_watchdog(self):
        self.start_stream();self.clock.now=15;self.s.receive(self.g,{'type':'stream_end','id':'request','ok':False});self.assertIsNone(self.s.stream)
        self.clock.now=200;self.assertIsNone(self.s.tick());self.worker.terminate.assert_not_called()
    def test_unrelated_activity_cannot_extend_timeout(self):
        self.start_stream();self.clock.now=55;self.s.receive(self.g,{'type':'stream_delta','id':'other','text':'x'});self.s.receive(self.g,{'type':'tasks_snapshot'});self.clock.now=60;self.assertIsNotNone(self.s.tick())
    def test_unconfirmed_or_attachment_or_tool_never_terminates(self):
        self.s.track_request({'type':'attachment_send','id':'file'});self.s.receive(self.g,{'type':'stream_start','id':'file'});self.assertIsNone(self.s.stream)
        self.s.track_request({'type':'send','id':'action'});self.assertIsNone(self.s.stream)
        self.s.track_request({'type':'dialogue_send','id':'queued'});self.clock.now=999;self.assertIsNone(self.s.tick());self.worker.terminate.assert_not_called()
    def test_preflight_rejection_abandons_watch(self):
        self.s.track_request({'type':'dialogue_send','id':'queued'});self.s.receive(self.g,{'type':'error','text':'rejected'});self.assertIsNone(self.s.stream)
    def test_stale_after_restart_ignored_no_replay(self):
        self.start_stream();self.clock.now=60;self.s.tick();self.worker.exit=0;self.assertTrue(self.s.tick()['retry']);self.factory.return_value=Worker();self.s.start(['fake'])
        self.assertIsNone(self.s.receive(self.g,{'type':'stream_delta','id':'request','text':'late'}));self.assertIsNone(self.s.stream);self.assertEqual(self.factory.call_count,2)

    def test_second_text_request_rejected_without_overwriting_id(self):
        self.start_stream();self.assertFalse(self.s.track_request({'type':'dialogue_send','id':'second'}));self.assertEqual(self.s.stream['id'],'request')
    def test_preflight_terminal_before_start_clears_admission(self):
        self.assertTrue(self.s.track_request({'type':'dialogue_send','id':'queued'}));self.s.receive(self.g,{'type':'stream_end','id':'queued','ok':False});self.assertIsNone(self.s.stream)
        self.assertTrue(self.s.track_request({'type':'dialogue_send','id':'next'}))
