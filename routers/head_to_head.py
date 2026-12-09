"""Router for driver lists and head-to-head comparisons."""

from typing import Optional

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

import h2h_sessions
import scoring
from charts import create_cumulative_points_chart
from config import ENABLE_FASTF1_QUALI_GAP, FASTF1_AVAILABLE
from f1_data import build_enriched_results, data_version, load_data, load_driver_sessions
from h2h_cache import h2h_cache_get, h2h_cache_put
from middleware import get_logger

if FASTF1_AVAILABLE:
    import fastf1

logger = get_logger("head_to_head")


router = APIRouter(tags=["Head-to-Head & Drivers"])


@router.get("/api/drivers")
async def get_drivers(
    season: Optional[int] = Query(default=None, ge=1950, le=2030, description="Filter by season")
):
    """Get drivers list, optionally for a specific season."""
    try:
        results, races, drivers, _, _, _ = load_data()
        if season is not None:
            # Get race IDs for the specific season
            season_races = races[races['year'] == season]
            if season_races.empty:
                return {"drivers": []}
            
            race_ids = season_races['raceId'].tolist()
            # Get drivers who participated in any race of this season
            season_results = results[results['raceId'].isin(race_ids)]
            driver_ids = season_results['driverId'].unique().tolist()
            df = drivers[drivers['driverId'].isin(driver_ids)].copy()
        else:
            df = drivers.copy()
        
        df = df.sort_values(by=['surname', 'forename'])
        return {"drivers": df[['driverId', 'forename', 'surname']].to_dict('records')}
    except Exception as e:
        logger.exception(f"Error loading drivers: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get('/api/head-to-head')
async def api_head_to_head(driver1_id: int, driver2_id: int, season: Optional[int] = None, mode: Optional[str] = 'season'):
    """Return season head-to-head statistics for two drivers."""
    # This endpoint takes raw query params rather than the HeadToHeadRequest
    # model, so its "can't compare a driver with themselves" validation
    # never ran -- enforce it explicitly here instead.
    if driver1_id == driver2_id:
        raise HTTPException(status_code=422, detail="Cannot compare a driver with themselves")
    try:
        # Season-only mode (career comparisons disabled).
        mode = 'season'
        _, races, drivers, seasons, _, _ = load_data()

        # Scored and joined once, on the default modern rules, filtered to the
        # requested season inside the builder rather than after a 26k-row join.
        df = build_enriched_results(season=int(season) if season is not None else None)

        # Try cache (Redis first, then SQL). An answer computed from another
        # data version is stale even inside its TTL: the lake was rebuilt.
        version = data_version()
        cache_key = f"h2h:v3:{version}:{driver1_id}:{driver2_id}:{season}:{mode}"
        cached_payload = h2h_cache_get(cache_key, driver1_id, driver2_id, season, mode)
        if cached_payload is not None and cached_payload.get('data_version') == version:
            return cached_payload

        # Helper to compute stats for a driver
        def compute_stats(driver_id):
            d = df[df['driverId'] == int(driver_id)].copy()
            name_row = drivers[drivers['driverId'] == int(driver_id)]
            driver_name = ''
            if not name_row.empty:
                driver_name = f"{name_row.iloc[0]['forename']} {name_row.iloc[0]['surname']}"

            wins = int(d[d.get('positionOrder', pd.Series()).fillna(9999) == 1].shape[0])
            podiums = int(d[d.get('positionOrder', pd.Series()).fillna(9999) <= 3].shape[0])
            poles = int(d[d.get('grid', pd.Series()) == 1].shape[0]) if 'grid' in d.columns else 0
            total_points = float(d['adjusted_points'].sum()) if 'adjusted_points' in d.columns else 0.0

            # DNFs: prefer positionText semantics (non-numeric means non-classified/retired).
            dnfs = 0
            if 'positionText' in d.columns:
                try:
                    pos_text = d['positionText'].astype(str).str.strip()
                    # Numeric positionText values indicate classified finishers.
                    dnf_mask = ~pos_text.str.match(r'^\d+$')
                    dnfs = int(dnf_mask.sum())
                except Exception:
                    dnfs = 0
            elif 'positionOrder' in d.columns:
                dnfs = int(d['positionOrder'].isna().sum())

            # Grid stats (rounded to nearest tenth)
            avg_grid = None
            avg_quali = None
            if 'grid' in d.columns and not d['grid'].dropna().empty:
                grids = d['grid'].replace(0, pd.NA).dropna().astype(float)
                if not grids.empty:
                    avg_grid = round(float(grids.mean()), 1)
                    avg_quali = round(float(grids.mean()), 1)

            # Average finish and consistency metrics
            avg_finish = None
            finish_variance = None
            if 'positionOrder' in d.columns and not d['positionOrder'].dropna().empty:
                finishes = d['positionOrder'].dropna().astype(float)
                if not finishes.empty:
                    avg_finish = round(float(finishes.mean()), 2)
                    finish_variance = round(float(finishes.var(ddof=0)), 3)

            # Net positions gained (grid - finish); positive is better
            net_positions_gained = None
            try:
                nets = []
                for _, rr in d.iterrows():
                    g = rr.get('grid')
                    p = rr.get('positionOrder')
                    if pd.notna(g) and pd.notna(p):
                        g = float(g)
                        p = float(p)
                        if g > 0:
                            nets.append(g - p)
                if nets:
                    net_positions_gained = round(float(pd.Series(nets).mean()), 3)
            except Exception:
                net_positions_gained = None

            # Teammate comparison metrics
            teammate_race_count = 0
            outqualified_by_5 = 0
            outraced_by_5 = 0
            teammate_points_driver = 0.0
            teammate_points_peer = 0.0
            if 'constructorId' in d.columns and 'raceId' in d.columns:
                for _, row in d.iterrows():
                    race_id = row.get('raceId')
                    constructor = row.get('constructorId')
                    if pd.isna(race_id) or pd.isna(constructor):
                        continue
                    peers = df[(df['raceId'] == race_id) & (df['constructorId'] == constructor) & (df['driverId'] != driver_id)]
                    if peers.empty:
                        continue
                    peer = peers.iloc[0]
                    teammate_race_count += 1

                    g_self = row.get('grid')
                    g_peer = peer.get('grid')
                    if pd.notna(g_self) and pd.notna(g_peer) and float(g_self) > 0 and float(g_peer) > 0:
                        if (float(g_self) - float(g_peer)) >= 5:
                            outqualified_by_5 += 1

                    p_self = row.get('positionOrder')
                    p_peer = peer.get('positionOrder')
                    if pd.notna(p_self) and pd.notna(p_peer):
                        if (float(p_self) - float(p_peer)) >= 5:
                            outraced_by_5 += 1

                    try:
                        teammate_points_driver += float(row.get('adjusted_points') or 0.0)
                    except Exception:
                        pass
                    try:
                        teammate_points_peer += float(peer.get('adjusted_points') or 0.0)
                    except Exception:
                        pass

            teammate_points_pct = None
            denom = teammate_points_driver + teammate_points_peer
            if denom > 0:
                teammate_points_pct = round((teammate_points_driver / denom) * 100.0, 2)

            # Clutchness score requested by user
            race_count = int(len(d)) if len(d) else 0
            dnf_rate = (dnfs / race_count * 100.0) if race_count > 0 else 0.0
            teammate_rate_base = teammate_race_count if teammate_race_count > 0 else 1
            outqualified_by_5_rate = (outqualified_by_5 / teammate_rate_base) * 100.0
            outraced_by_5_rate = (outraced_by_5 / teammate_rate_base) * 100.0
            clutchness = round(max(0.0, 100.0 - (0.50 * dnf_rate + 0.25 * outqualified_by_5_rate + 0.25 * outraced_by_5_rate)), 2)

            # Average qualifying gap to teammate: try fastf1 (qualifying lap-time gap) otherwise fallback to grid difference
            avg_grid_gap = None
            if 'constructorId' in d.columns:
                gaps = []
                session_cache = {}
                for _, row in d.iterrows():
                    race_id = row.get('raceId')
                    constructor = row.get('constructorId')
                    if pd.isna(race_id) or pd.isna(constructor):
                        continue
                    peers = df[(df['raceId'] == race_id) & (df['constructorId'] == constructor) & (df['driverId'] != driver_id)]
                    if peers.empty:
                        continue
                    peer = peers.iloc[0]

                    qual_gap_found = False
                    if FASTF1_AVAILABLE and ENABLE_FASTF1_QUALI_GAP:
                        try:
                            race_row = races[races['raceId'] == race_id]
                            if race_row.empty:
                                raise Exception('no race row')
                            year = int(race_row.iloc[0]['year'])
                            round_no = int(race_row.iloc[0]['round']) if 'round' in race_row.columns and not pd.isna(race_row.iloc[0]['round']) else None
                            if round_no is None:
                                raise Exception('no round')
                            sess_key = f"{year}-{round_no}"
                            if sess_key not in session_cache:
                                for sname in ['Q', 'SQ', 'Qualifying']:
                                    try:
                                        session = fastf1.get_session(year, round_no, sname)
                                        session.load(laps=True, telemetry=False)
                                        session_cache[sess_key] = session
                                        break
                                    except Exception:
                                        continue
                            session = session_cache.get(sess_key)
                            if session is not None:
                                code1 = None
                                code2 = None
                                try:
                                    code1 = drivers.loc[drivers['driverId'] == int(driver_id), 'code'].values[0]
                                except Exception:
                                    code1 = None
                                try:
                                    code2 = drivers.loc[drivers['driverId'] == int(peer['driverId']), 'code'].values[0]
                                except Exception:
                                    code2 = None
                                if code1 and code2:
                                    laps1 = session.laps.pick_driver(code1)
                                    laps2 = session.laps.pick_driver(code2)
                                    if not laps1.empty and not laps2.empty:
                                        t1 = laps1['LapTime'].min()
                                        t2 = laps2['LapTime'].min()
                                        if pd.notna(t1) and pd.notna(t2):
                                            s1 = t1.total_seconds()
                                            s2 = t2.total_seconds()
                                            gaps.append(abs(s1 - s2))
                                            qual_gap_found = True
                        except Exception as exc:
                            # Falls through to the grid-position gap below, which
                            # is the intended degradation -- but a fastf1 cache
                            # miss, a network failure and a season with no
                            # telemetry all looked identical from outside.
                            logger.debug(
                                "fastf1 qualifying gap unavailable for race %s: %s: %s",
                                race_id, type(exc).__name__, exc,
                            )
                    if not qual_gap_found:
                        if pd.notna(row.get('grid')) and pd.notna(peer.get('grid')):
                            try:
                                gaps.append(abs(float(row.get('grid')) - float(peer.get('grid'))))
                            except Exception:
                                pass
                if gaps:
                    avg_grid_gap = float(pd.Series(gaps).mean())

            return {
                'driver_id': int(driver_id),
                'driver_name': driver_name,
                'wins': wins,
                'podiums': podiums,
                'poles': poles,
                'total_points': total_points,
                'dnfs': dnfs,
                'avg_grid': avg_grid,
                'avg_quali': avg_quali,
                'avg_finish': avg_finish,
                'net_positions_gained': net_positions_gained,
                'finish_variance': finish_variance,
                'teammate_points_pct': teammate_points_pct,
                'outqualified_by_5': outqualified_by_5,
                'outraced_by_5': outraced_by_5,
                'clutchness': clutchness,
                'avg_grid_gap_to_teammate': avg_grid_gap
            }

        driver1_stats = compute_stats(driver1_id)
        driver2_stats = compute_stats(driver2_id)

        # Every comparable session (qualifying, Q1-Q3, grid, race), aggregated.
        sessions = load_driver_sessions()
        season_race_ids = (races.loc[races['year'] == int(season), 'raceId'].tolist()
                           if season is not None else None)
        session_h2h = h2h_sessions.compare(sessions, int(driver1_id), int(driver2_id), season_race_ids)
        quali_by_race = h2h_sessions.per_race(sessions, int(driver1_id), int(driver2_id), season_race_ids)
        for stats in (driver1_stats, driver2_stats):
            # Average qualifying position from the qualifying classification, not
            # the grid, which carries penalties. The grid stays the fallback.
            q = sessions[(sessions['driverId'] == stats['driver_id']) & (sessions['session'] == 'QUALIFYING')]
            if season_race_ids is not None:
                q = q[q['raceId'].isin(season_race_ids)]
            if not q.empty:
                stats['avg_quali'] = round(float(q['position'].mean()), 1)

        def clamp01(v):
            return max(0.0, min(100.0, float(v)))

        def normalize_to_100(value, min_val, max_val, invert=False):
            if value is None:
                return 50.0
            val = float(value)
            if max_val <= min_val:
                return 50.0
            ratio = (val - float(min_val)) / (float(max_val) - float(min_val))
            ratio = max(0.0, min(1.0, ratio))
            score = (1.0 - ratio) * 100.0 if invert else ratio * 100.0
            return clamp01(score)

        def score_avg_position(v):
            # Lower average position is better (1 is best, 21 is worst/DNF bucket).
            return normalize_to_100(v, 1.0, 21.0, invert=True)

        def score_net_positions(v):
            # Typical range from -10 (bad) to +10 (great).
            return normalize_to_100(v, -10.0, 10.0, invert=False)

        def score_consistency(variance):
            # Same formula-based scaling as other metrics: min-max normalization to 0..100.
            # Lower variance is better; near-zero variance should map close to 100.
            return normalize_to_100(variance, 0.0, 25.0, invert=True)

        def build_radar_scores(stats):
            return {
                'Avg Finish (Race Pace)': round(score_avg_position(stats.get('avg_finish')), 2),
                'Avg Quali (Raw Pace)': round(score_avg_position(stats.get('avg_quali')), 2),
                'Net Positions Gained (Race Craft)': round(score_net_positions(stats.get('net_positions_gained')), 2),
                'Consistency (Low Variance)': round(score_consistency(stats.get('finish_variance')), 2),
                'Teammate Dominance (%)': round(clamp01(stats.get('teammate_points_pct') if stats.get('teammate_points_pct') is not None else 50.0), 2),
                'Clutchness': round(clamp01(stats.get('clutchness') if stats.get('clutchness') is not None else 50.0), 2)
            }

        driver1_stats['radar_scores'] = build_radar_scores(driver1_stats)
        driver2_stats['radar_scores'] = build_radar_scores(driver2_stats)

        # Race-by-race comparison
        race_list = []
        # consider races in the filtered df where either driver participated
        races_of_interest = df[df['driverId'].isin([int(driver1_id), int(driver2_id)])]['raceId'].unique().tolist()
        for rid in races_of_interest:
            race_row = races[races['raceId'] == rid]
            if race_row.empty:
                continue
            race_info = race_row.iloc[0]
            round_val = int(race_info['round']) if 'round' in race_info and not pd.isna(race_info['round']) else None
            race_name = race_info.get('name', '')
            row1 = df[(df['raceId'] == rid) & (df['driverId'] == int(driver1_id))]
            row2 = df[(df['raceId'] == rid) & (df['driverId'] == int(driver2_id))]
            pos1 = int(row1.iloc[0]['positionOrder']) if not row1.empty and not pd.isna(row1.iloc[0].get('positionOrder')) else None
            pos2 = int(row2.iloc[0]['positionOrder']) if not row2.empty and not pd.isna(row2.iloc[0].get('positionOrder')) else None
            constructor1 = row1.iloc[0].get('constructor_name') if not row1.empty else None
            constructor2 = row2.iloc[0].get('constructor_name') if not row2.empty else None
            grid1 = int(row1.iloc[0]['grid']) if not row1.empty and not pd.isna(row1.iloc[0].get('grid')) and float(row1.iloc[0].get('grid')) > 0 else None
            grid2 = int(row2.iloc[0]['grid']) if not row2.empty and not pd.isna(row2.iloc[0].get('grid')) and float(row2.iloc[0].get('grid')) > 0 else None
            # Qualifying position from the qualifying classification when there is
            # one (1994 onwards), the grid slot otherwise.
            race_quali = quali_by_race.get(int(rid), {})
            quali1 = race_quali.get('quali1') or grid1
            quali2 = race_quali.get('quali2') or grid2

            # Determine race winner if both finished
            winner = None
            winner_driver = None
            if pos1 and pos2:
                if pos1 < pos2:
                    winner = driver1_stats['driver_name']
                    winner_driver = 'driver1'
                elif pos2 < pos1:
                    winner = driver2_stats['driver_name']
                    winner_driver = 'driver2'
                else:
                    winner = 'Tie'
                    winner_driver = 'tie'
            elif pos1 and not pos2:
                winner = driver1_stats['driver_name']
                winner_driver = 'driver1'
            elif pos2 and not pos1:
                winner = driver2_stats['driver_name']
                winner_driver = 'driver2'
            # Compute margin in seconds if finish time milliseconds available for both
            margin = None
            try:
                if not row1.empty and not row2.empty and 'milliseconds' in row1.columns and 'milliseconds' in row2.columns:
                    ms1 = row1.iloc[0].get('milliseconds')
                    ms2 = row2.iloc[0].get('milliseconds')
                    if pd.notna(ms1) and pd.notna(ms2):
                        margin = round(abs(float(ms1) - float(ms2)) / 1000.0, 3)
            except Exception:
                margin = None

            # Determine quali winner and margin in grid places
            quali_winner = None
            quali_winner_driver = None
            quali_margin = None
            if quali1 and quali2:
                if quali1 < quali2:
                    quali_winner = driver1_stats['driver_name']
                    quali_winner_driver = 'driver1'
                elif quali2 < quali1:
                    quali_winner = driver2_stats['driver_name']
                    quali_winner_driver = 'driver2'
                else:
                    quali_winner = 'Tie'
                    quali_winner_driver = 'tie'
                quali_margin = abs(quali1 - quali2)
            elif quali1 and not quali2:
                quali_winner = driver1_stats['driver_name']
                quali_winner_driver = 'driver1'
            elif quali2 and not quali1:
                quali_winner = driver2_stats['driver_name']
                quali_winner_driver = 'driver2'

            race_list.append({
                'round': round_val,
                'race_name': race_name,
                'driver1_race_position': pos1,
                'driver2_race_position': pos2,
                'driver1_quali_position': quali1,
                'driver2_quali_position': quali2,
                'driver1_grid': grid1,
                'driver2_grid': grid2,
                'quali_gap_seconds': race_quali.get('gap_s'),
                'quali_gap_session': race_quali.get('session'),
                'driver1_position': pos1,
                'driver2_position': pos2,
                'driver1_constructor': constructor1,
                'driver2_constructor': constructor2,
                'winner': winner,
                'winner_driver': winner_driver,
                'winner_race': winner,
                'winner_driver_race': winner_driver,
                'margin': margin,
                'race_margin_seconds': margin,
                'winner_quali': quali_winner,
                'winner_driver_quali': quali_winner_driver,
                'quali_margin_positions': quali_margin
            })

        # Build cumulative chart JSON for the two drivers using existing function
        try:
            # `df` is already the scored, joined frame for this season.
            chart_year = int(season) if season else int(df['year'].min())
            cumulative_chart = create_cumulative_points_chart(
                df, chart_year, scoring.points_system_label(None), [int(driver1_id), int(driver2_id)]
            )
        except Exception:
            cumulative_chart = None

        response = {
            'driver1_stats': driver1_stats,
            'driver2_stats': driver2_stats,
            'race_by_race': race_list,
            'session_h2h': session_h2h,
            'cumulative_chart': cumulative_chart,
            'data_version': version,
        }

        h2h_cache_put(cache_key, driver1_id, driver2_id, season, mode, response)
        return response
    except Exception as e:
        logger.exception(f"Error computing head-to-head stats: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get('/api/h2h-wikipedia')
async def api_h2h_wikipedia(driver1: int, driver2: int, season: Optional[int] = None):
    """Return a simple assembled summary for two drivers (offline fallback)."""
    try:
        _, _, drivers, seasons, _, _ = load_data()
        def brief(driver_id):
            row = drivers[drivers['driverId'] == int(driver_id)]
            if row.empty:
                return ''
            r = row.iloc[0]
            parts = [f"{r.get('forename','')} {r.get('surname','')}."]
            if 'dob' in r.index and not pd.isna(r['dob']):
                parts.append(f"Born {r['dob']}")
            if 'nationality' in r.index and not pd.isna(r['nationality']):
                parts.append(f"Nationality: {r['nationality']}")
            return ' '.join(parts)

        summary = f"{brief(driver1)}\n\n{brief(driver2)}\n\nNote: This is an offline summary. For richer summaries, enable external Wikipedia fetch." 
        return {'summary': summary}
    except Exception as e:
        logger.exception(f"Error building h2h summary: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


# Include modular API routers. This must stay below every definition above:
# routers/chat.py imports mcp_server, which does `from main import
# build_enriched_results, ...` at import time -- included any earlier, that
# import finds a half-initialised main and the app fails to start.
