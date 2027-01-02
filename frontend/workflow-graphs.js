const text = (tag, value) => Object.assign(document.createElement(tag), {textContent: value});
const group = kind => ['page', 'component'].includes(kind) ? 'ui' : kind === 'api_endpoint' ? 'api' : 'support';

export function moduleMap(entries, selectGroup) {
  const section = document.createElement('section'); section.className = 'module-map';
  section.append(text('h4', 'Module map'), text('p', 'Recognized modules and their saved checks. Choose a group to filter the module list. These are definitions, not execution results.'));
  const canvas = document.createElement('div'); canvas.className = 'graph-canvas';
  canvas.tabIndex = 0; canvas.setAttribute('role', 'region');
  canvas.setAttribute('aria-label', 'Module map diagram; scroll horizontally on small screens');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 660 300'); svg.setAttribute('role', 'img');
  const groups = [['ui', 'UI pages & components'], ['api', 'API endpoints'], ['support', 'Services & existing tests']];
  const counts = groups.map(([id]) => entries.filter(item => group(item.module.kind) === id));
  svg.setAttribute('aria-label', counts.map((items, index) => groups[index][1] + ': ' + items.length + ' modules, ' + items.reduce((sum, item) => sum + item.tests.length, 0) + ' saved checks').join('. '));
  function shape(tag, attrs, value) {
    const node = document.createElementNS(svg.namespaceURI, tag);
    for (const [key, val] of Object.entries(attrs)) node.setAttribute(key, val);
    if (value !== undefined) node.textContent = value;
    svg.append(node); return node;
  }
  for (let index = 0; index < groups.length; index++) {
    const y = 15 + index * 100, items = counts[index];
    shape('path', {d: 'M215 150 C260 150 265 ' + (y + 35) + ' 315 ' + (y + 35), class: 'map-edge'});
    shape('rect', {x:315, y, width:325, height:70, rx:10, class:'map-node'});
    shape('text', {x:335, y:y + 27, class:'map-title'}, groups[index][1]);
    shape('text', {x:335, y:y + 51, class:'map-count'}, items.length + ' modules · ' + items.reduce((sum, item) => sum + item.tests.length, 0) + ' saved checks');
  }
  shape('rect', {x:15, y:115, width:200, height:70, rx:10, class:'map-root'});
  shape('text', {x:35, y:144, class:'map-root-title'}, 'Repository');
  shape('text', {x:35, y:167, class:'map-root-count'}, entries.length + ' recognized modules');
  canvas.append(svg); section.append(canvas);
  const controls = document.createElement('div'); controls.className = 'row-actions';
  for (const [index, [id, label]] of groups.entries()) {
    const button = text('button', label + ' (' + counts[index].length + ')'); button.type = 'button';
    button.addEventListener('click', () => selectGroup(id)); controls.append(button);
  }
  section.append(controls);
  if (!entries.length) section.append(text('p', 'No modules were recognized by this plan. This is a discovery limitation, not evidence that the repository has no behavior.'));
  return section;
}

export function outcomeChart(outcomes) {
  const section = document.createElement('section'); section.className = 'outcome-chart';
  section.append(text('h5', 'Recorded outcome breakdown'));
  if (!outcomes.length) {
    section.append(text('p', 'No recorded test outcomes for this attempt.')); return section;
  }
  const bar = document.createElement('div'); bar.className = 'outcome-chart-bar';
  bar.setAttribute('aria-hidden', 'true');
  const values = document.createElement('dl');
  for (const state of ['passed', 'failed', 'skipped']) {
    const count = outcomes.filter(item => item.status === state).length;
    const piece = document.createElement('span'); piece.className = 'chart-' + state;
    piece.style.width = (count * 100 / outcomes.length) + '%'; bar.append(piece);
    const value = document.createElement('div'); value.append(text('dt', state), text('dd', count)); values.append(value);
  }
  section.append(bar, values, text('p', 'Counts reflect this saved attempt only. Missing outcomes are not passes.'));
  return section;
}
