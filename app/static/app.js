const $ = (id) => document.getElementById(id);
const STATUS = {
  received: ['Queued', ''],
  needs_review: ['Needs review', 'warn'],
  approved: ['Loading', ''],
  loaded: ['Loaded', ''],
  dead_letter: ['Set aside', 'bad'],
};
const EVENTS = {
  received: 'Received',
  needs_review: 'Needs review',
  approved: 'Approved',
  auto_approved: 'Approved by memory',
  attempt_failed: 'Attempt failed',
  loaded: 'Loaded',
  dead_letter: 'Dead letter queue',
  replayed: 'Replayed',
  duplicate_ignored: 'Duplicate ignored',
  redelivery_ignored: 'Redelivery ignored',
};

let config;
let selected = null;
let shown = ''; // Last rendered detail, so polling does not reset the form.
let timer;
let latest = { files: [], members: 0 };
const VIEWS = ['business', 'operations', 'engineering'];
// The view is in the address, so a link can open the page for one audience.
const viewFromAddress = () => (VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'business');
let view = viewFromAddress();
const BUILD = 'build'; // Value of `selected` while the file builder is open.
const recipe = { headers: 'spanish', dates: 'day_first', problems: ['impossible_date'], extra_column: false, month: 1 };

function newWorkspace() {
  // getRandomValues also works on plain http, unlike randomUUID.
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64;
  b[8] = (b[8] & 63) | 128;
  const hex = [...b].map((x) => x.toString(16).padStart(2, '0')).join('');
  return hex.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, '$1-$2-$3-$4-$5');
}
let workspace = localStorage.getItem('workspace') || newWorkspace();
localStorage.setItem('workspace', workspace);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null));
  return node;
}

async function api(path, body) {
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET',
    headers: { 'X-Workspace': workspace, 'Content-Type': 'application/json' },
    body: body && JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : 'The request failed.');
  }
  return data;
}

function notify(text) {
  $('notice').textContent = text;
  clearTimeout(notify.timer);
  notify.timer = setTimeout(() => ($('notice').textContent = ''), 5000);
}

async function act(button, work) {
  button.disabled = true;
  try {
    await work();
    await refresh();
  } catch (error) {
    notify(error.message);
  } finally {
    button.disabled = false;
  }
}

function tag(status) {
  const [text, tone] = STATUS[status];
  return el('span', { className: `tag ${tone}` }, text);
}

function renderSamples() {
  $('samples').replaceChildren(
    ...config.samples.map((sample) => {
      const button = el(
        'button',
        { className: 'row' },
        el('span', { className: 'name' }, sample.name),
        el('small', {}, `${sample.client}. ${sample.shows}`),
      );
      button.onclick = () => act(button, () => send({ sample: sample.id }));
      return el('li', {}, button);
    }),
  );
}

async function send(source, failTimes = Number($('failure').value)) {
  const result = await api('/api/files', { ...source, fail_times: failTimes });
  select(result.id);
  if (!result.accepted) notify('Already received. The duplicate was ignored.');
}

function setView(next) {
  view = next;
  shown = '';
  history.replaceState(null, '', `#${next}`);
  renderViews();
}

function renderViews() {
  for (const button of document.querySelectorAll('[data-view]')) {
    button.setAttribute('aria-pressed', String(button.dataset.view === view));
  }
}

function select(id) {
  selected = id;
  shown = '';
}

function renderFiles({ files, members }) {
  $('members').textContent = members ? `${members} members loaded` : '';
  $('reset').hidden = !files.length;
  $('files').replaceChildren(
    ...files.map((file) => {
      const counts =
        file.status === 'loaded'
          ? `${file.rows_loaded} loaded, ${file.rows_quarantined} quarantined`
          : file.client;
      const button = el(
        'button',
        { className: 'row', 'aria-current': String(file.id === selected) },
        el('span', { className: 'top' }, el('span', { className: 'name' }, file.name), tag(file.status)),
        el('small', {}, counts),
      );
      button.onclick = () => {
        select(file.id);
        refresh();
      };
      return el('li', {}, button);
    }),
  );
  if (!files.length) $('files').append(el('li', {}, el('p', {}, 'Nothing yet.')));
}

function options(select, values, current) {
  for (const [value, text] of values) {
    select.append(el('option', { value, selected: value === (current ?? '') }, text));
  }
  return select;
}

function label(target) {
  return target.replaceAll('_', ' ');
}

function mappingTable(file) {
  const editable = file.status === 'needs_review';
  const inputs = [];
  const rows = file.columns.map((column, index) => {
    const values = file.preview.map((row) => row[index]).filter(Boolean).slice(0, 2).join(', ');
    let decision;
    if (editable) {
      const target = options(
        el('select', { 'aria-label': `Target for ${column.header}` }),
        [['', 'Leave out'], ...config.targets.map((t) => [t, label(t)])],
        column.target,
      );
      const format = options(
        el('select', { 'aria-label': `Date format for ${column.header}` }),
        [['', 'Choose a format'], ...config.date_formats.map((f) => [f, f])],
        column.date_format,
      );
      const sync = () => (format.hidden = !config.date_targets.includes(target.value));
      target.onchange = sync;
      sync();
      inputs.push({ target, format });
      decision = el('td', {}, target, format);
    } else {
      decision = el('td', {}, column.target ? label(column.target) : 'Left out');
      if (column.date_format) decision.append(el('small', {}, column.date_format));
    }
    const why = { person: 'Chosen by a person.', model: 'Suggested by the model.' }[column.origin];
    return el(
      'tr',
      { className: column.review ? 'check' : '' },
      el('td', {}, el('strong', {}, column.header)),
      el('td', { className: 'values' }, values || 'empty'),
      decision,
      el('td', {}, el('small', {}, why ?? column.reason)),
    );
  });
  const table = el(
    'div',
    { className: 'scroll' },
    el(
      'table',
      {},
      el('thead', {}, el('tr', {}, ...['Client column', 'First values', 'Loads into', 'Why'].map((h) => el('th', {}, h)))),
      // Columns that need a decision come first. inputs keeps the file order.
      el('tbody', {}, ...rows.filter((r) => r.className), ...rows.filter((r) => !r.className)),
    ),
  );
  return { table, inputs };
}

function quarantineTable(file) {
  if (!file.quarantine.length) return [];
  const rows = file.quarantine.map((q) =>
    el('tr', {}, el('td', {}, `Row ${q.row_number}`), el('td', {}, q.reasons.join('; ').replaceAll('_', ' '))),
  );
  return [el('h3', {}, 'Rows held back'), el('table', {}, el('tbody', {}, ...rows))];
}

function replayAction(file) {
  if (file.status !== 'dead_letter') return [];
  const button = el('button', { className: 'primary' }, 'Fix the database and replay');
  button.onclick = () => act(button, () => api(`/api/files/${file.id}/replay`, {}));
  return [el('div', { className: 'actions' }, button)];
}

function tiles(items) {
  return el(
    'dl',
    { className: 'tiles' },
    ...items.map(([value, name]) => el('div', {}, el('dt', {}, name), el('dd', {}, String(value)))),
  );
}

function businessView(file) {
  const text = {
    received: 'The file arrived and is waiting its turn.',
    needs_review: 'The file is waiting for operations to confirm what each column means. No member data has changed.',
    approved: 'The file is being loaded.',
    loaded: file.rows_quarantined
      ? `${file.rows_loaded} members are ready to use. ${file.rows_quarantined} rows had errors, so they were held back instead of loading wrong data.`
      : `${file.rows_loaded} members are ready to use. No row had errors.`,
    dead_letter: 'The database failed, so the file was set aside. No member data changed, and the client does not need to send it again.',
  }[file.status];
  const parts = [el('p', { className: 'lead' }, text)];
  if (file.status === 'needs_review') {
    const button = el('button', { className: 'primary' }, 'See what operations sees');
    button.onclick = () => act(button, async () => setView('operations'));
    parts.push(el('div', { className: 'actions' }, button));
  }
  parts.push(...quarantineTable(file));
  const { totals, members } = latest;
  if (totals.files_loaded) {
    parts.push(
      el('h3', {}, 'All files so far'),
      tiles([
        [members, 'Members ready'],
        [totals.rows_held, 'Rows held back'],
        [`${totals.columns - totals.columns_asked} of ${totals.columns}`, 'Columns understood without asking'],
      ]),
    );
  }
  return parts;
}

function operationsView(file) {
  const parts = [el('p', {}, summary(file)), ...replayAction(file)];
  if (file.columns) {
    const { table, inputs } = mappingTable(file);
    parts.push(el('h3', {}, 'What each column means'), table);
    if (file.status === 'needs_review') {
      const problem = el('span', { className: 'problem', role: 'alert' });
      const button = el('button', { className: 'primary' }, 'Approve and load');
      button.onclick = () =>
        act(button, async () => {
          problem.textContent = '';
          const columns = inputs.map(({ target, format }) => ({
            target: target.value || null,
            date_format: format.hidden ? null : format.value || null,
          }));
          try {
            await api(`/api/files/${file.id}/approve`, { columns });
          } catch (error) {
            problem.textContent = error.message;
          }
        });
      parts.push(el('div', { className: 'actions' }, button, problem));
    }
  }
  parts.push(...quarantineTable(file));
  if (file.members.length) {
    const keys = Object.keys(file.members[0]);
    parts.push(
      el('h3', {}, 'First loaded members'),
      el(
        'div',
        { className: 'scroll' },
        el(
          'table',
          {},
          el('thead', {}, el('tr', {}, ...keys.map((k) => el('th', {}, label(k))))),
          el('tbody', {}, ...file.members.map((m) => el('tr', {}, ...keys.map((k) => el('td', {}, m[k] ?? ''))))),
        ),
      ),
    );
  }
  return parts;
}

function engineeringView(file) {
  const parts = [el('p', {}, summary(file)), ...replayAction(file)];
  if (file.status === 'loaded') {
    const button = el('button', {}, 'Deliver the same message again');
    button.onclick = () =>
      act(button, async () => {
        await api(`/api/files/${file.id}/redeliver`, {});
        await new Promise((done) => setTimeout(done, 300));
      });
    parts.push(
      el('div', { className: 'actions' }, button, el('span', {}, 'Queues can deliver twice. The second delivery must change nothing.')),
    );
  }
  parts.push(
    el('h3', {}, 'Event log'),
    el(
      'ul',
      { className: 'events' },
      ...file.events.map((event) =>
        el(
          'li',
          {},
          el('time', { dateTime: event.at }, new Date(event.at).toLocaleTimeString([], { hour12: false })),
          el('span', { className: ['attempt_failed', 'dead_letter'].includes(event.kind) ? 'bad' : '' }, EVENTS[event.kind]),
          el('span', {}, event.detail),
        ),
      ),
    ),
  );
  if (file.columns) {
    const shapes = file.columns.map((c) => ({ header: c.header, decided_by: c.origin, ...c.profile }));
    parts.push(
      el('h3', {}, 'What the mapper knows about each column'),
      el('p', {}, 'Statistics only. If a language model is enabled, it receives these and the headers, never the values.'),
      el('pre', { tabIndex: 0 }, shapes.map((shape) => JSON.stringify(shape)).join('\n')),
    );
  }
  return parts;
}

function renderDetail(file) {
  const parts = { business: businessView, operations: operationsView, engineering: engineeringView }[view](file);
  $('detail').replaceChildren(
    el('div', { className: 'title' }, el('h2', {}, file.name), tag(file.status)),
    ...parts,
  );
}

function summary(file) {
  if (file.status === 'needs_review') {
    const count = file.columns.filter((c) => c.review).length;
    if (!count) return 'Every column is clear. The first file from a client still needs approval.';
    return `Columns that need a decision: ${count} of ${file.columns.length}. They are listed first.`;
  }
  return {
    received: 'Waiting for a worker.',
    approved: 'The worker is loading this file. Failed attempts are retried after a delay.',
    loaded: `${file.rows_loaded} rows loaded and ${file.rows_quarantined} held back, in one transaction.`,
    dead_letter: 'Every attempt failed, so the file was set aside. None of its rows were loaded.',
  }[file.status];
}

function field(name, control) {
  return el('label', {}, name, control);
}

function choice(key, values) {
  const control = options(el('select'), values, String(recipe[key]));
  control.onchange = () => {
    recipe[key] = key === 'month' ? Number(control.value) : control.value;
    preview();
  };
  return control;
}

function check(text, checked, change) {
  const box = el('input', { type: 'checkbox', checked });
  box.onchange = () => {
    change(box.checked);
    preview();
  };
  return el('label', { className: 'check' }, box, text);
}

async function preview() {
  try {
    const asked = JSON.stringify(recipe);
    const { lines, rows } = await api('/api/preview', recipe);
    // Ignore an answer that arrives after another change.
    if (selected !== BUILD || asked !== JSON.stringify(recipe)) return;
    $('preview').textContent = lines.join('\n');
    $('preview-title').textContent = `Your file: first ${lines.length - 1} of ${rows} rows`;
  } catch (error) {
    notify(error.message);
  }
}

function renderBuilder() {
  const problems = [
    ['impossible_date', 'An impossible date'],
    ['missing_id', 'A missing member ID'],
    ['repeated_id', 'The same member twice'],
    ['broken_email', 'A broken email'],
  ].map(([key, text]) =>
    check(text, recipe.problems.includes(key), (on) => {
      recipe.problems = recipe.problems.filter((p) => p !== key).concat(on ? key : []);
    }),
  );
  const button = el('button', { className: 'primary' }, 'Send this file');
  button.onclick = () => act(button, () => send({ recipe }));
  $('detail').replaceChildren(
    el('h2', {}, 'Build your own messy file'),
    el('p', {}, 'Play the client. Send month 1, approve it, then change something in month 2 and see what the system asks.'),
    el(
      'div',
      { className: 'form' },
      field('Column names', choice('headers', [['english', 'English'], ['spanish', 'Spanish'], ['abbreviated', 'Old system codes'], ['meaningless', 'Meaningless: Col 1, Col 2…']])),
      field('Dates', choice('dates', [['month_first', 'Month first: 12/31/2026'], ['day_first', 'Day first: 31/12/2026'], ['year_first', 'Year first: 2026-12-31'], ['ambiguous', 'Impossible to tell: 05/06/2026']])),
      field('Month', choice('month', Array.from({ length: 12 }, (_, i) => [String(i + 1), String(i + 1)]))),
    ),
    el('fieldset', {}, el('legend', {}, 'Mistakes to include'), ...problems),
    check('Add a column nobody expects', recipe.extra_column, (on) => (recipe.extra_column = on)),
    el('div', { className: 'actions' }, button),
    el('h3', { id: 'preview-title' }, 'Your file'),
    el('pre', { id: 'preview', tabIndex: 0 }),
  );
  preview();
}

function tourStep() {
  const status = (name) => latest.files.find((f) => f.name === name)?.status;
  const receive = (sample, failTimes = 0) => async () => {
    setView('business');
    await send({ sample }, failTimes);
  };
  const open = (name, next) => async () => {
    setView(next);
    select(latest.files.find((f) => f.name === name).id);
  };
  const [jan, feb, mar, spanish] = ['clinic_a_january.csv', 'clinic_a_february.csv', 'clinic_a_march.csv', 'clinica_b_afiliados.csv'];
  const review = (name, number, title, text) => {
    const there = view === 'operations' && latest.files.find((f) => f.name === name).id === selected;
    return there
      ? [number, title, `${text} Press “Approve and load” below the table.`]
      : [number, title, text, 'Go to the review', open(name, 'operations')];
  };
  const busy = ['received', 'approved'];

  if (!status(jan)) return [1, 'A new client sends its member list', 'Every client names its columns differently. Someone usually has to fix the file by hand.', 'Receive the file', receive('a-january')];
  if (status(jan) === 'received') return [1, 'Reading the first file', 'The system is working out what each column means.'];
  if (status(jan) === 'needs_review') return review(jan, 2, 'A person confirms the first file', 'The system worked out what each column means, but nothing loads until operations agrees.');
  if (status(jan) === 'approved') return [2, 'Loading January', 'Good rows load together. Rows with errors are held back.'];
  if (!status(feb)) return [3, 'A month later, the client changes its format', 'January is loaded and its bad rows were held back. In February, one column has a new name and another is new.', 'Receive February', receive('a-february')];
  if (status(feb) === 'received') return [3, 'Reading February', 'It compares the new layout with the one approved in January.'];
  if (status(feb) === 'needs_review') return review(feb, 4, 'It asks only about what changed', 'The other columns were approved in January, so there are just two decisions left.');
  if (status(feb) === 'approved') return [4, 'Loading February', 'Your decisions are saved for the next file from this client.'];
  if (!status(mar)) return [5, 'March arrives in the same format', 'The system has learned this client. Watch what happens without anyone touching it.', 'Receive March', receive('a-march')];
  if (busy.includes(status(mar))) return [5, 'March is loading alone', 'Every column was already approved, so nobody has to review it.'];
  if (!status(spanish)) return [6, 'Now something breaks', 'March loaded alone. Next, a file in Spanish arrives while the database is failing.', 'Receive a file during a failure', receive('b', 5)];
  if (status(spanish) === 'received') return [6, 'Reading the Spanish file', 'The headers are new, but the values help to recognize them.'];
  if (status(spanish) === 'needs_review') return review(spanish, 7, 'Approve it, and watch it fail', 'It understood the Spanish columns. The database will fail halfway through the load.');
  if (status(spanish) === 'approved') {
    return view === 'engineering'
      ? [8, 'It retries on its own', 'Each failed attempt is undone completely, then tried again after a longer wait.']
      : [8, 'It retries on its own', 'Each failed attempt is undone completely, then tried again after a longer wait.', 'Watch the retries', open(spanish, 'engineering')];
  }
  if (status(spanish) === 'dead_letter') return [9, 'Nothing was half-loaded', 'After five attempts the file was set aside, intact. Once the database is fixed, one click loads it.', 'Fix it and replay', async () => {
      await open(spanish, 'engineering')();
      await api(`/api/files/${selected}/replay`, {});
      await new Promise((done) => setTimeout(done, 300));
    }];
  return [10, 'Your turn', 'Make a file as messy as you like and see how the system reacts.', 'Build a messy file', async () => select(BUILD)];
}

function renderTour() {
  const closed = localStorage.getItem('tour') === 'closed';
  $('tour').hidden = closed;
  $('tour-open').hidden = !closed;
  if (closed) return;
  const [number, title, text, action, work] = tourStep();
  // Skip an unchanged step, so polling does not repeat it to screen readers.
  const key = JSON.stringify([number, text, action, selected, view]);
  if (key === renderTour.key) return;
  renderTour.key = key;
  const close = el('button', { className: 'quiet' }, 'Close the tour');
  close.onclick = () => {
    localStorage.setItem('tour', 'closed');
    renderTour.key = '';
    renderTour();
  };
  let button = null;
  if (action) {
    button = el('button', { className: 'primary' }, action);
    button.onclick = () => act(button, work);
  }
  $('tour').replaceChildren(
    el('progress', { max: 10, value: number, 'aria-label': `Step ${number} of 10` }),
    el('div', {}, el('h2', {}, title), el('p', {}, text)),
    el('div', { className: 'tour-actions' }, button, close),
  );
}

function renderIntro() {
  const text = {
    business: 'How many members are ready, what was held back, and why.',
    operations: 'What each column means, which ones need a decision, and which rows to send back to the client.',
    engineering: 'Every attempt, retry and duplicate, and what the mapper knows about the data.',
  };
  $('detail').replaceChildren(
    el('h2', {}, 'One file, three points of view'),
    el('p', {}, 'Send a file, then switch between the views above.'),
    el('dl', { className: 'views' }, ...VIEWS.flatMap((name) => [el('dt', {}, name[0].toUpperCase() + name.slice(1)), el('dd', {}, text[name])])),
  );
}

async function refresh() {
  clearTimeout(timer);
  const overview = await api('/api/files');
  latest = overview;
  if (selected !== BUILD && !overview.files.some((f) => f.id === selected)) selected = null;
  renderFiles(overview);
  renderTour();
  const opened = !shown;
  if (selected === BUILD) {
    if (opened) renderBuilder();
    shown = BUILD;
  } else if (selected) {
    const [id, wanted] = [selected, view];
    const file = await api(`/api/files/${id}`);
    const next = JSON.stringify([file, overview.totals]);
    // The visitor may have moved on while the request was running.
    if (id !== selected || wanted !== view) return refresh();
    if (next !== shown) {
      shown = next;
      renderDetail(file);
    }
  } else {
    renderIntro();
  }
  if (opened && selected && matchMedia('(max-width: 860px)').matches) {
    // The tour, when open, sits just above the file.
    ($('tour').hidden ? document.querySelector('nav') : $('tour')).scrollIntoView();
  }
  if (overview.files.some((f) => ['received', 'approved'].includes(f.status))) {
    clearTimeout(timer);
    timer = setTimeout(() => refresh().catch((e) => notify(e.message)), 500);
  }
}

for (const button of document.querySelectorAll('[data-view]')) {
  button.onclick = () => {
    setView(button.dataset.view);
    refresh().catch((e) => notify(e.message));
  };
}
window.onhashchange = () => {
  setView(viewFromAddress());
  refresh().catch((e) => notify(e.message));
};
$('build').onclick = () => {
  select(BUILD);
  refresh().catch((e) => notify(e.message));
};
$('tour-open').onclick = () => {
  localStorage.removeItem('tour');
  renderTour();
};

$('reset').onclick = () => {
  workspace = newWorkspace();
  localStorage.setItem('workspace', workspace);
  select(null);
  refresh().catch((e) => notify(e.message));
};

(async () => {
  config = await api('/api/config');
  renderSamples();
  renderViews();
  await refresh();
})().catch((error) => notify(error.message));
