from argparse import Namespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from scripts.benchmark import Benchmark


class CrashSequenceTests(IsolatedAsyncioTestCase):
    async def simulate(self, count, retries):
        bench = Benchmark(Namespace(crash_count=count))
        records = {i: {"retry_count": retries} for i in range(4)}
        bench.submit = AsyncMock(return_value=(records, []))
        bench.complete = AsyncMock()
        bench.verify_archives = AsyncMock()

        def active(retry):
            return {
                i: {"status": "PROCESSING", "retry_count": retry} for i in records
            }

        states = [active(0), active(0)]
        if count == 2:
            states.extend([active(0), active(1), active(1)])
        bench.list_jobs = AsyncMock(side_effect=states)
        with patch("scripts.benchmark.command", AsyncMock(return_value="137")) as cmd:
            report = await bench.crash(None)
        actions = [call.args[1] for call in cmd.await_args_list]
        self.assertEqual(actions.count("kill"), count)
        self.assertEqual(actions.count("start"), count + 1)
        self.assertEqual(bench.list_jobs.await_count, len(states))
        self.assertEqual(report["interrupted_by_round"], [list(records)] * count)
        bench.verify_archives.assert_awaited_once_with(None, records, 10)

    async def test_single_crash(self):
        await self.simulate(1, 1)

    async def test_waits_for_new_attempt_before_second_kill(self):
        await self.simulate(2, 2)

    async def test_one_retry_after_two_interruptions_fails(self):
        with self.assertRaisesRegex(AssertionError, "Missing second retry"):
            await self.simulate(2, 1)
