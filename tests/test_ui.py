"""Public controller imports and desktop callback compatibility."""

import inspect
import unittest

from file_assistant.ui import ConversationController


class ControllerApiTests(unittest.TestCase):
    """The module split must preserve the public UI facade and callback contract."""

    def test_existing_controller_imports_still_identify_the_public_facade(self):
        from file_assistant.ui import ConversationController as public
        from file_assistant.ui.controller import ConversationController as direct
        self.assertIs(public, direct)

    def test_existing_record_imports_remain_compatible(self):
        from file_assistant.ui import ReviewCard as public
        from file_assistant.ui.controller import LastOrganization, ReviewCard
        self.assertIs(public, ReviewCard)
        card = ReviewCard(None, {"moves": []}, ())
        self.assertEqual((card.status, card.explanation), ("Current", ""))
        self.assertEqual(LastOrganization("proposal", "outcome").outcome, "outcome")

    def test_action_signatures_still_match_desktop_callbacks(self):
        expected = {
            "select_root": "(self, root)", "select_model": "(self, model)",
            "rescan": "(self)", "send": "(self, request)",
            "select_moves": "(self, plan_id, selected)",
            "open_confirmation": "(self, plan_id)", "cancel_confirmation": "(self)",
            "confirm_moves": "(self, plan_id)", "explain_last_result": "(self)",
            "open_recovery_confirmation": "(self)", "cancel_recovery_confirmation": "(self)",
            "confirm_recovery": "(self, review=None)", "is_processing": "(self)",
            "cancel": "(self)", "close": "(self)",
        }
        for name, signature in expected.items():
            with self.subTest(method=name):
                self.assertEqual(str(inspect.signature(getattr(ConversationController, name))), signature)


if __name__ == "__main__":
    unittest.main()
