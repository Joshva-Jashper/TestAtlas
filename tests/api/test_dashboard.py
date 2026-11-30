from __future__ import annotations

from collections.abc import Sequence

from fastapi.testclient import TestClient

from testatlas.domain.dashboard import (
    DashboardTestCase,
    ModuleTestSummary,
)
from testatlas.domain.dashboard import (
    TestStatus as DashboardStatus,
)
from testatlas.main import create_app
from testatlas.web.dashboard import render_dashboard


class StaticDashboardSource:
    def __init__(self, modules: Sequence[ModuleTestSummary]) -> None:
        self._modules = modules

    async def get_module_summaries(self) -> Sequence[ModuleTestSummary]:
        return self._modules


def test_dashboard_empty_state_does_not_show_sample_counts() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/dashboard")

    assert response.status_code == 200
    assert "No module results yet" in response.text
    assert "No example or estimated counts are shown." in response.text
    assert "saucelabs" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in response.headers["content-security-policy"]


def test_graph_shows_exact_status_counts_and_test_list() -> None:
    modules = [
        ModuleTestSummary(
            module_id="checkout",
            module_name="Checkout flow",
            tests=(
                DashboardTestCase(test_id="t1", title="Add an item", status=DashboardStatus.PASSED),
                DashboardTestCase(
                    test_id="t2", title="Pay for item", status=DashboardStatus.PASSED
                ),
                DashboardTestCase(test_id="t3", title="Refund item", status=DashboardStatus.FAILED),
                DashboardTestCase(
                    test_id="t4", title="Use saved card", status=DashboardStatus.NOT_RUN
                ),
                DashboardTestCase(
                    test_id="t5", title="Save receipt", status=DashboardStatus.BLOCKED
                ),
                DashboardTestCase(
                    test_id="t6", title="Check receipt", status=DashboardStatus.SKIPPED
                ),
                DashboardTestCase(
                    test_id="t7",
                    title="Verify tax estimate",
                    status=DashboardStatus.INCONCLUSIVE,
                ),
            ),
        ),
        ModuleTestSummary(module_id="search", module_name="Search", tests=()),
        ModuleTestSummary(
            module_id="profile",
            module_name="Profile",
            tests=(
                DashboardTestCase(
                    test_id="profile-view", title="Open profile", status=DashboardStatus.NOT_RUN
                ),
            ),
        ),
    ]
    with TestClient(create_app(dashboard_module_source=StaticDashboardSource(modules))) as client:
        response = client.get("/dashboard")

    assert response.status_code == 200
    assert 'role="img" aria-label="Checkout flow: 7 generated; 5 executed;' in response.text
    assert "width:28.5714%" in response.text
    assert "width:14.2857%" in response.text
    assert "Checkout flow" in response.text
    assert "7</td>" in response.text
    assert "5</td>" in response.text
    assert "No tests generated" in response.text
    assert "Not yet run" in response.text
    assert "View tests (7)" in response.text
    assert "Add an item" in response.text
    assert "Verify tax estimate" in response.text
    assert "Blocked and not-run tests are shown separately" in response.text


def test_dashboard_escapes_module_and_test_text() -> None:
    html = render_dashboard(
        [
            ModuleTestSummary(
                module_id="unsafe",
                module_name='<img src=x onerror="alert(1)">',
                tests=(
                    DashboardTestCase(
                        test_id="xss",
                        title="<script>alert('test')</script>",
                        status=DashboardStatus.FAILED,
                    ),
                ),
            )
        ]
    )

    assert '<img src=x onerror="alert(1)">' not in html
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in html
    assert "<script>alert('test')</script>" not in html
    assert "&lt;script&gt;alert(&#x27;test&#x27;)&lt;/script&gt;" in html


def test_module_summary_counts_test_states_without_guessing() -> None:
    summary = ModuleTestSummary(
        module_id="settings",
        module_name="Settings",
        tests=(
            DashboardTestCase(test_id="passed", title="Pass", status=DashboardStatus.PASSED),
            DashboardTestCase(test_id="failed", title="Fail", status=DashboardStatus.FAILED),
            DashboardTestCase(test_id="blocked", title="Blocked", status=DashboardStatus.BLOCKED),
            DashboardTestCase(test_id="waiting", title="Waiting", status=DashboardStatus.NOT_RUN),
        ),
    )

    assert summary.generated_count == 4
    assert summary.executed_count == 2
    assert summary.status_counts[DashboardStatus.PASSED] == 1
    assert summary.status_counts[DashboardStatus.FAILED] == 1
    assert summary.status_counts[DashboardStatus.BLOCKED] == 1
    assert summary.status_counts[DashboardStatus.NOT_RUN] == 1
