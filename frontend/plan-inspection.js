import { moduleMap } from './workflow-graphs.js';
// Read-only saved-plan inspection. Counts describe definitions, never execution results.
const kinds = {page: 'Page', component: 'Component', api_endpoint: 'API endpoint', service: 'Service', existing_test: 'Existing test file'};
const group = kind => ['page', 'component'].includes(kind) ? 'ui' : kind === 'api_endpoint' ? 'api' : 'support';
function text(tag, value) {
  const node = document.createElement(tag); node.textContent = value; return node;
}
function sourceLink(value, plan) {
  try {
    const url = new URL(value), root = '/' + plan.inventory.repository;
    if (url.origin !== 'https://github.com' || url.username || url.password || url.search || url.hash ||
        !(url.pathname.startsWith(root + '/blob/' + plan.inventory.commit_sha + '/') ||
          url.pathname === root + '/commit/' + plan.inventory.commit_sha)) return null;
    const link = text('a', 'Open pinned source'); link.href = url.href;
    link.target = '_blank'; link.rel = 'noopener noreferrer'; link.referrerPolicy = 'no-referrer';
    return link;
  } catch { return null; }
}

export function renderPlanInspection(plan, target) {
  const modules = plan.inventory?.modules, tests = plan.tests;
  if (!Array.isArray(modules) || modules.length > 10000 || !Array.isArray(tests) || tests.length > 200 ||
      !/^[0-9a-f]{40}$/.test(plan.inventory.commit_sha) || plan.setup?.commit_sha !== plan.inventory.commit_sha ||
      typeof plan.inventory.repository !== 'string' || !Array.isArray(plan.limitations) ||
      !Array.isArray(plan.inventory.warnings) || !Array.isArray(plan.setup.blockers) || !Array.isArray(plan.setup.evidence)) throw new Error();
  const catalog = new Map(), identities = new Set();
  for (const module of modules) {
    if (typeof module.module_id !== 'string' || !module.module_id || catalog.has(module.module_id) ||
        !Object.hasOwn(kinds, module.kind) || !['high', 'medium', 'low'].includes(module.confidence) ||
        typeof module.name !== 'string' || typeof module.source_path !== 'string' || typeof module.evidence !== 'string') throw new Error();
    catalog.set(module.module_id, {module, tests: []});
  }
  for (const test of tests) {
    if (!catalog.has(test.module_id) || !/^[0-9a-f]{24}$/.test(test.test_id) || identities.has(test.test_id) ||
        !['ui', 'api'].includes(test.kind) || !['not_run', 'blocked'].includes(test.status) ||
        !['assumption', 'documented'].includes(test.expectation_basis) ||
        typeof test.title !== 'string' || typeof test.path !== 'string' || typeof test.expectation !== 'string') throw new Error();
    identities.add(test.test_id); catalog.get(test.module_id).tests.push(test);
  }
  const entries = [...catalog.values()], maxChecks = Math.max(1, ...entries.map(item => item.tests.length));
  const fragment = document.createDocumentFragment();
  fragment.append(text('h4', plan.inventory.repository),
    Object.assign(text('p', 'Plan ' + plan.run_id + ' · Commit ' + plan.inventory.commit_sha), {className: 'identity-stamp'}),
    text('p', plan.suite_kind + ' suite · ' + (plan.repository_access === 'private' ? 'Private repository' : 'Public repository')),
    text('p', 'Saved definitions only. Counts and plan statuses do not describe executions. Open Execution for recorded outcomes.'));
  const metrics = document.createElement('dl'); metrics.className = 'inspection-metrics';
  for (const [label, value] of [['Discovered modules', modules.length], ['Saved checks', tests.length],
    ['Modules without checks', entries.filter(item => !item.tests.length).length]]) {
    const item = document.createElement('div'); item.append(text('dt', label), text('dd', value)); metrics.append(item);
  }
  fragment.append(metrics);
  const setup = document.createElement('details'); setup.id = 'inspection-setup';
  if (plan.setup.status !== 'ready') {
    const note = document.createElement('aside'); note.className = 'setup-admission-note';
    note.setAttribute('role', 'note');
    note.append(text('strong', 'Execution setup required'),
      text('p', plan.setup.blockers[0] || 'This repository needs a supported setup profile before execution.'),
      text('p', 'You can explore modules and review test proposals. Automated execution still needs a supported setup and an assigned worker.'));
    const explain = text('button', 'Review setup requirements'); explain.type = 'button';
    explain.setAttribute('aria-controls', setup.id);
    explain.addEventListener('click', () => { setup.open = true; setup.querySelector('summary').focus(); });
    note.append(explain); fragment.append(note);
  }
  setup.append(text('summary', 'Setup inference: ' + plan.setup.status),
    text('p', 'Setup inference does not verify installed dependencies, worker readiness or execution admission. Commands below are saved declarations; inspecting does not run them.'));
  const facts = document.createElement('dl'); facts.className = 'inspection-facts';
  for (const [label, value] of [['Profile', plan.setup.profile], ['Runtime', plan.setup.runtime], ['Runtime version', plan.setup.runtime_version],
    ['Package manager', plan.setup.package_manager], ['Port', plan.setup.port], ['Health path', plan.setup.health_check_path]]) {
    facts.append(text('dt', label), text('dd', value ?? 'Not inferred'));
  }
  setup.append(facts);
  for (const [label, value] of [['Install', plan.setup.install_command], ['Build', plan.setup.build_command], ['Start', plan.setup.start_command]]) {
    if (value) setup.append(text('h5', label), text('pre', value));
  }
  setup.append(text('h5', 'Setup blockers'));
  if (!plan.setup.blockers.length) setup.append(text('p', 'No setup-inference blockers recorded. Execution still has separate prerequisites.'));
  for (const blocker of plan.setup.blockers) setup.append(text('p', blocker));
  for (const service of plan.setup.services || []) setup.append(text('p', 'Declared dependency: ' + service.type + ' ' + service.version));
  const evidence = document.createElement('ul');
  for (const item of plan.setup.evidence) evidence.append(text('li', item.field + ': ' + item.value + ' · ' + item.source_path + ' · ' + item.confidence + (item.note ? ' · ' + item.note : '')));
  setup.append(text('h5', 'Setup evidence'), evidence); fragment.append(setup);
  const limits = document.createElement('details'); limits.id = 'inspection-limits';
  limits.append(text('summary', 'Discovery limits and plan assumptions'));
  for (const note of [...plan.limitations, ...plan.inventory.warnings]) limits.append(text('p', note));
  limits.append(text('p', 'File-path discovery can miss behavior. A module with no saved check is a planning gap, not a test failure or a coverage percentage.'));
  if (plan.suite_kind === 'discovery') limits.append(text('p', 'Discovery visits collect observations; they do not verify functional behavior.'));
  fragment.append(limits);
  const filters = document.createElement('div'); filters.className = 'inspection-filters';
  const searchLabel = text('label', 'Search modules'), search = document.createElement('input');
  search.id = 'inspection-search'; search.type = 'search'; search.maxLength = 200; search.autocomplete = 'off'; searchLabel.append(search);
  const kindLabel = text('label', 'Module group'), kind = document.createElement('select'); kind.id = 'inspection-group'; kindLabel.htmlFor = kind.id;
  for (const [value, label] of [['all', 'All modules'], ['ui', 'UI pages and components'], ['api', 'API endpoints'], ['support', 'Services and existing tests']]) {
    const option = text('option', label); option.value = value; kind.append(option);
  }
  const kindControl = document.createElement('div'); kindControl.append(kindLabel, kind);
  filters.append(searchLabel, kindControl);
  fragment.append(moduleMap(entries, selected => {
    search.value = ''; kind.value = selected; kind.dispatchEvent(new Event('change'));
  }), filters);
  const heading = text('h4', 'Matching modules'); heading.tabIndex = -1;
  const status = document.createElement('p'); status.id = 'inspection-module-status'; status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
  const list = document.createElement('ul'); list.id = 'inspection-modules';
  list.tabIndex = 0; list.setAttribute('aria-label', 'Matching module list');
  const controls = document.createElement('div'); controls.className = 'row-actions';
  const previous = text('button', 'Previous modules'), next = text('button', 'Next modules'); previous.type = next.type = 'button';
  controls.append(previous, next);
  fragment.append(heading, text('p', 'Bars compare saved check counts against the largest module in this plan. Not run and blocked are saved plan statuses, not observed outcomes.'), status, list, controls);
  let offset = 0;
  function render(focus = false) {
    const query = search.value.trim().toLowerCase();
    const matched = entries.filter(item => (kind.value === 'all' || group(item.module.kind) === kind.value) &&
      [item.module.name, item.module.source_path, item.module.route_path || ''].some(value => value.toLowerCase().includes(query)));
    list.replaceChildren();
    for (const item of matched.slice(offset, offset + 25)) {
      const module = item.module, li = document.createElement('li'), details = document.createElement('details');
      details.className = 'inspection-module';
      const summary = text('summary', module.source_path + ' · Saved checks: ' + item.tests.length); details.append(summary);
      details.append(text('p', kinds[module.kind] + ' · Confidence: ' + module.confidence + (module.route_path ? ' · Inferred path: ' + module.route_path : '')),
        text('p', module.evidence));
      const link = sourceLink(module.source_url, plan); if (link) details.append(link);
      else details.append(text('p', 'No verified pinned GitHub source link is available.'));
      let initialized = false;
      details.addEventListener('toggle', () => {
        if (!details.open || initialized) return; initialized = true;
        if (!item.tests.length) details.append(text('p', 'No saved check references this module. This does not establish whether its behavior is correct.'));
        for (const test of item.tests) {
          const check = document.createElement('section'); check.className = 'inspection-check';
          check.append(text('h5', test.title), Object.assign(text('p', test.test_id), {className: 'identity-stamp'}),
            text('p', test.kind.toUpperCase() + ' · ' + test.path + ' · Plan status: ' + test.status),
            text('p', 'Expectation basis: ' + test.expectation_basis), text('p', test.expectation));
          if (test.provenance) {
            check.append(text('p', 'Source: ' + test.provenance.source_path + ' · ' + test.provenance.locator));
            const citation = sourceLink(test.provenance.source_url, plan); if (citation) check.append(citation);
          }
          const full = document.createElement('details'); full.append(text('summary', 'Full saved definition'), text('pre', JSON.stringify(test, null, 2))); check.append(full); details.append(check);
        }
      });
      const count = text('p', 'Not run: ' + item.tests.filter(t => t.status === 'not_run').length + ' · Blocked: ' + item.tests.filter(t => t.status === 'blocked').length);
      const bar = document.createElement('div'); bar.className = 'inspection-bar'; bar.setAttribute('role', 'img');
      bar.setAttribute('aria-label', module.source_path + ': ' + item.tests.length + ' saved checks. ' + count.textContent);
      for (const state of ['not_run', 'blocked']) {
        const segment = document.createElement('span'); segment.className = 'inspection-' + state;
        segment.style.width = (item.tests.filter(t => t.status === state).length * 100 / maxChecks) + '%'; bar.append(segment);
      }
      li.append(details, bar, count); list.append(li);
    }
    status.textContent = matched.length ? 'Showing modules ' + (offset + 1) + '–' + Math.min(offset + 25, matched.length) + ' of ' + matched.length + ' matching modules.' : modules.length ? 'No modules match these filters.' : 'No modules were discovered in this saved plan.';
    previous.disabled = offset === 0; next.disabled = offset + 25 >= matched.length;
    if (focus) heading.focus();
  }
  search.addEventListener('input', () => { offset = 0; render(); }); kind.addEventListener('change', () => { offset = 0; render(); });
  previous.addEventListener('click', () => { offset = Math.max(0, offset - 25); render(true); });
  next.addEventListener('click', () => { offset += 25; render(true); });
  render(); target.replaceChildren(fragment);
}
