// The Drivers landing page: /drivers?system=

import { $, $$, esc, getJSON, pts, toast } from './ui.js';

const params = new URLSearchParams(window.location.search);

function formatValue(value, unit) {
    if (value === null || value === undefined) return '—';
    if (unit === 'percent') return `${(Number(value) * 100).toFixed(1)}%`;
    if (unit === 'points') return pts(Number.isInteger(value) ? value : Math.round(value * 100) / 100);
    return String(value);
}

function extraText(board, row) {
    if (row.extra === undefined || row.extra === null) return '';
    if (board.group === 'season' || board.group === 'streaks') return board.group === 'streaks' ? `from ${row.extra}` : String(row.extra);
    if (board.key === 'teammate_rate' || board.key === 'teammate_grid_rate') return `${row.extra} races`;
    return `${row.extra} starts`;
}

function boardCard(board, system) {
    const rescored = system !== 'official';
    const rows = board.rows.map((row) => {
        const official = rescored && row.official !== undefined && row.official !== null && row.official !== row.value
            ? `<span class="board-official" title="Official figure">${esc(formatValue(row.official, board.unit))}</span>`
            : '';
        const extra = extraText(board, row);
        return `<li class="${row.rank === 1 ? 'top' : ''}">
            <span class="board-rank">${row.rank}</span>
            <a class="board-name" href="/drivers/${encodeURIComponent(row.ref)}?system=${encodeURIComponent(system)}">${esc(row.name)}</a>
            <span class="board-extra">${esc(extra)}</span>
            <span class="board-value">${esc(formatValue(row.value, board.unit))}${official}</span>
        </li>`;
    }).join('');
    return `<article class="panel board">
        <div class="panel-body">
            <h3>${esc(board.title)}</h3>
            ${rows ? `<ol class="board-list">${rows}</ol>` : '<p class="fine">No qualifying drivers.</p>'}
        </div>
    </article>`;
}

async function load(system) {
    $('#recordsLoading').hidden = false;
    let data;
    try {
        data = await getJSON(`/api/driver-records?system=${encodeURIComponent(system)}`);
    } catch (err) {
        $('#recordsLoading').hidden = true;
        toast(`Couldn’t load the records: ${err.message}`, 'danger');
        return;
    }
    const select = $('#recordsSystem');
    if (select.options.length <= 1) {
        select.innerHTML = data.systems.map((s) => `<option value="${esc(s.key)}">${esc(s.name)}</option>`).join('');
    }
    select.value = data.system;

    $('#recordsSpan').textContent = `${data.first_year}–${data.last_year}`;
    $('#recordsTitle').textContent = data.system === 'official' ? 'All-time records' : 'All-time records, rescored';
    $('#recordsLead').textContent = data.system === 'official'
        ? 'Every race since 1950, as the points were actually awarded.'
        : `Every season since ${data.first_year} replayed under ${data.system_name}. The official figure sits beside any record it changes.`;

    $$('.record-group').forEach((group) => {
        const boards = data.boards.filter((b) => b.group === group.dataset.group);
        $('.board-grid', group).innerHTML = boards.map((b) => boardCard(b, data.system)).join('');
    });
    $('#recordsLoading').hidden = true;
    $('#recordsBody').hidden = false;
}

async function initSearch() {
    let drivers = [];
    try {
        drivers = (await getJSON('/api/drivers')).drivers || [];
    } catch {
        return; // the search box is a convenience; the records still work
    }
    const byName = new Map(drivers.map((d) => [`${d.forename} ${d.surname}`, d.driverId]));
    $('#driverOptions').innerHTML = [...byName.keys()].map((name) => `<option value="${esc(name)}"></option>`).join('');
    const go = () => {
        const id = byName.get($('#driverSearch').value.trim());
        if (id !== undefined) window.location.href = `/drivers/${id}?system=${encodeURIComponent($('#recordsSystem').value)}`;
    };
    $('#driverSearch').addEventListener('change', go);
    $('#driverSearch').addEventListener('keydown', (event) => { if (event.key === 'Enter') go(); });
}

$('#recordsSystem').addEventListener('change', () => {
    const system = $('#recordsSystem').value;
    const next = new URLSearchParams(window.location.search);
    next.set('system', system);
    history.replaceState(null, '', `/drivers?${next}`);
    load(system);
});

load(params.get('system') || 'official');
initSearch();
