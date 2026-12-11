from __future__ import annotations

import logging
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import epb.browser as browser_module  # noqa: E402
from epb.browser import BrowserManager  # noqa: E402
from epb.models import EmailProfile  # noqa: E402


def _profile(profile_id: str, name: str, url: str = "https://example.com/") -> EmailProfile:
    return EmailProfile(
        id=profile_id,
        display_name=name,
        email_address=f"{name.lower()}@example.com",
        provider="Custom Website",
        category="Custom",
        start_url=url,
        created_at="2026-06-28T00:00:00+00:00",
        updated_at="2026-06-28T00:00:00+00:00",
        last_opened_at=None,
    )


class FakeProcess:
    _next_pid = 4100

    def __init__(self) -> None:
        self.pid = FakeProcess._next_pid
        FakeProcess._next_pid += 1
        self.args: list[str] | None = None
        self.kwargs: dict[str, object] | None = None
        self._poll = None

    def poll(self) -> None:
        return self._poll

    def wait(self) -> int:
        return 0


class BrowserMultiProfileTest(unittest.TestCase):
    def test_opening_multiple_profiles_keeps_previous_sessions_running(self) -> None:
        with TemporaryDirectory() as temporary:
            tmp_path = Path(temporary)
            chromium = tmp_path / "runtime" / "chromium" / "chrome.exe"
            chromium.parent.mkdir(parents=True, exist_ok=True)
            chromium.write_text("", encoding="utf-8")

            downloads_dir = tmp_path / "downloads"
            crash_dir = tmp_path / "crash"
            temp_dir = tmp_path / "temp"
            profiles_root = tmp_path / "profiles"
            profile_a_dir = profiles_root / ("a" * 32)
            profile_b_dir = profiles_root / ("b" * 32)

            fake_processes: list[FakeProcess] = []
            closed_pids: list[int] = []

            def fake_popen(*_args, **_kwargs) -> FakeProcess:
                process = FakeProcess()
                fake_processes.append(process)
                return process

            with (
                patch.object(browser_module, "discover_chromium", lambda: chromium),
                patch.object(browser_module, "DOWNLOADS_DIR", downloads_dir),
                patch.object(browser_module, "CRASH_DIR", crash_dir),
                patch.object(browser_module, "TEMP_DIR", temp_dir),
                patch.object(browser_module, "is_within_base", lambda _path: True),
                patch.object(browser_module.time, "sleep", lambda *_args, **_kwargs: None),
                patch.object(browser_module.subprocess, "Popen", fake_popen),
                patch.object(browser_module.threading.Thread, "start", lambda self: None),
                patch.object(
                    browser_module,
                    "close_process_tree",
                    lambda pid, graceful_timeout=8.0: closed_pids.append(pid),
                ),
            ):
                manager = BrowserManager(logger=logging.getLogger("test"))
                profile_a = _profile("a" * 32, "Alpha")
                profile_b = _profile("b" * 32, "Beta")

                pid_a = manager.open_profile(profile_a, profile_a_dir)
                pid_b = manager.open_profile(profile_b, profile_b_dir)
                pid_a_again = manager.open_profile(profile_a, profile_a_dir)

                self.assertEqual(pid_a, fake_processes[0].pid)
                self.assertEqual(pid_b, fake_processes[1].pid)
                self.assertEqual(pid_a_again, pid_a)
                self.assertEqual(manager.active_profile_ids, (profile_a.id, profile_b.id))
                self.assertEqual(manager.active_count, 2)

                manager.close_profile(profile_a.id)

                self.assertEqual(closed_pids, [pid_a])
                self.assertEqual(manager.active_profile_ids, (profile_b.id,))
                self.assertEqual(manager.active_count, 1)

                manager.close_all()

                self.assertEqual(closed_pids, [pid_a, pid_b])
                self.assertEqual(manager.active_profile_ids, ())
                self.assertEqual(manager.active_count, 0)


if __name__ == "__main__":
    unittest.main()
