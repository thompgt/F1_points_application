import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


# ============================================================================
# /api/seasons
# ============================================================================

@pytest.mark.needs_data
def test_seasons():
    resp = client.get('/api/seasons')
    assert resp.status_code == 200
    data = resp.json()
    assert 'seasons' in data
    assert isinstance(data['seasons'], list)


# ============================================================================
# /api/points-systems
# ============================================================================

def test_points_systems():
    resp = client.get('/api/points-systems')
    assert resp.status_code == 200
    data = resp.json()
    assert 'points_systems' in data
    for key in ('modern', 'classic', 'pre_1991', 'custom'):
        assert key in data['points_systems']


# ============================================================================
# /api/calculate-standings
# ============================================================================

@pytest.mark.needs_data
def test_calculate_standings_valid():
    """2009: Button's title, and the eight-scorer system's own numbers.

    Asserting only that a 'standings' key exists let every scoring bug in the
    audit through. 2009 is a good anchor because the era is fully modelled --
    no fastest-lap point, no sprints -- so the totals must be the real ones.
    """
    resp = client.post(
        '/api/calculate-standings',
        json={"season_year": 2009, "points_system": [10, 8, 6, 5, 4, 3, 2, 1]},
    )
    assert resp.status_code == 200
    data = resp.json()

    standings = data['standings']
    assert standings, "2009 returned an empty championship"
    assert [row['Position'] for row in standings[:3]] == [1, 2, 3]

    champion = standings[0]
    assert champion['surname'] == 'Button'
    assert champion['adjusted_points'] == 95.0
    assert champion['constructor_name'] == 'Brawn'
    assert standings[1]['surname'] == 'Vettel'
    assert standings[1]['adjusted_points'] == 84.0
    assert standings[2]['surname'] == 'Barrichello'
    assert standings[2]['adjusted_points'] == 77.0
    # Malaysia was stopped at 31 laps and paid half points, which is the only
    # reason anyone in 2009 finished on a half.
    webber = next(row for row in standings if row['surname'] == 'Webber')
    assert webber['adjusted_points'] == 69.5

    assert data['points_system_name'] == 'Eight-scorer era (2003-2009)'


@pytest.mark.needs_data
def test_standings_are_ordered_by_points_descending():
    resp = client.post('/api/calculate-standings', json={"season_year": 1995})
    totals = [row['adjusted_points'] for row in resp.json()['standings']]
    assert totals == sorted(totals, reverse=True)


@pytest.mark.needs_data
def test_a_retirement_inside_the_top_ten_does_not_score(monkeypatch):
    """End-to-end version of the headline finding, on the season that has it.

    1957 Monaco classified a car P7 in positionOrder with an engine failure.
    Under the old positionOrder scoring that entry collected points; the
    championship totals below are what the FIA actually awarded, minus the
    1950s fastest-lap point this app does not model.
    """
    resp = client.post(
        '/api/calculate-standings',
        json={"season_year": 1957, "points_system": [8, 6, 4, 3, 2]},
    )
    assert resp.status_code == 200
    standings = resp.json()['standings']
    assert standings[0]['surname'] == 'Fangio'
    # The real check: 8 races with 8+6+4+3+2 = 23 points on offer each, so the
    # season total is exactly 184 and not a point more. Paying retirements, or
    # paying both halves of a shared drive in full, breaks this immediately.
    assert sum(row['adjusted_points'] for row in standings) == 8 * 23


@pytest.mark.needs_data
def test_dnfs_plot_behind_the_last_finisher_of_their_own_race():
    """The timeline chart used a fixed 20 for DNFs.

    Grids ran to 26 cars in the 1950s, so a retirement was drawn *ahead* of
    genuinely classified finishers. The fallback is now one place behind that
    race's own entrant count.
    """
    import json

    import charts
    import f1_data

    for season, minimum in ((1955, 22), (2021, 20)):
        frame = f1_data.build_enriched_results(season=season)
        chart = json.loads(charts.create_race_results_timeline_chart(frame, season))
        plotted = [y for trace in chart['data'] for y in trace['y']]
        assert max(plotted) > minimum, (
            f"{season} plots nothing below P{minimum}; DNFs are being drawn "
            "among the classified finishers"
        )


@pytest.mark.needs_data
def test_calculate_standings_no_data_returns_404():
    # 2029 passes Pydantic's range validation but has no underlying data.
    resp = client.post('/api/calculate-standings', json={"season_year": 2029})
    assert resp.status_code == 404


def test_calculate_standings_missing_season_year_returns_422():
    resp = client.post('/api/calculate-standings', json={})
    assert resp.status_code == 422


def test_calculate_standings_season_out_of_range_returns_422():
    resp = client.post('/api/calculate-standings', json={"season_year": 1800})
    assert resp.status_code == 422


# ============================================================================
# /api/races
# ============================================================================

@pytest.mark.needs_data
def test_races_valid_season():
    resp = client.get('/api/races?season=2009')
    assert resp.status_code == 200
    data = resp.json()
    assert 'races' in data
    assert isinstance(data['races'], list)
    if data['races']:
        assert 'year' in data['races'][0]


@pytest.mark.needs_data
def test_races_missing_season_returns_422():
    resp = client.get('/api/races')
    assert resp.status_code == 422


@pytest.mark.needs_data
def test_races_season_out_of_range_returns_422():
    resp = client.get('/api/races?season=1800')
    assert resp.status_code == 422


# ============================================================================
# /api/race-results
# ============================================================================

@pytest.mark.needs_data
def test_race_results_api():
    resp = client.post('/api/race-results', json={
        "season_year": 2023,
        "race_id": 1101
    })
    # If 2023 data isn't in the small sample, it might 404, but we check if it handles the request
    assert resp.status_code in (200, 404)
    if resp.status_code == 200:
        data = resp.json()
        assert 'results' in data
        assert 'race_name' in data


@pytest.mark.needs_data
def test_race_results_rows_carry_a_team_colour():
    from team_colors import team_color

    resp = client.post('/api/race-results', json={"season_year": 1988, "race_id": 383})
    assert resp.status_code == 200
    winner = resp.json()['results'][0]
    assert winner['surname'] == 'Berger'
    assert winner['team_color'] == team_color('Ferrari')


@pytest.mark.needs_data
def test_race_results_requires_race_number_or_id():
    resp = client.post('/api/race-results', json={"season_year": 2009})
    assert resp.status_code == 422


@pytest.mark.needs_data
def test_race_results_unknown_race_id_returns_404():
    resp = client.post('/api/race-results', json={"season_year": 2009, "race_id": 999999})
    assert resp.status_code == 404


# ============================================================================
# /api/drivers
# ============================================================================

@pytest.mark.needs_data
def test_drivers_all():
    resp = client.get('/api/drivers')
    assert resp.status_code == 200
    data = resp.json()
    assert 'drivers' in data
    assert isinstance(data['drivers'], list)
    assert len(data['drivers']) > 0


@pytest.mark.needs_data
def test_drivers_filtered_by_season():
    resp = client.get('/api/drivers?season=2009')
    assert resp.status_code == 200
    data = resp.json()
    assert 'drivers' in data


# ============================================================================
# /api/head-to-head
# ============================================================================

@pytest.mark.needs_data
def test_head_to_head_basic():
    # pick two driver ids from dataset (1 and 3 are typical)
    resp = client.get('/api/head-to-head?driver1_id=1&driver2_id=3&mode=season')
    assert resp.status_code in (200, 404)
    if resp.status_code == 200:
        data = resp.json()
        assert 'driver1_stats' in data and 'driver2_stats' in data


def test_head_to_head_same_driver_returns_422():
    resp = client.get('/api/head-to-head?driver1_id=1&driver2_id=1')
    assert resp.status_code == 422


# ============================================================================
# /api/h2h-wikipedia
# ============================================================================

@pytest.mark.needs_data
def test_h2h_wikipedia():
    resp = client.get('/api/h2h-wikipedia?driver1=1&driver2=3')
    assert resp.status_code == 200
    data = resp.json()
    assert 'summary' in data


# ============================================================================
# /api/race/{race_id}
# ============================================================================

@pytest.mark.needs_data
def test_race_detail_valid():
    resp = client.get('/api/race/1')
    assert resp.status_code == 200
    data = resp.json()
    assert data['raceId'] == 1
    assert 'results' in data


@pytest.mark.needs_data
def test_race_detail_not_found():
    resp = client.get('/api/race/999999')
    assert resp.status_code == 404


# ============================================================================
# Health probes
# ============================================================================

def test_health():
    resp = client.get('/health')
    assert resp.status_code == 200
    data = resp.json()
    assert data['status'] == 'healthy'


def test_ready():
    resp = client.get('/ready')
    assert resp.status_code in (200, 503)
    data = resp.json()
    assert data['status'] in ('ready', 'not_ready')
    assert 'checks' in data
    assert (resp.status_code == 200) == (data['status'] == 'ready')


def test_live():
    resp = client.get('/live')
    assert resp.status_code == 200
    data = resp.json()
    assert data['status'] == 'alive'


def test_health_detailed():
    resp = client.get('/health/detailed')
    assert resp.status_code == 200
    data = resp.json()
    assert 'database' in data and 'cache' in data and 'data_files' in data


# ============================================================================
# Head-to-head response cache
# ============================================================================

def _sample_payload(marker):
    """A payload shaped like a real head-to-head response."""
    return {
        'driver1_stats': {'avg_finish': marker, 'radar_scores': {}},
        'driver2_stats': {'avg_finish': 0, 'radar_scores': {}},
        'race_by_race': [],
        'session_h2h': {'sessions': [], 'quali_pace': {}},
        'cumulative_chart': None,
    }


def _clear_h2h_rows(key):
    import h2h_cache
    from db import HeadToHeadCache, SessionLocal

    with SessionLocal() as db:
        db.query(HeadToHeadCache).filter_by(
            driver1_id=key[0], driver2_id=key[1], season=key[2], mode=key[3]
        ).delete()
        db.commit()
    if h2h_cache.REDIS_CLIENT:
        h2h_cache.REDIS_CLIENT.delete(f"h2h:test:{key[0]}:{key[1]}")


def test_h2h_cache_round_trips():
    import h2h_cache

    key = (999001, 999002, 1999, 'season')
    _clear_h2h_rows(key)
    try:
        assert h2h_cache.h2h_cache_get('h2h:test:999001:999002', *key) is None
        h2h_cache.h2h_cache_put('h2h:test:999001:999002', *key, _sample_payload(1))
        assert h2h_cache.h2h_cache_get('h2h:test:999001:999002', *key)['driver1_stats']['avg_finish'] == 1
    finally:
        _clear_h2h_rows(key)


def test_h2h_cache_upserts_instead_of_growing():
    """The SQL cache used to INSERT a row per miss and read back the newest.

    Re-seeding the data then meant the table grew forever while serving the
    original answer, because nothing expired or replaced it.
    """
    import h2h_cache
    from db import HeadToHeadCache, SessionLocal

    key = (999003, 999004, 1999, 'season')
    _clear_h2h_rows(key)
    try:
        for marker in range(1, 4):
            h2h_cache.h2h_cache_put('h2h:test:999003:999004', *key, _sample_payload(marker))

        with SessionLocal() as db:
            rows = db.query(HeadToHeadCache).filter_by(
                driver1_id=key[0], driver2_id=key[1], season=key[2], mode=key[3]
            ).count()
        assert rows == 1, f"three writes left {rows} rows behind"

        served = h2h_cache.h2h_cache_get('h2h:test:999003:999004', *key)
        assert served['driver1_stats']['avg_finish'] == 3, "cache served a stale payload"
    finally:
        _clear_h2h_rows(key)


def test_h2h_cache_expires_old_sql_rows(monkeypatch):
    """Redis rows had a 1h TTL; SQL rows had none at all."""
    import h2h_cache

    key = (999005, 999006, 1999, 'season')
    _clear_h2h_rows(key)
    try:
        h2h_cache.h2h_cache_put('h2h:test:999005:999006', *key, _sample_payload(1))
        assert h2h_cache.h2h_cache_get('h2h:test:999005:999006', *key) is not None

        # Re-read with a cutoff past the row's timestamp. Not a TTL of 0: MySQL
        # DATETIME rounds fractional seconds, so a row written at :11.6 is stored
        # as :12, up to half a second in the future, and a cutoff of "now" then
        # failed this test depending on the fraction of the second.
        monkeypatch.setattr(h2h_cache, 'H2H_CACHE_TTL_SECONDS', -2)
        if h2h_cache.REDIS_CLIENT:
            h2h_cache.REDIS_CLIENT.delete('h2h:test:999005:999006')
        assert h2h_cache.h2h_cache_get('h2h:test:999005:999006', *key) is None
    finally:
        _clear_h2h_rows(key)


def test_h2h_cache_read_survives_a_broken_backend(monkeypatch):
    """A dead cache must degrade to a miss, not a 500 -- but must be counted."""
    import h2h_cache

    class Broken:
        def get(self, *args, **kwargs):
            raise RuntimeError("redis is down")

        def set(self, *args, **kwargs):
            raise RuntimeError("redis is down")

        def delete(self, *args, **kwargs):
            return None

    monkeypatch.setattr(h2h_cache, 'REDIS_CLIENT', Broken())
    before = h2h_cache.metrics.h2h_cache_total.labels(backend='redis', outcome='error')._value.get()
    assert h2h_cache.h2h_cache_get('h2h:test:broken', 999007, 999008, 1999, 'season') is None
    after = h2h_cache.metrics.h2h_cache_total.labels(backend='redis', outcome='error')._value.get()
    assert after == before + 1, "a broken cache went unrecorded"


# ============================================================================
# Rate limiter client identification
# ============================================================================

def _limiter(trusted=None):
    from middleware import RateLimitMiddleware

    return RateLimitMiddleware(app=None, trusted_proxies=trusted)


class _FakeRequest:
    def __init__(self, peer, forwarded=None):
        self.client = type('C', (), {'host': peer})()
        self.headers = {'X-Forwarded-For': forwarded} if forwarded else {}


def test_forwarded_header_is_ignored_from_an_untrusted_peer():
    """Otherwise the limiter is decorative: one header buys a fresh bucket."""
    limiter = _limiter()
    request = _FakeRequest('203.0.113.9', forwarded='1.2.3.4')
    assert limiter._get_client_id(request) == '203.0.113.9'


def test_forwarded_header_is_honoured_behind_a_trusted_proxy():
    limiter = _limiter('10.0.0.0/8')
    request = _FakeRequest('10.1.2.3', forwarded='203.0.113.9')
    assert limiter._get_client_id(request) == '203.0.113.9'


def test_spoofed_entries_left_of_the_real_client_are_discarded():
    """A client can prepend anything; only the right-hand hops are trustworthy.

    Here the client claims to be 9.9.9.9, the real edge saw 203.0.113.9, and the
    internal proxy chain is ours. Walking from the right past the trusted hops
    lands on 203.0.113.9, not the value the client made up.
    """
    limiter = _limiter('10.0.0.0/8')
    request = _FakeRequest('10.1.2.3', forwarded='9.9.9.9, 203.0.113.9, 10.4.5.6')
    assert limiter._get_client_id(request) == '203.0.113.9'


def test_a_garbage_forwarded_value_does_not_mint_a_bucket():
    limiter = _limiter()
    request = _FakeRequest('203.0.113.9', forwarded='not-an-ip')
    assert limiter._get_client_id(request) == '203.0.113.9'


def test_unparseable_trusted_proxy_entries_are_dropped_not_trusted():
    limiter = _limiter('not-a-network, 10.0.0.0/8')
    from middleware import _is_trusted
    assert _is_trusted('10.1.2.3', limiter.trusted_proxies) is True
    assert _is_trusted('203.0.113.9', limiter.trusted_proxies) is False


@pytest.mark.needs_data
def test_standings_carry_the_real_result_alongside_the_recalculated_one():
    """1988 is the season the redesigned page leads with.

    Under modern points Prost beats Senna; officially Senna won 90-87 because
    only the best 11 scores counted. Each row has to carry both sides of that,
    plus wins, podiums and a team colour, or the comparison can't be drawn.
    """
    resp = client.post(
        '/api/calculate-standings',
        json={"season_year": 1988, "points_system": [25, 18, 15, 12, 10, 8, 6, 4, 2, 1]},
    )
    assert resp.status_code == 200
    data = resp.json()

    prost, senna = data['standings'][:2]
    assert (prost['surname'], prost['adjusted_points']) == ('Prost', 301.0)
    assert (prost['official_position'], prost['official_points']) == (2, 87.0)
    assert (senna['surname'], senna['official_position'], senna['official_points']) == ('Senna', 1, 90.0)
    assert (prost['wins'], prost['podiums']) == (7, 14)
    assert (senna['wins'], senna['podiums']) == (8, 11)
    assert prost['team_color'].startswith('#')

    winners = data['race_winners']
    assert len(winners) == 16
    assert [w['round'] for w in winners] == list(range(1, 17))
    assert winners[11]['surname'] == 'Berger'  # Monza
    assert all(isinstance(w['raceId'], int) for w in winners)


@pytest.mark.needs_data
def test_chart_lines_are_coloured_by_team_with_teammates_dashed():
    import json

    import charts
    import f1_data
    from team_colors import team_color

    frame = f1_data.build_enriched_results([25, 18, 15, 12, 10, 8, 6, 4, 2, 1], season=1988)
    chart = json.loads(charts.create_title_fight_chart(frame, 1988, "Modern"))
    lines = {trace['name']: trace['line'] for trace in chart['data']}

    assert lines['A. Prost'] == {'dash': 'solid', 'color': team_color('McLaren')}
    assert lines['A. Senna'] == {'dash': 'dash', 'color': team_color('McLaren')}


def test_static_assets_are_served():
    resp = client.get('/static/css/app.css')
    assert resp.status_code == 200
    assert 'text/css' in resp.headers['content-type']


def test_static_assets_do_not_use_up_the_burst_limit():
    """A page load fetches a stylesheet and ~10 JS modules before its API calls.

    With those counted, a cold load hit the 10-per-second burst limit and the
    page's own requests were rejected.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from middleware import RateLimitMiddleware

    app = FastAPI()
    app.add_middleware(RateLimitMiddleware, burst_limit=3)

    @app.get('/static/{name}')
    def asset(name: str):
        return {'name': name}

    @app.get('/api/thing')
    def thing():
        return {'ok': True}

    limited = TestClient(app)
    for i in range(10):
        assert limited.get(f'/static/file{i}.js').status_code == 200
    assert limited.get('/api/thing').status_code == 200
