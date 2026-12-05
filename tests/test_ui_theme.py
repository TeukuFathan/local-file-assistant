"""Font selection preserves a readable system fallback without downloads."""

import ctypes
import unittest
from unittest.mock import Mock, patch

from file_assistant.ui import theme

from file_assistant.ui.theme import choose_font


class FontChoiceTests(unittest.TestCase):
    def test_inter_is_preferred_and_installed_spelling_is_preserved(self):
        self.assertEqual(choose_font(["Arial", "Segoe UI", "INTER"], "System"), "INTER")

    def test_windows_sans_serif_is_used_when_inter_is_absent(self):
        self.assertEqual(choose_font(["Arial", "Segoe UI"], "System"), "Segoe UI")

    def test_system_font_is_preserved_if_no_preferred_family_exists(self):
        self.assertEqual(choose_font(["Other font"], "System Sans"), "System Sans")


class TitleBarTests(unittest.TestCase):
    """Native decoration is optional and must never prevent the app opening."""

    def test_offscreen_windows_never_pass_fake_handles_to_windows(self):
        """Headless Qt tests must leave native window APIs untouched."""
        with patch.object(theme.QGuiApplication, "platformName", return_value="offscreen"), \
                patch("ctypes.WinDLL") as loader:
            self.assertFalse(theme.apply_title_bar(Mock()))
        loader.assert_not_called()

    def test_native_api_failure_is_a_harmless_style_fallback(self):
        """A missing Windows styling API leaves the normal title bar usable."""
        with patch.object(theme.QGuiApplication, "platformName", return_value="windows"), \
                patch("ctypes.WinDLL", side_effect=OSError("API unavailable")):
            self.assertFalse(theme.apply_title_bar(Mock()))

    def test_high_contrast_restores_system_colors_with_pointer_sized_handle(self):
        """Respect accessibility colors, including after switching themes."""
        user = Mock()
        def high_contrast(action, size, pointer, flags):
            pointer._obj.dwFlags = 1
            return 1
        user.SystemParametersInfoW.side_effect = high_contrast
        dwm = Mock()
        calls = []
        def set_attribute(handle, attribute, pointer, size):
            calls.append((handle, attribute, pointer._obj.value, size))
            return 0
        dwm.DwmSetWindowAttribute.side_effect = set_attribute
        window = Mock()
        window.winId.return_value = 0x123456789
        with patch.object(theme.QGuiApplication, "platformName", return_value="windows"), \
                patch("ctypes.WinDLL", side_effect=[user, dwm]):
            self.assertTrue(theme.apply_title_bar(window))
        self.assertEqual(calls, [(0x123456789, 35, 0xFFFFFFFF, 4),
                                 (0x123456789, 36, 0xFFFFFFFF, 4)])
        self.assertEqual(dwm.DwmSetWindowAttribute.argtypes[0], ctypes.c_void_p)


if __name__ == "__main__":
    unittest.main()
