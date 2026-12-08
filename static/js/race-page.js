// The standalone race page: /race-detail?season=&race=

import { $, esc, postJSON, pts } from './ui.js';
import { classificationTable } from './races.js';

const params = new URLSearchParams(window.location.search);
const raceId = Number(params.get('race'));
const season = params.get('season');

function stat(label, value, sub) {
    return `<div class="stat"><span class="stat-label">${esc(label)}</span><span class="stat-value">${esc(value)}</span><span class="stat-sub">${esc(sub)}</span></div>`;
}

function gainsChart(results) {
    // Grid 0 means a pit-lane start: there is no grid slot to measure from.
    const rows = results
        .filter((r) => r.position && r.grid)
        .map((r) => ({ name: r.surname || r.driver, gained: r.grid - r.position, color: r.team_color || '#9CA3AF' }))
        .reverse();
    if (!rows.length) {
        $('#gainsChart').innerHTML = '<p class="fine">No grid positions recorded for this race.</p>';
        return null;
    }
    Plotly.react('gainsChart', [{
        type: 'bar',
        orientation: 'h',
        y: rows.map((r) => r.name),
        x: rows.map((r) => r.gained),
        marker: { color: rows.map((r) => r.color) },
        hovertemplate: '%{y}: %{x:+d} places<extra></extra>',
    }], {
        height: Math.max(260, rows.length * 26 + 60),
        paper_bgcolor: 'rgba(0,0,0,0)',
        plot_bgcolor: 'rgba(0,0,0,0)',
        font: { family: 'Titillium Web, sans-serif', color: '#C4C8CF', size: 12 },
        margin: { t: 8, r: 16, b: 40, l: 100 },
        xaxis: { gridcolor: '#22252B', zerolinecolor: '#9CA3AF', tickfont: { family: 'JetBrains Mono, monospace', color: '#9CA3AF' }, title: { text: 'Places gained', font: { color: '#9CA3AF' } } },
        yaxis: { tickfont: { family: 'Saira Condensed, sans-serif', size: 14, color: '#FFFFFF' }, automargin: true },
        bargap: 0.35,
    }, { displaylogo: false, responsive: true });
    return rows.reduce((best, r) => (r.gained > best.gained ? r : best), rows[0]);
}

async function init() {
    $('#backLink').href = `/?season=${encodeURIComponent(season || '')}&tab=races`;
    if (!raceId) {
        $('#raceTitle').textContent = 'No race chosen';
        $('#raceResults').innerHTML = '<p class="empty">Open a race from the season calendar.</p>';
        return;
    }
    try {
        const resp = await postJSON('/api/race-results', { season_year: Number(season) || null, race_id: raceId });
        const data = await resp.json();
        const results = data.results || [];
        $('#raceTitle').textContent = data.race_name || `Race ${raceId}`;
        document.title = `${data.race_name || 'Race'} ${season || ''} — F1 Points Calculator`;
        $('#raceRound').textContent = data.round ? `Round ${data.round}` : 'Race';
        $('#raceDate').textContent = [season, data.date].filter(Boolean).join(' · ');
        $('#raceResults').innerHTML = classificationTable(results);

        const finishers = results.filter((r) => r.position);
        const winner = finishers[0];
        const climber = gainsChart(results);
        if (winner) {
            $('#raceSummary').textContent = `${winner.driver} won for ${winner.constructor_name}`
                + (winner.grid ? ` from P${winner.grid} on the grid.` : '.');
            $('#raceStats').innerHTML = stat('Finished', `${finishers.length}/${results.length}`, `${results.length - finishers.length} not classified`)
                + stat('Winner from', winner.grid ? `P${winner.grid}` : '—', winner.surname || '')
                + (climber ? stat('Best climb', climber.gained > 0 ? `+${climber.gained}` : String(climber.gained), climber.name) : stat('Points', pts(winner.points), 'to the winner'));
            $('#raceStats').hidden = false;
        }
    } catch (err) {
        $('#raceTitle').textContent = 'Couldn’t load this race';
        $('#raceResults').innerHTML = `<p class="empty">${esc(err.message)}</p>`;
    }
}

init();
