import { AuthClient } from '@supabase/auth-js';

const $ = id => document.getElementById(id);
const status = message => { $('account-status').textContent = message; };
const mode = document.body.dataset.accountMode;
$('register-form').hidden = mode !== 'register';
$('login-form').hidden = mode === 'register';
// Email verification completes at Supabase. Never adopt credentials from a URL.
const returned = Boolean(location.hash || location.search);
history.replaceState(null, '', location.pathname);
let config, client, subscription, generation = 0, cursor = null;
const pending = new Set();
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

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
  generation++;
  for (const controller of pending) controller.abort();
  pending.clear(); cursor = null; closeReview();
  $('plan-form').reset(); privateIntakeMode(); clearPrivateAccess('private-plan-access');
  $('personal-plans').replaceChildren();
  $('personal-workspace').hidden = true;
  $('account-forms').hidden = false;
  $('more-plans').hidden = true;
  for (const field of document.querySelectorAll('input[type=password]')) field.value = '';
}
function newClient() {
  client = new AuthClient({url: config.url + '/auth/v1', headers: {apikey: config.publishable_key},
    persistSession: false, autoRefreshToken: true, detectSessionInUrl: false, fetch: boundedFetch});
  subscription = client.onAuthStateChange(event => {
    if (event === 'SIGNED_OUT') { clearWorkspace(); status('Session ended. Sign in again.'); }
  }).data.subscription;
}
async function discardClient() {
  const previous = client; client = null;
  subscription?.unsubscribe(); subscription = null;
  if (previous) await previous.dispose();
}
async function api(path, options = {}, allowMissing = false) {
  const current = client, stamp = generation;
  if (!current) throw new Error('Sign in again to continue.');
  const {data, error} = await current.getSession();
  if (current !== client || stamp !== generation) throw new Error('Session ended. Sign in again.');
  if (error || !data.session) {
    clearWorkspace(); await discardClient(); status('Session ended. Sign in again.');
    throw new Error('Sign in again to continue.');
  }
  const controller = new AbortController(); pending.add(controller);
  const timer = setTimeout(() => controller.abort(), 100000);
  try {
    const response = await fetch('/api/v2' + path, {...options, signal: controller.signal,
      credentials: 'omit', redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer',
      headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + data.session.access_token}});
    if (response.status === 401) {
      clearWorkspace(); await discardClient(); status('Session ended. Sign in again.');
      throw new Error('Session ended. Sign in again.');
    }
    if (!response.ok && !(allowMissing && response.status === 404)) throw new Error(response.status === 404 ? 'Saved plan unavailable.' : 'Workspace unavailable. Please try again.');
    return response;
  } finally { clearTimeout(timer); pending.delete(controller); }
}
async function loadPlans(append = false) {
  const stamp = generation;
  const query = append && cursor ? '?before=' + encodeURIComponent(cursor) : '';
  const data = await (await api('/runs' + query)).json();
  if (stamp !== generation) return;
  if (!Array.isArray(data.items) || data.items.some(plan => !uuid.test(plan.run_id))) throw new Error('Saved plans unavailable.');
  if (!append) $('personal-plans').replaceChildren();
  for (const plan of data.items) {
    const li = document.createElement('li');
    const label = document.createElement('span');
    label.textContent = plan.inventory.repository +
      (plan.repository_access === 'private' ? ' [private]' : '') + ' · ' + plan.suite_kind;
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
    review.addEventListener('click', () => openReview(plan));
    li.append(label, document.createTextNode(' '), download, review); $('personal-plans').append(li);
  }
  cursor = uuid.test(data.next_before || '') ? data.next_before : null;
  $('more-plans').hidden = !cursor;
  status($('personal-plans').children.length ? 'Your saved plans are ready.' : 'No saved plans yet.');
}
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
async function openReview(plan) {
  closeReview(); reviewPlan = plan; reviewRun = plan.run_id; $('source-review').hidden = false;
  $('source-heading').focus();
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
      $('ai-proposal-form').hidden = !sourceProviders.length;
      providerFormat(); compilationControls();
    }
  } catch { if (currentReview(stamp, sequence)) sourceStatus('Source review unavailable. Reload or analyze again.'); }
  finally { if (currentReview(stamp, sequence)) $('analyze-source').disabled = sourceBusy || !config.plan_creation_enabled; }
}
$('close-source-review').addEventListener('click', closeReview);
$('reload-source').addEventListener('click', () => { if (reviewPlan && !sourceBusy) openReview(reviewPlan); });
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
    if (currentReview(stamp, sequence)) renderReview(data);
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
    if (currentReview(stamp, sequence)) renderReview(data);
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
    await api('/runs/' + reviewRun + '/compile', {method: 'POST', body: JSON.stringify(payload)});
    if (currentReview(stamp, sequence)) {
      closeReview(); await loadPlans();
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
for (const id of ['login-form', 'register-form']) {
  $(id).addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget, button = form.querySelector('button');
    if (!form.reportValidity() || button.disabled) return;
    const email = form.elements.email.value.trim(), password = form.elements.password.value;
    if (id === 'register-form' && password !== form.elements.confirmation.value) {
      status('Passwords must match.'); return;
    }
    const stamp = ++generation; button.disabled = true; status('Contacting sign-in service…');
    try {
      if (!client) newClient();
      const result = id === 'register-form' ? await client.signUp({email, password,
        options: {emailRedirectTo: location.origin + '/account'}}) : await client.signInWithPassword({email, password});
      if (stamp !== generation) return;
      if (result.error) throw new Error(result.error.status === 429 ? 'Too many attempts. Please wait before trying again.' : 'Unable to sign in or register. Check your details and email confirmation.');
      if (!result.data.session) { status('Check your email to confirm your account, then sign in.'); return; }
      // Only the API's online-verified identity may unlock the personal workspace.
      const identity = await (await api('/me')).json();
      if (stamp !== generation) return;
      if (!uuid.test(identity.user_id)) throw new Error('Identity verification unavailable.');
      $('account-forms').hidden = true; $('personal-workspace').hidden = false;
      $('plan-form').hidden = !config.plan_creation_enabled;
      await loadPlans();
    } catch (error) { if (stamp === generation) status(error.message); }
    finally {
      for (const field of form.querySelectorAll('input[type=password]')) field.value = '';
      button.disabled = false;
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
$('plan-form').addEventListener('submit', async event => {
  event.preventDefault(); const form = event.currentTarget, button = form.querySelector('button');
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
    await api(isPrivate ? '/private-repositories/runs' : '/runs', {method: 'POST', body: JSON.stringify(payload)});
    if (stamp === generation) { await loadPlans(); status('Plan saved. No tests were run.'); }
  } catch (error) {
    if (stamp === generation) status(isPrivate ? 'Private intake unavailable. Check repository access and consent, then try again.' : error.message);
  } finally { button.disabled = false; }
});
(async () => {
  try {
    const response = await boundedFetch('/api/v2/auth/config');
    if (!response.ok) throw new Error();
    config = await response.json();
    if (!/^https:\/\/[a-z]{20}\.supabase\.co$/.test(config.url) || !/^sb_publishable_[A-Za-z0-9_-]+$/.test(config.publishable_key)) throw new Error();
    newClient();
    for (const button of document.querySelectorAll('#account-forms button')) button.disabled = false;
    status(returned ? 'Return from email confirmation received. Sign in to continue.' : 'Sign in to open your workspace.');
  } catch { status('Account workspace is not available. Please try again later.'); }
})();
