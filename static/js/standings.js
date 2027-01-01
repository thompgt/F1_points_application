// Standings view: the verdict banner, the timing tower and the winners strip.

import { $, esc, movement, pts, signed } from './ui.js';

function fullName(row) {
    return `${row.forename} ${row.surname}`;
}

function wonOrLost(diff) {
    return diff >= 0 ? `${pts(diff)} ahead` : `${pts(-diff)} behind`;
}

/**
 * The headline: does the title change hands under the chosen system?
 * `system` is { short, name } describing the points system; `complete` is false
 * while the season still has rounds to run, when nobody has won anything yet.
 */
export function renderVerdict(container, standings, season, system, complete = true) {
    const champ = standings[0];
    const realChamp = standings.find((row) => row.official_position === 1);
    const hasReal = Boolean(realChamp);
    const changed = hasReal && realChamp !== champ;
    const rival = changed ? realChamp : standings[1];

    const margin = rival ? champ.adjusted_points - rival.adjusted_points : null;
    const realMargin = rival && hasReal && champ.official_points !== null && rival.official_points !== null
        ? champ.official_points - rival.official_points
        : null;

    let tag;
    let headline;
    let body;
    if (!complete) {
        tag = '<span class="tag">Season in progress</span>';
        headline = `${esc(champ.surname)} leads under ${esc(system.short)}`;
        body = `The data does not hold the whole ${esc(season)} season, so there is no champion yet.`
            + (hasReal ? ` Officially ${esc(fullName(realChamp))} leads on ${pts(realChamp.official_points)} points.` : '');
    } else if (!hasReal) {
        tag = '<span class="tag">No real result in the data</span>';
        headline = `${esc(champ.surname)} leads under ${esc(system.short)}`;
        body = `The dataset has no official standings for ${esc(season)}, so there is nothing to compare against.`;
    } else if (changed) {
        const realRunner = standings.find((row) => row.official_position === 2);
        tag = '<span class="tag tag-alert">Title changes hands</span>';
        headline = `${esc(champ.surname)} is champion under ${esc(system.short)}`;
        body = `Officially ${esc(fullName(realChamp))} won ${esc(season)} on ${pts(realChamp.official_points)} points`
            + (realRunner ? `, ${pts(realChamp.official_points - realRunner.official_points)} ahead of ${esc(realRunner.surname)}` : '')
            + `. Under ${esc(system.name)}, ${esc(champ.surname)} finishes ${pts(margin)} clear.`;
    } else {
        tag = '<span class="tag">Same champion</span>';
        headline = `${esc(champ.surname)} still takes the title`;
        body = rival
            ? `Under ${esc(system.name)}, ${esc(fullName(champ))} beats ${esc(rival.surname)} by ${pts(margin)} points.`
              + (realMargin !== null ? ` The real margin was ${pts(realMargin)}.` : '')
            : `Under ${esc(system.name)}, ${esc(fullName(champ))} wins.`;
    }
    if (hasReal && Number(season) <= 1990) {
        body += ' Real totals then counted only each driver’s best results; this recalculation counts every round.';
    }

    const tiles = rival ? `
        <div class="stat-tiles">
            <div class="stat"><span class="stat-label">Margin</span><span class="stat-value">${signed(margin)}</span>
                <span class="stat-sub">${realMargin !== null ? `was ${signed(realMargin)}` : `over ${esc(rival.surname)}`}</span></div>
            <div class="stat"><span class="stat-label">Wins</span><span class="stat-value">${champ.wins}–${rival.wins}</span>
                <span class="stat-sub">${esc(champ.surname)}–${esc(rival.surname)}</span></div>
            <div class="stat"><span class="stat-label">Podiums</span><span class="stat-value">${champ.podiums}–${rival.podiums}</span>
                <span class="stat-sub">${esc(champ.surname)}–${esc(rival.surname)}</span></div>
        </div>` : '';

    container.innerHTML = `
        <div class="verdict-copy">
            <div class="tag-row">${tag}<span class="tag-meta">${esc(season)}</span></div>
            <h1>${headline}</h1>
            <p>${body}</p>
        </div>${tiles}`;
}

export function renderDriverTower(container, standings) {
    const leader = standings[0]?.adjusted_points ?? 0;
    const rows = standings.map((row, i) => {
        const move = movement(row.official_position, row.Position);
        return `
        <div class="tower-row${i === 0 ? ' leader' : ''}">
            <span class="pos">${row.Position}</span>
            <span class="delta ${move.cls}" aria-label="${move.label}">${move.text}</span>
            <span class="team-bar" style="background:${esc(row.team_color)}" aria-hidden="true"></span>
            <span class="driver"><span class="surname">${esc(row.surname)}</span><span class="forename">${esc(row.forename)}</span></span>
            <span class="team-name col-team">${esc(row.constructor_name || '')}</span>
            <span class="real num">${row.official_points === null ? '—' : pts(row.official_points)}</span>
            <span class="pts num">${pts(row.adjusted_points)}</span>
            <span class="gap num col-gap">${i === 0 ? 'LEADER' : `−${pts(leader - row.adjusted_points)}`}</span>
        </div>`;
    }).join('');
    container.className = 'tower';
    container.innerHTML = `
        <div class="tower-row head" role="presentation">
            <span>POS</span><span>±</span><span></span><span>DRIVER</span><span class="col-team">TEAM</span>
            <span class="num">REAL</span><span class="num">NEW</span><span class="num col-gap">GAP</span>
        </div>${rows}`;
}

export function constructorTotals(standings) {
    const byTeam = new Map();
    for (const row of standings) {
        if (!row.constructor_name) continue;
        const team = byTeam.get(row.constructor_name) || { name: row.constructor_name, color: row.team_color, points: 0 };
        team.points += row.adjusted_points;
        byTeam.set(row.constructor_name, team);
    }
    return [...byTeam.values()].sort((a, b) => b.points - a.points);
}

export function renderConstructorTower(container, standings) {
    const teams = constructorTotals(standings);
    const leader = teams[0]?.points ?? 0;
    container.className = 'tower constructors';
    container.innerHTML = `
        <div class="tower-row head" role="presentation">
            <span>POS</span><span></span><span>TEAM</span><span class="num">NEW</span><span class="num">GAP</span>
        </div>` + teams.map((team, i) => `
        <div class="tower-row${i === 0 ? ' leader' : ''}">
            <span class="pos">${i + 1}</span>
            <span class="team-bar" style="background:${esc(team.color)}" aria-hidden="true"></span>
            <span class="driver"><span class="surname">${esc(team.name)}</span></span>
            <span class="pts num">${pts(team.points)}</span>
            <span class="gap num">${i === 0 ? 'LEADER' : `−${pts(leader - team.points)}`}</span>
        </div>`).join('');
}

function shortRace(name) {
    return String(name || '').replace(/\s*Grand Prix$/i, '');
}

/** One tile per round. `onPick(raceId)` fires when a tile is chosen. */
export function renderRaceTiles(container, races, { selectedId = null, onPick } = {}) {
    container.innerHTML = races.map((race) => `
        <button type="button" class="race-tile" data-race="${race.raceId}" aria-pressed="${race.raceId === selectedId}"
            style="border-top-color:${esc(race.team_color || '#33373F')}"
            title="${esc(race.race_name)}${race.surname ? ` — won by ${esc(race.forename)} ${esc(race.surname)}` : ''}">
            <span class="race-code">R${esc(race.round ?? '?')} ${esc(shortRace(race.race_name))}</span>
            <span class="race-winner">${esc(race.surname || '—')}</span>
        </button>`).join('');
    if (onPick) {
        container.querySelectorAll('.race-tile').forEach((tile) => {
            tile.addEventListener('click', () => onPick(Number(tile.dataset.race)));
        });
    }
}

/**
 * One sentence on how the fight went, from the first two title-fight traces
 * (the server sorts them by final points). Null when there's no fight to tell.
 */
export function describeFight(figure) {
    const fig = typeof figure === 'string' ? JSON.parse(figure) : figure;
    const [a, b] = fig?.data || [];
    if (!a || !b) return null;
    const total = (trace) => {
        const byRound = new Map();
        trace.x.forEach((x, i) => byRound.set(x, trace.y[i]));
        return byRound;
    };
    const ta = total(a);
    const tb = total(b);
    const rounds = [...new Set([...a.x, ...b.x])].sort((p, q) => p - q);
    let lastA = 0;
    let lastB = 0;
    let lastBehind = null;
    for (const r of rounds) {
        lastA = ta.get(r) ?? lastA;
        lastB = tb.get(r) ?? lastB;
        if (lastB > lastA) lastBehind = r;
    }
    const nameA = a.name;
    const nameB = b.name;
    if (lastBehind === null) return `${nameA} was never behind ${nameB} in the standings.`;
    const takeover = rounds.find((r) => r > lastBehind);
    if (takeover === undefined) return null;
    return `${nameB} led after round ${lastBehind}. ${nameA} took the lead at round ${takeover} and kept it.`;
}
