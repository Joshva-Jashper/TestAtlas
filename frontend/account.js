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
function clearWorkspace() {
  generation++;
  for (const controller of pending) controller.abort();
  pending.clear(); cursor = null;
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
async function api(path, options = {}) {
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
    if (!response.ok) throw new Error(response.status === 404 ? 'Saved plan unavailable.' : 'Workspace unavailable. Please try again.');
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
    label.textContent = plan.inventory.repository + ' · ' + plan.suite_kind;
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
    li.append(label, document.createTextNode(' '), download); $('personal-plans').append(li);
  }
  cursor = uuid.test(data.next_before || '') ? data.next_before : null;
  $('more-plans').hidden = !cursor;
  status($('personal-plans').children.length ? 'Your saved plans are ready.' : 'No saved plans yet.');
}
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
  const stamp = generation; button.disabled = true; status('Planning repository…');
  try {
    await api('/runs', {method: 'POST', body: JSON.stringify({repository_url: form.elements.repository_url.value.trim()})});
    if (stamp === generation) await loadPlans();
  } catch (error) { if (stamp === generation) status(error.message); }
  finally { button.disabled = false; }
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
