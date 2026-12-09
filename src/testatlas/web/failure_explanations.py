"""Escaped evidence explanations; model output can reorder only fixed unconfirmed hypotheses."""

from html import escape


def render_failure_explanation(report, ranking, providers):
    selected = {item.test_id: item for item in ranking.rankings} if ranking else {}

    def citations(refs):
        return " ".join(
            f'<a href="#fact-{ref}">Evidence {index + 1}</a>' for index, ref in enumerate(refs)
        )

    def hypotheses(items, scope):
        if not items:
            return ""
        by_id = {item.hypothesis_id: item for item in items}
        ordered = list(selected[scope].hypothesis_ids) if scope in selected else []
        ordered.extend(item.hypothesis_id for item in items if item.hypothesis_id not in ordered)
        html = "<h4>Possible causes and next checks — unconfirmed</h4><ul>"
        for key in ordered:
            item = by_id[key]
            html += f"<li><strong>{escape(item.title)}</strong>: {escape(item.description)} "
            html += citations(item.evidence_ids) + "<ul>"
            html += "".join(f"<li>{escape(check)}</li>" for check in item.checks) + "</ul></li>"
        return html + "</ul>"

    html = '<section class="panel"><h2>Execution explanation</h2>'
    html += f"<p>{escape(report.summary)}</p>"
    if report.safety_hold:
        html += (
            '<p role="alert">Cleanup needs reconciliation. '
            "Resolve worker resources before retrying.</p>"
        )
    html += "<p>Causes remain unconfirmed. Artifact contents have not been analyzed.</p>"
    html += hypotheses(report.run_hypotheses, None)
    if ranking:
        html += (
            f"<p>AI prioritization: {escape(ranking.provider)} / {escape(ranking.model)}. "
            "Selected items reorder the same unconfirmed investigation options.</p>"
        )
    for case in report.cases:
        html += (
            f"<details><summary>{escape(case.title)} — {case.status}</summary>"
            f"<p>Category: {escape(case.category.replace('_', ' '))}. Expectation basis: "
            f"{case.expectation_basis}.</p>"
            f"<p>{escape(case.summary)}</p>{citations(case.evidence_ids)}"
        )
        html += hypotheses(case.hypotheses, case.test_id)
        if case.artifacts:
            html += (
                "<ul>"
                + "".join(
                    f'<li><a href="{escape(item.url, quote=True)}">{escape(item.path)}</a></li>'
                    for item in case.artifacts
                )
                + "</ul>"
            )
        html += "</details>"
    html += "<details><summary>Structured evidence facts</summary><dl>"
    for fact in report.facts:
        origin = "Plan" if fact.kind == "expectation" else "Execution"
        html += (
            f'<dt id="fact-{fact.fact_id}">{origin} {escape(fact.pointer)}</dt>'
            f"<dd>{escape(fact.text)}</dd>"
        )
    html += (
        "</dl></details><ul>"
        + "".join(f"<li>{escape(value)}</li>" for value in report.limitations)
        + "</ul>"
    )
    if report.status != "running" and (
        report.run_hypotheses or any(case.hypotheses for case in report.cases)
    ):
        html += (
            "<h3>Optional AI prioritization</h3><p>Select your provider and exact model ID. "
            "The key is used for this request only. Up to ten scopes can be prioritized.</p>"
            f'<form data-failure-ai="{report.run_id}" data-attempt-id="{report.attempt_id}" '
            f'data-report-digest="{report.digest}" autocomplete="off">'
            '<label>Provider <select name="provider">'
        )
        html += "".join(
            f'<option value="{escape(name)}">{escape(name)}</option>' for name in providers
        )
        html += (
            '</select></label> <label>Model ID <input name="model" '
            'required maxlength="200"></label> '
            '<label>API format <select name="api_format"><option '
            'value="default">Provider default</option>'
            '<option value="chat">OpenAI-compatible Chat</option>'
            '<option value="responses">OpenAI-compatible Responses</option></select></label> '
            '<label>API key <input name="api_key" type="password" '
            'autocomplete="off" required></label>'
            '<p><label><input name="share_evidence_with_ai" type="checkbox" required> '
            "Send structured facts and candidate hypotheses to my selected provider. "
            "Screenshots, traces, response bodies and input values are excluded.</label></p>"
            '<button type="submit">Prioritize investigation checks</button>'
            '<p role="status" aria-live="polite"></p></form>'
        )
    return html + "</section>"
