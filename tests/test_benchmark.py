import unittest
import benchmark

class BenchmarkTests(unittest.TestCase):
    def test_nearest_rank_thirtieth_batch_uses_29th(self):
        result=benchmark.stats(list(range(30,0,-1)))
        self.assertEqual(result,{'n':30,'median':15.5,'p95_nearest_rank':29})

    def test_missing_or_reversed_observations_are_rejected(self):
        r={'submission_started_monotonic':3,'observed_timings':{'readiness_observed_monotonic':4,'workload_exit_observed_monotonic':5},
           'cleanup_started_monotonic':6,'cleanup_evidence':{'removal_verified_monotonic':7},
           'preflight_started_monotonic':1,'preflight_finished_monotonic':2}
        self.assertEqual(benchmark.metrics(r,0,8)['end_to_end_ms'],8000)
        r['observed_timings']['readiness_observed_monotonic']=None
        with self.assertRaises(ValueError): benchmark.metrics(r,0,8)
        r['observed_timings']['readiness_observed_monotonic']=5.5
        with self.assertRaises(ValueError): benchmark.metrics(r,0,8)

    def test_failed_sample_cannot_disappear_from_verdict(self):
        rows=[]
        for w in ('print','csv'):
            for stage,n in [('first',1),('warmup',3),('measured',30)]:
                rows.extend({'workload':w,'stage':stage,'verdict':'PASS','metrics_ms':{k:1 for k in benchmark.METRICS}} for _ in range(n))
        self.assertEqual(benchmark.summarize(rows)['verdict'],'PASS')
        rows[-1]['verdict']='FAIL'
        result=benchmark.summarize(rows)
        self.assertEqual(result['verdict'],'FAIL')
        self.assertEqual(result['statistics_ms']['csv']['end_to_end_ms']['n'],29)
        self.assertEqual(result['failed_attempts'],1)

if __name__=='__main__': unittest.main()
