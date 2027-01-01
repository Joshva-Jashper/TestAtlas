const executionStatuses = new Set(['running', 'succeeded', 'failed', 'blocked', 'cancelled', 'timed_out']);
export function validWorkerReview(plan, status, review) {
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  if (!status || !review || ['enabled','backend_configured','supports_credentials'].some(key => typeof status[key] !== 'boolean')) return false;
  if (review.latest_attempt_id === null ? review.latest_status !== null : !executionStatuses.has(review.latest_status)) return false;
  if (review.latest_attempt_id !== null && typeof review.latest_attempt_id !== 'string') return false;
  if (typeof review.plan_sha256 !== 'string') return false;
  if (review.run_id !== plan.run_id || review.commit_sha !== plan.inventory.commit_sha || review.repository_access !== (plan.repository_access || 'public') || !/^[0-9a-f]{64}$/.test(review.plan_sha256) ||
      !(review.latest_attempt_id === null || uuid.test(review.latest_attempt_id)) || !Array.isArray(review.named_secrets) || review.named_secrets.length > 10 || review.named_secrets.some(x => typeof x !== 'string' || !/^[a-z][a-z0-9_]{0,39}$/.test(x)) ||
      !Array.isArray(review.api_bearer_tests) || review.api_bearer_tests.length > 25 || review.api_bearer_tests.some(x => !/^[0-9a-f]{24}$/.test(x) || !plan.tests.some(t => t.test_id === x && t.kind === 'api')) ||
      new Set(review.named_secrets).size !== review.named_secrets.length || new Set(review.api_bearer_tests).size !== review.api_bearer_tests.length || review.test_count !== plan.tests.length || review.suite_kind !== plan.suite_kind) return false;
  const names = [...new Set(plan.tests.flatMap(t => (t.ui_flow?.steps?.length ? t.ui_flow.steps : t.ui_flow?.actions || []).map(step => step.secret_ref).filter(Boolean)))].sort();
  if (JSON.stringify([...review.named_secrets].sort()) !== JSON.stringify(names) || JSON.stringify([...review.api_bearer_tests].sort()) !== JSON.stringify(plan.tests.filter(t => t.requires_bearer).map(t => t.test_id).sort())) return false;

  return true;
}
// The caller supplies only the fixed, verified-owner same-origin worker transport.
export function createImmediateControls({target, request, openResult}) {
  let revision = 0;
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const element = (tag, text) => { const n = document.createElement(tag); n.textContent = text; return n; };
  function close() {
    revision++;
    for (const input of target.querySelectorAll('input')) { input.value = ''; input.checked = false; }
    target.replaceChildren(); target.hidden = true;
  }
  async function open(plan, enabled) {
    close(); if (!enabled) return;
    target.hidden = false;
    const stamp = revision, current = () => stamp === revision;
    const root = '/runs/' + plan.run_id;
    const heading = element('h4', 'Immediate execution');
    const feedback = element('p', 'Review the saved requirements before supplying credentials.');
    feedback.setAttribute('role', 'status'); feedback.id = 'immediate-status';
    const reload = element('button', 'Review worker requirements'); reload.type = 'button';
    const content = document.createElement('div');
    target.append(heading, element('p', 'Uses your assigned dedicated worker. Credentials are used for this request. A lost response does not prove execution stopped; refresh saved history before retrying.'), reload, feedback, content);
    function resultActions(attemptId, active) {
      const show = element('button', 'Open immediate result'); show.type = 'button';
      show.addEventListener('click', () => { if (active()) openResult(plan.run_id, attemptId); });
      const cancel = element('button', 'Cancel immediate execution'); cancel.type = 'button';
      cancel.addEventListener('click', async () => {
        cancel.disabled = true;
        try {
          const result = await (await request(root + '/executions/' + attemptId + '/cancel', {method:'POST', body:'{}'})).json();
          if (active()) feedback.textContent = result.run_id === plan.run_id && result.attempt_id === attemptId && executionStatuses.has(result.status) && typeof result.cleanup_confirmed === 'boolean' ? 'Recorded execution status: ' + result.status + '. Review the saved result.' : 'Cancellation response inconsistent. Review saved history.';
        } catch { if (active()) feedback.textContent = 'Cancellation unconfirmed. Review saved history and worker cleanup.'; }
      });
      content.append(show, cancel);
    }
    let reviewSequence = 0;
    reload.addEventListener('click', async () => {
      const sequence = ++reviewSequence, active = () => current() && sequence === reviewSequence;
      for (const input of content.querySelectorAll('input')) { input.value = ''; input.checked = false; }
      content.replaceChildren(); reload.disabled = true;
      try {
        const [status, review] = await Promise.all([(await request('/status')).json(), (await request(root + '/requirements')).json()]);
        if (!active()) return;
        if (!validWorkerReview(plan, status, review)) throw new Error();
        content.append(element('p', 'Commit: ' + review.commit_sha + ' · Checks: ' + review.test_count + ' · Latest attempt: ' + (review.latest_attempt_id || 'none')));
        if (!status.enabled || !status.backend_configured || review.latest_status === 'running' || !['smoke','contract','interaction'].includes(review.suite_kind) || review.test_count < 1 || review.test_count > 25 || plan.setup.status !== 'ready') {
          feedback.textContent = 'New execution is unavailable. Review saved history and worker configuration.';
          if (review.latest_attempt_id && review.latest_status === 'running') resultActions(review.latest_attempt_id, active);
          return;
        }
        if ((review.named_secrets.length || review.api_bearer_tests.length) && !status.supports_credentials) throw new Error();
        let submitting = false;
        const form = document.createElement('form'), fields = document.createElement('fieldset');
        fields.append(element('legend', 'Request-only execution inputs'));
        function input(label, type, id) {
          const wrapper = element('label', label), n = document.createElement('input');
          n.type = type; n.id = id; n.required = true; n.autocomplete = 'off';
          if (type === 'password') { n.maxLength = 4096; n.spellcheck = false; }
          wrapper.append(n); fields.append(wrapper); return n;
        }
        let github, sourceConsent;
        if (plan.repository_access === 'private') {
          github = input('GitHub token for pinned private checkout', 'password', 'immediate-github'); github.minLength = 20; github.maxLength = 512;
          sourceConsent = input('I authorize reading this pinned private source.', 'checkbox', 'immediate-source-consent');
        }
        const named = review.named_secrets.map((name, index) => [name, input('Test credential: ' + name, 'password', 'immediate-secret-' + index)]);
        const bearer = review.api_bearer_tests.map((id, index) => [id, input('API bearer for test ' + id, 'password', 'immediate-bearer-' + index)]);
        const credentialConsent = named.length || bearer.length ? input('I authorize sharing these test credentials with the isolated runner. Restricted evidence rules apply.', 'checkbox', 'immediate-credential-consent') : null;
        const consent = input('I reviewed this saved suite and authorize one immediate execution.', 'checkbox', 'immediate-consent');
        const submit = element('button', 'Start immediate execution'); submit.type = 'submit'; submit.disabled = true;
        fields.append(submit); form.append(fields); content.append(form);
        function clear() { for (const n of fields.querySelectorAll('input')) { if (n.type === 'checkbox') n.checked = false; else n.value = ''; } }
        fields.addEventListener('input', event => { if (event.target !== consent) consent.checked = false; submit.disabled = !consent.checked; });
        consent.addEventListener('change', () => { submit.disabled = !consent.checked; });
        form.addEventListener('submit', async event => {
          event.preventDefault(); if (!active() || submitting || submit.disabled || !form.reportValidity()) return;
          submitting = true;
          const payload = {plan_sha256: review.plan_sha256, latest_attempt_id: review.latest_attempt_id, allow_execution: consent.checked};
          if (github) payload.private_access = {github_token: github.value, allow_private_source: sourceConsent.checked};
          if (credentialConsent) payload.test_credentials = {allow_test_credentials: credentialConsent.checked, values: Object.fromEntries(named.map(([k,n]) => [k,n.value])), api_bearer: Object.fromEntries(bearer.map(([k,n]) => [k,n.value]))};
          clear(); fields.disabled = true; reload.disabled = true; feedback.textContent = 'Submitting the reviewed execution…';
          try {
            const attempt = await (await request(root + '/executions', {method: 'POST', body: JSON.stringify(payload)})).json();
            if (!active()) return;
            if (attempt.run_id !== plan.run_id || attempt.commit_sha !== review.commit_sha || typeof attempt.attempt_id !== 'string' || !uuid.test(attempt.attempt_id) || !executionStatuses.has(attempt.status)) throw new Error();
            content.replaceChildren(); feedback.textContent = 'Execution admitted. Refresh saved history for progress; admission is not a test pass.';
            resultActions(attempt.attempt_id, active);
          } catch { if (active()) { content.replaceChildren(); feedback.textContent = 'Admission unconfirmed or review stale. Refresh saved history before reviewing requirements again. No automatic retry was sent.'; } }
          finally { if (active()) reload.disabled = false; }
        });
        feedback.textContent = 'Review the suite, supply required inputs and explicitly authorize execution.';
      } catch { if (active()) { content.replaceChildren(); feedback.textContent = 'Worker requirements unavailable or inconsistent. Check your assigned worker and retry the review.'; } }
      finally { if (active()) reload.disabled = false; }
    });
  }
  return {open, close};
}
