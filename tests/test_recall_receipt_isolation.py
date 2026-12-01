from seedround.model import Missing, Request
from seedround.loan_manifest.contracts import RunKey
from tests.fixture import Base, QUERY, DEGRADED, SAMPLE


class TestRecallReceiptGeneration(Base):
    def setUp(self):
        super().setUp()
        self.publish()
        self.request = Request.parse(QUERY)
        self.key = RunKey.build(self.request, self.desk.catalog.read())

    def save_old_receipt(self):
        return self.desk.receipts.save(self.key, 'pilot', {'items': [], 'filtered': {}})

    def test_recall_release_is_marked_in_stream(self):
        delta = self.desk.catalog.promote(DEGRADED)
        self.assertTrue(delta['recall'])
        self.assertEqual(delta['epoch'], 2)
        self.assertEqual(delta['version'], 2)
        self.assertEqual(self.desk.catalog.recall_epochs(), [2])
        finding = delta['recall_findings'][0]
        self.assertEqual(finding['key'], 'first')
        self.assertEqual(finding['kind'], 'recalled')

    def test_clean_release_is_not_marked_recall(self):
        clean_update = {'expected_epoch': 1,
                        'records': [SAMPLE | {'revision': 2}]}
        delta = self.desk.catalog.promote(clean_update)
        self.assertFalse(delta['recall'])
        self.assertEqual(self.desk.catalog.recall_epochs(), [])
        # A plain generation move does not hide the prior receipt.
        self.save_old_receipt()
        receipt = self.desk.receipts.recall_decision(1, self.key.request_id)
        self.assertEqual(receipt['run'], self.key.request_id)

    def test_old_generation_receipt_unreadable_after_recall(self):
        self.save_old_receipt()
        self.desk.catalog.promote(DEGRADED)
        with self.assertRaisesRegex(Missing, 'RUN_NOT_FOUND'):
            self.desk.receipts.recall_decision(1, self.key.request_id)

    def test_stale_generation_replay_returns_none_after_recall(self):
        self.save_old_receipt()
        self.desk.catalog.promote(DEGRADED)
        stale = RunKey(self.key.request_id, self.key.request_hash, 1, 1, self.request.at)
        self.assertIsNone(self.desk.receipts.replay(stale))

    def test_recall_generation_decision_receipt_remains_readable(self):
        self.save_old_receipt()
        self.desk.catalog.promote(DEGRADED)
        outcome = self.desk.find(QUERY)
        self.assertEqual((outcome['version'], outcome['epoch']), (2, 2))
        receipt = self.desk.receipts.recall_decision(2, QUERY['request_id'])
        self.assertEqual(receipt['epoch'], 2)
        self.assertEqual(receipt['response']['version'], 2)

    def test_recall_fence_survives_process_restart(self):
        self.save_old_receipt()
        self.desk.catalog.promote(DEGRADED)
        renewed = self.restart()
        self.assertEqual(renewed.catalog.recall_epochs(), [2])
        with self.assertRaises(Missing):
            renewed.receipts.recall_decision(1, self.key.request_id)

    def test_find_and_recall_publish_concurrently_never_raises(self):
        from concurrent.futures import ThreadPoolExecutor

        self.save_old_receipt()

        with ThreadPoolExecutor(2) as workers:
            recall = workers.submit(self.desk.catalog.promote, DEGRADED)
            decision = workers.submit(self.desk.find, QUERY)
            delta = recall.result()
            outcome = decision.result()
        self.assertTrue(delta['recall'])
        self.assertIn(outcome.get('epoch'), (1, 2))
        # Once the recall release is committed, the old generation receipt is
        # unreadable regardless of which interleaving the request observed.
        with self.assertRaises(Missing):
            self.desk.receipts.recall_decision(1, self.key.request_id)
        self.assertEqual(self.desk.catalog.recall_epochs(), [2])
