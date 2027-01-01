// Main page controller: race-control strip, tabs, URL state and recalculation.

import { $, $$, getJSON, postJSON, show, toast } from './ui.js';
import { renderFigure, replay, resizeWithin } from './charts.js';
import {
    describeFight, renderConstructorTower, renderDriverTower, renderRaceTiles, renderVerdict,
} from './standings.js';
import { selectRace, setRaces } from './races.js';
import { initHeadToHead, setDrivers as setH2hDrivers } from './h2h.js';
import { initWhatIf, setContext as setWhatIfContext, setDrivers as setWhatIfDrivers } from './whatif.js';

// Keys mirror scoring.NAMED_POINTS_SYSTEMS on the server. "modern" sends null
// so the API applies its full rules, fastest-lap point included; every other
// named system is sent as a bare positions array.
const SYSTEMS = {
    modern: { array: null, short: 'modern points', name: 'modern scoring with the fastest-lap point' },
    modern_no_fl: { array: [25, 18, 15, 12, 10, 8, 6, 4, 2, 1], short: 'modern points', name: '25-18-15 scoring' },
    points_2003: { array: [10, 8, 6, 5, 4, 3, 2, 1], short: '2003–09 points', name: '10-8-6 scoring' },
    classic: { array: [10, 6, 4, 3, 2, 1], short: '1991–2002 points', name: '10-6-4 scoring' },
    pre_1991: { array: [9, 6, 4, 3, 2, 1], short: 'pre-1991 points', name: '9-6-4 scoring' },
    custom: { array: null, short: 'your points', name: 'your custom scale' },
};
const TABS = ['standings', 'fight', 'races', 'h2h', 'whatif'];

const state = {
    tab: 'standings',
    data: null,        // last /api/calculate-standings response
    drawn: new Set(),  // chart element ids drawn for the current data
    titleFight: null,  // drawn title-fight figure, for replay
    stopReplay: null,
    showConstructors: false,
    request: 0,        // guards against an older response landing last
};

// ---------- URL state ----------

function readUrl() {
    const params = new URLSearchParams(window.location.search);
    return {
        season: params.get('season'),
        system: params.get('system'),
        points: params.get('points'),
        tab: TABS.includes(params.get('tab')) ? params.get('tab') : 'standings',
    };
}

function writeUrl() {
    const params = new URLSearchParams();
    const season = $('#seasonSelect').value;
    const system = $('#pointsSystemSelect').value;
    if (season) params.set('season', season);
    params.set('system', system);
    if (system === 'custom' && $('#customPoints').value.trim()) params.set('points', $('#customPoints').value.replace(/\s+/g, ''));
    if (state.tab !== 'standings') params.set('tab', state.tab);
    history.replaceState(null, '', `/?${params}`);
}

// ---------- Tabs ----------

function setTab(tab) {
    state.tab = tab;
    $$('.nav a[data-tab]').forEach((a) => {
        if (a.dataset.tab === tab) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    $$('[data-view]').forEach((view) => { view.hidden = view.dataset.view !== tab; });
    drawCharts();
    const view = $(`[data-view="${tab}"]`);
    if (view) resizeWithin(view);
    writeUrl();
}

// ---------- Points system ----------

function currentSystem() {
    const key = $('#pointsSystemSelect').value;
    const system = SYSTEMS[key] || SYSTEMS.modern;
    if (key !== 'custom') return { key, ...system, ok: true };
    const array = $('#customPoints').value.split(',').map((p) => parseInt(p.trim(), 10)).filter((n) => !Number.isNaN(n));
    return { key, ...system, array, ok: array.length > 0 };
}

// ---------- Charts (drawn lazily: Plotly can't size a chart inside a hidden view) ----------

const CHARTS = {
    standings: [['titleFightChart', 'title_fight_chart', { height: 340 }]],
    fight: [
        ['cumulativeChart', 'cumulative_chart', { height: 460 }],
        ['constructorsCumulativeChart', 'constructors_cumulative_chart', { height: 420 }],
        ['distributionChart', 'distribution_chart', { height: 420, legend: false }],
    ],
};

function drawCharts() {
    if (!state.data) return;
    for (const [id, key, options] of CHARTS[state.tab] || []) {
        if (state.drawn.has(id) || !state.data[key]) continue;
        const drawn = renderFigure(id, state.data[key], options);
        state.drawn.add(id);
        if (id === 'titleFightChart') state.titleFight = drawn;
    }
}

function toggleReplay() {
    const label = $('#replayBtn span');
    if (state.stopReplay) {
        state.stopReplay();
        state.stopReplay = null;
        label.textContent = 'Replay season';
        return;
    }
    if (!state.titleFight) return;
    label.textContent = 'Stop';
    state.stopReplay = replay(state.titleFight, {
        onDone: () => { state.stopReplay = null; label.textContent = 'Replay season'; },
    });
}

// ---------- Rendering ----------

function renderTower() {
    const standings = state.data?.standings || [];
    $('#showDrivers').setAttribute('aria-pressed', String(!state.showConstructors));
    $('#showConstructors').setAttribute('aria-pressed', String(state.showConstructors));
    $('#towerTitle').textContent = state.showConstructors ? 'Constructors’ championship' : 'Drivers’ championship';
    $('#towerNote').hidden = state.showConstructors;
    if (state.showConstructors) renderConstructorTower($('#tower'), standings);
    else renderDriverTower($('#tower'), standings);
}

function goToRace(raceId) {
    setTab('races');
    selectRace(raceId);
}

function render(season, system, calendar) {
    const { standings, race_winners: winners = [] } = state.data;
    renderVerdict($('#verdict'), standings, season, system, state.data.season_complete);
    renderTower();
    renderRaceTiles($('#winnersStrip'), winners, { onPick: goToRace });
    $('#fightNote').textContent = state.data.title_fight_chart ? (describeFight(state.data.title_fight_chart) || '') : '';
    setRaces(season, calendar, winners);

    const colors = new Map(standings.map((row) => [row.constructor_name, row.team_color]));
    setWhatIfContext({
        season,
        pointsArray: system.array,
        realChampions: standings.filter((row) => row.official_position).sort((a, b) => a.official_position - b.official_position),
        colorFor: (name) => colors.get(name) || '#33373F',
    });

    state.drawn = new Set();
    state.titleFight = null;
    drawCharts();
}

// ---------- Loading ----------

async function calculate() {
    const season = $('#seasonSelect').value;
    if (!season) return;
    const system = currentSystem();
    if (!system.ok) {
        toast('Enter the points for each place, separated by commas.', 'warning');
        $('#customPoints').focus();
        return;
    }
    writeUrl();
    if (state.stopReplay) toggleReplay();
    const ticket = ++state.request;
    show($('#loading'), true);
    try {
        const [resp, calendar] = await Promise.all([
            postJSON('/api/calculate-standings', { season_year: Number(season), points_system: system.array }),
            getJSON(`/api/races?season=${encodeURIComponent(season)}`).then((d) => d.races || []).catch(() => []),
        ]);
        const data = await resp.json();
        if (ticket !== state.request) return;
        state.data = data;
        render(season, system, calendar);
        const csv = $('#standingsCsv');
        if (csv) {
            const points = system.array ? `&points=${system.array.join(',')}` : '';
            csv.href = `/api/export/standings.csv?season=${encodeURIComponent(season)}${points}`;
            csv.hidden = false;
        }
    } catch (err) {
        if (ticket === state.request) toast(`Couldn’t rescore ${season}: ${err.message}`, 'danger');
    } finally {
        if (ticket === state.request) show($('#loading'), false);
    }
}

async function loadDrivers(season) {
    try {
        const data = await getJSON(`/api/drivers?season=${encodeURIComponent(season)}`);
        setH2hDrivers(season, data.drivers || []);
        setWhatIfDrivers(data.drivers || []);
    } catch (err) {
        toast(`Couldn’t load the ${season} drivers: ${err.message}`, 'danger');
    }
}

async function loadSeasons(preferred) {
    const data = await getJSON('/api/seasons');
    const seasons = (data.seasons || []).slice().sort((a, b) => b - a);
    const select = $('#seasonSelect');
    select.innerHTML = seasons.map((y) => `<option value="${y}">${y}</option>`).join('');
    let stored = null;
    try { stored = localStorage.getItem('selectedSeason'); } catch { /* private mode */ }
    const pick = [preferred, stored].map(Number).find((y) => seasons.includes(y)) ?? seasons[0];
    select.value = String(pick);
}

async function onSeasonChange() {
    const season = $('#seasonSelect').value;
    try { localStorage.setItem('selectedSeason', season); } catch { /* private mode */ }
    await Promise.all([calculate(), loadDrivers(season)]);
}

// ---------- Season report (PDF) ----------

async function downloadReport() {
    const season = $('#seasonSelect').value;
    const system = currentSystem();
    if (!season || !system.ok) return;
    const btn = $('#reportBtn');
    btn.disabled = true;
    toast('Writing the season report. This can take up to a minute.', 'info');
    try {
        const resp = await postJSON('/api/simulate-season', { season_year: Number(season), points_system: system.array });
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `F1_Season_${season}_Report.pdf`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        toast('Report downloaded.', 'success');
    } catch (err) {
        toast(`Report failed: ${err.message}`, 'danger');
    } finally {
        btn.disabled = false;
    }
}

// ---------- Start ----------

async function init() {
    const url = readUrl();
    if (url.system && SYSTEMS[url.system]) $('#pointsSystemSelect').value = url.system;
    if (url.points) $('#customPoints').value = url.points.split(',').join(', ');
    $('#customField').hidden = $('#pointsSystemSelect').value !== 'custom';

    $$('.nav a[data-tab]').forEach((a) => a.addEventListener('click', (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey) return;
        event.preventDefault();
        setTab(a.dataset.tab);
    }));
    $('#seasonSelect').addEventListener('change', onSeasonChange);
    $('#pointsSystemSelect').addEventListener('change', () => {
        const custom = $('#pointsSystemSelect').value === 'custom';
        $('#customField').hidden = !custom;
        if (custom && !$('#customPoints').value.trim()) { $('#customPoints').focus(); writeUrl(); return; }
        calculate();
    });
    $('#customPoints').addEventListener('change', calculate);
    $('#copyLink').addEventListener('click', async () => {
        try { await navigator.clipboard.writeText(window.location.href); toast('Link copied.', 'success'); }
        catch { toast('Couldn’t copy. The address bar has the link.', 'warning'); }
    });
    $('#reportBtn').addEventListener('click', downloadReport);
    $('#showDrivers').addEventListener('click', () => { state.showConstructors = false; renderTower(); });
    $('#showConstructors').addEventListener('click', () => { state.showConstructors = true; renderTower(); });
    $('#replayBtn').addEventListener('click', toggleReplay);
    initHeadToHead();
    initWhatIf();

    setTab(url.tab);
    try {
        await loadSeasons(url.season);
    } catch (err) {
        toast(`Couldn’t load the seasons: ${err.message}`, 'danger');
        return;
    }
    await onSeasonChange();
}

init();
