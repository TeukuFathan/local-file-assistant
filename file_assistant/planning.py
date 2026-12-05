"""Read-only proposal assessment and immutable organization-plan construction.

Planning records in-process provenance for the approval boundary; it never
issues approval, executes moves or writes journals. Existing operations imports
re-export the public functions from this module.
"""

import copy
import json
import os
import stat
import weakref
from pathlib import Path
from threading import Lock
from uuid import uuid4

from . import operation_messages as messages
from .models import (
    MoveCandidate, OperationPlan, OperationRequest, OrganizationPlan,
    PathObservation, ProposalAssessment, RejectedMove,
)
from .ollama_client import parse_candidate_proposal, parse_proposal
from .protection import ProtectionPolicy
from .recovery import MAX_OPERATIONS
from .scanning import ScanSnapshot, _observe
from .workspace import (
    DestinationConflictError, _inspect_component, destination_components,
    validate_destination, validate_path, validate_workspace,
)


# Provenance is not approval. operations shares this lock and registry when
# issuing capabilities; assessment's temporary plans disappear via weakrefs.
_PLAN_LOCK = Lock()
_BUILT_PLANS = {}


def _review_child(
    root: Path, expected: PathObservation, root_details: os.stat_result,
    *, policy: ProtectionPolicy = ProtectionPolicy(),
) -> tuple[Path, os.stat_result]:
    """Revalidate one observed root child without reading its contents."""
    path = validate_path(root, expected.relative_path, policy=policy)
    if path.parent != root or path.name != expected.relative_path:
        raise ValueError(messages.CHANGED_SCANNED_PATH.format(path=expected.relative_path))
    details = _inspect_component(path)
    if _observe(expected.relative_path, details, root_details) != expected:
        raise ValueError(messages.CHANGED_SCANNED_OBJECT.format(path=expected.relative_path))
    if details.st_dev != root_details.st_dev:
        raise ValueError(messages.CROSS_VOLUME)
    return path, details


def build_organization_plan(
    workspace: Path, snapshot: ScanSnapshot, proposal: str | dict, *,
    proposal_scan_id: str, selected_file_ids: tuple[str, ...] | None = None,
    policy: ProtectionPolicy = ProtectionPolicy(),
) -> OrganizationPlan:
    """Build fresh immutable review data, never authorization or filesystem work.

    proposal_scan_id must be retained by trusted caller code when dispatching
    the proposal request. Pass the current scan and selected root here; never
    infer the response's scan ID from that current scan or from model output.
    This rejects delayed responses when file IDs recur in a newer scan.

    JSON text is preferred so duplicate keys remain detectable. Dictionaries
    are serialized and passed through the same T13 parser. All proposed moves
    must validate before selection; malformed/stale operations are not hidden
    by deselection. None selects all moves; an empty collection selects none.

    Checks use metadata only and are not atomic. T9 must revalidate at execution,
    including observing the identity of any newly created parent; absence of
    that parent is recorded here without inventing an identity.
    """
    if (not isinstance(snapshot, ScanSnapshot) or snapshot.root is None
            or snapshot.result.errors or snapshot.result.cancelled):
        raise ValueError(messages.INCOMPLETE_PLAN_SNAPSHOT)
    if (not isinstance(proposal_scan_id, str) or not proposal_scan_id
            or proposal_scan_id != snapshot.scan_id):
        raise ValueError(messages.STALE_PROPOSAL)
    if isinstance(proposal, dict):
        try:
            proposal = json.dumps(proposal, allow_nan=False)
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(messages.NON_JSON_PROPOSAL) from exc
    if snapshot.policy != policy:
        raise ValueError("Protection settings changed; scan and review again.")
    parsed = parse_proposal(proposal, snapshot.manifest())
    proposed_ids = {move["file_id"] for move in parsed["moves"]}
    if selected_file_ids is None:
        selected = proposed_ids
    else:
        if (not isinstance(selected_file_ids, (tuple, list, set, frozenset))
                or any(not isinstance(item, str) for item in selected_file_ids)):
            raise ValueError(messages.INVALID_SELECTION)
        selected = set(selected_file_ids)
        if len(selected) != len(selected_file_ids) or not selected <= proposed_ids:
            raise ValueError(messages.INVALID_SELECTION)

    # A successful scan must retain its complete, unambiguous local evidence.
    observed = {item.relative_path: item for item in snapshot.observations}
    kinds = {item.filename: "file" for item in snapshot.files}
    kinds.update({name: "directory" for name in snapshot.folders})
    expected_kinds = {".": "directory", **kinds}
    if (len(observed) != len(snapshot.observations) or set(observed) != set(expected_kinds)
            or any(item.present is not True or item.kind != expected_kinds[name]
                   for name, item in observed.items())
            or len(snapshot.result.entries) != len(kinds)
            or {item.relative_path: item.kind for item in snapshot.result.entries} != kinds):
        raise ValueError(messages.INVALID_SCAN_OBSERVATIONS)

    root = validate_workspace(workspace, policy=policy)
    if root != snapshot.root:
        raise ValueError(messages.WRONG_SCAN_ROOT)
    root_details = _inspect_component(root)
    root_observation = observed["."]
    if _observe(".", root_details) != root_observation:
        raise ValueError(messages.CHANGED_SCAN_ROOT)
    root_identity = (root_details.st_dev, root_details.st_ino)
    by_id = {item.file_id: item for item in snapshot.files}
    existing_folders = {name.casefold(): name for name in snapshot.folders}
    folder_states = {}
    new_folders = {}
    source_names, source_identities, destinations = set(), set(), set()
    review_moves = []

    for move in parsed["moves"]:
        item = by_id[move["file_id"]]
        source_observation = observed[item.filename]
        source, details = _review_child(root, source_observation, root_details, policy=policy)
        if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1:
            raise ValueError(messages.INVALID_SOURCE)
        identity = (details.st_dev, details.st_ino)
        if source.name.casefold() in source_names or identity in source_identities:
            raise ValueError(messages.DUPLICATE_SOURCE)
        source_names.add(source.name.casefold())
        source_identities.add(identity)

        chain = []
        folder = ""
        for part in destination_components(move["destination_folder"]):
            proposed = f"{folder}/{part}" if folder else part
            key = proposed.casefold()
            if key not in folder_states:
                parent_observation = chain[-1] if chain else root_observation
                if not folder:
                    # Top-level entries remain bound to the complete scan.
                    existing = existing_folders.get(key)
                    if existing is not None:
                        path, child_details = _review_child(root, observed[existing], root_details, policy=policy)
                    else:
                        path = validate_destination(root, proposed, policy=policy)
                        child_details = None
                elif parent_observation.present:
                    parent_path = root / folder
                    matches = [child for child in parent_path.iterdir() if child.name.casefold() == part.casefold()]
                    if len(matches) > 1:
                        raise ValueError(messages.DESTINATION_COLLISION)
                    if matches:
                        path = validate_path(root, matches[0].relative_to(root).as_posix(), policy=policy)
                        child_details = _inspect_component(path)
                    else:
                        path = validate_destination(root, proposed, policy=policy)
                        child_details = None
                else:
                    path = validate_destination(root, proposed, policy=policy, planned_folders=tuple(
                        item.relative_path for item in chain if not item.present
                    ))
                    child_details = None
                canonical = path.relative_to(root).as_posix()
                if child_details is not None:
                    if not stat.S_ISDIR(child_details.st_mode):
                        raise DestinationConflictError(path, canonical,
                            reason="Required destination ancestor is not a directory.")
                    if child_details.st_dev != root_details.st_dev:
                        raise ValueError(messages.CROSS_VOLUME)
                    observation = _observe(canonical, child_details, _inspect_component(path.parent))
                else:
                    observation = PathObservation(
                        canonical, False, parent_device=parent_observation.device,
                        parent_file_id=parent_observation.file_id,
                    )
                    new_folders[canonical] = observation
                folder_states[key] = observation
            observation = folder_states[key]
            chain.append(observation)
            folder = observation.relative_path
        destination = validate_destination(
            root, f"{folder}/{source.name}", policy=policy,
            planned_folders=tuple(item.relative_path for item in chain if not item.present),
        )
        relative = destination.relative_to(root).as_posix()
        if destination.name != source.name:
            raise ValueError(messages.INVALID_DESTINATION_SHAPE)
        if relative.casefold() in destinations:
            raise ValueError(messages.DESTINATION_COLLISION)
        destinations.add(relative.casefold())
        absent_destination = PathObservation(
            relative, False,
            parent_device=chain[-1].device, parent_file_id=chain[-1].file_id,
        )
        request = OperationRequest("move", item.filename, relative)
        review_moves.append((item.file_id, request, (
            root_observation, source_observation, *chain, absent_destination,
        )))

    if _observe(".", _inspect_component(root)) != root_observation:
        raise ValueError(messages.ROOT_CHANGED_DURING_PLANNING)
    selected_moves = [item for item in review_moves if item[0] in selected]
    folder_paths = {item.relative_path.casefold() for item in folder_states.values()}
    if destinations & folder_paths:
        raise ValueError(messages.DESTINATION_COLLISION)
    if len(new_folders) + len(review_moves) > MAX_OPERATIONS:
        raise ValueError(f"Plan exceeds the {MAX_OPERATIONS}-operation journal limit; request a smaller batch.")
    # Revalidate every existing ancestor after assembling the complete batch.
    for observation in folder_states.values():
        if observation.present:
            path = validate_path(root, observation.relative_path, policy=policy)
            if _observe(observation.relative_path, _inspect_component(path), _inspect_component(path.parent)) != observation:
                raise ValueError(messages.CHANGED_IDENTITY.format(path=observation.relative_path))
    needed_folders = {item.relative_path for _, _, evidence in selected_moves
                      for item in evidence if item.relative_path in new_folders}
    operations = []
    for folder in sorted(needed_folders, key=lambda name: (name.count("/"), name.casefold(), name)):
        parts = folder.split("/")
        ancestors = tuple(folder_states["/".join(parts[:index]).casefold()]
                          for index in range(1, len(parts)))
        operations.append(OperationPlan(
            uuid4().hex, root, root_identity, OperationRequest("mkdir", destination=folder),
            (root_observation, *ancestors, new_folders[folder]),
        ))
    for _, request, observations in sorted(
        selected_moves, key=lambda item: (item[1].source.casefold(), item[1].source),
    ):
        operations.append(OperationPlan(uuid4().hex, root, root_identity, request, observations))
    plan = OrganizationPlan(uuid4().hex, snapshot.scan_id, root, root_identity, tuple(operations))
    key = plan.plan_id
    with _PLAN_LOCK:
        _BUILT_PLANS[key] = (weakref.ref(plan, lambda ref: _BUILT_PLANS.pop(key, None)), copy.deepcopy(plan), policy)
    return plan


def _assessment_context(workspace, snapshot, scan_id, policy):
    """Validate shared evidence, including sources later excluded from the plan."""
    # Reuse the strict builder's complete snapshot/root checks, without exposing
    # its empty temporary plan. Weak registration is released with the object.
    build_organization_plan(workspace, snapshot, {"moves": []}, proposal_scan_id=scan_id, policy=policy)
    root = validate_workspace(workspace, policy=policy)
    details = _inspect_component(root)
    identities = set()
    for observed in snapshot.observations:
        if observed.relative_path == ".":
            continue
        _, child = _review_child(root, observed, details, policy=policy)
        if observed.kind == "file":
            identity = (child.st_dev, child.st_ino)
            if not stat.S_ISREG(child.st_mode) or child.st_nlink != 1:
                raise ValueError(messages.INVALID_SOURCE)
            if identity in identities:
                raise ValueError(messages.DUPLICATE_SOURCE)
            identities.add(identity)


def assess_organization_proposal(
    workspace: Path, snapshot: ScanSnapshot, proposal: str | dict, *, proposal_scan_id: str,
    policy: ProtectionPolicy = ProtectionPolicy(),
) -> ProposalAssessment:
    """Assess candidates read-only, before a fresh strict plan and explicit review.

    Only deterministic destination syntax, batch collisions and typed occupied
    destination failures can exclude moves. Root/source changes, redirects,
    permissions, limits and all other failures block globally. The original
    proposal is never mutated. No returned value confers execution authority.
    """
    _assessment_context(workspace, snapshot, proposal_scan_id, policy)
    if isinstance(proposal, dict):
        try:
            proposal = json.dumps(proposal, allow_nan=False)
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(messages.NON_JSON_PROPOSAL) from exc
    parsed = parse_candidate_proposal(proposal, snapshot.manifest())
    names = {item.file_id: item.filename for item in snapshot.files}
    moves = tuple(MoveCandidate(move["file_id"], move["destination_folder"]) for move in parsed["moves"])
    rejected, folders, destinations = {}, {}, {}
    for move in moves:
        try:
            parts = destination_components(move.destination_folder)
        except ValueError as exc:
            # Syntax-only validation cannot hide a filesystem or source failure.
            rejected[move.file_id] = str(exc)
            continue
        for depth in range(1, len(parts) + 1):
            folders.setdefault("/".join(parts[:depth]).casefold(), set()).add(move.file_id)
        target = f"{move.destination_folder}/{names[move.file_id]}".casefold()
        destinations.setdefault(target, set()).add(move.file_id)
    # Compute conflicts on ALL syntactically valid candidates before removing
    # any participant. Never choose a first/last winner, even if it is later
    # found to have an occupied destination of its own.
    for target, producers in destinations.items():
        consumers = folders.get(target, set())
        if len(producers) > 1 or consumers:
            for identifier in producers | consumers:
                rejected[identifier] = "Case-insensitive file/folder destination collision; all affected moves are excluded."
    retained = [move for move in moves if move.file_id not in rejected]
    # Reuse complete-batch planning rather than maintaining a second filesystem
    # validator. Each retry removes at least one candidate; the response limit
    # bounds this loop. Discard temporary plans; callers build their own fresh plan.
    while True:
        candidate = {"moves": [{"file_id": m.file_id, "destination_folder": m.destination_folder}
                               for m in retained]}
        try:
            build_organization_plan(workspace, snapshot, candidate, proposal_scan_id=proposal_scan_id, policy=policy)
            break
        except DestinationConflictError as exc:
            target = exc.relative_destination.casefold()
            affected = [move for move in retained if (
                move.destination_folder.casefold() == target
                or move.destination_folder.casefold().startswith(target + "/")
                or f"{move.destination_folder}/{names[move.file_id]}".casefold() == target
            )]
            if not affected:
                raise  # Attribution or independence could not be established.
            for move in affected:
                rejected[move.file_id] = f"{exc.reason} Conflicting path: {exc.relative_destination!r}."
            retained = [move for move in retained if move.file_id not in rejected]
    _assessment_context(workspace, snapshot, proposal_scan_id, policy)
    return ProposalAssessment(tuple(retained), tuple(
        RejectedMove(move.file_id, names[move.file_id], move.destination_folder, rejected[move.file_id])
        for move in moves if move.file_id in rejected
    ))
