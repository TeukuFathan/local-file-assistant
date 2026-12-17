"""Disposable controller fixtures shared by the UI test modules."""

from temp_fixtures import TemporaryDirectory
import unittest
from pathlib import Path

from file_assistant.operations import ExecutionReport
from file_assistant.ui import ConversationController, Services


class ManualWorker:
    """Delay I/O and delivery independently to exercise stale completions."""

    def __init__(self):
        self.jobs = []
        self.results = []

    def submit(self, work, done):
        self.jobs.append((work, done))

    def compute(self):
        work, done = self.jobs.pop(0)
        try:
            value = work()
        except Exception as exc:
            self.results.append((done, None, exc))
        else:
            self.results.append((done, value, None))

    def deliver(self):
        done, value, error = self.results.pop(0)
        done(value, error)

    def run(self):
        self.compute()
        self.deliver()

    def poll(self):
        pass


class FakeServices(Services):
    """Real validation/planning; inert model and executor for controller tests."""

    def __init__(self, state):
        super().__init__(state)
        self.calls = []
        self.reply = {"kind": "proposal", "message": "Review these moves.", "moves": [
            {"file_id": "f1", "destination_folder": "Docs"},
            {"file_id": "f2", "destination_folder": "Pictures"}]}
        self.failure = None
        self.recovery_review = ((), ())

    def inspect(self, root):
        if isinstance(self.recovery_review, Exception):
            raise self.recovery_review
        return self.recovery_review

    def converse(self, manifest, request, *, model, history, diagnostic=None, current_proposal=None,
                 prompt_mode="standard"):
        self.calls.append((manifest, request, model, history))
        if self.failure:
            raise self.failure
        return self.reply

    def execute(self, root, plan, **kwargs):
        self.calls.append(("execute", root, plan, kwargs))
        return ExecutionReport(plan.plan_id, "cancelled", (), None,
                               tuple(op.plan_id for op in plan.operations), (), False, "Stopped")


class ControllerFixtures(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.area = Path(self.temp.name)
        self.root = self.area / "managed"
        self.root.mkdir()
        (self.root / "a.txt").write_bytes(b"alpha")
        (self.root / "b.jpg").write_bytes(b"beta")
        self.services = FakeServices(self.area / "state")
        self.worker = ManualWorker()
        self.c = ConversationController(self.services, self.worker)

    def ready(self):
        self.assertTrue(self.c.select_root(self.root))
        self.worker.run()
        self.assertEqual(self.c.state, "ready")
        self.assertTrue(self.c.select_model("fixture:local"))

    def review(self):
        self.ready()
        self.assertTrue(self.c.send("Group by type"))
        self.worker.run()
        self.assertEqual(self.c.state, "reviewable")
        return self.c.plan
