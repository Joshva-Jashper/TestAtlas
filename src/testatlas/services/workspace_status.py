"""Read-only workspace observations. No schema repair, leases, network or worker calls."""

from testatlas.domain.workspace_status import EvidenceCapacity, WorkspaceStatus
from testatlas.services.evidence_storage import EvidenceStorage
from testatlas.services.execution_jobs import ExecutionJobStore
from testatlas.services.queue_health import QueueHealthStore
from testatlas.services.run_store import RunPlanStore


class ObservationStore(RunPlanStore):
    def __init__(self, store):
        super().__init__(store.connection_factory, store.owner_id)

    def _connect(self, **kwargs):
        return super()._connect(readonly=True)


def read_queue(store):
    return QueueHealthStore(ObservationStore(store), initialize=False).snapshot()


def read_capacity(store):
    return EvidenceStorage(ObservationStore(store)).snapshot()


def read_dashboard_details(store):
    store = ObservationStore(store)
    return store.list_reconciliations(), ExecutionJobStore(store, initialize=False).pending()


def workspace_status(health, capacity, *, preflight, execution, sharing):
    evidence = EvidenceCapacity.model_validate(capacity)
    reasons = []
    attention = evidence.available_bytes == 0 or evidence.over_limit
    if attention:
        reasons.append("storage_capacity")
    if health.dispatch_state == "cleanup_hold":
        attention = True
        reasons.append("cleanup_reconciliation")
    if health.clock_warning:
        attention = True
        reasons.append("clock_uncertain")
    if health.worker_slot == "reserved":
        reasons.append("worker_slot_reserved")
    if not execution:
        reasons.append("immediate_execution_unconfigured")
    if not health.consumers_reporting:
        reasons.append("no_recent_queue_consumer")
    if not sharing:
        reasons.append("evidence_links_optional")
    assessment = (
        "attention_required"
        if attention
        else "busy"
        if health.worker_slot == "reserved"
        else "configuration_observed"
        if execution or health.consumers_reporting
        else "no_execution_route_observed"
    )
    return WorkspaceStatus(
        observed_at=health.observed_at,
        execution_assessment=assessment,
        preflight_configured=preflight,
        immediate_execution_configured=execution,
        evidence_links_configured=sharing,
        queue=health,
        evidence=evidence,
        reasons=tuple(reasons),
    )
