"""Check the replay driver without requiring Docker or a GPU."""

import io
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from frigate.test import adaptive_replay as replay


class ReplayDriver(unittest.TestCase):
    def test_partial_line(self) -> None:
        """A worker that never finishes its first line cannot block the driver."""
        with subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; print('ready', end='', flush=True); input()",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as worker:
            try:
                with self.assertRaises(TimeoutError):
                    replay.response(worker, "ready", 0.1)
            finally:
                worker.kill()
                worker.wait(timeout=5)

    def test_invalid_response(self) -> None:
        """Fail closed on early exit, partial output or a stale workload."""
        for line in ("", "ready", "training 10\n"):
            with self.assertRaises(RuntimeError):
                replay.response(Mock(stdout=io.StringIO(line)), "ready", 2)

    @patch.dict(os.environ)
    @patch.object(replay.shutil, "which", return_value=None)
    @patch.object(replay.time, "sleep")
    @patch.object(replay.sp, "run")
    @patch.object(replay.sp, "Popen")
    def test_cpu_probe_timeout(self, popen, run, sleep, which) -> None:
        """Retire both workers and the isolated project on a staff probe timeout."""
        worker = Mock(stdout=io.StringIO("ready\nsecurity 10\n"))
        staff = Mock()
        staff.poll.return_value = None
        popen.side_effect = [worker, staff]
        success = Mock(returncode=0)
        run.side_effect = [
            success,
            success,
            success,
            subprocess.TimeoutExpired("probe", 360),
            success,
        ]
        with self.assertRaises(subprocess.TimeoutExpired):
            replay.main()
        staff.kill.assert_called_once()
        worker.stdin.close.assert_called_once()
        self.assertEqual(run.call_args.args[0][-2:], ["down", "-v"])
