"""Refresh changes target the playback monitor and require verified status."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from src.display import _KScreen, _XRandr


def screen(name: str, mode: str, priority: int) -> dict:
    return {"name": name, "priority": priority, "currentModeId": mode,
            "modes": [{"id": "0", "size": {"width": 1920, "height": 1080}, "refreshRate": 60},
                      {"id": "1", "size": {"width": 1920, "height": 1080}, "refreshRate": 23.976},
                      {"id": "2", "size": {"width": 3840, "height": 2160}, "refreshRate": 24}]}


class DisplayTests(unittest.TestCase):
    def test_kscreen_uses_connector_and_restores_exact_mode(self) -> None:
        backend = _KScreen()
        primary, television = screen("eDP-1", "0", 1), screen("HDMI-A-1", "0", 2)
        backend._outputs = Mock(side_effect=[
            [primary, television], [primary, screen("HDMI-A-1", "1", 2)], [primary, television],
        ])
        backend._set = Mock()
        self.assertEqual(backend.switch(23.976, "HDMI-A-1"), "23.976 Hz")
        self.assertEqual(backend.original, ("HDMI-A-1", "0"))
        backend.restore()
        self.assertIsNone(backend.original)
        self.assertEqual([call.args for call in backend._set.call_args_list],
                         [("HDMI-A-1", "1"), ("HDMI-A-1", "0")])

    def test_unverified_kscreen_switch_retains_restore_information(self) -> None:
        backend = _KScreen()
        backend._outputs = Mock(return_value=[screen("HDMI-A-1", "0", 1)])
        backend._set = Mock()
        self.assertIsNone(backend.switch(23.976, "DP-99"))
        backend._set.assert_not_called()
        self.assertIsNone(backend.switch(23.976, "HDMI-A-1"))
        self.assertEqual(backend.original, ("HDMI-A-1", "0"))

    def test_missing_connector_is_ambiguous_with_multiple_displays(self) -> None:
        backend = _KScreen()
        backend._outputs = Mock(return_value=[screen("eDP-1", "0", 1),
                                              screen("HDMI-A-1", "0", 2)])
        backend._set = Mock()
        self.assertIsNone(backend.switch(23.976))
        backend._set.assert_not_called()
        self.assertIsNone(backend.original)

    def test_xrandr_verifies_requested_rate_before_showing_success(self) -> None:
        backend = _XRandr()
        states = [
            "HDMI-1 connected primary\n   1920x1080_60  60.00*  50.00\n",
            "HDMI-1 connected primary\n   1920x1080_60  60.00  50.00*\n",
            "HDMI-1 connected primary\n   1920x1080_60  60.00*  50.00\n",
        ]
        with patch("src.display.subprocess.run") as command:
            command.side_effect = [Mock(stdout=states[0]), Mock(), Mock(stdout=states[1]),
                                   Mock(), Mock(stdout=states[2])]
            self.assertEqual(backend.switch(25, "HDMI-1"), "50 Hz")
            backend.restore()
            self.assertTrue(all(call.kwargs["check"] for call in command.call_args_list))
            self.assertEqual(command.call_args_list[1].args[0],
                             ["xrandr", "--output", "HDMI-1", "--mode",
                              "1920x1080_60", "--rate", "50.000"])
