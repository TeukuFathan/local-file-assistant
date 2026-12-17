"""Guided filename organization with synthetic files and offline model replies."""
import json
from unittest.mock import patch

from file_assistant import ollama_client as client
from file_assistant.prompts import compact_prompts
from file_assistant.ui.services import Services
from qt_fixtures import QtFixtures
from test_ollama_client import connections


class FilenameTidyTests(QtFixtures):
    def test_select_answer_and_review(self):
        # Inspect both requests on the real GUI -> service -> client path.
        view = self.view()
        self.assertFalse(view.welcome.tidy_button.isEnabled())
        self.ready()
        question = {"kind": "clarification", "message": "Would Docs and Art work?", "moves": []}
        proposal = {"kind": "proposal", "message": "I suggest Art.", "moves": [
            {"file_id": "f2", "destination_folder": "Art"}]}
        http = connections(json.dumps(question)) + connections(json.dumps(proposal))
        with patch.object(self.services, "converse", Services.converse.__get__(self.services)), \
             patch.object(client, "HTTPConnection", side_effect=http):
            view.welcome.tidy_button.click()
            self.worker.run()
            self.assertEqual(self.c.state, "clarification")
            self.assertFalse(self.c.cards)
            self.assertIsNone(self.c.plan)
            self.assertEqual(self.c.messages[-1][1], question["message"])
            schema = http[1].requests[0][2]["format"]["properties"]
            self.assertEqual(schema["moves"]["maxItems"], 0)
            self.assertEqual(schema["kind"]["enum"], ["clarification"])
            view.input.setPlainText("Use Art for my pictures.")
            view.send_button.click()
            self.worker.run()
            body = http[3].requests[0][2]
            self.assertEqual(body["messages"][0]["content"], compact_prompts()[0])
            self.assertEqual(json.loads(body["messages"][1]["content"])["history"][0]["reply"], question)
            self.assertEqual(self.c.state, "reviewable")
            self.assertIsNone(self.c.confirmation)
            self.assertFalse((self.root / "Art").exists())
        self.c.reset_chat()
        self.assertFalse(self.c.filename_tidy)

    def test_opening_proposal_is_rejected(self):
        # Even a server that ignores the opening schema cannot create a review card.
        self.ready()
        http = connections(json.dumps(self.services.reply))
        with patch.object(self.services, "converse", Services.converse.__get__(self.services)), \
             patch.object(client, "HTTPConnection", side_effect=http):
            self.c.start_filename_tidy()
            self.worker.run()
        self.assertEqual(self.c.state, "blocked")
        self.assertFalse(self.c.cards)
        self.assertIsNone(self.c.plan)
        self.assertFalse(self.c.history)

    def test_changed_files_get_new_folder_question(self):
        # A reply referring to earlier ideas must not create a plan on a changed manifest.
        self.ready()
        question = {"kind": "clarification", "message": "Which folders would you like?", "moves": []}
        http = connections(json.dumps(question)) + connections(json.dumps(question))
        with patch.object(self.services, "converse", Services.converse.__get__(self.services)), \
             patch.object(client, "HTTPConnection", side_effect=http):
            self.c.start_filename_tidy()
            self.worker.run()
            (self.root / "train_ticket.pdf").touch()
            self.c.send("Use those folders.")
            self.worker.run()
        body = http[3].requests[0][2]
        context = json.loads(body["messages"][1]["content"])
        self.assertEqual(context["history"], [])
        self.assertEqual(body["format"]["properties"]["moves"]["maxItems"], 0)
        self.assertEqual(self.c.history[0]["request"], context["request"])
        self.assertNotEqual(context["request"], "Use those folders.")
        self.assertIsNone(self.c.plan)
