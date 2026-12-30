// This page relays only a code and correlation value, never a session or provider token.
const params = new URLSearchParams(location.search);
const fragment = Boolean(location.hash);
history.replaceState(null, '', location.pathname);
const state = params.get('state');
const code = params.get('code');
const allowed = new Set(['state', 'code', 'error', 'error_code', 'error_description']);
const valid = !fragment && /^[0-9a-f]{64}$/.test(state || '') &&
  [...params.keys()].every(key => allowed.has(key) && params.getAll(key).length === 1) &&
  [...params.values()].every(value => value.length <= 2048);
const success = valid && [...params.keys()].length === 2 && /^[A-Za-z0-9_-]{8,2048}$/.test(code || '');
if (window.opener && (success || (valid && params.has('error') && !params.has('code')))) {
  window.opener.postMessage({type: 'testatlas-oauth', state, ...(success ? {code} : {error: true})}, location.origin);
} else {
  document.getElementById('callback-status').textContent = 'This sign-in return is unavailable. Restart sign-in in the original tab.';
}
params.delete('code'); params.delete('state');
