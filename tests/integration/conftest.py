"""Choose the workspace browser explicitly; application-runner tests keep Chromium."""

import os

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--testatlas-dashboard-browser",
        choices=("chromium", "firefox", "webkit"),
        default="chromium",
        help="Browser engine for the trusted workspace checks only (default: chromium).",
    )


@pytest.fixture
def launch_dashboard_browser(request, record_testsuite_property):
    name = request.config.getoption("--testatlas-dashboard-browser")

    def launch(playwright):
        # No fallback or missing-binary skip: the requested engine must launch.
        browser = getattr(playwright, name).launch()
        record_testsuite_property("source_commit", os.environ.get("GITHUB_SHA", "local_unrecorded"))
        record_testsuite_property("dashboard_browser", name)
        record_testsuite_property("dashboard_browser_version", browser.version)
        return browser

    return launch
