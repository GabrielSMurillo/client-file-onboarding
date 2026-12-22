const $ = (id) => document.getElementById(id);
const STATUS = {
  received: ['Queued', ''],
  needs_review: ['Needs review', 'warn'],
  approved: ['Loading', ''],
  loaded: ['Loaded', ''],
  dead_letter: ['Dead letter', 'bad'],
};
const EVENTS = {
  received: 'Received',
  needs_review: 'Needs review',
  approved: 'Approved',
  auto_approved: 'Approved by memory',
  attempt_failed: 'Attempt failed',
  loaded: 'Loaded',
  dead_letter: 'Dead letter',
  replayed: 'Replayed',
  duplicate_ignored: 'Duplicate ignored',
};

let config;
let selected = null;
let shown = ''; // Last rendered detail, so polling does not reset the form.
let timer;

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
      button.onclick = () =>
        act(button, async () => {
          const body = { sample: sample.id, fail_times: Number($('failure').value) };
          const result = await api('/api/files', body);
          select(result.id);
          if (!result.accepted) notify('Already received. The duplicate was ignored.');
        });
      return el('li', {}, button);
    }),
  );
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

function renderDetail(file) {
  const parts = [
    el('div', { className: 'title' }, el('h2', {}, file.name), tag(file.status)),
    el('p', {}, summary(file)),
  ];
  if (file.status === 'dead_letter') {
    const button = el('button', { className: 'primary' }, 'Replay file');
    button.onclick = () => act(button, () => api(`/api/files/${file.id}/replay`, {}));
    parts.push(
      el('div', { className: 'actions' }, button, el('span', {}, 'The failure is fixed before the replay.')),
    );
  }
  if (file.columns) {
    const { table, inputs } = mappingTable(file);
    parts.push(el('h3', {}, 'Column mapping'), table);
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
  if (file.quarantine.length) {
    parts.push(
      el('h3', {}, 'Quarantined rows'),
      el(
        'table',
        {},
        el('tbody', {}, ...file.quarantine.map((q) => el('tr', {}, el('td', {}, `Row ${q.row_number}`), el('td', {}, q.reasons.join('; '))))),
      ),
    );
  }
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
  parts.push(
    el('h3', {}, 'History'),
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
  $('detail').replaceChildren(...parts);
}

function summary(file) {
  if (file.status === 'needs_review') {
    const count = file.columns.filter((c) => c.review).length;
    if (!count) return 'Every column is clear. The first file from a client still needs your approval.';
    return `Columns that need a decision: ${count} of ${file.columns.length}. They are listed first.`;
  }
  return {
    received: 'Waiting for a worker.',
    approved: 'The worker is loading this file. Failed attempts are retried after a delay.',
    loaded: `${file.rows_loaded} rows loaded and ${file.rows_quarantined} quarantined, in one transaction.`,
    dead_letter: 'Every attempt failed, so the file was set aside. None of its rows were loaded.',
  }[file.status];
}

function renderIntro() {
  $('detail').replaceChildren(
    el('h2', {}, 'Try this'),
    el(
      'ol',
      { className: 'steps' },
      el('li', {}, 'Send clinic_a_january.csv and approve it. Four bad rows are quarantined and the rest load.'),
      el('li', {}, 'Send February. Only the two columns that changed need a decision.'),
      el('li', {}, 'Send March. It loads without a person, because its layout was already approved.'),
      el('li', {}, 'Choose “Fail every attempt”, send another clinic, then approve it. It ends as a dead letter with no partial rows, and you can replay it.'),
    ),
  );
}

async function refresh() {
  clearTimeout(timer);
  const overview = await api('/api/files');
  if (!overview.files.some((f) => f.id === selected)) selected = null;
  renderFiles(overview);
  if (selected) {
    const id = selected;
    const file = await api(`/api/files/${id}`);
    const next = JSON.stringify(file);
    if (id === selected && next !== shown) {
      const opened = !shown;
      shown = next;
      renderDetail(file);
      if (opened && matchMedia('(max-width: 860px)').matches) $('detail').scrollIntoView();
    }
  } else {
    renderIntro();
  }
  if (overview.files.some((f) => ['received', 'approved'].includes(f.status))) {
    clearTimeout(timer);
    timer = setTimeout(() => refresh().catch((e) => notify(e.message)), 500);
  }
}

$('reset').onclick = () => {
  workspace = newWorkspace();
  localStorage.setItem('workspace', workspace);
  select(null);
  refresh().catch((e) => notify(e.message));
};

(async () => {
  config = await api('/api/config');
  renderSamples();
  await refresh();
})().catch((error) => notify(error.message));
