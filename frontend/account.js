import { outcomeChart } from './workflow-graphs.js';
import { enhancePasswordInputs, clearPasswordInputs } from './password-inputs.js';
import { AuthClient } from '@supabase/auth-js';
import { renderPlanInspection } from './plan-inspection.js';
import { createImmediateControls } from './immediate-execution.js';

const $ = id => document.getElementById(id);
const status = message => { $('account-status').textContent = message; };
enhancePasswordInputs($('account-forms'));
const mode = document.body.dataset.accountMode;
$('register-form').hidden = mode !== 'register';
$('login-form').hidden = mode === 'register';
// Never adopt access/refresh tokens from a URL. A recovery hash is exchanged
// only after explicit confirmation, and can never open the workspace here.
const returned = Boolean(location.hash || location.search);
const recoveryParams = new URLSearchParams(location.hash.slice(1));
let recoveryHash = !location.search && [...recoveryParams.keys()].length === 2 &&
  recoveryParams.get('type') === 'recovery' &&
  /^[A-Za-z0-9_-]{20,256}$/.test(recoveryParams.get('token_hash') || '') ? recoveryParams.get('token_hash') : null;
const recoveryLink = recoveryHash !== null;
recoveryParams.delete('token_hash');
history.replaceState(null, '', location.pathname);
// Opening another email link in this tab can be a same-document navigation.
// Start afresh so no workspace/reset session survives into that recovery flow.
window.addEventListener('hashchange', () => {
  if (location.hash !== '#account-content') location.reload();
});
let config, client, subscription, generation = 0, cursor = null, accountOwner = null;
const immediateControls = createImmediateControls({target: $("immediate-controls"), request: (path, options) => api(path, options, false, true), openResult: (run, attempt) => showResult(run, attempt)});
let authBusy = false, oauth = null;
let recoveryVerified = false;
function recoveryScreen(id) {
  $('oauth-options').hidden = !['login-form', 'register-form'].includes(id) || !config?.oauth_providers?.length;
  for (const name of ['login-form', 'register-form', 'recovery-request-form', 'recovery-confirm', 'recovery-password-form']) {
    $(name).hidden = name !== id;
  }
}
if (recoveryLink) recoveryScreen('recovery-confirm');
const pending = new Set();
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

let workflowPlan = null;
function setWorkflowView(view) {
  $('personal-workspace').dataset.view = view;
  $('model-start').hidden = view !== 'model' || Boolean(workflowPlan);
  const screens = {
    library: ['Your repositories.', 'Start with a GitHub repository. We’ll map its source before you design or run checks.'],
    modules: ['Explore your code.', 'Browse the saved modules, search by file, and see where checks are still missing.'],
    model: ['Your model. Your key.', 'Analyze the source, choose your provider, and connect the model you want to use.'],
    design: ['Build your test plan.', 'Generate proposals, review their expectations, and save the checks you want to run.'],
    execution: ['Run. Review. Resolve.', 'Check your worker, run a reviewed plan, and investigate its recorded results.'],
    storage: ['Your evidence library.', 'Review account storage and keep the evidence that matters.'],
  };
  const [heading, description] = screens[view] || screens.library;
  $('workspace-heading').textContent = heading;
  $('workspace-intro').textContent = description;
  for (const button of document.querySelectorAll('[data-workflow]')) {
    if (button.dataset.workflow === view) button.setAttribute('aria-current', 'step');
    else button.removeAttribute('aria-current');
  }
}
function updateWorkflowNavigation() {
  for (const button of document.querySelectorAll('[data-workflow]')) {
    button.disabled = !['library', 'model', 'storage'].includes(button.dataset.workflow) && !workflowPlan;
  }
  $('workflow-context').textContent = workflowPlan ?
    workflowPlan.inventory.repository + ' · commit ' + workflowPlan.inventory.commit_sha.slice(0, 7) + ' · plan ' + workflowPlan.run_id.slice(0, 8) :
    'No repository selected.';
  $('metric-plans').textContent = String($('personal-plans').children.length);
  $('metric-modules').textContent = workflowPlan ? String(workflowPlan.inventory.modules.length) : '—';
  $('metric-checks').textContent = workflowPlan ? String(workflowPlan.tests.length) : '—';
  $('selection-status').textContent = workflowPlan ? 'Plan selected · choose your next step' : 'Connect your first repository';
  for (const card of document.querySelectorAll('#personal-plans>li')) {
    card.dataset.selected = String(card.dataset.runId === workflowPlan?.run_id);
  }
}
function chooseWorkflowPlan(plan) { workflowPlan = plan; updateWorkflowNavigation(); }
for (const button of document.querySelectorAll('[data-workflow]')) {
  button.addEventListener('click', () => {
    if (button.disabled) return;
    const view = button.dataset.workflow;
    if (view === 'library') {
      closeReview(); closeExecution(); closePlanInspection(false); setWorkflowView('library');
      $('workspace-heading').focus();
    } else if (view === 'storage') {
      closeReview(); closeExecution(); closePlanInspection(false); setWorkflowView('storage');
      $('personal-storage').open = true;
      $('personal-storage').querySelector('summary').focus();
    } else if (view === 'model' && !workflowPlan) {
      closeReview(); closeExecution(); closePlanInspection(false); setWorkflowView('model');
      $('model-start-heading').focus();
    } else if (workflowPlan) {
      if (view === 'modules') void openPlanInspection(workflowPlan.run_id);
      if (view === 'model') void openReview(workflowPlan, 'model');
      if (view === 'design') void openReview(workflowPlan);
      if (view === 'execution') void openExecution(workflowPlan);
    }
  });
}
$('model-connect-repository').addEventListener('click', () => {
  setWorkflowView('library'); $('plan-form').elements.repository_url.focus();
});
$('inspection-continue').addEventListener('click', () => {
  document.querySelector('[data-workflow=model]').click();
});

async function boundedFetch(input, options = {}) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  options.signal?.addEventListener('abort', abort, {once: true});
  if (options.signal?.aborted) abort();
  const timer = setTimeout(abort, 10000);
  try { return await fetch(input, {...options, signal: controller.signal, credentials: 'omit', redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer'}); }
  finally { clearTimeout(timer); options.signal?.removeEventListener('abort', abort); }
}
function clearPrivateAccess(id) {
  for (const field of $(id).querySelectorAll('input')) {
    if (field.type === 'checkbox') field.checked = false;
    else field.value = '';
  }
}
function privateIntakeMode() {
  const privateMode = $('plan-access').value === 'private';
  $('private-plan-access').hidden = !privateMode;
  $('private-plan-access').disabled = !privateMode;
  if (!privateMode) clearPrivateAccess('private-plan-access');
}
$('plan-access').addEventListener('change', privateIntakeMode);
privateIntakeMode();
function clearWorkspace() {
  recoveryVerified = false; accountOwner = null; workflowPlan = null;
  setWorkflowView('library'); updateWorkflowNavigation();
  generation++; document.body.classList.remove('workspace-open');
  for (const controller of pending) controller.abort();
  pending.clear(); cursor = null; closeReview(); closeExecution(); closePlanInspection(false);
  capacitySequence++;
  $('personal-storage').open = false;
  $('storage-observation').replaceChildren(); $('storage-status').textContent = '';
  $('refresh-storage').disabled = false;
  $('plan-form').reset(); privateIntakeMode(); clearPrivateAccess('private-plan-access');
  $('personal-plans').replaceChildren();
  updateWorkflowNavigation();
  $('personal-plans').removeAttribute('aria-busy'); $('plans-empty').hidden = true;
  $('personal-workspace').hidden = true;
  $('account-forms').hidden = false;
  $('more-plans').hidden = true;
  clearPasswordInputs(document);
}
async function endRecovery(message) {
  recoveryHash = null; recoveryVerified = false;
  const previous = client;
  clearWorkspace();
  subscription?.unsubscribe(); subscription = null; client = null;
  let revoked = false;
  try { revoked = !(await previous?.signOut({scope: 'local'}))?.error; }
  catch { /* The local client is still discarded below. */ }
  finally {
    if (previous) await previous.dispose();
    recoveryScreen('login-form');
    status(message + (revoked ? '' : ' Remote session revocation could not be confirmed.'));
  }
}
$('forgot-password').addEventListener('click', () => {
  if (!config?.password_recovery_enabled || authBusy) return;
  recoveryScreen('recovery-request-form'); status('Request a password reset email.');
  $('recovery-request-form').elements.email.focus();
});
$('recovery-request-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector('button:not([type=button])');
  if (!form.reportValidity() || button.disabled || !config?.password_recovery_enabled) return;
  button.disabled = true;
  try {
    if (!client) newClient();
    // The same response is shown for unknown accounts and Auth delivery errors.
    await client.resetPasswordForEmail(form.elements.email.value.trim(), {redirectTo: location.origin + '/account'});
  } catch { /* Do not disclose account existence or upstream details. */ }
  finally {
    form.reset(); button.disabled = false;
    status('If this account can receive reset emails, a link will arrive. Check your inbox or try again later.');
  }
});
$('verify-recovery').addEventListener('click', async () => {
  const button = $('verify-recovery');
  if (button.disabled || !recoveryHash || !config?.password_recovery_enabled) return;
  button.disabled = true;
  const token_hash = recoveryHash; recoveryHash = null;
  status('Checking password reset link…');
  try {
    const {data, error} = await client.verifyOtp({token_hash, type: 'recovery'});
    if (error || !data.session) throw new Error();
    recoveryVerified = true; recoveryScreen('recovery-password-form');
    status('Reset link verified. Choose a new password.');
    $('recovery-password-form').elements.password.focus();
  } catch {
    await endRecovery('Reset link unavailable or expired. Request a new reset email.');
  }
});
$('recovery-password-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector('button:not([type=button])');
  if (!form.reportValidity() || button.disabled || !recoveryVerified || !client) return;
  if (form.elements.password.value !== form.elements.confirmation.value) {
    status('Passwords must match.'); return;
  }
  const password = form.elements.password.value;
  form.reset(); button.disabled = true;
  try {
    const {error} = await client.updateUser({password});
    if (error) {
      if (error.status === 401 || error.status === 403) {
        await endRecovery('Reset session expired. Request a new reset email.'); return;
      }
      status('Password could not be changed. Try a different password or request a new reset email.'); return;
    }
    await endRecovery('Password changed. Sign in with your new password.');
  } catch { status('Password change could not be confirmed. Try signing in or request a new reset email.'); }
  finally { button.disabled = false; }
});
function newClient(flowType = 'implicit') {
  client = new AuthClient({url: config.url + '/auth/v1', headers: {apikey: config.publishable_key},
    persistSession: false, autoRefreshToken: true, detectSessionInUrl: false, flowType, fetch: boundedFetch});
  subscription = client.onAuthStateChange(event => {
    if (event === 'SIGNED_OUT') { clearWorkspace(); status('Session ended. Sign in again.'); }
  }).data.subscription;
}
async function discardClient() {
  const previous = client; client = null;
  subscription?.unsubscribe(); subscription = null;
  if (previous) await previous.dispose();
}
function authButtons(disabled) {
  for (const button of document.querySelectorAll('#account-forms button')) button.disabled = disabled;
  $('cancel-oauth').disabled = false;
}
async function stopOAuth(message, discard = true) {
  const flow = oauth;
  if (!flow) return;
  oauth = null; clearInterval(flow.monitor); flow.popup.close();
  if (discard) { clearWorkspace(); await discardClient(); }
  authBusy = false; authButtons(false); $('cancel-oauth').hidden = true;
  if (message) status(message);
}
async function startOAuth(provider) {
  if (authBusy || !config.oauth_providers.includes(provider)) return;
  // Open during the user's click, before awaiting anything, to support popup policies.
  const popup = window.open('about:blank', '_blank', 'popup,width=520,height=700');
  if (!popup) { status('Allow popups for this site, then try provider sign-in again.'); return; }
  clearPasswordInputs($('account-forms'));
  const state = Array.from(crypto.getRandomValues(new Uint8Array(32)), byte => byte.toString(16).padStart(2, '0')).join('');
  const flow = {popup, state, stamp: ++generation, started: Date.now()};
  oauth = flow; authBusy = true; authButtons(true); $('cancel-oauth').hidden = false;
  status('Complete provider sign-in in the separate window.');
  flow.monitor = setInterval(() => {
    if (oauth === flow && (popup.closed || Date.now() - flow.started >= 300000)) {
      void stopOAuth('Provider sign-in ended or timed out. Please try again.');
    }
  }, 500);
  try {
    await discardClient();
    if (oauth !== flow) return;
    newClient('pkce'); flow.client = client;
    const {data, error} = await client.signInWithOAuth({provider,
      options: {redirectTo: location.origin + '/account/oauth/callback?state=' + state, skipBrowserRedirect: true}});
    if (oauth !== flow) return;
    if (error || !data.flowId) throw new Error();
    const url = new URL(data.url);
    if (url.origin !== config.url || url.pathname !== '/auth/v1/authorize' ||
        url.searchParams.get('code_challenge_method') !== 's256') throw new Error();
    flow.flowId = data.flowId; popup.location.replace(url.href);
  } catch { if (oauth === flow) await stopOAuth('Provider sign-in unavailable. Please try again.'); }
}
$('cancel-oauth').addEventListener('click', () => { void stopOAuth('Provider sign-in cancelled.'); });
window.addEventListener('pagehide', () => { if (oauth) void stopOAuth('Provider sign-in ended.'); });
window.addEventListener('message', async event => {
  const flow = oauth, data = event.data;
  if (!flow || flow.exchanging || !flow.flowId || event.origin !== location.origin || event.source !== flow.popup ||
      !data || data.type !== 'testatlas-oauth' || data.state !== flow.state || Date.now() - flow.started >= 300000) return;
  const code = data.code;
  if (data.error === true) { await stopOAuth('Provider sign-in was not completed. Please try again.'); return; }
  if (Object.keys(data).length !== 3 || typeof code !== 'string' || !/^[A-Za-z0-9_-]{8,2048}$/.test(code)) return;
  flow.exchanging = true; clearInterval(flow.monitor); flow.popup.close();
  status('Verifying provider sign-in…');
  try {
    const result = await flow.client.exchangeCodeForSession(code, {flowId: flow.flowId});
    if (oauth !== flow || flow.stamp !== generation) return;
    if (result.error || !result.data.session) throw new Error();
    await openWorkspace(flow.stamp);
    if (oauth === flow) await stopOAuth(null, false);
  } catch { if (oauth === flow) await stopOAuth('Provider identity could not be verified. Please sign in again.'); }
});
async function api(path, options = {}, allowMissing = false, worker = false, timeout = 100000) {
  if (worker && !uuid.test(accountOwner || "")) throw new Error("Verified worker identity unavailable.");
  const base = worker ? "/workers/" + accountOwner + "/api/worker/v1" : "/api/v2";
  const current = client, stamp = generation;
  if (!current) throw new Error('Sign in again to continue.');
  const {data, error} = await current.getSession();
  if (current !== client || stamp !== generation) throw new Error('Session ended. Sign in again.');
  if (error || !data.session) {
    clearWorkspace(); await discardClient(); status('Session ended. Sign in again.');
    throw new Error('Sign in again to continue.');
  }
  const controller = new AbortController(); pending.add(controller);
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetch(base + path, {...options, signal: controller.signal,
      credentials: 'omit', redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer',
      headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + data.session.access_token}});
    if (response.status === 401) {
      clearWorkspace(); await discardClient(); status('Session ended. Sign in again.');
      throw new Error('Session ended. Sign in again.');
    }
    if (!response.ok && !(allowMissing && response.status === 404)) {
      const failure = new Error(response.status === 404 ? 'Saved plan unavailable.' : 'Workspace unavailable. Please try again.');
      failure.httpStatus = response.status; throw failure;
    }
    return response;
  } finally { clearTimeout(timer); pending.delete(controller); }
}
async function loadPlans(append = false) {
  const stamp = generation;
  $('personal-plans').setAttribute('aria-busy', 'true'); $('plans-empty').hidden = true;
  try {
    const query = append && cursor ? '?before=' + encodeURIComponent(cursor) : '';
    const data = await (await api('/runs' + query)).json();
    if (stamp !== generation) return;
    if (!Array.isArray(data.items) || data.items.some(plan => !uuid.test(plan.run_id))) throw new Error('Saved plans unavailable.');
    if (!append) $('personal-plans').replaceChildren();
    for (const plan of data.items) {
      if (!workflowPlan || workflowPlan.run_id === plan.run_id) workflowPlan = plan;
      const li = document.createElement('li');
      const label = document.createElement('span'); label.className = 'repository-name';
      label.textContent = plan.inventory.repository;
      const badge = textElement('span', plan.suite_kind + ' · ' + (plan.repository_access === 'private' ? '[private]' : 'public'));
      badge.className = 'repository-badge';
      const identity = textElement('p', 'PLAN / ' + plan.run_id); identity.className = 'repository-meta';
      const download = document.createElement('button');
      download.type = 'button'; download.textContent = 'Download bundle';
      download.addEventListener('click', async () => {
        download.disabled = true;
        try {
          const response = await api('/runs/' + plan.run_id + '/bundle');
          const content = await response.blob();
          if (stamp !== generation) return;
          if (content.size > 8 * 1024 * 1024) throw new Error('Bundle exceeds the download limit.');
          const url = URL.createObjectURL(content), link = document.createElement('a');
          link.href = url; link.download = 'testatlas-' + plan.run_id + '.zip'; link.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (error) { if (stamp === generation) status(error.message); }
        finally { download.disabled = false; }
      });
      const review = document.createElement('button');
      review.type = 'button'; review.textContent = 'Review source';
      review.addEventListener('click', () => { chooseWorkflowPlan(plan); void openReview(plan); });
      const execute = document.createElement('button'); execute.type = 'button'; execute.textContent = 'Execution';
      execute.addEventListener('click', () => { chooseWorkflowPlan(plan); void openExecution(plan); });
      const inspect = textElement('button', 'Inspect plan'); inspect.type = 'button';
      inspect.addEventListener('click', () => { chooseWorkflowPlan(plan); void openPlanInspection(plan.run_id, inspect); });
      const actions = document.createElement('div'); actions.className = 'row-actions';
      li.dataset.runId = plan.run_id;
      const facts = textElement('p', plan.inventory.modules.length + (plan.inventory.modules.length === 1 ? ' module · ' : ' modules · ') + plan.tests.length + (plan.tests.length === 1 ? ' saved check' : ' saved checks'));
      facts.className = 'repository-facts';
      actions.append(inspect, review, execute, download); li.append(badge, label, facts, identity, actions); $('personal-plans').append(li);
    }
    updateWorkflowNavigation();
    cursor = uuid.test(data.next_before || '') ? data.next_before : null;
    $('more-plans').hidden = !cursor;
    $('plans-empty').hidden = $('personal-plans').children.length > 0;
    status($('personal-plans').children.length ? 'Your saved plans are ready.' : 'No saved plans yet.');
  } finally { if (stamp === generation) $('personal-plans').removeAttribute('aria-busy'); }
}
let inspectionSequence = 0, inspectionRun = null, inspectionOpener = null;
function closePlanInspection(restoreFocus = true) {
  inspectionSequence++; inspectionRun = null;
  $('plan-inspection').hidden = true; $('inspection-content').replaceChildren();
  $('inspection-status').textContent = ''; $('reload-inspection').disabled = false;
  if (restoreFocus && inspectionOpener?.isConnected && !$('personal-workspace').hidden) inspectionOpener.focus();
  inspectionOpener = null;
}
async function openPlanInspection(run, opener = null, refresh = false) {
  closeReview(); closeExecution(); setWorkflowView('modules');
  const stamp = generation, sequence = ++inspectionSequence;
  const current = () => stamp === generation && sequence === inspectionSequence;
  inspectionRun = run; if (opener) inspectionOpener = opener;
  $('plan-inspection').hidden = false;
  $('inspection-content').replaceChildren(); $('inspection-status').textContent = 'Loading saved plan…';
  $('reload-inspection').disabled = true; $('inspection-heading').focus();
  try {
    // The authenticated library already supplies complete immutable plan snapshots.
    // Reuse this session's selected snapshot; only Reload plan needs another read.
    const cached = !refresh && workflowPlan?.run_id === run ? workflowPlan : null;
    const plan = cached || await (await api('/runs/' + run, {}, false, false, 12000)).json();
    if (!current()) return;
    if (plan.run_id !== run) throw new Error();
    renderPlanInspection(plan, $('inspection-content'));
    $('inspection-status').textContent = cached ?
      'Saved plan loaded from this session. Reload plan to check the latest saved copy. No tests were run.' :
      'Saved plan loaded. No source was fetched and no tests were run.';
  } catch {
    if (current()) {
      $('inspection-content').replaceChildren();
      $('inspection-status').textContent = 'Plan inspection unavailable. Reload the saved plan to try again.';
    }
  } finally { if (current()) $('reload-inspection').disabled = false; }
}
$('close-inspection').addEventListener('click', () => { setWorkflowView('library'); closePlanInspection(); });
$('reload-inspection').addEventListener('click', () => { if (inspectionRun && !$('reload-inspection').disabled) void openPlanInspection(inspectionRun, null, true); });
let sourceProviders = [];
let reviewPlan = null, reviewRun = null, revision = null, reviewSequence = 0, sourceBusy = false;
const sourceStatus = message => { $('source-status').textContent = message; };
function currentReview(stamp, sequence) { return stamp === generation && sequence === reviewSequence; }
function closeReview() {
  reviewSequence++; reviewPlan = null; reviewRun = null; revision = null; sourceBusy = false;
  $('source-review').hidden = true;
  $('ai-proposal-form').reset(); $('ai-proposal-form').hidden = true;
  $('ai-fields').disabled = true; sourceProviders = []; $('ai-provider').replaceChildren();
  clearPrivateAccess('private-review-access');
  $('private-review-access').hidden = true; $('private-review-access').disabled = true;
  $('source-reviewed').checked = false; $('compile-source').disabled = true;
  for (const id of ['source-files', 'source-evidence', 'source-proposals', 'source-warnings']) $(id).replaceChildren();
  $('source-summary').textContent = ''; sourceStatus('');
}
function compilationControls() {
  $('ai-setup-note').textContent = !config.plan_creation_enabled ?
    'Test generation is disabled by the workspace operator. Saved reviews remain available.' :
    !sourceProviders.length ? 'Model providers are unavailable. Reload the saved review to try again.' :
    revision ? 'Choose your provider and exact model ID, enter its API key, then authorize sharing the saved analysis. Review generated proposals below.' : 'Analyze pinned source first to enable the model and API-key inputs. This step does not call an AI model.';
  const count = document.querySelectorAll('#source-proposals input:checked').length;
  $('compile-source').disabled = sourceBusy || !revision || !config.plan_creation_enabled ||
    !count || count > 25 || !$('source-reviewed').checked;
  $('ai-fields').disabled = sourceBusy || !revision || !config.plan_creation_enabled || !sourceProviders.length;
}
function textElement(tag, text) {
  const node = document.createElement(tag); node.textContent = text; return node;
}
function renderReview(data) {
  const {analysis, proposals, preview} = data;
  if (analysis.run_id !== reviewRun || proposals.run_id !== reviewRun ||
      preview.analysis_id !== analysis.analysis_id || proposals.analysis_id !== analysis.analysis_id ||
      !uuid.test(analysis.analysis_id) || !/^[0-9a-f]{64}$/.test(preview.proposal_digest)) throw new Error();
  revision = {analysis_id: analysis.analysis_id, proposal_digest: preview.proposal_digest};
  $('source-reviewed').checked = false;
  for (const id of ['source-files', 'source-evidence', 'source-proposals', 'source-warnings']) $(id).replaceChildren();
  $('source-summary').textContent = analysis.repository + ' · commit ' + analysis.commit_sha +
    ' · omitted files: ' + analysis.omitted_file_count +
    ' · proposals: ' + proposals.provider + ' / ' + proposals.model;
  for (const path of analysis.selected_files) $('source-files').append(textElement('li', path));
  for (const warning of analysis.warnings) $('source-warnings').append(textElement('li', warning));
  const citations = new Map();
  for (const evidence of analysis.evidence) {
    const detail = document.createElement('details');
    detail.append(textElement('summary', evidence.source_path + ' · ' + evidence.locator +
      (evidence.redacted ? ' (redacted)' : '')), textElement('pre', evidence.excerpt));
    $('source-evidence').append(detail);
    citations.set(evidence.evidence_id, detail);
  }
  const candidates = new Map(proposals.proposals.map(item => [item.case_id, item]));
  for (const item of preview.cases) {
    const proposal = candidates.get(item.case_id);
    if (!proposal) throw new Error();
    const row = document.createElement('div'); row.className = 'source-case';
    const label = document.createElement('label'), checkbox = document.createElement('input');
    checkbox.type = 'checkbox'; checkbox.value = item.case_id; checkbox.disabled = !item.supported;
    checkbox.addEventListener('change', () => { $('source-reviewed').checked = false; compilationControls(); });
    label.append(checkbox, document.createTextNode(' ' + proposal.goal));
    row.append(label, textElement('p', proposal.expected_behavior),
      textElement('p', 'Expectation basis: ' + proposal.expectation_basis +
        ' · Evidence: ' + proposal.evidence_ids.join(', ')));
    for (const ref of proposal.evidence_ids) {
      const detail = citations.get(ref);
      if (!detail) throw new Error();
      const citation = document.createElement('button');
      citation.type = 'button'; citation.textContent = 'View cited source ' + ref;
      citation.addEventListener('click', () => {
        detail.open = true; detail.querySelector('summary').focus(); detail.scrollIntoView({block: 'nearest'});
      });
      row.append(citation);
    }
    if (!item.supported) row.append(textElement('p', item.reason || 'Requires manual test design.'));
    $('source-proposals').append(row);
  }
  compilationControls();
  sourceStatus(preview.cases.some(item => item.supported) ?
    'Select up to 25 supported checks, then confirm your review.' : 'No supported checks. These observations need manual test design.');
}
async function openReview(plan, view = 'design', refresh = false) {
  if (!refresh && reviewRun === plan.run_id && !$('source-review').hidden) {
    setWorkflowView(view);
    $('source-heading').textContent = view === 'model' ? 'Connect your AI model' : 'Generate tests from source';
    (view === 'model' ? $('model-settings-heading') : $('review-proposals-heading')).focus();
    return;
  }
  closePlanInspection(false); setWorkflowView(view); closeExecution();
  closeReview(); reviewPlan = plan; reviewRun = plan.run_id; $('source-review').hidden = false;
  $('ai-proposal-form').hidden = false;
  $('source-heading').textContent = view === 'model' ? 'Connect your AI model' : 'Generate tests from source';
  compilationControls();
  (view === 'model' ? $('model-settings-heading') : $('source-heading')).focus();
  const stamp = generation, sequence = reviewSequence;
  const isPrivate = plan.repository_access === 'private';
  $('private-review-access').hidden = !isPrivate;
  $('private-review-access').disabled = !isPrivate || !config.plan_creation_enabled;
  $('analyze-source').disabled = true;
  sourceStatus('Loading saved review…');
  try {
    const response = await api('/runs/' + reviewRun + '/source-review', {}, true);
    const data = response.status === 404 ? null : await response.json();
    if (!currentReview(stamp, sequence)) return;
    if (data) renderReview(data); else sourceStatus('No saved review. Analyze the pinned source to begin.');
    if (config.plan_creation_enabled) {
      const available = await (await api('/source-providers')).json();
      if (!currentReview(stamp, sequence)) return;
      sourceProviders = available.providers.filter(item => /^[a-z][a-z0-9_-]{0,39}$/.test(item.id) &&
        ['openai', 'anthropic', 'google'].includes(item.protocol));
      for (const item of sourceProviders) {
        const option = document.createElement('option'); option.value = item.id;
        option.textContent = item.id; $('ai-provider').append(option);
      }
      providerFormat(); compilationControls();
    }
  } catch { if (currentReview(stamp, sequence)) sourceStatus('Source review unavailable. Reload or analyze again.'); }
  finally { if (currentReview(stamp, sequence)) $('analyze-source').disabled = sourceBusy || !config.plan_creation_enabled; }
}
$('close-source-review').addEventListener('click', () => { closeReview(); setWorkflowView('library'); });
$('reload-source').addEventListener('click', () => { if (reviewPlan && !sourceBusy) openReview(reviewPlan, $('personal-workspace').dataset.view, true); });
$('source-reviewed').addEventListener('change', compilationControls);
$('analyze-source').addEventListener('click', async () => {
  if (!reviewRun || sourceBusy || !config.plan_creation_enabled) return;
  const isPrivate = reviewPlan?.repository_access === 'private';
  if (isPrivate && (!$('review-github-token').reportValidity() || !$('review-private-consent').reportValidity())) return;
  const payload = isPrivate ? {github_token: $('review-github-token').value,
    allow_private_source: $('review-private-consent').checked} : {};
  clearPrivateAccess('private-review-access');
  $('ai-key').value = ''; $('ai-consent').checked = false;
  const stamp = generation, sequence = ++reviewSequence;
  revision = null; sourceBusy = true; compilationControls(); $('analyze-source').disabled = true;
  $('source-reviewed').checked = false;
  for (const id of ['source-files', 'source-evidence', 'source-proposals', 'source-warnings']) $(id).replaceChildren();
  $('source-summary').textContent = ''; sourceStatus('Reading pinned source…');
  try {
    const data = await (await api('/runs/' + reviewRun + (isPrivate ? '/private-source-review' : '/source-review'), {method: 'POST', body: JSON.stringify(payload)})).json();
    if (currentReview(stamp, sequence)) { renderReview(data); $('model-settings-heading').focus(); }
  } catch { if (currentReview(stamp, sequence)) sourceStatus(isPrivate ? 'Private source refresh unavailable. Reload the saved review or re-enter access.' : 'Source analysis unavailable. Please try again.'); }
  finally {
    if (currentReview(stamp, sequence)) {
      sourceBusy = false; $('analyze-source').disabled = !config.plan_creation_enabled; compilationControls();
    }
  }
});
function providerFormat() {
  const native = sourceProviders.find(item => item.id === $('ai-provider').value)?.protocol !== 'openai';
  $('ai-format').disabled = native;
  if (native) $('ai-format').value = 'default';
}
$('ai-provider').addEventListener('change', () => {
  providerFormat(); $('ai-key').value = ''; $('ai-consent').checked = false;
});
for (const id of ['ai-model', 'ai-format']) $(id).addEventListener('input', () => { $('ai-consent').checked = false; });
$('ai-proposal-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  if (sourceBusy || !reviewRun || !revision || !config.plan_creation_enabled || !form.reportValidity()) return;
  const payload = {...revision, provider: $('ai-provider').value, model: $('ai-model').value,
    api_format: $('ai-format').value, api_key: $('ai-key').value,
    share_source_with_ai: $('ai-consent').checked};
  $('ai-key').value = ''; $('ai-consent').checked = false;
  const stamp = generation, sequence = ++reviewSequence, run = reviewRun;
  sourceBusy = true; revision = null; $('source-reviewed').checked = false;
  for (const field of document.querySelectorAll('#source-proposals input:checked')) field.checked = false;
  $('analyze-source').disabled = true; compilationControls();
  sourceStatus('Drafting proposals with your selected model…');
  try {
    const response = await api('/runs/' + run + '/source-proposals', {method: 'POST', body: JSON.stringify(payload)});
    if (!currentReview(stamp, sequence)) return;
    const data = await response.json();
    if (currentReview(stamp, sequence)) { renderReview(data); $('review-proposals-heading').focus(); }
  } catch {
    if (currentReview(stamp, sequence)) sourceStatus('AI proposals unavailable. Reload the saved review before trying again.');
  } finally {
    payload.api_key = '';
    if (currentReview(stamp, sequence)) {
      sourceBusy = false; $('analyze-source').disabled = !config.plan_creation_enabled; compilationControls();
    }
  }
});
$('compile-form').addEventListener('submit', async event => {
  event.preventDefault(); compilationControls();
  if ($('compile-source').disabled || !reviewRun || !revision) return;
  const stamp = generation, sequence = reviewSequence;
  const payload = {...revision, reviewed: true,
    case_ids: Array.from(document.querySelectorAll('#source-proposals input:checked'), field => field.value)};
  sourceBusy = true; compilationControls(); $('analyze-source').disabled = true;
  sourceStatus('Saving reviewed plan…');
  try {
    const compiled = await (await api('/runs/' + reviewRun + '/compile', {method: 'POST', body: JSON.stringify(payload)})).json();
    if (currentReview(stamp, sequence)) {
      if (!uuid.test(compiled.run_id) || compiled.inventory?.repository !== reviewPlan.inventory.repository || compiled.inventory?.commit_sha !== reviewPlan.inventory.commit_sha) throw new Error();
      chooseWorkflowPlan(compiled); closeReview(); setWorkflowView('library'); await loadPlans();
      if (stamp === generation) status('Reviewed plan saved. No tests were run.');
    }
  } catch {
    if (currentReview(stamp, sequence)) {
      revision = null; sourceStatus('Could not save this revision. Reload the review before trying again.');
    }
  } finally {
    if (currentReview(stamp, sequence)) {
      sourceBusy = false; $('analyze-source').disabled = !config.plan_creation_enabled; compilationControls();
    }
  }
});
async function openWorkspace(stamp) {
  // Only the API's online-verified identity may unlock the personal workspace.
  const identity = await (await api('/me')).json();
  if (stamp !== generation) return;
  if (!uuid.test(identity.user_id)) throw new Error('Identity verification unavailable.');
  accountOwner = identity.user_id;
  setWorkflowView('library');
  $('account-forms').hidden = true; $('personal-workspace').hidden = false;
  document.body.classList.add('workspace-open');
  $('plan-form').hidden = !config.plan_creation_enabled;
  $('plan-creation-status').hidden = config.plan_creation_enabled;
  await loadPlans();
}
let capacitySequence = 0;
async function loadCapacity() {
  const stamp = generation, sequence = ++capacitySequence;
  const current = () => stamp === generation && sequence === capacitySequence && $('personal-storage').open;
  $('refresh-storage').disabled = true; $('storage-observation').replaceChildren();
  $('storage-status').textContent = 'Reading account evidence capacity…';
  try {
    const data = await (await api('/evidence-storage')).json();
    if (!current()) return;
    if (typeof data.observed_at !== 'string' || !Number.isFinite(Date.parse(data.observed_at))) throw new Error();
    const target = $('storage-observation'), capacity = data.capacity;
    if (capacity === null) {
      $('storage-status').textContent = 'No evidence policy has been initialized for this account. Ask the operator to configure the assigned worker.';
      return;
    }
    for (const name of ['limit_bytes', 'used_bytes', 'available_bytes', 'artifact_count', 'revision']) {
      if (!Number.isSafeInteger(capacity?.[name]) || capacity[name] < 0) throw new Error();
    }
    if (!capacity.limit_bytes || capacity.available_bytes !== Math.max(0, capacity.limit_bytes - capacity.used_bytes) ||
        capacity.over_limit !== (capacity.used_bytes > capacity.limit_bytes)) throw new Error();
    const values = document.createElement('dl'); values.className = 'storage-values';
    for (const [name, value] of [['Used', capacity.used_bytes], ['Limit', capacity.limit_bytes], ['Available', capacity.available_bytes]]) {
      const item = document.createElement('div');
      item.append(textElement('dt', name), textElement('dd', value.toLocaleString() + ' bytes')); values.append(item);
    }
    const meter = document.createElement('meter');
    meter.min = 0; meter.max = capacity.limit_bytes; meter.value = Math.min(capacity.used_bytes, capacity.limit_bytes);
    meter.setAttribute('aria-label', 'Stored evidence usage');
    target.append(values, meter, textElement('p', 'Artifacts stored: ' + capacity.artifact_count.toLocaleString() + ' · Policy revision ' + capacity.revision));
    const observed = document.createElement('time'); observed.dateTime = data.observed_at;
    observed.textContent = 'Observed ' + new Date(data.observed_at).toLocaleString(); target.append(observed);
    $('storage-status').textContent = capacity.over_limit ?
      'Usage exceeds the configured limit. Existing evidence is retained; new result bundles may be blocked.' :
      capacity.available_bytes === 0 ? 'No evidence capacity is available. New result bundles may be blocked.' :
      'Evidence capacity observed. New writes recheck the available space.';
  } catch {
    if (current()) {
      $('storage-observation').replaceChildren();
      $('storage-status').textContent = 'Evidence capacity unavailable. Refresh to try again.';
    }
  } finally { if (current()) $('refresh-storage').disabled = false; }
}
$('personal-storage').addEventListener('toggle', () => {
  if ($('personal-storage').open) void loadCapacity();
  else {
    capacitySequence++; $('storage-observation').replaceChildren();
    $('storage-status').textContent = ''; $('refresh-storage').disabled = false;
  }
});
$('refresh-storage').addEventListener('click', () => { if (!$('refresh-storage').disabled) void loadCapacity(); });
for (const id of ['login-form', 'register-form']) {
  $(id).addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget, button = form.querySelector('button:not([type=button])');
    if (!form.reportValidity() || button.disabled || authBusy) return;
    const email = form.elements.email.value.trim(), password = form.elements.password.value;
    if (id === 'register-form' && password !== form.elements.confirmation.value) {
      status('Passwords must match.'); return;
    }
    const stamp = ++generation; authBusy = true; authButtons(true); status('Contacting sign-in service…');
    try {
      if (!client) newClient();
      const result = id === 'register-form' ? await client.signUp({email, password,
        options: {emailRedirectTo: location.origin + '/account'}}) : await client.signInWithPassword({email, password});
      if (stamp !== generation) return;
      if (result.error) throw new Error(result.error.status === 429 ? 'Too many attempts. Please wait before trying again.' : 'Unable to sign in or register. Check your details and email confirmation.');
      if (!result.data.session) { status('Check your email to confirm your account, then sign in.'); return; }
      await openWorkspace(stamp);
    } catch (error) { if (stamp === generation) status(error.message); }
    finally {
      clearPasswordInputs(form);
      authBusy = false; authButtons(false);
    }
  });
}
$('sign-out').addEventListener('click', async () => {
  const previous = client;
  clearWorkspace(); status('Signing out…');
  // Discard the client even when remote revocation is unavailable.
  subscription?.unsubscribe(); subscription = null; client = null;
  for (const button of document.querySelectorAll('#account-forms button')) button.disabled = true;
  try {
    const result = previous ? await previous.signOut({scope: 'local'}) : {error: null};
    status(result.error ? 'Signed out of this tab. Remote session revocation could not be confirmed.' : 'Signed out.');
  } catch { status('Signed out of this tab. Remote session revocation could not be confirmed.'); }
  finally {
    if (previous) await previous.dispose();
    for (const button of document.querySelectorAll('#account-forms button')) button.disabled = false;
  }
});
for (const [id, append] of [['reload-plans', false], ['more-plans', true]]) {
  $(id).addEventListener('click', async () => {
    const stamp = generation; $(id).disabled = true;
    try { await loadPlans(append); }
    catch (error) { if (stamp === generation) status(error.message); }
    finally { $(id).disabled = false; }
  });
}

let executionLoadSequence = 0, executionResultSequence = 0;
let executionJobsCursor = null, executionJobsBusy = false;
let executionHistorySequence = 0, executionHistoryCursor = null, executionHistoryBusy = false;
let comparisonSequence = 0, comparisonBusy = false;
let executionPlan = null, executionSequence = 0, executionBusy = false, executionEnabled = false;
function currentExecution(stamp, sequence) { return stamp === generation && sequence === executionSequence; }
function executionStatus(message) { $('execution-status').textContent = message; }
function clearFailureAI() {
  if ($('failure-ai-key')) $('failure-ai-key').value = '';
  if ($('failure-ai-consent')) $('failure-ai-consent').checked = false;
}
function clearEvidenceReview() {
  if ($('retention-confirm')) $('retention-confirm').checked = false;
}
function closeExecution() {
  immediateControls.close();
  clearEvidenceReview();
  clearFailureAI();
  resetComparison(true);
  executionHistorySequence++; executionHistoryCursor = null; executionHistoryBusy = false;
  $('execution-history').replaceChildren(); $('execution-history-status').textContent = '';
  $('older-executions').hidden = true; $('refresh-history').disabled = false;
  executionSequence++; executionLoadSequence++; executionResultSequence++; executionPlan = null; executionBusy = false; executionEnabled = false;
  executionJobsCursor = null; executionJobsBusy = false;
  $('older-jobs').hidden = true; $('older-jobs').disabled = false;
  $('execution-workspace').hidden = true; $('execution-jobs').replaceChildren();
  $('execution-result').replaceChildren(); $('worker-contact').textContent = ''; executionStatus('');
  $('queue-tests').disabled = true;
}
function queueControls() {
  $('queue-tests').disabled = executionBusy || !executionEnabled || !executionPlan ||
    executionPlan.repository_access === 'private' || !executionPlan.tests.length || executionPlan.tests.length > 25;
}
async function loadJobs(append = false) {
  if (!executionPlan || (append && (executionJobsBusy || !executionJobsCursor))) return;
  const stamp = generation, sequence = executionSequence, loadSequence = ++executionLoadSequence, run = executionPlan.run_id;
  const current = () => currentExecution(stamp, sequence) && loadSequence === executionLoadSequence;
  const cursor = append ? executionJobsCursor : null;
  executionJobsBusy = true; $('older-jobs').disabled = true;
  if (!append) { executionJobsCursor = null; $('older-jobs').hidden = true; $('execution-jobs').replaceChildren(); }
  try {
    const [response, statusResponse] = await Promise.all([api('/runs/' + run + '/jobs' + (cursor ? '?before=' + encodeURIComponent(cursor) : '')), api('/execution-status')]);
    const data = await response.json(), observation = await statusResponse.json();
    if (!current()) return;
    if (!Array.isArray(data.items) || data.items.length > 20 ||
        data.items.some(item => !uuid.test(item.job_id) || item.run_id !== run) ||
        new Set(data.items.map(item => item.job_id)).size !== data.items.length ||
        (data.next_before !== null && (!uuid.test(data.next_before) || data.next_before !== data.items.at(-1)?.job_id || data.next_before === cursor))) throw new Error();
    const seen = new Set(append ? Array.from($('execution-jobs').children, row => row.dataset.job) : []);
    if (data.items.some(item => seen.has(item.job_id))) throw new Error();
    executionEnabled = observation.enabled === true;
    $('worker-contact').textContent = observation.queue.explanation;
    const rows = [];
    for (const job of data.items) {
      const row = textElement('li', job.created_at + ' · ' + job.status + (job.cancel_requested ? ' · cancellation requested' : '') +
        (job.reason_code ? ' · ' + job.reason_code : ''));
      row.dataset.job = job.job_id; row.tabIndex = -1;
      if (['queued', 'running'].includes(job.status)) {
        const cancel = textElement('button', 'Cancel job'); cancel.type = 'button';
        cancel.disabled = job.cancel_requested;
        cancel.addEventListener('click', () => changeJob('/jobs/' + job.job_id + '/cancel'));
        row.append(cancel);
      }
      if (uuid.test(job.attempt_id || '')) {
        const show = textElement('button', 'View result'); show.type = 'button';
        show.addEventListener('click', () => showResult(run, job.attempt_id)); row.append(show);
      }
      rows.push(row);
    }
    $('execution-jobs').append(...rows); executionJobsCursor = data.next_before;
    $('older-jobs').hidden = !executionJobsCursor;
    if (append) rows[0]?.focus();
    queueControls();
    executionStatus(executionPlan.repository_access === 'private' ?
      'Private execution requires immediate credentials and cannot use this queue.' :
      !executionEnabled ? 'New execution requests are disabled. Saved results and cancellation remain available.' :
      !executionPlan.tests.length ? 'This plan has no executable tests. Review source and compile checks first.' :
      executionPlan.tests.length > 25 ? 'This queue supports up to 25 tests per plan.' :
      $('execution-jobs').children.length ? 'Jobs loaded. Refresh to check for worker updates.' : 'No jobs yet. Queue tests to save a request.');
  } catch {
    if (current()) executionStatus('Jobs unavailable. Refresh or retry loading older jobs.');
  } finally {
    if (current()) { executionJobsBusy = false; $('older-jobs').disabled = false; }
  }
}
$('older-jobs').addEventListener('click', () => { void loadJobs(true); });
async function openExecution(plan) {
  closePlanInspection(false); setWorkflowView('execution');
  closeReview(); closeExecution(); executionPlan = plan; $('execution-workspace').hidden = false;
  $('execution-compare-form').hidden = plan.suite_kind === 'discovery';
  $('execution-heading').focus(); executionStatus('Loading jobs…');
  immediateControls.open(plan, config.immediate_controls_enabled === true);
  const stamp = generation, sequence = executionSequence;
  await Promise.all([loadHistory(), (async () => {
    try { await loadJobs(); } catch { if (currentExecution(stamp, sequence)) executionStatus('Jobs unavailable. Refresh to try again.'); }
  })()]);
}
async function loadHistory(append = false) {
  if (!executionPlan || executionHistoryBusy) return;
  if (!append) resetComparison(true);
  const stamp = generation, sequence = executionSequence, historySequence = ++executionHistorySequence;
  const run = executionPlan.run_id, cursor = append ? executionHistoryCursor : null;
  const current = () => currentExecution(stamp, sequence) && historySequence === executionHistorySequence;
  executionHistoryBusy = true; $('refresh-history').disabled = true; $('older-executions').disabled = true;
  $('execution-history-status').textContent = 'Loading execution history…';
  try {
    const data = await (await api('/runs/' + run + '/executions' + (cursor ? '?before=' + encodeURIComponent(cursor) : ''))).json();
    if (!current()) return;
    if (!Array.isArray(data.items) || data.items.some(item => item.run_id !== run || !uuid.test(item.attempt_id)) ||
        new Set(data.items.map(item => item.attempt_id)).size !== data.items.length ||
        (data.next_before !== null && (!uuid.test(data.next_before) || data.next_before !== data.items.at(-1)?.attempt_id || data.next_before === cursor))) throw new Error();
    const seen = new Set(append ? Array.from($('execution-history').children, row => row.dataset.attempt) : []);
    if (data.items.some(item => seen.has(item.attempt_id))) throw new Error();
    const rows = data.items.map(item => {
      const row = textElement('li', item.started_at + ' · ' + item.status +
        ' · passed: ' + item.counts.passed + ' · failed: ' + item.counts.failed +
        ' · skipped: ' + item.counts.skipped + ' · not recorded: ' + item.counts.not_recorded +
        (item.evidence_expired ? ' · evidence expired' : ''));
      row.dataset.attempt = item.attempt_id;
      const open = textElement('button', 'Open attempt ' + item.attempt_id); open.type = 'button';
      open.addEventListener('click', () => showResult(run, item.attempt_id)); row.append(open); return row;
    });
    if (!append) $('execution-history').replaceChildren();
    $('execution-history').append(...rows); executionHistoryCursor = data.next_before;
    if (executionPlan.suite_kind !== 'discovery') {
      for (const item of data.items.filter(item => ['succeeded', 'failed', 'blocked', 'cancelled', 'timed_out'].includes(item.status))) {
        for (const id of ['comparison-baseline', 'comparison-current']) {
          const option = textElement('option', item.attempt_id.slice(0, 4) + '…' + item.attempt_id.slice(-6) + ' · ' + item.status + ' · ' + item.started_at);
          option.value = item.attempt_id; $(id).append(option);
        }
      }
      comparisonControls();
    }
    $('older-executions').hidden = !executionHistoryCursor;
    $('execution-history-status').textContent = $('execution-history').children.length ?
      'Saved attempts loaded. Queued jobs without an attempt are listed above.' : 'No saved attempts yet.';
  } catch {
    if (current()) $('execution-history-status').textContent = 'History unavailable. Refresh or retry loading older attempts.';
  } finally {
    if (current()) { executionHistoryBusy = false; $('refresh-history').disabled = false; $('older-executions').disabled = false; }
  }
}
$('refresh-history').addEventListener('click', () => loadHistory());
$('older-executions').addEventListener('click', () => { if (executionHistoryCursor) loadHistory(true); });
function comparisonControls() {
  const before = $('comparison-baseline').value, after = $('comparison-current').value;
  $('compare-attempts').disabled = comparisonBusy || !uuid.test(before) || !uuid.test(after) || before === after;
}
function invalidateComparison() {
  comparisonSequence++; comparisonBusy = false;
  $('execution-comparison').replaceChildren(); $('comparison-status').textContent = '';
  comparisonControls();
}
function resetComparison(clearOptions) {
  for (const id of ['comparison-baseline', 'comparison-current']) {
    if (clearOptions) { const option = textElement('option', 'Choose a saved attempt'); option.value = ''; $(id).replaceChildren(option); }
    $(id).value = '';
  }
  invalidateComparison();
}
for (const id of ['comparison-baseline', 'comparison-current']) $(id).addEventListener('change', () => {
  invalidateComparison();
  $('comparison-status').textContent = 'Choose distinct baseline and current attempts, then compare.';
});
$('clear-comparison').addEventListener('click', () => resetComparison(false));
const comparisonLabels = {new_failure: 'New failure', recovered: 'Recovered', still_failing: 'Still failing',
  still_passing: 'Still passing', inconclusive: 'Inconclusive', definition_changed: 'Check definition changed',
  added: 'Added check', removed: 'Removed check', ambiguous: 'Ambiguous match'};
$('execution-compare-form').addEventListener('submit', async event => {
  event.preventDefault();
  if ($('compare-attempts').disabled || !executionPlan) return;
  const before = $('comparison-baseline').value, after = $('comparison-current').value;
  const stamp = generation, sequence = executionSequence, selected = ++comparisonSequence, run = executionPlan.run_id;
  const current = () => currentExecution(stamp, sequence) && selected === comparisonSequence;
  comparisonBusy = true; comparisonControls(); $('execution-comparison').replaceChildren();
  $('comparison-status').textContent = 'Loading saved comparison…';
  try {
    const data = await (await api('/runs/' + run + '/executions/' + after + '/comparison?baseline_attempt_id=' + before)).json();
    if (!current()) return;
    const model = data.comparison;
    if (model.baseline.run_id !== run || model.current.run_id !== run || model.baseline.attempt_id !== before ||
        model.current.attempt_id !== after || !Array.isArray(model.cases) || model.cases.length > 50) throw new Error();
    const result = $('execution-comparison');
    result.append(textElement('h4', 'Compared saved attempts'));
    const yesNo = value => value ? 'Yes' : 'No';
    const identities = document.createElement('div'); identities.className = 'comparison-identities';
    for (const [label, item, expired] of [['Baseline', model.baseline, data.baseline_evidence_expired],
      ['Current', model.current, data.current_evidence_expired]]) {
      const section = document.createElement('section');
      const identity = textElement('p', 'Attempt: ' + item.attempt_id + '\nCommit: ' + item.commit_sha);
      identity.className = 'identity-stamp';
      section.append(textElement('h5', label), identity,
        textElement('p', 'Status: ' + item.status + ' · Cleanup confirmed: ' + yesNo(item.cleanup_confirmed)),
        textElement('p', 'Evidence: ' + (expired ? 'expired' : 'no purge recorded')));
      identities.append(section);
    }
    result.append(identities, textElement('p', 'Same commit: ' + yesNo(model.same_commit) +
      ' · Setup changed: ' + yesNo(model.setup_changed) +
      ' · Credential profile changed: ' + yesNo(model.credential_profile_changed)));
    const counts = document.createElement('div'); counts.className = 'comparison-counts';
    for (const [key, label] of Object.entries(comparisonLabels)) {
      if (model.counts[key]) counts.append(textElement('p', label + ': ' + model.counts[key]));
    }
    result.append(counts, textElement('p', model.notes[0]));
    const limits = document.createElement('details'); limits.append(textElement('summary', 'Comparison limits'));
    for (const note of model.notes.slice(1)) limits.append(textElement('p', note));
    result.append(limits);
    const cases = document.createElement('ul');
    for (const item of model.cases) {
      const row = document.createElement('li');
      row.append(textElement('h5', comparisonLabels[item.change] + ' · ' + item.path));
      for (const side of ['baseline', 'current']) {
        if (!item[side].length) row.append(textElement('p', side + ': no matching check'));
        for (const check of item[side]) row.append(textElement('p', side + ': ' + check.title + ' · ' + (check.outcome?.status || 'not recorded')));
      }
      if (item.duration_change_ms !== null) row.append(textElement('p', 'Recorded duration difference: ' + item.duration_change_ms + ' ms'));
      cases.append(row);
    }
    result.append(cases);
    for (const [label, attempt] of [['Open baseline result', before], ['Open current result', after]]) {
      const button = textElement('button', label); button.type = 'button';
      button.addEventListener('click', () => showResult(run, attempt)); result.append(button);
    }
    $('comparison-status').textContent = 'Saved comparison loaded. No tests were run.';
  } catch { if (current()) { $('execution-comparison').replaceChildren(); $('comparison-status').textContent = 'Comparison unavailable. Choose distinct terminal attempts and refresh history.'; } }
  finally { if (current()) { comparisonBusy = false; comparisonControls(); } }
});
async function changeJob(suffix) {
  if (!executionPlan || executionBusy) return;
  const stamp = generation, sequence = executionSequence, run = executionPlan.run_id;
  executionBusy = true; queueControls(); executionStatus('Saving execution request…');
  try {
    await api('/runs/' + run + suffix, {method: 'POST', body: '{}'});
    if (currentExecution(stamp, sequence)) await loadJobs();
  } catch { if (currentExecution(stamp, sequence)) executionStatus('Execution request unavailable. Refresh jobs before trying again.'); }
  finally { if (currentExecution(stamp, sequence)) { executionBusy = false; queueControls(); } }
}
function attachFailurePrioritization(explanation, report, run, attemptId, isCurrent) {
  if (report.status === 'running' || !(report.run_hypotheses.length || report.cases.some(item => item.hypotheses.length))) return;
  const preview = textElement('button', 'Review AI prioritization'); preview.type = 'button';
  const feedback = textElement('p', 'Optional: review the exact failure metadata before sharing it with a provider.');
  feedback.id = 'failure-ai-status'; feedback.setAttribute('role', 'status');
  const workspace = document.createElement('section'); workspace.id = 'failure-ai-workspace';
  explanation.append(preview, feedback, workspace);
  let revision = 0;
  function renderRanking(ranking, target) {
    target.replaceChildren();
    if (!ranking) return;
    if (ranking.run_id !== run || ranking.attempt_id !== attemptId || ranking.report_digest !== report.digest) throw new Error();
    target.append(textElement('h5', 'AI prioritization — unconfirmed'),
      textElement('p', ranking.provider + ' · ' + ranking.model + ' · ' + ranking.created_at),
      textElement('p', 'Advisory ordering only. Recorded outcomes and original hypotheses are unchanged.'));
    const scopes = new Map([[null, {title: 'Execution', hypotheses: report.run_hypotheses}],
      ...report.cases.map(item => [item.test_id, item])]);
    for (const choice of ranking.rankings) {
      const scope = scopes.get(choice.test_id); if (!scope) throw new Error();
      target.append(textElement('h5', scope.title));
      choice.hypothesis_ids.forEach((id, index) => {
        const hypothesis = scope.hypotheses.find(item => item.hypothesis_id === id);
        if (!hypothesis) throw new Error();
        target.append(textElement('p', 'AI order ' + (index + 1) + ' · Unconfirmed: ' + hypothesis.title));
      });
      for (const id of choice.evidence_ids) {
        const fact = report.facts.find(item => item.fact_id === id);
        if (!fact) throw new Error();
        target.append(textElement('p', 'Cited ' + fact.kind + ': ' + fact.text + ' · ' + id));
      }
    }
    if (!ranking.rankings.length) target.append(textElement('p', 'The model returned no priorities.'));
  }
  preview.addEventListener('click', async () => {
    if (preview.disabled) return;
    clearFailureAI(); const selected = ++revision;
    const current = () => isCurrent() && selected === revision;
    preview.disabled = true; workspace.replaceChildren(); feedback.textContent = 'Loading metadata review…';
    try {
      const [contextResponse, providersResponse] = await Promise.all([
        api('/runs/' + run + '/executions/' + attemptId + '/explanation/ai-context'), api('/source-providers')]);
      const review = await contextResponse.json(), registry = await providersResponse.json();
      if (!current()) return;
      if (review.report_digest !== report.digest || typeof review.context !== 'string' ||
          new TextEncoder().encode(review.context).length > 50 * 1024 || !Array.isArray(registry.providers)) throw new Error();
      workspace.append(textElement('h5', 'Metadata shared with your model'), textElement('pre', review.context));
      const ranked = document.createElement('section'); ranked.id = 'failure-ai-ranking';
      renderRanking(review.ai, ranked); workspace.append(ranked);
      const form = document.createElement('form'), fields = document.createElement('fieldset');
      fields.append(textElement('legend', 'Prioritize unconfirmed hypotheses'),
        textElement('p', 'Share the reviewed metadata, including private names or paths, with your chosen provider. Raw captures are not sent. Your key is used only for this request.'));
      function input(labelText, type, id, maximum) {
        const label = textElement('label', labelText), field = document.createElement('input');
        field.type = type; field.id = id; field.required = true; field.maxLength = maximum;
        field.autocomplete = 'off'; field.spellcheck = false; label.append(field); fields.append(label); return field;
      }
      function select(labelText, id, options) {
        const label = textElement('label', labelText), field = document.createElement('select');
        field.id = id; label.htmlFor = id;
        for (const [value, name] of options) { const option = textElement('option', name); option.value = value; field.append(option); }
        fields.append(label, field); return field;
      }
      const provider = select('AI provider for failure review', 'failure-ai-provider', registry.providers.map(item => [item.id, item.id]));
      provider.required = true;
      const model = input('Exact model ID for failure review', 'text', 'failure-ai-model', 200);
      const format = select('Failure review API format', 'failure-ai-format', [['default', 'Provider default'], ['chat', 'Chat completions'], ['responses', 'Responses']]);
      const key = input('Failure review API key', 'password', 'failure-ai-key', 8192);
      const consentLabel = document.createElement('label'), consent = document.createElement('input');
      consent.type = 'checkbox'; consent.id = 'failure-ai-consent'; consent.required = true;
      consentLabel.append(consent, document.createTextNode(' I authorize sharing the reviewed failure metadata with this provider for advisory prioritization.'));
      fields.append(consentLabel);
      const submit = textElement('button', 'Prioritize hypotheses'); fields.append(submit); form.append(fields); workspace.append(form);
      let busy = false;
      function controls() {
        format.disabled = registry.providers.find(item => item.id === provider.value)?.protocol !== 'openai';
        submit.disabled = busy || !provider.value || !model.value || !key.value || !consent.checked;
      }
      provider.addEventListener('change', () => { key.value = ''; format.value = 'default'; consent.checked = false; controls(); });
      for (const field of [model, format, key]) field.addEventListener('input', () => { consent.checked = false; controls(); });
      consent.addEventListener('change', controls); controls();
      form.addEventListener('submit', async event => {
        event.preventDefault(); if (submit.disabled || !current() || !form.reportValidity()) return;
        const payload = {provider: provider.value, model: model.value, api_format: format.value, api_key: key.value,
          share_evidence_with_ai: consent.checked, report_digest: review.report_digest};
        key.value = ''; consent.checked = false; busy = true; fields.disabled = true;
        feedback.textContent = 'Requesting advisory prioritization…';
        try {
          const ranking = await (await api('/runs/' + run + '/executions/' + attemptId + '/explanation/ai',
            {method: 'POST', body: JSON.stringify(payload)})).json();
          if (!current()) return;
          renderRanking(ranking, ranked); feedback.textContent = 'Advisory ranking saved. No outcomes changed and no tests ran.';
        } catch { if (current()) feedback.textContent = 'Prioritization unavailable. Refresh the explanation and review metadata before trying again.'; }
        finally { if (current()) { busy = false; fields.disabled = false; controls(); } }
      });
      feedback.textContent = 'Review the metadata above, choose a provider/model and explicitly authorize sharing.';
    } catch { if (current()) { workspace.replaceChildren(); feedback.textContent = 'AI metadata review unavailable. Refresh the explanation or use its recorded observations.'; } }
    finally { if (current()) preview.disabled = false; }
  });
}

function attachEvidenceRetention(target, run, attemptId, isCurrent) {
  const accountStamp = generation, executionStamp = executionSequence;
  const panel = document.createElement('details'); panel.id = 'evidence-retention';
  panel.append(textElement('summary', 'Remove old evidence'), textElement('p',
    'Preview removal of all stored captures for this exact attempt. Saved outcomes remain. Removal cannot be undone here; existing downloads and backups are separate.'));
  const form = document.createElement('form'), fields = document.createElement('fieldset');
  fields.append(textElement('legend', 'Review one attempt'));
  const ageLabel = textElement('label', 'Minimum evidence age (days)'), age = document.createElement('input');
  age.type = 'number'; age.id = 'retention-age'; age.min = 1; age.max = 3650; age.step = 1; age.value = 30; age.required = true;
  ageLabel.append(age); fields.append(ageLabel, textElement('p',
    'Choose 1–3650 days. Age is measured from the most recent terminal save. Cleanup, job ownership and file integrity must also be verified.'));
  const preview = textElement('button', 'Preview evidence removal'); preview.type = 'button';
  const reviewed = document.createElement('div'); reviewed.id = 'retention-preview';
  const label = document.createElement('label'), consent = document.createElement('input');
  consent.type = 'checkbox'; consent.id = 'retention-confirm'; consent.required = true; consent.disabled = true;
  label.append(consent, document.createTextNode(' I reviewed this exact attempt and authorize removing its evidence files while keeping saved outcomes.'));
  label.hidden = true;
  const remove = textElement('button', 'Remove reviewed evidence'); remove.type = 'submit'; remove.disabled = true; remove.hidden = true;
  const refresh = textElement('button', 'Refresh saved result'); refresh.type = 'button';
  refresh.addEventListener('click', () => { if (isCurrent()) void showResult(run, attemptId); });
  fields.append(preview, reviewed, label, remove, refresh); form.append(fields);
  const feedback = textElement('p', 'Preview the exact files and bytes before authorizing removal.');
  feedback.id = 'retention-status'; feedback.setAttribute('role', 'status');
  panel.append(form, feedback, textElement('p',
    'A submitted removal may finish after this view closes. Refresh the result before retrying an unconfirmed request.'));
  target.append(panel);
  let revision = 0, review = null, busy = false;
  const reset = message => {
    revision++; review = null; busy = false; consent.checked = false; consent.disabled = true;
    label.hidden = true; remove.hidden = true; remove.disabled = true; fields.disabled = false;
    reviewed.replaceChildren(); feedback.textContent = message;
  };
  age.addEventListener('input', () => reset('Minimum age changed. Preview again before authorizing removal.'));
  consent.addEventListener('change', () => { remove.disabled = busy || !review || !consent.checked; });
  panel.querySelector('summary').addEventListener('click', () => {
    if (panel.open) reset('Preview again before authorizing removal.');
  });
  panel.addEventListener('toggle', () => { if (!panel.open) reset('Preview again before authorizing removal.'); });
  preview.addEventListener('click', async () => {
    if (busy || !isCurrent() || !panel.open || !age.reportValidity()) return;
    reset('Checking evidence eligibility…');
    const selected = ++revision, days = Number(age.value);
    const current = () => isCurrent() && panel.open && selected === revision;
    busy = true; fields.disabled = true;
    try {
      const data = await (await api('/runs/' + run + '/executions/' + attemptId + '/evidence-retention?minimum_age_days=' + days)).json();
      if (!current()) return;
      if (data.run_id !== run || data.attempt_id !== attemptId) throw new Error();
      if (data.status === 'blocked') {
        if (typeof data.reason !== 'string' || data.reason.length > 200) throw new Error();
        feedback.textContent = 'Removal blocked: ' + data.reason; return;
      }
      if (data.status !== 'eligible' || data.minimum_age_days !== days || !/^[0-9a-f]{64}$/.test(data.proof_digest) ||
          !Number.isSafeInteger(data.artifact_count) || data.artifact_count < 1 || data.artifact_count > 100 ||
          !Number.isSafeInteger(data.bytes_to_remove) || data.bytes_to_remove < 0 || !Number.isFinite(Date.parse(data.terminal_saved_at))) throw new Error();
      review = data;
      reviewed.append(textElement('h5', 'Review evidence removal'),
        Object.assign(textElement('p', 'Attempt ' + attemptId), {className: 'identity-stamp'}),
        textElement('p', 'Artifacts to remove: ' + data.artifact_count + ' · Bytes to remove: ' + data.bytes_to_remove.toLocaleString()),
        textElement('p', 'Minimum age: ' + days + ' days · Terminal save: ' + new Date(data.terminal_saved_at).toLocaleString()),
        textElement('p', 'Saved tests, outcomes and original artifact metadata will remain.'));
      label.hidden = false; consent.disabled = false; remove.hidden = false;
      feedback.textContent = 'Review the attempt, age, file count and bytes, then explicitly authorize removal.';
    } catch { if (current()) reset('Removal preview unavailable. Refresh the saved result before trying again.'); }
    finally { if (current()) { busy = false; fields.disabled = false; } }
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy || !review || !consent.checked || !isCurrent() || !panel.open || !form.reportValidity()) return;
    const proof = review, selected = ++revision;
    const current = () => isCurrent() && panel.open && selected === revision;
    consent.checked = false; review = null; busy = true; fields.disabled = true;
    feedback.textContent = 'Removing reviewed evidence…';
    try {
      const audit = await (await api('/runs/' + run + '/executions/' + attemptId + '/evidence-retention', {
        method: 'POST', body: JSON.stringify({expected_digest: proof.proof_digest, minimum_age_days: proof.minimum_age_days, confirm_removal: true})})).json();
      if (!current()) return;
      if (audit.run_id !== run || audit.attempt_id !== attemptId || audit.status !== 'purged' ||
          audit.proof_digest !== proof.proof_digest || audit.artifact_count !== proof.artifact_count || audit.bytes_to_remove !== proof.bytes_to_remove) throw new Error();
      await Promise.all([showResult(run, attemptId), loadHistory()]);
      if (currentExecution(accountStamp, executionStamp) && $('personal-storage').open) void loadCapacity();
    } catch { if (current()) reset('Removal could not be confirmed or its conditions changed. Refresh the saved result and preview again.'); }
  });
}

async function showResult(run, attemptId) {
  clearEvidenceReview();
  clearFailureAI();
  const stamp = generation, sequence = executionSequence, resultSequence = ++executionResultSequence;
  const current = () => currentExecution(stamp, sequence) && resultSequence === executionResultSequence;
  $('execution-result').replaceChildren(); executionStatus('Loading saved result…');
  try {
    const data = await (await api('/runs/' + run + '/executions/' + attemptId)).json();
    if (!current()) return;
    const result = data.attempt;
    if (result.run_id !== run || result.attempt_id !== attemptId) throw new Error();
    $('execution-result').append(textElement('h4', 'Result: ' + result.status),
      Object.assign(textElement('p', 'Attempt ' + attemptId + ' · commit ' + result.commit_sha), {className: 'identity-stamp'}),
      textElement('p', 'Cleanup confirmed: ' + result.cleanup_confirmed + ' · Reason: ' + (result.reason_code || 'none')),
      textElement('p', 'Phases: ' + result.events.map(event => event.phase).join(' → ')));
    $('execution-result').append(outcomeChart(result.outcomes));
    for (const outcome of result.outcomes) {
      const test = executionPlan.tests.find(test => test.test_id === outcome.test_id);
      const row = textElement('p', (test?.title || outcome.test_id) + ': ' + outcome.status +
        (outcome.error_code ? ' · ' + outcome.error_code : ''));
      row.className = 'outcome-row'; $('execution-result').append(row);
    }
    if (!result.outcomes.length) $('execution-result').append(textElement('p', 'No verified test outcomes.'));
    if (data.evidence_expired) $('execution-result').append(textElement('p', 'Evidence expired under retention.'));
    else for (const artifact of result.artifacts) {
      if (!/^[0-9a-f]{32}$/.test(artifact.artifact_id)) throw new Error();
      const download = textElement('button', 'Download evidence ' + artifact.relative_path); download.type = 'button';
      download.addEventListener('click', async () => {
        download.disabled = true;
        try {
          const response = await api('/runs/' + run + '/executions/' + attemptId + '/artifacts/' + artifact.artifact_id);
          const blob = await response.blob();
          if (!current()) return;
          if (blob.size > 5 * 1024 * 1024) throw new Error();
          const url = URL.createObjectURL(blob), link = document.createElement('a');
          link.href = url; link.download = 'evidence-' + artifact.artifact_id; link.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch { if (current()) executionStatus('Evidence unavailable or expired. Refresh the result.'); }
        finally { download.disabled = false; }
      });
      $('execution-result').append(download);
    }
    const explain = textElement('button', 'Show explanation'); explain.type = 'button';
    const explanation = document.createElement('section'); explanation.id = 'execution-explanation';
    let explanationSequence = 0;
    explain.addEventListener('click', async () => {
      clearFailureAI(); const selected = ++explanationSequence;
      const explanationCurrent = () => current() && selected === explanationSequence;
      explain.disabled = true; explanation.replaceChildren(textElement('p', 'Loading explanation…'));
      try {
        const data = await (await api('/runs/' + run + '/executions/' + attemptId + '/explanation')).json();
        if (!explanationCurrent()) return;
        const report = data.report;
        if (report.run_id !== run || report.attempt_id !== attemptId) throw new Error();
        explanation.replaceChildren(textElement('h4', 'Recorded observations'), textElement('p', report.summary));
        if (report.safety_hold) explanation.append(textElement('p', 'Cleanup needs operator review.'));
        for (const limitation of report.limitations) explanation.append(textElement('p', limitation));
        function hypotheses(items) {
          for (const item of items) {
            explanation.append(textElement('h5', 'Unconfirmed: ' + item.title), textElement('p', item.description));
            const checks = document.createElement('ul');
            for (const check of item.checks) checks.append(textElement('li', check));
            explanation.append(checks);
          }
        }
        hypotheses(report.run_hypotheses);
        for (const item of report.cases) {
          explanation.append(textElement('h5', item.title), textElement('p', item.summary)); hypotheses(item.hypotheses);
        }
        const facts = document.createElement('ul');
        for (const fact of report.facts) facts.append(textElement('li', fact.kind + ': ' + fact.text));
        explanation.append(facts);
        attachFailurePrioritization(explanation, report, run, attemptId, explanationCurrent);
      } catch { if (explanationCurrent()) explanation.replaceChildren(textElement('p', 'Explanation unavailable. Refresh the saved result.')); }
      finally { if (explanationCurrent()) explain.disabled = false; }
    });
    const reportDownload = textElement('button', 'Download execution report'); reportDownload.type = 'button';
    reportDownload.addEventListener('click', async () => {
      reportDownload.disabled = true;
      try {
        const response = await api('/runs/' + run + '/executions/' + attemptId + '/report');
        const blob = await response.blob();
        if (!current()) return;
        if (blob.size > 2 * 1024 * 1024) throw new Error();
        const url = URL.createObjectURL(blob), link = document.createElement('a');
        link.href = url; link.download = 'testatlas-' + run + '-' + attemptId + '.html'; link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch { if (current()) executionStatus('Execution report unavailable. Refresh the result.'); }
      finally { reportDownload.disabled = false; }
    });
    $('execution-result').append(explain, reportDownload, textElement('p',
      'The report contains saved metadata and may include private names, titles and paths. Review it before sharing.'), explanation);
    if (!data.evidence_expired && result.status !== 'running' && result.artifacts.length) {
      attachEvidenceRetention($('execution-result'), run, attemptId, current);
    }
    executionStatus('Saved result loaded.');
  } catch { if (current()) executionStatus('Result unavailable. Refresh jobs to try again.'); }
}
$('queue-tests').addEventListener('click', () => { if (!$('queue-tests').disabled) changeJob('/jobs'); });
$('close-execution').addEventListener('click', () => { closeExecution(); setWorkflowView('library'); });
$('refresh-jobs').addEventListener('click', async () => {
  if (!executionPlan || executionBusy) return;
  const stamp = generation, sequence = executionSequence;
  await Promise.all([loadHistory(), (async () => {
    try { await loadJobs(); } catch { if (currentExecution(stamp, sequence)) executionStatus('Jobs unavailable. Refresh to try again.'); }
  })()]);
});

function clearRepositoryError() {
  $('repository-url-error').hidden = true; $('repository-url-error').textContent = '';
  $('plan-form').elements.repository_url.removeAttribute('aria-invalid');
}
$('plan-form').addEventListener('input', clearRepositoryError);
$('plan-form').addEventListener('reset', clearRepositoryError);
$('plan-form').addEventListener('submit', async event => {
  event.preventDefault(); const form = event.currentTarget, button = form.querySelector('button:not([type=button])');
  if (!form.reportValidity() || button.disabled) return;
  const isPrivate = $('plan-access').value === 'private';
  const payload = {repository_url: form.elements.repository_url.value.trim()};
  if (isPrivate) {
    payload.github_token = form.elements.github_token.value;
    payload.allow_private_source = form.elements.allow_private_source.checked;
  }
  clearPrivateAccess('private-plan-access');
  const stamp = generation; button.disabled = true; status('Planning repository…');
  try {
    const created = await (await api(isPrivate ? '/private-repositories/runs' : '/runs', {method: 'POST', body: JSON.stringify(payload)})).json();
    if (stamp === generation) {
      if (!uuid.test(created.run_id) || typeof created.inventory?.repository !== 'string' || !/^[0-9a-f]{40}$/.test(created.inventory.commit_sha)) throw new Error();
      chooseWorkflowPlan(created); await loadPlans(); status('Plan saved. No tests were run.'); }
  } catch (error) {
    if (stamp === generation) {
      if (error.httpStatus === 422) {
        const message = isPrivate ? 'Private repository request rejected. Check the plain HTTPS GitHub URL, token and required consent.' : 'Repository request rejected. Paste only an HTTPS GitHub repository URL, such as https://github.com/owner/repository, without labels, parentheses or extra text.';
        $('repository-url-error').textContent = message; $('repository-url-error').hidden = false;
        if (!isPrivate) form.elements.repository_url.setAttribute('aria-invalid', 'true');
        status('Repository request rejected. Check the intake details below.');
      } else status(isPrivate ? 'Private intake unavailable. Check repository access and consent, then try again.' : error.message);
    }
  } finally { button.disabled = false; }
});
(async () => {
  try {
    const response = await boundedFetch('/api/v2/auth/config');
    if (!response.ok) throw new Error();
    config = await response.json();
    if (!/^https:\/\/[a-z]{20}\.supabase\.co$/.test(config.url) || !/^sb_publishable_[A-Za-z0-9_-]+$/.test(config.publishable_key)) throw new Error();
    if (!Array.isArray(config.oauth_providers) || config.oauth_providers.length > 2 ||
        new Set(config.oauth_providers).size !== config.oauth_providers.length ||
        config.oauth_providers.some(provider => !['github', 'google'].includes(provider))) throw new Error();
    for (const provider of config.oauth_providers) {
      const button = textElement('button', 'Continue with ' + (provider === 'github' ? 'GitHub' : 'Google'));
      button.type = 'button'; button.addEventListener('click', () => { void startOAuth(provider); });
      $('oauth-providers').append(button);
    }
    $('oauth-options').hidden = recoveryLink || !config.oauth_providers.length;
    newClient();
    for (const button of document.querySelectorAll('#account-forms button')) button.disabled = false;
    $('forgot-password').hidden = config.password_recovery_enabled !== true;
    if (recoveryLink && config.password_recovery_enabled !== true) {
      recoveryHash = null; recoveryScreen('login-form');
      status('Password recovery is not available. Contact the application operator.');
    } else status(recoveryLink ? 'Confirm your password reset to continue.' : returned ? 'Return from email confirmation received. Sign in to continue.' : 'Sign in to open your workspace.');
  } catch { status('Account workspace is not available. Please try again later.'); }
})();
