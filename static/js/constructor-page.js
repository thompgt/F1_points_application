// A constructor's history page: /constructors/{ref}?system=

import { $, esc, getJSON, pts, toast } from './ui.js';

const ref = $('#profileRoot').dataset.constructorRef;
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
    bargap: 0.2,
};
const PLOT_CONFIG = { displaylogo: false, responsive: true };

const ordinal = (n) => {
    if (n === null || n === undefined) return '—';
    const s = ['th', 'st', 'nd', 'rd'];
    const v = n % 100;
    return `${n}${s[(v - 20) % 10] || s[v] || s[0]}`;
};
const driverLink = (d) => `/drivers/${encodeURIComponent(d.ref)}?system=${encodeURIComponent(state.system)}`;

function stat(label, value, sub = '') {
    return `<div class="stat"><span class="stat-label">${esc(label)}</span><span class="stat-value">${esc(value)}</span><span class="stat-sub">${esc(sub)}</span></div>`;
}

// Championship position as a badge: gold / silver / bronze for the top three,
// the FIA's own letter for an exclusion, a dash before the championship existed.
function posBadge(position, text, champion) {
    if (text && !/^\d+$/.test(text)) {
        const label = text === 'E' ? 'EX' : text;
        return `<span class="pos-badge pos-out" title="${text === 'E' ? 'Excluded from the championship' : esc(text)}">${esc(label)}</span>`;
    }
    if (position === null || position === undefined) return '<span class="pos-badge pos-none" title="No constructors’ championship">—</span>';
    const tier = champion || position === 1 ? 'pos-1' : position === 2 ? 'pos-2' : position === 3 ? 'pos-3' : '';
    return `<span class="pos-badge ${tier}">P${position}</span>`;
}

// A driver in the line-up, with their own drivers' championship finish.
function driverChip(d, rescored) {
    if (!d) return '<span class="status">—</span>';
    const position = rescored ? d.position : d.official_position;
    const text = rescored ? d.position_text : d.official_position_text;
    const champion = rescored ? d.champion : d.official_champion;
    const finish = text && !/^\d+$/.test(text) ? text : position ? `P${position}` : '—';
    const title = champion ? 'Drivers’ champion' : `${ordinal(position)} in the drivers’ championship`;
    return `<span class="lineup-driver">
        <a href="${driverLink(d)}">${esc(d.surname)}</a>
        <span class="driver-pos${champion ? ' champ' : ''}" title="${esc(title)}">${champion ? '★ ' : ''}${esc(finish)}</span>
    </span>`;
}

// A count with a thin bar under it: its share of the season's races.
function haul(value, races, led) {
    const share = races ? Math.min(1, value / races) : 0;
    return `<td class="num haul${led ? ' led' : ''}" title="${value} of ${races} races">
        <span>${value}</span><span class="haul-bar"><span style="width:${(share * 100).toFixed(1)}%"></span></span>
    </td>`;
}

// ---------- Header ----------

function renderHeader(data) {
    const t = data.constructor;
    const c = data.career;
    document.title = `${t.name} — F1 Points Calculator`;
    $('#profileName').textContent = t.name;
    $('.team-verdict').style.setProperty('--team', t.color);

    const tags = ['<span class="tag">Constructor</span>'];
    if (t.nationality) tags.push(`<span class="tag-meta">${esc(t.nationality)}</span>`);
    $('#profileTags').innerHTML = tags.join('');

    const span = c.first_year === c.last_year ? `in ${c.first_year}` : `from ${c.first_year} to ${c.last_year}`;
    const wiki = t.url ? ` <a href="${esc(t.url)}" target="_blank" rel="noopener">Wikipedia ↗</a>` : '';
    $('#profileLead').innerHTML = `Raced ${esc(span)}: ${c.races} Grands Prix over ${c.seasons} season${c.seasons === 1 ? '' : 's'}, ${data.drivers.length} drivers.${wiki}`;

    const rescored = data.system !== 'official';
    const titlesSub = rescored && c.official_titles !== c.titles ? `${c.official_titles} official` : 'constructors’';
    $('#profileTiles').innerHTML = [
        stat('Titles', c.titles, titlesSub),
        stat('Drivers’ titles', c.driver_titles, 'won in their car'),
        stat('Wins', c.wins, c.races ? `${((c.wins / c.races) * 100).toFixed(1)}% of races` : ''),
        stat('Poles', c.poles, `${c.front_rows} front-row starts`),
        stat('Podiums', c.podiums, `${c.one_twos} one-twos`),
        stat('Best finish', c.best_position ? ordinal(c.best_position) : '—', 'in the championship'),
    ].join('');
    $('#profileTiles').hidden = false;
}

// ---------- Season table ----------

function seasonRow(s, rescored) {
    const [d1, d2, ...others] = s.drivers;
    const champ = s.official_champion ? ' champion' : '';
    const champRescored = rescored && s.champion ? ' champion-rescored' : '';
    const led = (key) => (s.led || []).includes(key);
    const extra = others.length
        ? `<span class="lineup-more" title="${esc(others.map((d) => `${d.name} (${d.starts} starts)`).join(', '))}">+${others.length}</span>`
        : '';
    const delta = rescored && s.official_position && s.position ? s.official_position - s.position : null;
    const rescoredCells = rescored ? `
        <td class="num">${posBadge(s.position, s.position_text, s.champion)}</td>
        <td class="num${led('points') ? ' led' : ''}">${pts(s.points)}</td>
        <td class="num delta ${delta > 0 ? 'up' : delta < 0 ? 'down' : 'same'}">${delta ? (delta > 0 ? `▲ ${delta}` : `▼ ${-delta}`) : '—'}</td>` : '';
    return `<tr class="season-row${champ}${champRescored}" data-year="${s.year}">
        <td><button type="button" class="year-btn" aria-expanded="false" data-year="${s.year}">${s.year}</button></td>
        <td class="num">${posBadge(s.official_position, s.official_position_text, s.official_champion)}</td>
        <td class="num${!rescored && led('points') ? ' led' : ''}">${s.official_points === null ? '—' : pts(s.official_points)}</td>
        ${rescoredCells}
        <td class="lineup">${driverChip(d1, rescored)}</td>
        <td class="lineup">${driverChip(d2, rescored)}${extra}</td>
        ${haul(s.wins, s.races, led('wins'))}
        ${haul(s.poles, s.races, led('poles'))}
        ${haul(s.podiums, s.races, led('podiums'))}
        <td class="num${led('one_twos') ? ' led' : ''}">${s.one_twos || '<span class="status">0</span>'}</td>
        <td class="num status">${s.races}</td>
    </tr>
    <tr class="log-row" data-log="${s.year}" hidden><td colspan="${rescored ? 14 : 11}"><div class="log-body"></div></td></tr>`;
}

function renderSeasons(data) {
    const rescored = data.system !== 'official';
    const c = data.career;
    const head = `<thead><tr>
        <th>Year</th><th class="num">Pos</th><th class="num">Pts</th>
        ${rescored ? '<th class="num">Pos*</th><th class="num">Pts*</th><th class="num">±</th>' : ''}
        <th>Driver 1</th><th>Driver 2</th>
        <th class="num">Wins</th><th class="num">Poles</th><th class="num">Podiums</th><th class="num">1-2s</th><th class="num">Races</th>
    </tr></thead>`;
    const rows = [...data.seasons].reverse().map((s) => seasonRow(s, rescored)).join('');
    const foot = `<tfoot><tr>
        <td>Total</td><td class="num">${c.official_titles} ×P1</td><td class="num">${pts(c.official_points)}</td>
        ${rescored ? `<td class="num">${c.titles} ×P1</td><td class="num">${pts(c.points)}</td><td></td>` : ''}
        <td colspan="2">${c.seasons} seasons · ${data.drivers.length} drivers</td>
        <td class="num">${c.wins}</td><td class="num">${c.poles}</td><td class="num">${c.podiums}</td>
        <td class="num">${c.one_twos}</td><td class="num">${c.races}</td>
    </tr></tfoot>`;
    const caption = rescored
        ? `<caption class="fine">* rescored under ${esc(data.system_name)}, every car counting. Gold rows: official constructors’ title; blue edge: title under the rescoring. Bold: led the field. ★ drivers’ champion.</caption>`
        : '<caption class="fine">Gold rows: constructors’ title seasons. Bold: led the whole field that season. Bars: share of the season’s races. ★ drivers’ champion.</caption>';
    $('#seasonTable').innerHTML = caption + head + `<tbody>${rows}</tbody>` + foot;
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
            state.logs.set(key, await getJSON(`/api/constructor/${encodeURIComponent(state.data.constructor.ref)}/season/${year}?system=${encodeURIComponent(state.system)}`));
        } catch (err) {
            box.innerHTML = `<p class="fine">Couldn’t load ${year}: ${esc(err.message)}</p>`;
            return;
        }
    }
    const log = state.logs.get(key);
    // One column per driver, in the season's line-up order; anyone else shares the last.
    const season = state.data.seasons.find((s) => String(s.year) === String(year));
    const order = season.drivers.map((d) => d.ref);
    const columns = order.slice(0, 2);
    const hasOthers = log.races.some((r) => r.cars.some((car) => !columns.includes(car.ref)));
    const car = (c) => {
        if (!c) return '<span class="status">—</span>';
        const finished = /^\d+$/.test(c.result);
        return `<span class="log-car"><span class="status">P${c.grid || 'L'} →</span> <span class="${c.result === '1' ? 'p1' : ''}${finished ? '' : ' status out'}">${esc(c.result)}</span>${c.fastest_lap ? ' <span class="fl" title="Fastest lap">FL</span>' : ''}</span>`;
    };
    const headers = columns.map((r) => season.drivers.find((d) => d.ref === r)?.surname || r);
    box.innerHTML = `<table class="data-table log-table"><thead><tr>
        <th class="num">Rd</th><th>Grand Prix</th>${headers.map((h) => `<th>${esc(h)}</th>`).join('')}
        ${hasOthers ? '<th>Others</th>' : ''}<th class="num">Team pts</th>
    </tr></thead><tbody>${log.races.map((r) => {
        const byRef = new Map(r.cars.map((c) => [c.ref, c]));
        const others = r.cars.filter((c) => !columns.includes(c.ref));
        return `<tr>
            <td class="num">${r.round}</td>
            <td><a href="/race-detail?season=${year}&race=${r.raceId}">${esc(r.name.replace(' Grand Prix', ' GP'))}</a></td>
            ${columns.map((c) => `<td>${car(byRef.get(c))}</td>`).join('')}
            ${hasOthers ? `<td>${others.map((c) => `${esc(c.surname)} ${car(c)}`).join('<br>') || '<span class="status">—</span>'}</td>` : ''}
            <td class="num">${pts(r.points)}</td>
        </tr>`;
    }).join('')}</tbody></table>
    <p class="fine">Grid → result for each car. PL: pit-lane start.</p>`;
}

// ---------- Roster ----------

function renderRoster(data) {
    $('#rosterTable').innerHTML = `<thead><tr>
        <th>Driver</th><th>Years</th><th class="num">Seasons</th><th class="num">Starts</th><th class="num">Wins</th><th>Titles with the team</th>
    </tr></thead><tbody>${data.drivers.map((d) => `<tr>
        <td><a class="who" href="${driverLink(d)}">${esc(d.name)}</a></td>
        <td class="status">${d.first_year === d.last_year ? d.first_year : `${d.first_year}–${d.last_year}`}</td>
        <td class="num">${d.seasons}</td>
        <td class="num">${d.starts}</td>
        <td class="num">${d.wins || '<span class="status">0</span>'}</td>
        <td>${d.titles.map((y) => `<span class="title-year">${y}</span>`).join(' ')}</td>
    </tr>`).join('')}</tbody>`;
}

// ---------- Charts ----------

function renderCharts(data) {
    const years = data.seasons.map((s) => s.year);
    const bar = (name, key, color) => ({
        type: 'bar', name, x: years, y: data.seasons.map((s) => s[key]),
        marker: { color }, hovertemplate: `%{x}: %{y} ${name.toLowerCase()}<extra></extra>`,
    });
    Plotly.react('haulChart', [
        bar('Wins', 'wins', '#F2C200'),
        bar('Poles', 'poles', '#E10600'),
        bar('Podiums', 'podiums', '#9CA3AF'),
    ], { ...PLOT_LAYOUT, height: 320, barmode: 'group', xaxis: { ...PLOT_LAYOUT.xaxis, type: 'category' } }, PLOT_CONFIG);

    const rescored = data.system !== 'official';
    const official = data.seasons.filter((s) => s.official_position);
    const lines = [{
        type: 'scatter', mode: 'lines+markers', name: 'Official', x: official.map((s) => s.year),
        y: official.map((s) => s.official_position), line: { color: data.constructor.color || '#E10600' },
        marker: { size: 8, color: official.map((s) => (s.official_champion ? '#F2C200' : data.constructor.color || '#E10600')) },
        hovertemplate: '%{x}: P%{y}<extra>Official</extra>',
    }];
    if (rescored) {
        lines.push({
            type: 'scatter', mode: 'lines+markers', name: 'Rescored', x: years,
            y: data.seasons.map((s) => s.position), line: { color: '#38BDF8', dash: 'dot' }, marker: { size: 7 },
            hovertemplate: '%{x}: P%{y}<extra>Rescored</extra>',
        });
    }
    Plotly.react('positionChart', lines, {
        ...PLOT_LAYOUT, height: 320, showlegend: rescored,
        xaxis: { ...PLOT_LAYOUT.xaxis, type: 'category' },
        yaxis: { ...PLOT_LAYOUT.yaxis, autorange: 'reversed', title: { text: 'Position', font: { color: '#9CA3AF' } }, dtick: 2 },
    }, PLOT_CONFIG);
}

// ---------- Load ----------

async function load() {
    let data;
    try {
        data = await getJSON(`/api/constructor/${encodeURIComponent(ref)}?system=${encodeURIComponent(state.system)}`);
    } catch (err) {
        $('#profileName').textContent = 'Constructor not found';
        $('#profileLead').textContent = err.message;
        toast(`Couldn’t load the constructor: ${err.message}`, 'danger');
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
    $('#backToRecords').href = `/constructors?system=${encodeURIComponent(data.system)}`;

    const url = new URLSearchParams(window.location.search);
    url.set('system', data.system);
    history.replaceState(null, '', `/constructors/${encodeURIComponent(data.constructor.ref)}?${url}`);

    renderHeader(data);
    renderSeasons(data);
    renderRoster(data);
    $('#profileBody').hidden = false;
    renderCharts(data);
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
