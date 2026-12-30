// Relay only a code and correlation value, never a session or provider token.
const params = new URLSearchParams(location.search);
const fragment = new URLSearchParams(location.hash.slice(1));
const hasFragment = Boolean(location.hash);
history.replaceState(null, '', location.pathname);
const state = params.get('state'), code = params.get('code');
const errorFields = ['error', 'error_code', 'error_description'];
function validFields(values, allowed) {
  return [...values.keys()].every(key => allowed.includes(key) && values.getAll(key).length === 1) &&
    [...values.values()].every(value => value.length <= 2048);
}
const valid = /^[0-9a-f]{64}$/.test(state || '') && validFields(params, ['state', 'code', ...errorFields]);
const success = !hasFragment && valid && [...params.keys()].length === 2 && /^[A-Za-z0-9_-]{8,2048}$/.test(code || '');
const queryError = !hasFragment && valid && params.has('error') && !params.has('code');
// Supabase can report denied consent in the fragment. Accept error fields only;
// the correlation must still come from the original callback query.
const fragmentError = valid && [...params.keys()].length === 1 &&
  fragment.has('error') && validFields(fragment, errorFields);
if (window.opener && (success || queryError || fragmentError)) {
  window.opener.postMessage({type: 'testatlas-oauth', state, ...(success ? {code} : {error: true})}, location.origin);
} else {
  document.getElementById('callback-status').textContent = 'This sign-in return is unavailable. Restart sign-in in the original tab.';
}
params.delete('code'); params.delete('state');
