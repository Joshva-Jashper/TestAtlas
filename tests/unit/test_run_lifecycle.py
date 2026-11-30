from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from testatlas.domain.run import RunLifecycle, RunStatus, RunTransition, transition_run

RUN_ID = UUID("53e010b9-5f91-43f6-8acb-a5153bbaf42b")
COMMIT_SHA = "a" * 40
CREATED_AT = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


def new_run() -> RunLifecycle:
    return RunLifecycle(
        run_id=RUN_ID,
        repository="saucelabs/sample-app-web",
        commit_sha=COMMIT_SHA,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )


def advance(
    run: RunLifecycle, status: RunStatus, seconds: int, reason: str | None = None
) -> RunLifecycle:
    return transition_run(
        run,
        status,
        occurred_at=CREATED_AT + timedelta(seconds=seconds),
        reason_code=reason,
    )


def test_successful_lifecycle_is_immutable_and_auditable() -> None:
    queued = new_run()
    preparing = advance(queued, RunStatus.PREPARING, 1)
    running = advance(preparing, RunStatus.RUNNING, 2)
    collecting = advance(running, RunStatus.COLLECTING, 3)
    completed = advance(collecting, RunStatus.SUCCEEDED, 4)

    assert queued.status == RunStatus.QUEUED
    assert queued.transitions == ()
    assert completed.status == RunStatus.SUCCEEDED
    assert completed.is_terminal
    assert [item.to_status for item in completed.transitions] == [
        RunStatus.PREPARING,
        RunStatus.RUNNING,
        RunStatus.COLLECTING,
        RunStatus.SUCCEEDED,
    ]
    assert completed.updated_at == CREATED_AT + timedelta(seconds=4)


def test_failure_block_and_timeout_require_bounded_reason_codes() -> None:
    preparing = advance(new_run(), RunStatus.PREPARING, 1)

    with pytest.raises(ValidationError, match="need a reason code"):
        advance(preparing, RunStatus.FAILED, 2)

    failed = advance(preparing, RunStatus.FAILED, 2, "startup_failed")
    assert failed.status == RunStatus.FAILED
    assert failed.transitions[-1].reason_code == "startup_failed"
    assert failed.is_terminal

    with pytest.raises(ValidationError, match="reason_code"):
        RunTransition(
            from_status=RunStatus.PREPARING,
            to_status=RunStatus.BLOCKED,
            occurred_at=CREATED_AT,
            reason_code="raw error details must not be stored",
        )


def test_cancellation_must_be_requested_before_running_work_is_cancelled() -> None:
    running = advance(advance(new_run(), RunStatus.PREPARING, 1), RunStatus.RUNNING, 2)
    cancellation_requested = advance(running, RunStatus.CANCELLATION_REQUESTED, 3)
    cancelled = advance(cancellation_requested, RunStatus.CANCELLED, 4, "user_cancelled")

    assert cancelled.status == RunStatus.CANCELLED
    assert cancelled.is_terminal
    assert cancelled.transitions[-2].to_status == RunStatus.CANCELLATION_REQUESTED
    assert cancelled.transitions[-1].reason_code == "user_cancelled"


def test_queued_run_can_be_cancelled_without_being_dispatched() -> None:
    cancelled = advance(new_run(), RunStatus.CANCELLED, 1, "user_cancelled")

    assert cancelled.status == RunStatus.CANCELLED
    assert cancelled.is_terminal


def test_illegal_skipped_states_and_terminal_transitions_are_rejected() -> None:
    queued = new_run()
    with pytest.raises(ValueError, match="cannot transition"):
        advance(queued, RunStatus.RUNNING, 1)

    with pytest.raises(ValidationError, match="illegal state change"):
        RunTransition(
            from_status=RunStatus.QUEUED,
            to_status=RunStatus.SUCCEEDED,
            occurred_at=CREATED_AT + timedelta(seconds=1),
        )

    blocked = advance(
        advance(queued, RunStatus.PREPARING, 1), RunStatus.BLOCKED, 2, "runner_disabled"
    )
    with pytest.raises(ValueError, match="cannot transition"):
        advance(blocked, RunStatus.PREPARING, 3)


def test_timestamps_must_be_aware_and_monotonic() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        RunLifecycle(
            run_id=RUN_ID,
            repository="owner/repo",
            commit_sha=COMMIT_SHA,
            created_at=datetime(2026, 11, 29),
            updated_at=datetime(2026, 11, 29),
        )

    queued = new_run()
    with pytest.raises(ValueError, match="monotonic"):
        transition_run(queued, RunStatus.PREPARING, occurred_at=CREATED_AT - timedelta(seconds=1))


def test_run_identity_is_commit_pinned_and_validated() -> None:
    with pytest.raises(ValidationError, match="repository"):
        RunLifecycle(
            run_id=RUN_ID,
            repository="https://github.com/owner/repo",
            commit_sha=COMMIT_SHA,
            created_at=CREATED_AT,
            updated_at=CREATED_AT,
        )

    with pytest.raises(ValidationError, match="commit_sha"):
        RunLifecycle(
            run_id=RUN_ID,
            repository="owner/repo",
            commit_sha="HEAD",
            created_at=CREATED_AT,
            updated_at=CREATED_AT,
        )


def test_supplied_history_must_be_contiguous_and_match_current_state() -> None:
    event = RunTransition(
        from_status=RunStatus.QUEUED,
        to_status=RunStatus.PREPARING,
        occurred_at=CREATED_AT + timedelta(seconds=1),
    )
    with pytest.raises(ValidationError, match="match the transition history"):
        RunLifecycle(
            run_id=RUN_ID,
            repository="owner/repo",
            commit_sha=COMMIT_SHA,
            status=RunStatus.RUNNING,
            created_at=CREATED_AT,
            updated_at=event.occurred_at,
            transitions=(event,),
        )


def test_persisted_run_must_start_queued_and_cannot_predate_creation() -> None:
    with pytest.raises(ValidationError, match="updated before it was created"):
        RunLifecycle(
            run_id=RUN_ID,
            repository="owner/repo",
            commit_sha=COMMIT_SHA,
            created_at=CREATED_AT + timedelta(seconds=1),
            updated_at=CREATED_AT,
        )

    with pytest.raises(ValidationError, match="must be queued"):
        RunLifecycle(
            run_id=RUN_ID,
            repository="owner/repo",
            commit_sha=COMMIT_SHA,
            status=RunStatus.RUNNING,
            created_at=CREATED_AT,
            updated_at=CREATED_AT,
        )


def test_persisted_transition_history_must_be_contiguous_and_monotonic() -> None:
    out_of_order = (
        RunTransition(
            from_status=RunStatus.QUEUED,
            to_status=RunStatus.PREPARING,
            occurred_at=CREATED_AT + timedelta(seconds=2),
        ),
        RunTransition(
            from_status=RunStatus.PREPARING,
            to_status=RunStatus.RUNNING,
            occurred_at=CREATED_AT + timedelta(seconds=1),
        ),
    )
    with pytest.raises(ValidationError, match="monotonic"):
        RunLifecycle(
            run_id=RUN_ID,
            repository="owner/repo",
            commit_sha=COMMIT_SHA,
            status=RunStatus.RUNNING,
            created_at=CREATED_AT,
            updated_at=out_of_order[-1].occurred_at,
            transitions=out_of_order,
        )

    orphaned = RunTransition(
        from_status=RunStatus.PREPARING,
        to_status=RunStatus.RUNNING,
        occurred_at=CREATED_AT + timedelta(seconds=1),
    )
    with pytest.raises(ValidationError, match="not contiguous"):
        RunLifecycle(
            run_id=RUN_ID,
            repository="owner/repo",
            commit_sha=COMMIT_SHA,
            status=RunStatus.RUNNING,
            created_at=CREATED_AT,
            updated_at=orphaned.occurred_at,
            transitions=(orphaned,),
        )


def test_transition_rejects_unknown_target_status() -> None:
    with pytest.raises(ValueError, match="Unknown run status"):
        transition_run(new_run(), "unknown")
