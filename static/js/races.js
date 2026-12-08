// Races view: the season calendar and one race's classification.

import { $, esc, loadingHtml, postJSON, pts } from './ui.js';
import { renderRaceTiles } from './standings.js';

let current = { season: null, races: [], selected: null };

/** Merge the calendar with the winners the standings call returned. */
export function setRaces(season, calendar, winners) {
    const byId = new Map(winners.map((w) => [w.raceId, w]));
    current = {
        season,
        selected: null,
        races: calendar.map((race) => ({
            raceId: race.raceId,
            round: race.round,
            race_name: race.name,
            ...(byId.get(race.raceId) || {}),
        })),
    };
    renderCalendar();
    $('#raceResults').innerHTML = '<p class="fine">Pick a round above to see its classification.</p>';
    $('#raceTitle').textContent = 'Classification';
    $('#raceDetailLink').hidden = true;
}

function renderCalendar() {
    renderRaceTiles($('#racesGrid'), current.races, { selectedId: current.selected, onPick: selectRace });
}

export async function selectRace(raceId) {
    current.selected = raceId;
    renderCalendar();
    const race = current.races.find((r) => r.raceId === raceId);
    $('#raceTitle').textContent = race ? `Round ${race.round ?? '?'} · ${race.race_name}` : 'Classification';
    const link = $('#raceDetailLink');
    link.href = `/race-detail?season=${encodeURIComponent(current.season)}&race=${encodeURIComponent(raceId)}`;
    link.hidden = false;

    const box = $('#raceResults');
    box.innerHTML = loadingHtml('Loading classification…');
    try {
        const resp = await postJSON('/api/race-results', { season_year: Number(current.season), race_id: raceId });
        const data = await resp.json();
        box.innerHTML = classificationTable(data.results || []);
    } catch (err) {
        box.innerHTML = `<p class="fine">Couldn’t load this race: ${esc(err.message)}</p>`;
    }
}

export function classificationTable(results) {
    if (!results.length) return '<p class="fine">No results recorded for this race.</p>';
    const rows = results.map((r) => `
        <tr>
            <td class="num${r.position === 1 ? ' p1' : ''}">${esc(r.position ?? '—')}</td>
            <td class="who">${r.team_color ? `<span class="team-dot" style="background:${esc(r.team_color)}" aria-hidden="true"></span>` : ''}${esc(r.driver)}</td>
            <td>${esc(r.constructor)}</td>
            <td class="num">${pts(r.points)}</td>
            <td class="num">${esc(r.laps ?? '—')}</td>
            <td class="num">${esc(r.final_time || '—')}</td>
            <td class="num">${esc(r.grid || '—')}</td>
            <td><span class="status${r.position ? '' : ' out'}">${esc(r.status || (r.position ? 'Finished' : 'Retired'))}</span></td>
        </tr>`).join('');
    return `<div class="table-scroll"><table class="data-table">
        <thead><tr><th class="num">Pos</th><th>Driver</th><th>Team</th><th class="num">Real pts</th><th class="num">Laps</th><th class="num">Time / gap</th><th class="num">Grid</th><th>Status</th></tr></thead>
        <tbody>${rows}</tbody></table></div>`;
}
