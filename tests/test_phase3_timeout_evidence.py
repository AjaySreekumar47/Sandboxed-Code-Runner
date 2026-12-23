import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import phase3_acceptance as phase3
from docker_transport import TransportFailure

class Phase3EvidenceTests(unittest.TestCase):
    def test_timed_out_cli_preserves_partial_output_and_unknown_cleanup(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(phase3,'ROOT',Path(folder)):
            h=phase3.Harness()
            failure=TransportFailure(TimeoutError('controlled post-preflight stall'), '{"partial":', 'traceback marker', [False,False], pid=123456)
            with patch.object(phase3,'capture',side_effect=failure) as capture:
                with self.assertRaisesRegex(RuntimeError,'cleanup unverified'):
                    h.workload('cpu','control')
            self.assertEqual(capture.call_args.kwargs['timeout'],150)
            incident=h.report['unverified_invocations']['cpu-control']
            self.assertEqual(incident['supervisor_pid'],123456)
            self.assertEqual(incident['partial_stdout'],'{"partial":')
            self.assertEqual(incident['partial_stderr'],'traceback marker')
            self.assertFalse(incident['cleanup_verified'])
            self.assertEqual(incident['records'],[])
            saved=json.loads((h.out/'cpu-control-invocation-failure.json').read_text())
            self.assertEqual(saved,incident)

if __name__=='__main__': unittest.main()
