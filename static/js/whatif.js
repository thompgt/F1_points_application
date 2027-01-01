// What-if view: take drivers off the grid and re-run the season.

import { $, esc, loadingHtml, movement, postJSON, pts, signed, toast } from './ui.js';
import { renderFigure } from './charts.js';

let drivers = [];
let excluded = new Set();
let ctx = { season: null, pointsArray: null, realChampions: [], colorFor: () => '#33373F' };
let lastResult = null;

/** Called whenever the season or the points system changes. */
export function setContext(next) {
    ctx = { ...ctx, ...next };
}

export function setDrivers(list) {
    drivers = list;
    excluded = new Set();
    lastResult = null;
    $('#whatIfSearch').value = '';
    renderList();
    renderChips();
    $('#whatIfResults').innerHTML = '';
}

function nameOf(id) {
    const d = drivers.find((x) => Number(x.driverId) === id);
    return d ? `${d.forename} ${d.surname}` : `Driver ${id}`;
}

function renderList() {
    const filter = $('#whatIfSearch').value.trim().toLowerCase();
    const shown = drivers.filter((d) => `${d.forename} ${d.surname} ${d.code || ''}`.toLowerCase().includes(filter));
    $('#whatIfList').innerHTML = shown.length
        ? shown.map((d) => {
            const id = Number(d.driverId);
            return `<label><input type="checkbox" value="${id}"${excluded.has(id) ? ' checked' : ''}>
                <span>${esc(d.forename)} ${esc(d.surname)}</span><span class="code">${esc(d.code || '')}</span></label>`;
        }).join('')
        : '<p class="fine">No driver matches.</p>';
}

function renderChips() {
    const count = excluded.size;
    $('#whatIfSummary').textContent = count ? `${count} driver${count > 1 ? 's' : ''} off the grid` : 'Choose drivers to remove';
    $('#whatIfChips').innerHTML = count
        ? [...excluded].map((id) => `<span class="chip">${esc(nameOf(id))}<button type="button" data-remove="${id}" aria-label="Put ${esc(nameOf(id))} back on the grid">×</button></span>`).join('')
        : '<span class="fine">Everyone races. Remove at least one driver to see the season without them.</span>';
    $('#whatIfRun').disabled = count === 0;
}

function presetTop(n) {
    const ids = ctx.realChampions.slice(0, n)
        .map((row) => drivers.find((d) => d.surname === row.surname && d.forename === row.forename))
        .filter(Boolean)
        .map((d) => Number(d.driverId));
    if (!ids.length) {
        toast('No official standings to pick from for this season.', 'warning');
        return;
    }
    excluded = new Set(ids);
    renderList();
    renderChips();
}

export function initWhatIf() {
    $('#whatIfSearch').addEventListener('input', renderList);
    $('#whatIfList').addEventListener('change', (event) => {
        const id = Number(event.target.value);
        if (event.target.checked) excluded.add(id); else excluded.delete(id);
        renderChips();
    });
    $('#whatIfChips').addEventListener('click', (event) => {
        const id = event.target.dataset?.remove;
        if (!id) return;
        excluded.delete(Number(id));
        renderList();
        renderChips();
    });
    $('#whatIfChampion').addEventListener('click', () => presetTop(1));
    $('#whatIfTop2').addEventListener('click', () => presetTop(2));
    $('#whatIfClear').addEventListener('click', () => { excluded = new Set(); renderList(); renderChips(); });
    $('#whatIfRun').addEventListener('click', run);
    $('#whatIfResults').addEventListener('change', (event) => {
        if (event.target.id === 'whatIfRace') renderRace(Number(event.target.value));
    });
    $('#whatIfResults').addEventListener('click', (event) => {
        const pick = event.target.closest('[data-pick-race]');
        if (!pick) return;
        const select = $('#whatIfRace');
        select.value = pick.dataset.pickRace;
        renderRace(Number(select.value));
        select.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
}

async function run() {
    $('#whatIfPicker').open = false;
    const box = $('#whatIfResults');
    box.innerHTML = loadingHtml('Re-running the season without them…');
    try {
        const resp = await postJSON('/api/what-if-standings', {
            season_year: Number(ctx.season),
            excluded_driver_ids: [...excluded],
            points_system: ctx.pointsArray,
        });
        lastResult = await resp.json();
        renderResults(lastResult);
    } catch (err) {
        box.innerHTML = '';
        toast(`What-if failed: ${err.message}`, 'danger');
    }
}

function renderResults(data) {
    const standings = data.what_if_standings || [];
    const champ = standings[0];
    if (!champ) {
        $('#whatIfResults').innerHTML = '<p class="empty">Nobody scored once those drivers were removed.</p>';
        return;
    }
    const second = standings[1];
    const removed = (data.excluded_drivers || []).map((d) => d.name).join(', ');
    const changedRaces = (data.races_summary || []).filter((r) => r.winner_changed).length;

    // An unfinished season has a leader, not a champion.
    const title = data.season_complete === false ? ['still leads', 'takes the lead'] : ['is still champion', 'becomes champion'];
    const verdict = champ.orig_position === 1 ? title[0] : title[1];

    const rows = standings.map((row, i) => {
        const move = movement(row.orig_position, row.Position);
        return `<tr${i === 0 ? ' class="leader"' : ''}>
            <td class="num pos">${row.Position}</td>
            <td><span class="delta ${move.cls}" aria-label="${move.label}">${move.text}</span></td>
            <td class="who"><span class="team-dot" style="background:${esc(ctx.colorFor(row.constructor_name))}" aria-hidden="true"></span>${esc(row.forename)} ${esc(row.surname)}</td>
            <td>${esc(row.constructor_name || '')}</td>
            <td class="num">${pts(row.orig_points)}</td>
            <td class="num pts">${pts(row.adjusted_points)}</td>
            <td class="num">${signed(row.points_delta)}</td>
            <td class="num">${row.what_if_wins ?? 0}</td>
            <td class="num">${row.what_if_podiums ?? 0}</td>
        </tr>`;
    }).join('');

    const raceOptions = (data.races_summary || []).map((r) =>
        `<option value="${r.raceId}">R${esc(r.round ?? '?')} · ${esc(r.name)}${r.winner_changed ? ' · new winner' : ''}</option>`).join('');

    const summaryRows = (data.races_summary || []).map((r) => `
        <tr>
            <td class="num">R${esc(r.round ?? '?')}</td>
            <td><button type="button" class="btn btn-sm btn-ghost" data-pick-race="${r.raceId}">${esc(r.name)}</button></td>
            <td>${cell(r.pole_sitter, r.original_pole_sitter, r.pole_changed)}</td>
            <td>${cell(r.what_if_winner, r.original_winner, r.winner_changed)}</td>
            <td>${cell(r.what_if_p2, r.original_p2, r.p2_changed)}</td>
            <td>${cell(r.what_if_p3, r.original_p3, r.p3_changed)}</td>
        </tr>`).join('');

    $('#whatIfResults').innerHTML = `
    <section class="verdict" aria-label="What-if result">
        <div class="verdict-copy">
            <div class="tag-row"><span class="tag tag-alert">Without ${esc(removed)}</span><span class="tag-meta">${esc(ctx.season)} · ${esc(data.points_system_name)}</span></div>
            <h1>${esc(champ.surname)} ${verdict}</h1>
            <p>${esc(champ.forename)} ${esc(champ.surname)} ${data.season_complete === false ? 'has' : 'finishes on'} ${pts(champ.adjusted_points)}${second ? `, ${pts(champ.adjusted_points - second.adjusted_points)} ahead of ${esc(second.surname)}` : ''}. ${changedRaces} race${changedRaces === 1 ? '' : 's'} get a new winner.</p>
        </div>
    </section>
    <section class="panel"><div class="panel-body">
        <h2>New top ten, round by round</h2>
        <div id="whatIfChart" class="chart tall"></div>
    </div></section>
    <section class="panel">
        <div class="panel-head"><h2>What-if championship</h2></div>
        <div class="table-scroll"><table class="data-table">
            <thead><tr><th class="num">Pos</th><th>±</th><th>Driver</th><th>Team</th><th class="num">Before</th><th class="num">Now</th><th class="num">Change</th><th class="num">Wins</th><th class="num">Podiums</th></tr></thead>
            <tbody>${rows}</tbody></table></div>
    </section>
    <section class="panel"><div class="panel-body">
        <div class="panel-head"><h2>One race</h2>
            <div class="field" style="flex:0 1 360px"><label for="whatIfRace">Grand prix</label><select id="whatIfRace">${raceOptions}</select></div>
        </div>
        <div id="whatIfRaceNotice" class="notice"></div>
        <div id="whatIfRaceTable"></div>
    </div></section>
    <section class="panel">
        <div class="panel-head"><h2>Every race</h2><span class="fine">Names marked * moved up into that place.</span></div>
        <div class="table-scroll"><table class="data-table">
            <thead><tr><th class="num">Rnd</th><th>Grand prix</th><th>Pole</th><th>Winner</th><th>P2</th><th>P3</th></tr></thead>
            <tbody>${summaryRows}</tbody></table></div>
    </section>`;

    renderFigure('whatIfChart', data.battle_chart, { height: 460 });
    const first = data.races_summary?.[0];
    if (first) renderRace(first.raceId);
}

function cell(name, original, changed) {
    if (!name || name === 'None' || name === 'N/A') return '<span class="fine">—</span>';
    const was = changed && original && !['Unknown', 'None', 'N/A'].includes(original) ? ` title="Originally ${esc(original)}"` : '';
    return `<span${was}>${esc(name)}${changed ? ' *' : ''}</span>`;
}

function renderRace(raceId) {
    if (!lastResult) return;
    const summary = (lastResult.races_summary || []).find((r) => r.raceId === raceId);
    const notice = $('#whatIfRaceNotice');
    if (summary) {
        notice.className = summary.winner_changed ? 'notice changed' : 'notice';
        notice.textContent = summary.winner_changed
            ? `New winner: ${summary.what_if_winner}. ${summary.original_winner} won the real race.`
            : `Winner: ${summary.what_if_winner}.`;
    }
    const results = (lastResult.race_results || {})[String(raceId)] || [];
    $('#whatIfRaceTable').innerHTML = results.length ? `
        <div class="table-scroll"><table class="data-table">
        <thead><tr><th class="num">Now</th><th class="num">Was</th><th>±</th><th>Driver</th><th>Team</th><th class="num">Pts now</th><th class="num">Pts was</th><th>Time / status</th></tr></thead>
        <tbody>${results.map((r) => {
            if (r.is_excluded) {
                return `<tr class="excluded"><td class="num">—</td><td class="num">P${esc(r.original_position ?? '—')}</td><td></td>
                    <td class="who">${esc(r.driver_name)}</td><td>${esc(r.constructor_name)}</td><td class="num">0</td><td class="num">${pts(r.orig_points)}</td><td><span class="status out">Removed</span></td></tr>`;
            }
            const move = movement(r.original_position, r.position);
            return `<tr><td class="num${r.position === 1 ? ' p1' : ''}">${esc(r.position ?? r.position_text ?? '—')}</td>
                <td class="num">${r.original_position === null ? '—' : `P${esc(r.original_position)}`}</td>
                <td><span class="delta ${move.cls}" aria-label="${move.label}">${move.text}</span></td>
                <td class="who">${esc(r.driver_name)}</td><td>${esc(r.constructor_name)}</td>
                <td class="num">${pts(r.points)}</td><td class="num">${pts(r.orig_points)}</td>
                <td><span class="status${r.position ? '' : ' out'}">${esc(r.position ? (r.time || 'Finished') : (r.position_text || 'Retired'))}</span></td></tr>`;
        }).join('')}</tbody></table></div>`
        : '<p class="fine">No classification recorded for this race.</p>';
}
