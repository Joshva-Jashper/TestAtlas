"""Platform-owned browser inspector, staged only for explicitly created discovery runs."""

DOM_PROBE_SOURCE = r'''import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error

# This fixed DOM reader runs only in the isolated browser, never on the API host.
_DESCRIPTOR = r"""node => {
  const type = node.tagName === 'SELECT' ? 'select' :
    node.tagName === 'TEXTAREA' ? 'textarea' : (node.type || 'text');
  if (!['text','search','email','tel','url','textarea','select','checkbox'].includes(type))
    return null;
  if (node.disabled || node.readOnly || (type !== 'checkbox' && node.value !== '') ||
      node.closest('[inert],[aria-hidden="true" i]')) return null;
  if (type === 'checkbox' && (node.checked || node.indeterminate ||
      ['required','role','aria-checked'].some(a => node.hasAttribute(a)))) return null;
  const constrained = ['pattern','min','max','step','maxlength','minlength','aria-labelledby'];
  if (constrained.some(a => node.hasAttribute(a))) return null;
  if ([...node.attributes].some(a => a.name.startsWith('on'))) return null;
  if (node.getAttribute('aria-disabled') === 'true' ||
      node.getAttribute('aria-readonly') === 'true') return null;
  const sensitive = new RegExp(
    'password|passwd|secret|token|api.?key|credit|card.?number|otp|' +
    'one.?time|verification.?code', 'i');
  const identity = [node.name, node.id, node.autocomplete,
                    node.getAttribute('aria-label')].join(' ');
  if (sensitive.test(identity)) return null;
  const plain = value => typeof value === 'string' && value.trim().length > 0 && value.length <= 120
    ? value.replace(/\s+/g,' ').trim() : null;
  const label = node.labels && node.labels.length === 1 ? node.labels[0] : null;
  const name = plain(node.getAttribute('aria-label')) ||
    (label && !(type === 'select' && label.contains(node)) ? plain(label.textContent) : null);
  const test_id = plain(node.getAttribute('data-testid'));
  if ((name && sensitive.test(name)) || (test_id && sensitive.test(test_id))) return null;
  const result = {input_type:type, name:name, test_id:test_id};
  if (type === 'checkbox') result.initial_checked = false;
  if (type === 'select') {
    if (['multiple','size','role'].some(a => node.hasAttribute(a)) ||
        node.selectedIndex !== 0) return null;
    const options = [...node.options];
    if (options.length < 2 || options.length > 20 ||
        [...node.children].some(c => c.tagName !== 'OPTION') ||
        options[0].value !== '' ||
        new Set(options.map(o => o.value)).size !== options.length) return null;
    if (options.some(o => !o.hasAttribute('value') || o.children.length ||
        o.value.length > 200 || /[\x00-\x1f\x7f]/.test(o.value) ||
        sensitive.test(o.value + ' ' + o.textContent) ||
        o.hasAttribute('hidden') || o.getAttribute('aria-hidden') === 'true' ||
        [...o.attributes].some(a => a.name.startsWith('on')))) return null;
    const choice = options.slice(1).find(o => o.value.trim() && !o.disabled &&
      o.getAttribute('aria-disabled') !== 'true' && plain(o.textContent));
    if (!choice) return null;
    result.option_value = choice.value;
  }
  return result;
}"""


_FORM_GROUPS = "payload => { const describe = (" + _DESCRIPTOR + r""");
  const nodes = payload.nodes, controls = payload.controls, groups = new Map();
  nodes.forEach((node, index) => {
    const owner = node.form;
    if (owner && node.isConnected && owner.ownerDocument === document) {
      if (!groups.has(owner)) groups.set(owner, []);
      groups.get(owner).push(index);
    }
  });
  const result = [];
  for (const [owner, indices] of groups) {
    if (indices.length < 2 || indices.length > 3 ||
        owner.parentElement?.closest('form') || owner.querySelector('form')) continue;
    if (owner.elements.length > 500) continue;
    const associated = [...owner.elements];
    const allowed = ['INPUT','TEXTAREA','SELECT','BUTTON','FIELDSET','OUTPUT'];
    if (associated.some(n => !allowed.includes(n.tagName))) continue;
    const fields = associated.filter(n => ['INPUT','TEXTAREA','SELECT'].includes(n.tagName));
    if (fields.length !== indices.length ||
        owner.querySelectorAll('input,textarea,select').length !== fields.length ||
        !fields.every((field, i) => field === nodes[indices[i]] && owner.contains(field) &&
          !field.hasAttribute('form'))) continue;
    const current = indices.every(index => {
      const now = describe(nodes[index]), captured = controls[index];
      const name = captured.locator.by === 'label' ? now?.name : now?.test_id;
      return now && now.input_type === captured.input_type && name === captured.locator.name &&
        now.option_value === captured.option_value &&
        now.initial_checked === captured.initial_checked;
    });
    if (current) result.push({control_indices:indices});
  }
  return result;
}"""


def inspect_page(page, case, manifest, evidence):
    page.set_default_timeout(1000)
    page.wait_for_timeout(1500)  # Bounded snapshot window, not a claim of complete hydration.
    final = urlsplit(page.url)
    assert final.path == case['path'] and not final.query and not final.fragment, (
        'Redirected or stateful discovery URLs need explicit path review'
    )
    fields = page.locator('input,textarea,select')
    total = fields.count()
    assert total <= 500, 'DOM input count exceeds the discovery profile'
    scanned, eligible, seen, handles = min(total, 100), [], set(), []
    for index in range(scanned):
        element = fields.nth(index)
        try:
            if not element.is_visible() or not element.is_enabled():
                continue
            description = element.evaluate(_DESCRIPTOR, timeout=1000)
            if description is None:
                continue
            if (description['input_type'] not in {'select', 'checkbox'}
                    and not element.is_editable()):
                continue
            for by, key in (('label', 'name'), ('test_id', 'test_id')):
                name = description.get(key)
                if not name:
                    continue
                locator = (page.get_by_label(name, exact=True) if by == 'label'
                           else page.get_by_test_id(name))
                if locator.count() != 1:
                    continue
                match = locator.element_handle(timeout=1000)
                try:
                    if not element.evaluate('(node, other) => node === other', match, timeout=1000):
                        continue
                    key = (by, name)
                    if key in seen:
                        break
                    seen.add(key)
                    control = {'input_type': description['input_type'],
                               'locator': {'by': by, 'name': name}}
                    if description['input_type'] == 'select':
                        control['option_value'] = description['option_value']
                    if description['input_type'] == 'checkbox':
                        control['initial_checked'] = description['initial_checked']
                    eligible.append(control)
                    if len(eligible) <= 10:
                        handles.append(match)
                        match = None
                    break
                finally:
                    if match is not None:
                        match.dispose()
        except Error:
            continue  # A moving/detached control is excluded from this snapshot.
    try:
        forms = page.evaluate(_FORM_GROUPS, {'nodes':handles, 'controls':eligible[:10]})[:5]
    except Error:
        forms = []  # Moving forms do not prevent importing the individual snapshot.
    finally:
        for handle in handles:
            if handle is not None:
                handle.dispose()
    report = {'profile':'live-dom-control-v4', 'run_id':manifest['run_id'],
              'attempt_id':manifest.get('execution_attempt_id', manifest['run_id']),
              'commit_sha':manifest['inventory']['commit_sha'], 'test_id':case['test_id'],
              'path':case['path'], 'total_controls':total, 'scanned_controls':scanned,
              'excluded_controls':scanned-len(eligible),
              'omitted_controls':total-scanned+max(0,len(eligible)-10),
              'controls':eligible[:10], 'forms':forms}
    raw = json.dumps(report)
    assert len(raw.encode()) <= 65536, 'DOM report exceeds its evidence budget'
    (evidence / 'dom.json').write_text(raw)
    return len(report['controls'])
'''
