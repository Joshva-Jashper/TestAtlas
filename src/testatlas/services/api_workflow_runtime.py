"""Platform-owned workflow interpreter staged into the existing Playwright test bundle."""

API_WORKFLOW_SOURCE = """
import re


def workflow_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON properties")
        result[key] = value
    return result


def workflow_json(response):
    media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media != "application/json":
        raise AssertionError("Workflow response requires application/json")
    raw = response.body()
    if len(raw) > 65536:
        raise AssertionError("Workflow response exceeds JSON size limit")
    try:
        value = json.loads(raw, parse_float=Decimal, parse_constant=reject_constant,
                           object_pairs_hook=workflow_pairs)
    except (ValueError, UnicodeError, ArithmeticError, RecursionError):
        raise AssertionError("Workflow response is not supported JSON") from None
    if not isinstance(value, dict):
        raise AssertionError("Workflow response must be a JSON object")
    return value


def run_api_workflow(context, base, flow, observed):
    resource_id = None
    complete = False
    observed["api_cleanup_status"] = "unavailable"
    try:
        for index, step in enumerate(flow["steps"]):
            stage = "step:" + str(index + 1) + ":" + step["method"] + ":"
            observed["api_failed_step"] = stage + "request"
            observed["api_last_http_status"] = None
            path = step["path"].replace("{id}", resource_id or "")
            options = {"data": step["body"]} if step.get("body") is not None else {}
            response = context.fetch(base.rstrip("/") + path, method=step["method"],
                                     max_redirects=0, **options)
            if index == 0:
                observed["actual_http_status"] = response.status
            observed["api_last_http_status"] = response.status
            observed["api_failed_step"] = stage + "status"
            if response.status != step["expected_status"]:
                raise AssertionError("Workflow response status differs from the reviewed step")
            if step.get("capture_id_from") or step.get("json_equals"):
                observed["api_failed_step"] = stage + "json"
                body = workflow_json(response)
                if step.get("capture_id_from"):
                    observed["api_failed_step"] = stage + "capture"
                    identifier = body.get(step["capture_id_from"])
                    if type(identifier) not in {str, int} or not re.fullmatch(
                        r"[A-Za-z0-9_-]{1,80}", str(identifier)
                    ):
                        raise AssertionError("Created resource ID is unavailable or unsupported")
                    resource_id = str(identifier)
                observed["api_failed_step"] = stage + "json"
                for key, expected in step.get("json_equals", {}).items():
                    if (key not in body or type(body[key]) is not type(expected)
                            or body[key] != expected):
                        raise AssertionError("Workflow JSON differs from reviewed literal check")
            observed["api_steps_completed"] += 1
        observed["api_failed_step"] = None
        complete = True
    finally:
        if resource_id is not None:
            observed["api_cleanup_status"] = "failed"
            try:
                response = context.delete(
                    base.rstrip("/") + flow["cleanup"]["path"].replace("{id}", resource_id),
                    max_redirects=0,
                )
                observed["api_cleanup_http_status"] = response.status
                if response.status in flow["cleanup"]["expected_statuses"]:
                    observed["api_cleanup_status"] = "passed"
            except Exception:
                # Keep the primary failed step; never persist exception/request/response text.
                pass
        if complete and observed["api_cleanup_status"] != "passed":
            raise AssertionError("Workflow resource cleanup did not verify")
"""
