from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class TestStatus(StrEnum):
    NOT_RUN = "not_run"
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    BLOCKED = "blocked"
    INCONCLUSIVE = "inconclusive"


class DashboardTestCase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    test_id: str = Field(min_length=1, max_length=256)
    title: str = Field(min_length=1, max_length=500)
    status: TestStatus


class ModuleTestSummary(BaseModel):
    """Generated test cases and their latest known status for one module."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    module_id: str = Field(min_length=1, max_length=256)
    module_name: str = Field(min_length=1, max_length=500)
    tests: tuple[DashboardTestCase, ...] = ()

    @property
    def generated_count(self) -> int:
        return len(self.tests)

    @property
    def status_counts(self) -> dict[TestStatus, int]:
        counts = {status: 0 for status in TestStatus}
        for test in self.tests:
            counts[test.status] += 1
        return counts

    @property
    def executed_count(self) -> int:
        """Count tests with a runner outcome, excluding blocked and not-yet-run tests."""
        counts = self.status_counts
        return sum(
            counts[status]
            for status in (
                TestStatus.PASSED,
                TestStatus.FAILED,
                TestStatus.SKIPPED,
                TestStatus.INCONCLUSIVE,
            )
        )
