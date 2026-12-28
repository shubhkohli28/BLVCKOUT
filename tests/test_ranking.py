import unittest
from types import SimpleNamespace

from services.rca_service.app.ranking import compare, descendants, symptoms, trace_rank


def signal(service, trace="a", event="ERROR", latency=0):
    return {"service": service, "trace_id": trace, "event_type": event, "latency": latency}


def candidate(service, score):
    return SimpleNamespace(service=service, score=score)


API = "api-service"
AUTH = "auth-service"
CACHE = "cache-service"
DB = "database-service"
PAY = "payment-service"


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.hypotheses = [candidate(API, .95), candidate(DB, .55)]

    def test_full_read_topology(self):
        self.assertEqual(descendants(AUTH), {CACHE, DB})

    def test_shared_trace_demotes_propagated_errors(self):
        result = compare(self.hypotheses, [signal(API), signal(DB)], 500)
        self.assertEqual(result["original"], [API, DB])
        self.assertEqual(result["trace_aware"], [DB, API])

    def test_unrelated_requests_stay_independent(self):
        rows = [signal(API, "a"), signal(DB, "b")]
        self.assertEqual(trace_rank(self.hypotheses, rows, 500)[0].service, API)

    def test_canonical_trace_beats_reused_business_id(self):
        rows = [dict(signal(s), otel_trace_id=s) for s in (API, DB)]
        self.assertEqual(trace_rank(self.hypotheses, rows, 500)[0].service, API)

    def test_api_error_and_child_latency_share_request(self):
        rows = [signal(API), signal(DB, event="RESPONSE_SENT", latency=800)]
        self.assertEqual(compare(self.hypotheses, rows, 500)["trace_aware"][0], DB)

    def test_multiple_roots(self):
        rows = [signal(API), signal(PAY), signal(API, "b"), signal(CACHE, "b")]
        ranks = compare([candidate(s, .8) for s in (API, PAY, CACHE)], rows, 500)
        self.assertEqual(set(ranks["trace_aware"][:2]), {PAY, CACHE})

    def test_success_does_not_inherit_stale_rolling_errors(self):
        rows = [signal(s, event="RESPONSE_SENT", latency=5) for s in (API, DB)]
        self.assertEqual(trace_rank(self.hypotheses, rows, 500), [])

    def test_metric_only_fallback(self):
        rows = [signal(API, event="METRIC_POINT", latency=850)]
        self.assertEqual(trace_rank(self.hypotheses, rows, 500), self.hypotheses)
        self.assertFalse(symptoms(rows, 500)[2])

    def test_no_hypotheses(self):
        self.assertEqual(compare([], [], 500)["trace_aware"], [])

    def test_threshold_is_strict(self):
        rows = [signal(DB, event="RESPONSE_SENT", latency=500)]
        self.assertFalse(symptoms(rows, 500)[2])

    def test_repeated_logs_do_not_multiply_trace_vote(self):
        rows = [signal(API)] * 8 + [signal(DB)]
        ranks = compare(self.hypotheses, rows, 500)
        self.assertEqual(ranks["errors"][0], API)
        self.assertEqual(ranks["trace_aware"][0], DB)
