"""Platform-owned browser inspector, staged only for explicitly created discovery runs."""

DOM_PROBE_SOURCE = r'''import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error

# This fixed DOM reader runs only in the isolated browser, never on the API host.
_DESCRIPTOR = r"""node => {
  const type = node.tagName === 'TEXTAREA' ? 'textarea' : (node.type || 'text');
  if (!['text','search','email','tel','url','textarea'].includes(type)) return null;
  if (node.disabled || node.readOnly || node.value !== '' ||
      node.closest('[inert],[aria-hidden="true" i]')) return null;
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
  const name = plain(node.getAttribute('aria-label')) ||
    (node.labels && node.labels.length === 1 ? plain(node.labels[0].textContent) : null);
  const test_id = plain(node.getAttribute('data-testid'));
  if ((name && sensitive.test(name)) || (test_id && sensitive.test(test_id))) return null;
  return {input_type:type, name:name, test_id:test_id};
}"""


def inspect_page(page, case, manifest, evidence):
    page.set_default_timeout(1000)
    page.wait_for_timeout(1500)  # Bounded snapshot window, not a claim of complete hydration.
    final = urlsplit(page.url)
    assert final.path == case['path'] and not final.query and not final.fragment, (
        'Redirected or stateful discovery URLs need explicit path review'
    )
    fields = page.locator('input,textarea')
    total = fields.count()
    assert total <= 500, 'DOM input count exceeds the discovery profile'
    scanned, eligible, seen = min(total, 100), [], set()
    for index in range(scanned):
        element = fields.nth(index)
        try:
            if not element.is_visible() or not element.is_enabled() or not element.is_editable():
                continue
            description = element.evaluate(_DESCRIPTOR, timeout=1000)
            if description is None:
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
                finally:
                    if match is not None:
                        match.dispose()
                key = (by, name)
                if key in seen:
                    break
                seen.add(key)
                eligible.append({'input_type': description['input_type'],
                                 'locator': {'by': by, 'name': name}})
                break
        except Error:
            continue  # A moving/detached control is excluded from this snapshot.
    report = {'profile':'live-dom-input-v1', 'run_id':manifest['run_id'],
              'attempt_id':manifest.get('execution_attempt_id', manifest['run_id']),
              'commit_sha':manifest['inventory']['commit_sha'], 'test_id':case['test_id'],
              'path':case['path'], 'total_controls':total, 'scanned_controls':scanned,
              'excluded_controls':scanned-len(eligible),
              'omitted_controls':total-scanned+max(0,len(eligible)-10), 'controls':eligible[:10]}
    raw = json.dumps(report)
    assert len(raw.encode()) <= 65536, 'DOM report exceeds its evidence budget'
    (evidence / 'dom.json').write_text(raw)
    return len(report['controls'])
'''
