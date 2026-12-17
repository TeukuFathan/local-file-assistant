"""UI adapters for trusted configuration, planning, execution and recovery."""

from pathlib import Path
from uuid import uuid4
from ..protection import ProtectionPolicy

from .. import config, ollama_client, operations, recovery, operation_messages
from ..diagnostics import DiagnosticStore
from ..workspace import validate_workspace, validate_path


class Services:
    """Small adapter over existing APIs, with one trusted app-state location."""

    def __init__(self, state_directory=None, *, request_timeout=ollama_client.DEFAULT_REQUEST_TIMEOUT,
                 endpoint="http://127.0.0.1:11434"):
        self.endpoint = endpoint
        # Trusted application configuration; the client validates finite bounds.
        self.request_timeout = request_timeout
        self.state_directory = (Path(state_directory) if state_directory is not None
                                else config.default_config_path().parent)
        try:
            self.diagnostics = DiagnosticStore()
        except Exception:
            self.diagnostics = None

    def choose_root(self, root):
        settings = self._settings()
        root = validate_workspace(Path(root), policy=settings.policy)
        config.save_config(config.AppConfig(root, settings.protected_folders, settings.protection_revision),
                           self.state_directory / "config.json")
        return root

    def inspect(self, root):
        with recovery.ExecutionLock(root, self.state_directory) as lock:
            journals = tuple(j for j in recovery.load_journals(lock) if not recovery.is_complete(j))
            return journals, recovery.inspect_recovery(lock, policy=self._settings().policy)

    def acknowledge(self, root, review):
        journals, findings = review
        if self.inspect(root) != review:
            raise recovery.RecoveryRequired("Recovery findings changed; inspect again.")
        # The global journal directory can contain other previously chosen roots.
        # Every journal and root is shown in the separate confirmation. The backend
        # rechecks each exact journal/findings under its own trusted root context.
        for journal in journals:
            with recovery.ExecutionLock(journal.plan.root, self.state_directory) as lock:
                recovery.resolve_recovery(
                    lock, journal, tuple(f for f in findings if f.batch_id == journal.plan.plan_id),
                    confirmed=True, message="User explicitly acknowledged the displayed recovery findings; no retry or resume.",
                    policy=self._settings().policy,
                )

    def _settings(self):
        return config.load_config(self.state_directory / "config.json", strict=True)

    def get_protected_folders(self):
        return self._settings().protected_folders

    def set_protected_folders(self, folders):
        # Only the trusted settings UI calls this; no model-provided settings.
        previous = self._settings()
        policy = ProtectionPolicy(tuple(Path(folder) for folder in folders), uuid4().hex)
        root = previous.workspace
        if root is not None:
            try:
                policy.check_root(root)
            except ValueError:
                root = None
        config.save_config(config.AppConfig(root, policy.protected_folders, policy.revision),
                           self.state_directory / "config.json")
        return policy.protected_folders

    def scan(self, root, **kwargs):
        return operations.scan_files(root, policy=self._settings().policy, **kwargs)

    def validate_snapshot_policy(self, snapshot):
        """Recheck cached filename eligibility before sending anything to Ollama."""
        if (not isinstance(snapshot, operations.ScanSnapshot) or snapshot.root is None
                or snapshot.result.errors or snapshot.result.cancelled):
            raise ValueError(operation_messages.INCOMPLETE_PLAN_SNAPSHOT)
        policy = self._settings().policy
        if snapshot.policy != policy:
            raise ValueError("Protection settings changed; choose the folder again for a fresh conversation.")
        validate_workspace(snapshot.root, policy=policy)
        for item in snapshot.observations:
            validate_path(snapshot.root, item.relative_path, policy=policy)

    def assess(self, root, snapshot, proposal, **kwargs):
        return operations.assess_organization_proposal(root, snapshot, proposal,
            policy=self._settings().policy, **kwargs)

    def plan(self, root, snapshot, proposal, **kwargs):
        return operations.build_organization_plan(root, snapshot, proposal,
            policy=self._settings().policy, **kwargs)

    def approve(self, plan, **kwargs):
        return operations.approve_organization_plan(plan, policy=self._settings().policy, **kwargs)

    def begin_diagnostic(self, request, model, *, revision, scan_id=None):
        try:
            return self.diagnostics.begin(request, model, revision=revision, scan_id=scan_id)
        except Exception:
            return None

    def converse(self, manifest, request, *, model, history, diagnostic=None, current_proposal=None,
                 prompt_mode="standard"):
        return ollama_client.request_conversation(
            manifest, request, model=model, history=history,
            endpoint=self.endpoint, timeout=self.request_timeout, diagnostic=diagnostic,
            candidate_review=True, current_proposal=current_proposal, prompt_mode=prompt_mode)

    def execute(self, root, plan, **kwargs):
        return operations.execute_organization_plan(root, plan, state_directory=self.state_directory,
            policy=self._settings().policy, verify_saved_policy=True, **kwargs)
