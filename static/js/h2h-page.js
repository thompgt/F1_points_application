// The standalone head-to-head page: /head-to-head?driver1=&driver2=&season=

import { $, esc, getJSON } from './ui.js';
import { renderFigure } from './charts.js';
import { renderComparison } from './h2h.js';

const params = new URLSearchParams(window.location.search);
const driver1 = params.get('driver1');
const driver2 = params.get('driver2');
const season = params.get('season');

// The two drivers are often teammates, so they get a fixed pair that is easy to
// tell apart (and differs in lightness) rather than team colours.
const COLORS = ['#38BDF8', '#FB923C'];

const RADAR_AXES = [
    ['Avg Finish (Race Pace)', 'Race pace'],
    ['Avg Quali (Raw Pace)', 'Qualifying'],
    ['Net Positions Gained (Race Craft)', 'Race craft'],
    ['Consistency (Low Variance)', 'Consistency'],
    ['Teammate Dominance (%)', 'Vs teammate'],
    ['Clutchness', 'Clutch'],
];

function radar(one, two) {
    const trace = (stats, color) => ({
        type: 'scatterpolar',
        r: RADAR_AXES.map(([key]) => Number(stats.radar_scores?.[key] ?? 50)),
        theta: RADAR_AXES.map(([, label]) => label),
        fill: 'toself',
        name: stats.driver_name,
        line: { color, width: 2 },
        fillcolor: `${color}33`,
    });
    Plotly.react('h2hRadarChart', [trace(one, COLORS[0]), trace(two, COLORS[1])], {
        height: 360,
        paper_bgcolor: 'rgba(0,0,0,0)',
        font: { family: 'Titillium Web, sans-serif', color: '#C4C8CF', size: 12 },
        margin: { t: 24, r: 48, b: 24, l: 48 },
        legend: { orientation: 'h', x: 0, y: -0.08 },
        polar: {
            bgcolor: 'rgba(0,0,0,0)',
            radialaxis: { range: [0, 100], showticklabels: false, ticks: '', gridcolor: '#22252B', linecolor: '#33373F' },
            angularaxis: { gridcolor: '#22252B', linecolor: '#33373F', tickfont: { size: 11, color: '#9CA3AF' } },
        },
    }, { displaylogo: false, responsive: true });
}

async function loadSummary() {
    try {
        const data = await getJSON(`/api/h2h-wikipedia?driver1=${encodeURIComponent(driver1)}&driver2=${encodeURIComponent(driver2)}&season=${encodeURIComponent(season)}`);
        $('#wikiSummary').textContent = data.summary || 'No summary available.';
    } catch {
        $('#wikiSummary').textContent = 'Couldn’t fetch a summary.';
    }
}

async function init() {
    $('#backLink').href = `/?season=${encodeURIComponent(season || '')}&tab=h2h`;
    if (!driver1 || !driver2) {
        $('#h2hTitle').textContent = 'Pick two drivers first';
        $('#h2hPageResults').innerHTML = '<p class="empty">This page needs two drivers. Choose them from the head-to-head view.</p>';
        return;
    }
    $('#h2hSeason').textContent = season || '';
    loadSummary();
    try {
        const data = await getJSON(`/api/head-to-head?driver1_id=${encodeURIComponent(driver1)}&driver2_id=${encodeURIComponent(driver2)}&season=${encodeURIComponent(season)}&mode=season`);
        const one = data.driver1_stats;
        const two = data.driver2_stats;
        $('#h2hTitle').innerHTML = `${esc(one.driver_name)} <span style="color:var(--muted)">vs</span> ${esc(two.driver_name)}`;
        document.title = `${one.driver_name} vs ${two.driver_name} — ${season}`;
        $('#h2hPageResults').innerHTML = renderComparison(data);
        if (data.cumulative_chart) {
            // Same pair of colours as the radar, matched to each driver by name.
            const fig = JSON.parse(data.cumulative_chart);
            fig.data.forEach((trace) => {
                const color = trace.name === two.driver_name ? COLORS[1] : COLORS[0];
                trace.line = { ...trace.line, color, dash: 'solid' };
                trace.marker = { ...trace.marker, color };
            });
            renderFigure('h2hCumulativeChart', fig, { height: 320 });
        }
        radar(one, two);
    } catch (err) {
        $('#h2hTitle').textContent = 'Couldn’t load this comparison';
        $('#h2hPageResults').innerHTML = `<p class="empty">${esc(err.message)}</p>`;
    }
}

init();
