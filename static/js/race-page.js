// The standalone race page: /race-detail?season=&race=

import { $, esc, postJSON, pts } from './ui.js';
import { classificationTable } from './races.js';

const params = new URLSearchParams(window.location.search);
const raceId = Number(params.get('race'));

function showCsvLink(selector, href) {
    const link = document.querySelector(selector);
    if (link) { link.href = href; link.hidden = false; }
}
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

const PLOT_LAYOUT = {
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: 'Titillium Web, sans-serif', color: '#C4C8CF', size: 12 },
    margin: { t: 8, r: 16, b: 44, l: 56 },
};
const AXIS = { gridcolor: '#22252B', zerolinecolor: '#9CA3AF', tickfont: { family: 'JetBrains Mono, monospace', color: '#9CA3AF' } };

const lapList = (stops) => (stops.length ? stops.map((s) => `L${s}`).join(', ') : 'no stop');
const stopWord = (n) => `${n} stop${n === 1 ? '' : 's'}`;

function wearChart(curve) {
    Plotly.react('wearChart', [{
        type: 'scatter',
        mode: 'lines',
        x: curve.map((p) => p.tyre_age),
        y: curve.map((p) => p.delta_s),
        line: { color: '#E10600', width: 3, shape: 'spline' },
        hovertemplate: 'Tyre age %{x}: +%{y:.2f}s<extra></extra>',
    }], {
        ...PLOT_LAYOUT,
        height: 280,
        xaxis: { ...AXIS, title: { text: 'Tyre age (laps)', font: { color: '#9CA3AF' } } },
        yaxis: { ...AXIS, title: { text: 'Slower per lap (s)', font: { color: '#9CA3AF' } }, rangemode: 'tozero' },
    }, { displaylogo: false, responsive: true });
}

async function loadStrategy() {
    let data;
    try {
        const resp = await fetch(`/api/race/${raceId}/strategy`);
        data = await resp.json();
    } catch (err) {
        data = { available: false, reason: err.message };
    }
    if (!data.available) {
        $('#strategySummary').innerHTML = `<p class="empty">${esc(data.reason || 'No strategy analysis for this race.')}</p>`;
        $('#wearChart').innerHTML = '<p class="fine">No tyre data for this race.</p>';
        return;
    }

    const opt = data.optimal;
    const best = data.best_strategist;
    const alt = data.alternatives
        .filter((a) => a.stop_count !== opt.stop_count)
        .map((a) => `${stopWord(a.stop_count)} (${lapList(a.stops)}) +${a.slower_by_s.toFixed(1)}s`)
        .join(' · ');
    $('#strategySummary').innerHTML = `
        <div class="stat-tiles">
            ${stat('Optimal plan', stopWord(opt.stop_count), lapList(opt.stops))}
            ${best ? stat('Best strategist', best.code || best.name, `${best.time_lost_s.toFixed(1)}s off optimal`) : ''}
            ${stat('Pit loss', `${data.pit_loss_s.toFixed(1)}s`, data.neutralised_laps.length ? `${data.neutralised_laps.length} SC/VSC laps` : 'no SC/VSC laps')}
        </div>
        ${alt ? `<p class="fine">Next best: ${esc(alt)}</p>` : ''}`;

    const rows = data.drivers.map((d, i) => `
        <tr${i === 0 ? ' class="leader"' : ''}>
            <td class="num">${i + 1}</td>
            <td class="who">${esc(d.name)}</td>
            <td>${esc(stopWord(d.stops.length))}: ${esc(lapList(d.stops))}${d.under_sc.length ? ` <span class="tag">SC stop</span>` : ''}</td>
            <td class="num">+${d.time_lost_s.toFixed(1)}s</td>
        </tr>`).join('');
    $('#strategyTable').innerHTML = data.drivers.length
        ? `<div class="table-scroll"><table class="data-table">
            <thead><tr><th class="num">#</th><th>Driver</th><th>Actual stops</th><th class="num">Lost to strategy</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`
        : '<p class="fine">No finisher with a complete pit record.</p>';

    wearChart(data.degradation_curve);
    const m = data.model;
    $('#modelNote').textContent = [
        data.compound_data ? null : 'No compound data: plans are about how many stops and when, not which tyres.',
        m ? `${m.selected_model === 'linear' ? 'Linear' : 'Gradient-boosted'} wear model, trained on ${m.races} races; `
            + `error on unseen ${m.holdout_year} laps ${m.mae_s.toFixed(2)}s/lap (gradient boosting ${m.gradient_boosting_mae_s.toFixed(2)}s, `
            + `linear ${m.baseline_linear_mae_s.toFixed(2)}s, median guess ${m.naive_median_mae_s.toFixed(2)}s).` : null,
    ].filter(Boolean).join(' ');
}

function pct(p) {
    if (p === null || p === undefined) return '—';
    const v = Number(p) * 100;
    if (v > 0 && v < 1) return '<1%';
    return `${Math.round(v)}%`;
}

async function loadPrediction() {
    let data;
    try {
        data = await (await fetch(`/api/race/${raceId}/prediction`)).json();
    } catch (err) {
        data = { available: false, reason: err.message };
    }
    if (!data.available) {
        $('#predictionTable').innerHTML = `<p class="empty">${esc(data.reason || 'No prediction for this race.')}</p>`;
        return;
    }
    const hasOdds = data.drivers.some((d) => d.p_win !== undefined);
    const rows = data.drivers.map((d) => {
        const beat = d.beat_prediction_by;
        const cls = beat > 0 ? ' class="ahead"' : '';
        return `<tr>
            <td class="num">P${d.predicted}</td>
            <td class="who">${esc(d.name)}</td>
            <td class="num">P${d.grid}</td>
            <td class="num">${d.finished ? `P${d.actual}` : `P${d.actual} <span class="status out">DNF</span>`}</td>
            <td class="num"${cls}>${beat > 0 ? `+${beat}` : beat}</td>
            ${hasOdds ? `<td class="num">${pct(d.p_win)}</td><td class="num">${pct(d.p_podium)}</td><td class="num">${pct(d.p_points)}</td>` : ''}
        </tr>`;
    }).join('');
    showCsvLink('#predictionCsv', `/api/export/race/${raceId}/prediction.csv`);
    $('#predictionTable').innerHTML = `<div class="table-scroll"><table class="data-table">
        <thead><tr><th class="num">Predicted</th><th>Driver</th><th class="num">Grid</th><th class="num">Actual</th><th class="num">Beat it by</th>${hasOdds ? '<th class="num">Win</th><th class="num">Podium</th><th class="num">Points</th>' : ''}</tr></thead>
        <tbody>${rows}</tbody></table></div>`;
    const m = data.model;
    const notes = [];
    if (data.in_sample) {
        notes.push('This model was trained on this race too, so "Beat it by" is flattering to the model; '
            + 'retrain it (python -m ml.position_model) for predictions made without seeing the result.');
    }
    if (m) {
        notes.push(`On unseen ${m.holdout_years.join('–')} races the model is off by ${m.mae_positions.toFixed(2)} places on average `
            + `(predicting "finish where you started" is off by ${m.grid_baseline_mae_positions.toFixed(2)}).`);
    }
    const o = data.outcome_model;
    if (o) {
        notes.push(`Win, podium and points chances are calibrated: on unseen ${o.test_years.join('–')} races, drivers given about 30% `
            + `finished there about 30% of the time (calibration error ${pct(o.ece_win)} win, ${pct(o.ece_podium)} podium, ${pct(o.ece_points)} points). `
            + `Brier score ${o.brier_mean.toFixed(4)} against ${o.grid_baseline_brier_mean.toFixed(4)} for the historical odds of each grid slot (lower is better).`);
    }
    $('#predictionNote').textContent = notes.join(' ');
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
        showCsvLink('#raceCsv', `/api/export/race/${raceId}.csv`);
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
        loadStrategy();
        loadPrediction();
    } catch (err) {
        $('#raceTitle').textContent = 'Couldn’t load this race';
        $('#raceResults').innerHTML = `<p class="empty">${esc(err.message)}</p>`;
    }
}

init();
