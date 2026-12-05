#!/usr/bin/env python3
import sys

from craftflow_hooklib import (
    load_input,
    load_mode,
    log_event,
    parse_metadata,
    read_workflow_state,
    workflow_event_log_contains,
)


REQUIRED_METADATA = (
    "wf:",
    "kind:",
    "origin:",
    "phase:",
    "plan:",
    "scope:",
    "reason:",
)

MEMORY_FINAL_EVENT = "memory_finalized"


def validate_memory_task_completion(data: dict, metadata: dict, mode: dict) -> int:
    if metadata.get("kind") != "memory":
        return 0

    subject = data.get("task_subject", "")
    description = data.get("task_description") or ""
    workflow_id = metadata.get("wf")
    reasons: list[str] = []

    if metadata.get("origin") != "router":
        reasons.append("memory-task-origin-not-router")
    if "ROUTER ONLY: execute inline." not in description:
        reasons.append("memory-task-missing-router-only-marker")
    if not subject.startswith("CRAFTFLOW Memory Update:"):
        reasons.append("memory-task-subject-not-router-owned")

    payload, artifact_path, parse_error = read_workflow_state(workflow_id)
    if artifact_path is None:
        reasons.append("missing-workflow-artifact")
    elif parse_error:
        reasons.append(f"artifact-json:{parse_error}")
    else:
        artifact_wf = payload.get("workflow_uuid") or payload.get("workflow_id")
        if artifact_wf and artifact_wf != workflow_id:
            reasons.append("workflow-artifact-mismatch")

    if not workflow_event_log_contains(workflow_id, MEMORY_FINAL_EVENT):
        reasons.append("missing-memory-finalized-event")

    if not reasons:
        return 0

    log_event(
        "plugin_task_completed_memory_finalize_guard",
        {
            "wf": workflow_id,
            "phase": metadata.get("phase"),
            "task_id": data.get("task_id"),
            "agent": metadata.get("origin"),
            "event": "task_completed_memory_finalize_guard",
            "decision": "block" if mode.get("taskMetadata") == "block" else "audit",
            "reason": ",".join(reasons),
            "task_subject": subject,
        },
    )
    if mode.get("taskMetadata") == "block":
        sys.stderr.write(
            "CRAFTFLOW memory-task completion blocked: router-owned memory finalization evidence "
            "is missing (" + ", ".join(reasons) + ").\n"
        )
        return 2
    return 0


QA_EXECUTE_PHASES = ("qa-execute", "re-qa-execute")
QA_EXECUTOR_RECORD = (
    "python3 \"{plugin_root}/scripts/craftflow_contract_validate_pilot.py\" --agent qa-executor --project {project_root} "
    "--workflow-uuid {wf} --phase {phase} --record --stdin"
)


def validate_qa_execute_completion(data: dict, metadata: dict, mode: dict) -> int:
    """A qa-execute task closes only on the recorded, validated executor contract (`results.qa_executor`), or after the
    `qa_executor_failed` stop: the router ran no validator in live LV-QA runs and left no executor result."""
    if metadata.get("kind") != "agent" or metadata.get("phase") not in QA_EXECUTE_PHASES:
        return 0
    workflow_id = metadata.get("wf")
    payload, artifact_path, parse_error = read_workflow_state(workflow_id)
    if artifact_path is None:
        reason = "missing-workflow-artifact"
    elif parse_error:
        reason = f"artifact-json:{parse_error}"
    elif isinstance(payload.get("results"), dict) and isinstance(payload["results"].get("qa_executor"), dict):
        return 0
    elif payload.get("pending_gate") == "qa_executor_failed":
        return 0
    else:
        reason = "qa-executor-result-not-recorded"
    log_event(
        "plugin_task_completed_qa_execute_guard",
        {
            "wf": workflow_id,
            "phase": metadata.get("phase"),
            "task_id": data.get("task_id"),
            "agent": metadata.get("origin"),
            "event": "task_completed_qa_execute_guard",
            "decision": "block" if mode.get("taskMetadata") == "block" else "audit",
            "reason": reason,
            "task_subject": data.get("task_subject", ""),
        },
    )
    if mode.get("taskMetadata") == "block":
        sys.stderr.write(
            f"CRAFTFLOW qa-execute task completion blocked ({reason}): validate and record the executor return first, with "
            + QA_EXECUTOR_RECORD.format(plugin_root="{plugin_root}", project_root="{PROJECT_ROOT}", wf=workflow_id, phase=metadata.get("phase"))
            + "\n"
        )
        return 2
    return 0


def main() -> int:
    data = load_input()
    subject = data.get("task_subject", "")
    description = data.get("task_description") or ""
    mode = load_mode()
    metadata = parse_metadata(description)

    if not subject.startswith("CRAFTFLOW "):
        return 0

    missing = [item for item in REQUIRED_METADATA if item not in description]
    if not missing:
        return validate_memory_task_completion(data, metadata, mode) or validate_qa_execute_completion(data, metadata, mode)

    log_event(
        "plugin_task_completed_missing_metadata",
        {
            "wf": metadata.get("wf"),
            "phase": metadata.get("phase"),
            "task_id": data.get("task_id"),
            "agent": metadata.get("origin"),
            "event": "task_completed_guard",
            "decision": "block" if mode.get("taskMetadata") == "block" else "audit",
            "reason": ",".join(missing),
            "task_subject": subject,
        },
    )
    if mode.get("taskMetadata") == "block":
        sys.stderr.write(
            "CRAFTFLOW task completion blocked: task description is missing metadata lines: "
            + ", ".join(missing)
            + "\n"
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
