// Head-to-head view: two drivers in one season, side by side.

import { $, esc, getJSON, loadingHtml, toast } from './ui.js';

let season = null;

export function setDrivers(newSeason, drivers) {
    season = newSeason;
    for (const id of ['#h2hDriver1', '#h2hDriver2']) {
        const select = $(id);
        select.innerHTML = '<option value="">Choose a driver…</option>'
            + drivers.map((d) => `<option value="${d.driverId}">${esc(d.forename)} ${esc(d.surname)}</option>`).join('');
    }
    $('#h2hResults').innerHTML = '';
    syncButtons();
}

function picked() {
    return [$('#h2hDriver1').value, $('#h2hDriver2').value];
}

function syncButtons() {
    const [d1, d2] = picked();
    const ready = Boolean(d1 && d2 && d1 !== d2 && season);
    $('#h2hCompare').disabled = !ready;
    const link = $('#h2hPageLink');
    link.hidden = !ready;
    if (ready) {
        link.href = `/head-to-head?driver1=${encodeURIComponent(d1)}&driver2=${encodeURIComponent(d2)}&season=${encodeURIComponent(season)}`;
    }
}

export function initHeadToHead() {
    $('#h2hDriver1').addEventListener('change', syncButtons);
    $('#h2hDriver2').addEventListener('change', syncButtons);
    $('#h2hCompare').addEventListener('click', compare);
}

async function compare() {
    const [d1, d2] = picked();
    const box = $('#h2hResults');
    box.innerHTML = loadingHtml('Comparing…');
    try {
        const data = await getJSON(`/api/head-to-head?driver1_id=${encodeURIComponent(d1)}&driver2_id=${encodeURIComponent(d2)}&season=${encodeURIComponent(season)}`);
        box.innerHTML = renderComparison(data);
    } catch (err) {
        box.innerHTML = '';
        toast(`Head-to-head failed: ${err.message}`, 'danger');
    }
}

const STATS = [
    ['wins', 'Wins', 'high'],
    ['podiums', 'Podiums', 'high'],
    ['poles', 'Poles', 'high'],
    ['total_points', 'Points (modern)', 'high'],
    ['dnfs', 'DNFs', 'low'],
    ['avg_grid', 'Average grid', 'low'],
    ['avg_finish', 'Average finish', 'low'],
    ['net_positions_gained', 'Places gained per race', 'high'],
];

function fmtStat(value) {
    if (value === null || value === undefined || value === '') return '—';
    const n = Number(value);
    if (Number.isNaN(n)) return esc(value);
    return Number.isInteger(n) ? String(n) : n.toFixed(2);
}

function count(races, key, who) {
    return races.filter((race) => race[key] === who).length;
}

function mainTeam(races, key) {
    const tally = new Map();
    races.forEach((race) => race[key] && tally.set(race[key], (tally.get(race[key]) || 0) + 1));
    return [...tally.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || '';
}

function better(a, b, direction) {
    const x = Number(a);
    const y = Number(b);
    if (Number.isNaN(x) || Number.isNaN(y) || x === y) return [false, false];
    return direction === 'high' ? [x > y, y > x] : [x < y, y < x];
}

export function renderComparison(data) {
    const races = data?.race_by_race || [];
    if (!data?.driver1_stats || !data?.driver2_stats || !races.length) {
        return '<p class="empty">These two drivers never raced each other this season.</p>';
    }
    const one = { ...data.driver1_stats, constructor: mainTeam(races, 'driver1_constructor') };
    const two = { ...data.driver2_stats, constructor: mainTeam(races, 'driver2_constructor') };
    const record = {
        driver1_wins: count(races, 'winner_driver_race', 'driver1'),
        driver2_wins: count(races, 'winner_driver_race', 'driver2'),
        quali1: count(races, 'winner_driver_quali', 'driver1'),
        quali2: count(races, 'winner_driver_quali', 'driver2'),
        total_races: races.length,
    };

    const statRows = STATS.map(([key, label, direction]) => {
        const [aheadA, aheadB] = better(one[key], two[key], direction);
        return `<tr><td class="${aheadA ? 'ahead' : ''}">${fmtStat(one[key])}</td><td>${label}</td><td class="${aheadB ? 'ahead' : ''}">${fmtStat(two[key])}</td></tr>`;
    }).join('');

    const raceRows = races.map((race) => `
        <tr>
            <td class="num">${esc(race.round)}</td>
            <td>${esc(race.race_name)}</td>
            <td class="num">${esc(race.driver1_quali_position ?? '—')}</td>
            <td class="num">${esc(race.driver2_quali_position ?? '—')}</td>
            <td class="num${race.winner_driver_race === 'driver1' ? ' ahead' : ''}">${esc(race.driver1_race_position || 'DNF')}</td>
            <td class="num${race.winner_driver_race === 'driver2' ? ' ahead' : ''}">${esc(race.driver2_race_position || 'DNF')}</td>
            <td class="num">${race.race_margin_seconds === null || race.race_margin_seconds === undefined ? '—' : `${esc(race.race_margin_seconds)}s`}</td>
        </tr>`).join('');

    return `
    <div class="h2h-score">
        <div class="side"><span class="surname">${esc(one.driver_name)}</span><span class="team-name">${esc(one.constructor || '')}</span></div>
        <div class="big" aria-label="${esc(one.driver_name)} ${record.driver1_wins}, ${esc(two.driver_name)} ${record.driver2_wins}">${record.driver1_wins}–${record.driver2_wins}</div>
        <div class="side"><span class="surname">${esc(two.driver_name)}</span><span class="team-name">${esc(two.constructor || '')}</span></div>
    </div>
    <p class="fine">Finished ahead in ${record.driver1_wins} and ${record.driver2_wins} of ${record.total_races} shared races. Qualifying: ${record.quali1}–${record.quali2}.</p>
    <div class="table-scroll"><table class="data-table compare-table"><tbody>${statRows}</tbody></table></div>
    <h3>Race by race</h3>
    <div class="table-scroll"><table class="data-table">
        <thead><tr><th class="num">Rnd</th><th>Race</th><th class="num">Quali ${esc(one.driver_name.split(' ').pop())}</th><th class="num">Quali ${esc(two.driver_name.split(' ').pop())}</th>
        <th class="num">${esc(one.driver_name.split(' ').pop())}</th><th class="num">${esc(two.driver_name.split(' ').pop())}</th><th class="num">Gap</th></tr></thead>
        <tbody>${raceRows}</tbody></table></div>`;
}
