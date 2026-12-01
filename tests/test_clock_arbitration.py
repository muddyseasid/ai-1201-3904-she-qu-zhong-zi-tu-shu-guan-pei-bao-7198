from seedround.model import Candidate, Request, record
from seedround.sowing_proximity.freshness import latest_authorized
from seedround.sowing_proximity.service import distribution
from tests.fixture import Base, QUERY, SAMPLE


# The sample request clock sits near the first day; use a large absolute clock
# so the full policy history window (43200s default) is reachable.
AT = 200000


def clock_candidate(key, clock, *, relevance=1.0):
    row = record(SAMPLE)
    row['key'] = key
    attributes = dict(SAMPLE['attributes'])
    if clock is None:
        attributes.pop('clock', None)
    else:
        attributes['clock'] = clock
    row['attributes'] = attributes
    return Candidate(key, row, relevance)


class TestClockArbitration(Base):
    def setUp(self):
        super().setUp()
        self.publish()
        self.snapshot = self.desk.catalog.read()
        self.request = Request.parse(QUERY | {'at': AT})

    def score(self, candidates):
        _cohort, rows, summary = distribution(self.snapshot, self.request, candidates, {})
        return {hit.key: hit.signal for hit in rows}, summary, rows

    def test_same_level_same_time_conflict_resolves_without_order_jump(self):
        clocks = [
            {'source': 'station-b', 'observed_at': AT - 100, 'priority': 1, 'value': 0.2},
            {'source': 'station-a', 'observed_at': AT - 100, 'priority': 1, 'value': 0.9},
        ]
        first = latest_authorized(clocks, self.request)
        second = latest_authorized(list(reversed(clocks)), self.request)
        self.assertEqual(first, second)
        self.assertEqual(first['source'], 'station-a')

    def test_conflict_is_disambiguated_instead_of_collapsing(self):
        clocks = [
            {'source': 'a', 'observed_at': AT - 10, 'priority': 0, 'value': 0.4},
            {'source': 'b', 'observed_at': AT - 10, 'priority': 0, 'value': 0.8},
        ]
        stamp = latest_authorized(clocks, self.request)
        self.assertIsNotNone(stamp)
        self.assertIn(stamp['value'], (0.4, 0.8))

    def test_later_instant_wins_across_levels_and_priority_wins_at_same_instant(self):
        clocks = [
            {'source': 'old-high', 'observed_at': AT - 5000, 'priority': 2, 'value': 0.1},
            {'source': 'new-low', 'observed_at': AT - 10, 'priority': 0, 'value': 0.99},
        ]
        # The authoritative key is (observed_at, priority): the latest report
        # wins first; priority only breaks ties at the same instant.
        self.assertEqual(latest_authorized(clocks, self.request)['source'], 'new-low')
        same_time = [
            {'source': 'low', 'observed_at': AT - 100, 'priority': 0, 'value': 0.99},
            {'source': 'high', 'observed_at': AT - 100, 'priority': 2, 'value': 0.1},
        ]
        self.assertEqual(latest_authorized(same_time, self.request)['source'], 'high')

    def test_payload_tiebreak_is_order_independent_without_source(self):
        clocks = [
            {'observed_at': AT - 5, 'priority': 0, 'value': 0.3, 'node': 'b'},
            {'observed_at': AT - 5, 'priority': 0, 'value': 0.9, 'node': 'a'},
        ]
        self.assertEqual(latest_authorized(clocks, self.request),
                         latest_authorized(list(reversed(clocks)), self.request))

    def test_future_expired_and_malformed_never_outrank_decayed_normal(self):
        honest = clock_candidate('honest', {'observed_at': AT - 43200, 'value': 1.0})
        future = clock_candidate('future', {'observed_at': AT + 1, 'value': 1.0})
        expired = clock_candidate('expired', {'observed_at': AT - 43201, 'value': 1.0})
        malformed = clock_candidate('malformed', None)
        signals, summary, _ = self.score([honest, future, expired, malformed])
        self.assertLess(signals['future'], signals['honest'])
        self.assertLess(signals['expired'], signals['honest'])
        self.assertLess(signals['malformed'], signals['honest'])
        # The middle path keeps degraded readings positive so incomplete
        # stations still receive baskets instead of dropping the whole batch.
        for key in ('future', 'expired', 'malformed'):
            self.assertGreater(signals[key], 0)
        self.assertEqual(summary.origins['FUTURE_SIGNAL'], 1)
        self.assertEqual(summary.origins['EXPIRED_SIGNAL'], 1)
        self.assertEqual(summary.origins['MALFORMED_SIGNAL'], 1)

    def test_degraded_only_batch_keeps_calibrated_baseline(self):
        future = clock_candidate('future', {'observed_at': AT + 1, 'value': 1.0})
        signals, summary, _ = self.score([future])
        self.assertEqual(signals['future'], 0.72)
        self.assertEqual(summary.origins, {'FUTURE_SIGNAL': 1})

    def test_started_slot_does_not_outrank_upcoming_slot(self):
        started = clock_candidate('started',
                                  {'observed_at': AT - 10, 'value': 1.0, 'slot_at': AT - 1})
        upcoming_weak = clock_candidate('upcoming',
                                         {'observed_at': AT - 43000, 'value': 0.0})
        signals, summary, _ = self.score([started, upcoming_weak])
        self.assertLess(signals['started'], signals['upcoming'])
        self.assertEqual(summary.origins['SLOT_ALREADY_STARTED'], 1)

    def test_arbitration_permutation_keeps_batch_score_and_evidence(self):
        first = clock_candidate('clash', [
            {'source': 'a', 'observed_at': AT - 100, 'priority': 1, 'value': 0.9},
            {'source': 'b', 'observed_at': AT - 100, 'priority': 1, 'value': 0.2},
        ])
        second = clock_candidate('clash', list(reversed([
            {'source': 'a', 'observed_at': AT - 100, 'priority': 1, 'value': 0.9},
            {'source': 'b', 'observed_at': AT - 100, 'priority': 1, 'value': 0.2},
        ])))
        signals_a, _, rows_a = self.score([first])
        signals_b, _, rows_b = self.score([second])
        self.assertEqual(signals_a['clash'], signals_b['clash'])
        self.assertEqual(rows_a[0].signal, rows_b[0].signal)
        self.assertEqual(rows_a[0].evidence, rows_b[0].evidence)
