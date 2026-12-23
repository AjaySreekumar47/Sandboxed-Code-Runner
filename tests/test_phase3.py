import copy
import unittest
from phase3_acceptance import Blocked, cpu_pressure, memory_pressure, tasks_pressure

class EvidenceTests(unittest.TestCase):
    def test_exit137_alone_cannot_pass_oom(self):
        with self.assertRaises(Blocked):
            memory_pressure([{'phase': 'before'}], {'exit_code': 137, 'status': 'process_error', 'container_state': {'OOMKilled': False}})

    def test_oom_reported_as_success_fails(self):
        with self.assertRaises(AssertionError):
            memory_pressure([{'phase': 'before'}], {'exit_code': 0, 'status': 'completed', 'container_state': {'OOMKilled': True}})

    def test_full_memory_completion_fails_even_with_oom(self):
        with self.assertRaises(AssertionError):
            memory_pressure([{'marker': 'MEMORY_FULL_COMPLETE'}], {'container_state': {'OOMKilled': True}})

    def test_saturated_cpu_requires_both_counter_increases(self):
        d = {'cpu.max': '50000 100000', 'completed': True, 'deadline': False, 'process_cpu_seconds': 1.01,
             'wall_seconds': 2.1, 'before': {'nr_throttled': 0, 'throttled_usec': 0}, 'after': {'nr_throttled': 10, 'throttled_usec': 100}}
        cpu_pressure(d, 0)
        for k in ('nr_throttled', 'throttled_usec'):
            bad = copy.deepcopy(d)
            bad['after'][k] = 0
            with self.assertRaises(AssertionError):
                cpu_pressure(bad, 0)

    def test_cpu_deadline_cannot_be_success(self):
        d = {'cpu.max': '50000 100000', 'completed': False, 'deadline': True}
        with self.assertRaises(AssertionError):
            cpu_pressure(d, 0)
        with self.assertRaises(Blocked):
            cpu_pressure(d, 2)

    def test_eagain_requires_event_and_full_group(self):
        d = {'before': {'pids.max': '64', 'pids.current': 2, 'pids.events': {'max': 0}},
             'at_measurement': {'pids.max': '64', 'pids.current': 64, 'pids.events': {'max': 1}},
             'after_reap': {'pids.current': 2}, 'deadline': False, 'started': 62, 'live': 62, 'reaped': 62, 'refusal_errno': 11}
        tasks_pressure(d)
        bad = copy.deepcopy(d)
        bad['at_measurement']['pids.events']['max'] = 0
        with self.assertRaises(Blocked):
            tasks_pressure(bad)
        bad = copy.deepcopy(d)
        bad['at_measurement']['pids.current'] = 65
        with self.assertRaises(AssertionError):
            tasks_pressure(bad)

if __name__ == '__main__':
    unittest.main()
