// The Constructors landing page: /constructors?system=

import { $, $$, esc, getJSON, pts, toast } from './ui.js';

const params = new URLSearchParams(window.location.search);
let systemNow = params.get('system') || 'official';
let teams = [];

function formatValue(value, unit) {
    if (value === null || value === undefined) return '—';
    if (unit === 'percent') return `${(Number(value) * 100).toFixed(1)}%`;
    if (unit === 'points') return pts(Number.isInteger(value) ? value : Math.round(value * 100) / 100);
    return String(value);
}

function extraText(board, row) {
    if (row.extra === undefined || row.extra === null) return '';
    return board.group === 'season' ? String(row.extra) : `${row.extra} races`;
}

const teamLink = (ref, system) => `/constructors/${encodeURIComponent(ref)}?system=${encodeURIComponent(system)}`;

function boardCard(board, system) {
    const rescored = system !== 'official';
    const rows = board.rows.map((row) => {
        const official = rescored && row.official !== undefined && row.official !== null && row.official !== row.value
            ? `<span class="board-official" title="Official figure">${esc(formatValue(row.official, board.unit))}</span>`
            : '';
        return `<li class="${row.rank === 1 ? 'top' : ''}">
            <span class="board-rank">${row.rank}</span>
            <a class="board-name" href="${teamLink(row.ref, system)}"><span class="team-dot" style="background:${esc(row.color)}"></span>${esc(row.name)}</a>
            <span class="board-extra">${esc(extraText(board, row))}</span>
            <span class="board-value">${esc(formatValue(row.value, board.unit))}${official}</span>
        </li>`;
    }).join('');
    return `<article class="panel board">
        <div class="panel-body">
            <h3>${esc(board.title)}</h3>
            ${rows ? `<ol class="board-list">${rows}</ol>` : '<p class="fine">No qualifying teams.</p>'}
        </div>
    </article>`;
}

function renderTeamGrid() {
    $('#teamGrid').innerHTML = teams.map((t) => `<a class="team-card" href="${teamLink(t.ref, systemNow)}">
        <span class="team-dot" style="background:${esc(t.color || '#6B7280')}"></span>
        <span class="team-card-name">${esc(t.name)}</span>
        <span class="team-card-meta">${t.first_year === t.last_year ? t.first_year : `${t.first_year}–${t.last_year}`} · ${t.races} races</span>
    </a>`).join('');
}

async function load(system) {
    systemNow = system;
    $('#recordsLoading').hidden = false;
    let data;
    try {
        data = await getJSON(`/api/constructor-records?system=${encodeURIComponent(system)}`);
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
        ? 'Every team since 1950, with the constructors’ championship as it was actually awarded.'
        : `Every season since ${data.first_year} replayed under ${data.system_name}, every car counting. The official figure sits beside any record it changes.`;

    $$('.record-group').forEach((group) => {
        const boards = data.boards.filter((b) => b.group === group.dataset.group);
        $('.board-grid', group).innerHTML = boards.map((b) => boardCard(b, data.system)).join('');
    });
    renderTeamGrid();
    $('#recordsLoading').hidden = true;
    $('#recordsBody').hidden = false;
}

async function initTeams() {
    try {
        teams = (await getJSON('/api/constructors')).constructors || [];
    } catch {
        return; // the search box and grid are conveniences; the records still work
    }
    const byName = new Map(teams.map((t) => [t.name, t.ref]));
    $('#teamOptions').innerHTML = teams.map((t) => `<option value="${esc(t.name)}">${t.first_year}–${t.last_year}</option>`).join('');
    const go = () => {
        const ref = byName.get($('#teamSearch').value.trim());
        if (ref !== undefined) window.location.href = teamLink(ref, $('#recordsSystem').value);
    };
    $('#teamSearch').addEventListener('change', go);
    $('#teamSearch').addEventListener('keydown', (event) => { if (event.key === 'Enter') go(); });
    renderTeamGrid();
}

$('#recordsSystem').addEventListener('change', () => {
    const system = $('#recordsSystem').value;
    const next = new URLSearchParams(window.location.search);
    next.set('system', system);
    history.replaceState(null, '', `/constructors?${next}`);
    load(system);
});

load(systemNow);
initTeams();
