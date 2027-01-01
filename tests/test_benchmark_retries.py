from unittest import TestCase

from scripts.benchmark import verify_interrupted_retries


class InterruptedRetryTests(TestCase):
    def test_one_retry_cannot_mask_other_missing_retries(self):
        records = {i: {"retry_count": count} for i, count in enumerate([1, 0, 0])}
        with self.assertRaisesRegex(AssertionError, r"\[1, 2\]"):
            verify_interrupted_retries(records, [0, 1, 2])

    def test_only_interrupted_jobs_need_retries(self):
        records = {i: {"retry_count": count} for i, count in enumerate([2, 1, 0])}
        verify_interrupted_retries(records, [0, 1])
