// A driver's career page: /drivers/{ref}?system=

import { $, esc, getJSON, pts, toast } from './ui.js';

const ref = $('#profileRoot').dataset.driverRef;
const params = new URLSearchParams(window.location.search);
const state = { system: params.get('system') || 'official', data: null, logs: new Map() };

const PLOT_LAYOUT = {
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: 'Titillium Web, sans-serif', color: '#C4C8CF', size: 12 },
    margin: { t: 8, r: 16, b: 40, l: 48 },
    xaxis: { gridcolor: '#22252B', tickfont: { family: 'JetBrains Mono, monospace', color: '#9CA3AF' } },
    yaxis: { gridcolor: '#22252B', zerolinecolor: '#33373F', tickfont: { family: 'JetBrains Mono, monospace', color: '#9CA3AF' } },
    legend: { orientation: 'h', y: 1.12, font: { color: '#C4C8CF' } },
    bargap: 0.25,
};
const PLOT_CONFIG = { displaylogo: false, responsive: true };

const pct = (v) => (v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}%`);
const num = (v, digits = 2) => (v === null || v === undefined ? '—' : Number(v).toFixed(digits));
const ordinal = (n) => {
    if (n === null || n === undefined) return '—';
    const s = ['th', 'st', 'nd', 'rd'];
    const v = n % 100;
    return `${n}${s[(v - 20) % 10] || s[v] || s[0]}`;
};

function stat(label, value, sub = '') {
    return `<div class="stat"><span class="stat-label">${esc(label)}</span><span class="stat-value">${esc(value)}</span><span class="stat-sub">${esc(sub)}</span></div>`;
}

function age(dob, lastYear) {
    if (!dob) return null;
    const born = new Date(dob);
    const years = Math.floor((Date.now() - born) / (365.25 * 24 * 3600 * 1000));
    return { born: born.getFullYear(), years, lastYear };
}

// ---------- Header ----------

function renderHeader(data) {
    const d = data.driver;
    const c = data.career;
    document.title = `${d.name} — F1 Points Calculator`;
    $('#profileName').textContent = d.name;

    const tags = ['<span class="tag">Driver</span>'];
    if (d.nationality) tags.push(`<span class="tag-meta">${esc(d.nationality)}</span>`);
    if (d.code) tags.push(`<span class="tag-meta">${esc(d.code)}${d.number ? ` · #${d.number}` : ''}</span>`);
    $('#profileTags').innerHTML = tags.join('');

    const teams = [];
    for (const s of data.seasons) {
        for (const team of String(s.teams || '').split(' / ')) if (team && !teams.includes(team)) teams.push(team);
    }
    const born = age(d.dob);
    const span = c.first_year === c.last_year ? `in ${c.first_year}` : `from ${c.first_year} to ${c.last_year}`;
    const bornText = born ? `Born ${d.dob}. ` : '';
    const wiki = d.url ? ` <a href="${esc(d.url)}" target="_blank" rel="noopener">Wikipedia ↗</a>` : '';
    $('#profileLead').innerHTML = `${esc(bornText)}Raced ${esc(span)} for ${esc(teams.join(', '))}: ${c.starts} starts over ${c.seasons} season${c.seasons === 1 ? '' : 's'}.${wiki}`;

    const rescored = data.system !== 'official';
    const titlesSub = rescored && c.official_titles !== c.titles ? `${c.official_titles} official` : (c.titles ? 'world titles' : '');
    const pointsSub = rescored ? `${pts(c.official_points)} official` : 'as awarded';
    $('#profileTiles').innerHTML = [
        stat('Titles', c.titles, titlesSub),
        stat('Wins', c.wins, pct(c.win_rate)),
        stat('Podiums', c.podiums, pct(c.podium_rate)),
        stat('Poles', c.poles, `${c.front_rows} front rows`),
        stat('Points', pts(c.points), pointsSub),
        stat('Best finish', c.best_position ? ordinal(c.best_position) : '—', 'in the championship'),
    ].join('');
    $('#profileTiles').hidden = false;
}

// ---------- Season table ----------

function seasonColumns(rescored) {
    const cols = [
        ['Year', null], ['Team', null], ['Starts', 'starts'], ['W', 'wins'], ['Pod', 'podiums'], ['Pole', 'poles'],
        ['FL', 'fastest_laps'], ['DNF', 'dnfs'], ['Avg grid', 'avg_grid'], ['Avg fin', 'avg_finish'],
        ['Pts', 'official_points'], ['Pos', 'official_position'],
    ];
    if (rescored) cols.push(['Pts*', 'points'], ['Pos*', 'position'], ['±', null]);
    return cols;
}

function cell(season, key) {
    const led = (season.led || []).includes(key) || (key === 'official_points' && !state.rescored && (season.led || []).includes('points'));
    let value = season[key];
    if (key === 'avg_grid' || key === 'avg_finish') value = num(value, 1);
    else if (key === 'official_points' || key === 'points') value = pts(value);
    else if (key === 'official_position') value = season.official_position_text && !/^\d+$/.test(season.official_position_text) ? season.official_position_text : (value ?? '—');
    else if (key === 'position') value = value ?? '—';
    else value = value ?? '—';
    return `<td class="num${led ? ' led' : ''}">${esc(value)}</td>`;
}

function seasonRow(season, rescored, width) {
    const official = season.official_champion ? ' champion' : '';
    const rescoredChamp = rescored && season.champion ? ' champion-rescored' : '';
    const delta = rescored && season.official_position && season.position
        ? season.official_position - season.position : null;
    const deltaCell = rescored
        ? `<td class="num delta ${delta > 0 ? 'up' : delta < 0 ? 'down' : 'same'}">${delta ? (delta > 0 ? `▲ ${delta}` : `▼ ${-delta}`) : '—'}</td>`
        : '';
    const keys = seasonColumns(rescored).slice(2).map(([, key]) => key).filter(Boolean);
    return `<tr class="season-row${official}${rescoredChamp}" data-year="${season.year}">
        <td><button type="button" class="year-btn" aria-expanded="false" data-year="${season.year}">${season.year}</button></td>
        <td class="team-cell"><span class="team-dot" style="background:${esc(season.team_color || '#6B7280')}"></span>${season.team_ref
            ? `<a class="team-link" href="/constructors/${encodeURIComponent(season.team_ref)}?system=${encodeURIComponent(state.system)}">${esc(season.teams)}</a>`
            : esc(season.teams)}</td>
        ${keys.map((key) => cell(season, key)).join('')}
        ${deltaCell}
    </tr>
    <tr class="log-row" data-log="${season.year}" hidden><td colspan="${width}"><div class="log-body"></div></td></tr>`;
}

function renderSeasons(data) {
    const rescored = data.system !== 'official';
    state.rescored = rescored;
    const cols = seasonColumns(rescored);
    const c = data.career;
    const head = `<thead><tr>${cols.map(([label, key]) => `<th class="${key || label === '±' ? 'num' : ''}">${esc(label)}</th>`).join('')}</tr></thead>`;
    const body = `<tbody>${data.seasons.map((s) => seasonRow(s, rescored, cols.length)).join('')}</tbody>`;
    const totals = [
        `<td>Career</td>`, `<td>${c.seasons} seasons</td>`,
        `<td class="num">${c.starts}</td>`, `<td class="num">${c.wins}</td>`, `<td class="num">${c.podiums}</td>`,
        `<td class="num">${c.poles}</td>`, `<td class="num">${c.fastest_laps}</td>`, `<td class="num">${c.dnfs}</td>`,
        `<td class="num">${num(c.avg_grid, 1)}</td>`, `<td class="num">${num(c.avg_finish, 1)}</td>`,
        `<td class="num">${pts(c.official_points)}</td>`, `<td class="num">${c.official_titles} ×1st</td>`,
    ];
    if (rescored) totals.push(`<td class="num">${pts(c.points)}</td>`, `<td class="num">${c.titles} ×1st</td>`, '<td></td>');
    const foot = `<tfoot><tr>${totals.join('')}</tr></tfoot>`;
    const caption = rescored ? `<caption class="fine">* rescored under ${esc(data.system_name)}. Gold rows: official title; outlined: title under the rescoring.</caption>`
        : '<caption class="fine">Gold rows: world championship seasons.</caption>';
    $('#seasonTable').innerHTML = caption + head + body + foot;
}

async function toggleLog(year) {
    const row = $(`tr[data-log="${year}"]`);
    const button = $(`.year-btn[data-year="${year}"]`);
    const open = row.hidden;
    row.hidden = !open;
    button.setAttribute('aria-expanded', String(open));
    if (!open) return;
    const key = `${year}|${state.system}`;
    const box = $('.log-body', row);
    if (!state.logs.has(key)) {
        box.innerHTML = '<div class="loading"><span class="spinner" aria-hidden="true"></span>Loading races…</div>';
        try {
            state.logs.set(key, await getJSON(`/api/driver/${encodeURIComponent(state.data.driver.ref)}/season/${year}?system=${encodeURIComponent(state.system)}`));
        } catch (err) {
            box.innerHTML = `<p class="fine">Couldn’t load ${year}: ${esc(err.message)}</p>`;
            return;
        }
    }
    const log = state.logs.get(key);
    const rescored = state.system !== 'official';
    box.innerHTML = `<table class="data-table log-table"><thead><tr>
        <th class="num">Rd</th><th>Grand Prix</th><th>Team</th><th class="num">Grid</th><th class="num">Result</th>
        <th class="num">Pts</th>${rescored ? '<th class="num">Pts*</th>' : ''}<th>Teammate</th>
    </tr></thead><tbody>${log.races.map((r) => {
        const finished = /^\d+$/.test(r.result);
        const mate = r.teammate
            ? `<a href="/drivers/${encodeURIComponent(r.teammate_ref)}?system=${encodeURIComponent(state.system)}">${esc(r.teammate)}</a> <span class="status">${esc(r.teammate_result)}</span>${r.beat_teammate === true ? ' <span class="beat">beat</span>' : ''}`
            : '<span class="status">—</span>';
        return `<tr>
            <td class="num">${r.round}</td>
            <td><a href="/race-detail?season=${year}&race=${r.raceId}">${esc(r.name.replace(' Grand Prix', ' GP'))}</a></td>
            <td>${r.team_ref ? `<a href="/constructors/${encodeURIComponent(r.team_ref)}?system=${encodeURIComponent(state.system)}">${esc(r.team)}</a>` : esc(r.team)}</td>
            <td class="num">${r.grid || 'PL'}</td>
            <td class="num ${r.result === '1' ? 'p1' : ''} ${finished ? '' : 'status out'}">${esc(r.result)}${r.fastest_lap ? ' <span class="fl" title="Fastest lap">FL</span>' : ''}</td>
            <td class="num">${pts(r.official_points)}</td>
            ${rescored ? `<td class="num">${pts(r.points)}</td>` : ''}
            <td>${mate}</td>
        </tr>`;
    }).join('')}</tbody></table>`;
}

// ---------- Rates, teammates ----------

function renderRates(data) {
    const c = data.career;
    $('#rateTiles').innerHTML = [
        stat('Win rate', pct(c.win_rate), `${c.wins} of ${c.starts}`),
        stat('Podium rate', pct(c.podium_rate), `${c.podiums} of ${c.starts}`),
        stat('Points / start', num(c.points_per_start, 2), data.system === 'official' ? 'as awarded' : 'rescored'),
        stat('Finish rate', pct(c.finish_rate), `${c.dnfs} retirements`),
        stat('Avg grid', num(c.avg_grid, 1), 'starts from the grid'),
        stat('Avg finish', num(c.avg_finish, 1), 'classified finishes'),
        stat('Top 10s', c.top10s, pct(c.top10s / c.starts)),
        stat('Laps', c.laps.toLocaleString('en-GB'), 'completed'),
    ].join('');
}

function score(a, b) {
    const cls = a > b ? 'ahead' : '';
    return `<td class="num ${cls}">${a}–${b}</td>`;
}

function renderTeammates(data) {
    const system = encodeURIComponent(data.system);
    const link = (row) => `<a class="who" href="/drivers/${encodeURIComponent(row.teammate_ref)}?system=${system}">${esc(row.teammate)}</a>`;
    if (!data.teammate_totals.length) {
        $('#teammateTotals').innerHTML = '<tbody><tr><td class="fine">No teammate battles recorded.</td></tr></tbody>';
        $('#teammateSeasons').innerHTML = '';
        return;
    }
    $('#teammateTotals').innerHTML = `<thead><tr><th>Teammate</th><th>Years</th><th class="num">Races</th><th class="num">Race</th><th class="num">Grid</th></tr></thead>
    <tbody>${data.teammate_totals.map((t) => `<tr>
        <td>${link(t)}</td>
        <td class="status">${t.first_year === t.last_year ? t.first_year : `${t.first_year}–${t.last_year}`}</td>
        <td class="num">${t.races}</td>
        ${score(t.ahead, t.races - t.ahead)}
        ${score(t.grid_ahead, t.grid_races - t.grid_ahead)}
    </tr>`).join('')}</tbody>`;
    $('#teammateSeasons').innerHTML = `<thead><tr><th>Year</th><th>Teammate</th><th>Team</th><th class="num">Race</th><th class="num">Grid</th><th class="num">Both finished</th></tr></thead>
    <tbody>${data.teammates.map((t) => `<tr>
        <td class="num">${t.year}</td><td>${link(t)}</td><td>${esc(t.team)}</td>
        ${score(t.ahead, t.races - t.ahead)}
        ${score(t.grid_ahead, t.grid_races - t.grid_ahead)}
        ${score(t.ahead_classified, t.both_classified - t.ahead_classified)}
    </tr>`).join('')}</tbody>`;
}

// ---------- Versus ----------

function initRivals(data) {
    const byName = new Map(data.rivals.map((r) => [r.name, r]));
    $('#rivalOptions').innerHTML = data.rivals.map((r) => `<option value="${esc(r.name)}">${r.races} races together</option>`).join('');
    const go = () => {
        const rival = byName.get($('#rivalSearch').value.trim());
        if (rival) loadVersus(rival.ref);
    };
    $('#rivalSearch').onchange = go;
    $('#rivalSearch').onkeydown = (event) => { if (event.key === 'Enter') go(); };
}

async function loadVersus(otherRef) {
    const box = $('#versus');
    box.innerHTML = '<div class="loading"><span class="spinner" aria-hidden="true"></span>Comparing…</div>';
    let v;
    try {
        v = await getJSON(`/api/driver/${encodeURIComponent(state.data.driver.ref)}/versus/${encodeURIComponent(otherRef)}?system=${encodeURIComponent(state.system)}`);
    } catch (err) {
        box.innerHTML = `<p class="fine">${esc(err.message)}</p>`;
        return;
    }
    const [a, b] = v.drivers;
    const [ca, cb] = v.careers;
    const row = (label, x, y, fmt = (n) => n) => {
        const xa = x ?? 0;
        const yb = y ?? 0;
        return `<tr><td class="${xa > yb ? 'ahead' : ''}">${esc(fmt(x))}</td><td>${esc(label)}</td><td class="${yb > xa ? 'ahead' : ''}">${esc(fmt(y))}</td></tr>`;
    };
    const seasons = v.seasons.map((s) => `<tr>
        <td class="num">${s.year}</td>
        <td class="num">${s.races}</td>
        ${score(s.ahead[0], s.ahead[1])}
        <td class="num">${s.position[0] ? ordinal(s.position[0]) : '—'} / ${s.position[1] ? ordinal(s.position[1]) : '—'}</td>
        <td><a href="/head-to-head?driver1=${a.id}&driver2=${b.id}&season=${s.year}">detail</a>${s.teammates ? ' <span class="tag-meta">teammates</span>' : ''}</td>
    </tr>`).join('');
    box.innerHTML = `
        <div class="h2h-score">
            <div class="side"><span class="surname">${esc(a.surname)}</span><span class="fine">finished ahead</span></div>
            <div class="big">${v.ahead[0]}–${v.ahead[1]}</div>
            <div class="side"><a class="surname" href="/drivers/${encodeURIComponent(b.ref)}?system=${encodeURIComponent(state.system)}">${esc(b.surname)}</a><span class="fine">${v.races_together} races together${v.races_as_teammates ? `, ${v.races_as_teammates} as teammates` : ''}</span></div>
        </div>
        <table class="data-table compare-table"><tbody>
            ${row('Wins in shared races', v.wins_together[0], v.wins_together[1])}
            ${row('Ahead, both classified', v.ahead_both_classified[0], v.ahead_both_classified[1])}
            ${row('Career titles', ca?.titles, cb?.titles)}
            ${row('Career wins', ca?.wins, cb?.wins)}
            ${row('Career podiums', ca?.podiums, cb?.podiums)}
            ${row('Career points', ca?.points, cb?.points, pts)}
            ${row('Win rate', ca?.win_rate, cb?.win_rate, pct)}
        </tbody></table>
        ${seasons ? `<details class="teammate-detail"><summary>Season by season</summary><div class="table-scroll"><table class="data-table">
            <thead><tr><th class="num">Year</th><th class="num">Races</th><th class="num">Ahead</th><th class="num">Champ. pos</th><th></th></tr></thead>
            <tbody>${seasons}</tbody></table></div></details>` : ''}`;
}

// ---------- Charts ----------

function renderCharts(data) {
    const years = data.seasons.map((s) => s.year);
    const rescored = data.system !== 'official';
    const traces = [{
        type: 'bar', name: 'Official', x: years, y: data.seasons.map((s) => s.official_points),
        marker: { color: data.seasons.map((s) => (s.official_champion ? '#F2C200' : '#E10600')) },
        hovertemplate: '%{x}: %{y} pts<extra>Official</extra>',
    }];
    if (rescored) {
        traces.push({
            type: 'bar', name: 'Rescored', x: years, y: data.seasons.map((s) => s.points),
            marker: { color: '#38BDF8' }, hovertemplate: '%{x}: %{y} pts<extra>Rescored</extra>',
        });
    }
    Plotly.react('pointsChart', traces, {
        ...PLOT_LAYOUT, height: 320, barmode: 'group', showlegend: rescored,
        xaxis: { ...PLOT_LAYOUT.xaxis, type: 'category' },
    }, PLOT_CONFIG);

    const position = [{
        type: 'scatter', mode: 'lines+markers', name: 'Official', x: years,
        y: data.seasons.map((s) => s.official_position), line: { color: '#E10600' }, marker: { size: 8 },
        hovertemplate: '%{x}: P%{y}<extra>Official</extra>',
    }];
    if (rescored) {
        position.push({
            type: 'scatter', mode: 'lines+markers', name: 'Rescored', x: years,
            y: data.seasons.map((s) => s.position), line: { color: '#38BDF8', dash: 'dot' }, marker: { size: 7 },
            hovertemplate: '%{x}: P%{y}<extra>Rescored</extra>',
        });
    }
    Plotly.react('positionChart', position, {
        ...PLOT_LAYOUT, height: 320, showlegend: rescored,
        xaxis: { ...PLOT_LAYOUT.xaxis, type: 'category' },
        yaxis: { ...PLOT_LAYOUT.yaxis, autorange: 'reversed', title: { text: 'Position', font: { color: '#9CA3AF' } }, dtick: 2 },
    }, PLOT_CONFIG);

    const dist = data.finish_distribution;
    Plotly.react('finishChart', [{
        type: 'bar', x: [...dist.positions.map((p) => `P${p}`), 'DNF'], y: [...dist.counts, dist.dnfs],
        marker: { color: [...dist.positions.map((p) => (p === 1 ? '#F2C200' : p <= 3 ? '#E5E7EB' : '#6B7280')), '#FB923C'] },
        hovertemplate: '%{x}: %{y}<extra></extra>',
    }], { ...PLOT_LAYOUT, height: 280, xaxis: { ...PLOT_LAYOUT.xaxis, type: 'category' } }, PLOT_CONFIG);
}

// ---------- Load ----------

async function load() {
    let data;
    try {
        data = await getJSON(`/api/driver/${encodeURIComponent(ref)}?system=${encodeURIComponent(state.system)}`);
    } catch (err) {
        $('#profileName').textContent = 'Driver not found';
        $('#profileLead').textContent = err.message;
        toast(`Couldn’t load the driver: ${err.message}`, 'danger');
        return;
    }
    state.data = data;
    state.system = data.system;
    state.logs.clear();

    const select = $('#profileSystem');
    if (select.options.length <= 1) {
        select.innerHTML = data.systems.map((s) => `<option value="${esc(s.key)}">${esc(s.name)}</option>`).join('');
    }
    select.value = data.system;
    $('#backToRecords').href = `/drivers?system=${encodeURIComponent(data.system)}`;

    // A numeric id from the search box becomes the readable ref in the address bar.
    const url = new URLSearchParams(window.location.search);
    url.set('system', data.system);
    history.replaceState(null, '', `/drivers/${encodeURIComponent(data.driver.ref)}?${url}`);

    renderHeader(data);
    renderSeasons(data);
    renderRates(data);
    renderTeammates(data);
    initRivals(data);
    $('#profileBody').hidden = false;
    renderCharts(data);
    $('#versus').innerHTML = '<p class="fine">Pick a driver to see every race they started together.</p>';
    $('#rivalSearch').value = '';
}

$('#seasonTable').addEventListener('click', (event) => {
    const button = event.target.closest('.year-btn');
    if (button) toggleLog(button.dataset.year);
});
$('#profileSystem').addEventListener('change', () => {
    state.system = $('#profileSystem').value;
    load();
});

load();
