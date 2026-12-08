"""Plotly chart builders for the standings, what-if and timeline views."""

import json
from typing import List, Optional

import pandas as pd
import plotly.express as px
from plotly.utils import PlotlyJSONEncoder

import scoring
from team_colors import team_color



_TEAMMATE_DASHES = ('solid', 'dash', 'dot', 'dashdot')


def _style_traces_by_team(traces, frame, label_col):
    """Colour each trace by its team; teammates share the colour, not the dash.

    ``traces`` must already be in championship order, so the team leader gets
    the solid line. A trace's label is matched to the constructor the driver
    drove for most often in ``frame``. Frames without constructor names (some
    test fixtures) are left alone. Only colour and dash are set: the page and
    the PDF report each apply their own background and fonts.
    """
    if 'constructor_name' not in frame.columns or label_col not in frame.columns:
        return traces
    named = frame.dropna(subset=['constructor_name'])
    if named.empty:
        return traces
    primary = named.groupby(label_col)['constructor_name'].agg(lambda s: s.mode().iloc[0])
    used = {}
    for trace in traces:
        constructor = primary.get(trace['name'].split(': ', 1)[-1]) if label_col != 'constructor_name' else trace['name']
        if constructor is None:
            continue
        nth = used.get(constructor, 0)
        used[constructor] = nth + 1
        color = team_color(constructor)
        trace['line'] = {**trace.get('line', {}), 'color': color, 'dash': _TEAMMATE_DASHES[nth % len(_TEAMMATE_DASHES)]}
        trace['marker'] = {**trace.get('marker', {}), 'color': color}
    return traces


def create_title_fight_chart(adjusted_results_with_races, season_year, points_system_name):
    """Create a Title Fight chart showing drivers within 10% of the champion, or the runner-up if none qualify."""
    season_results = adjusted_results_with_races[adjusted_results_with_races['year'] == season_year]
    if season_results.empty:
        return None
    standings = season_results.groupby(['driverId', 'surname', 'forename'], as_index=False)['adjusted_points'].sum()
    standings = standings.sort_values(by='adjusted_points', ascending=False).reset_index(drop=True)
    champion_points = standings.iloc[0]['adjusted_points']
    within_10pct = standings[standings['adjusted_points'] >= 0.9 * champion_points]
    if len(within_10pct) > 1:
        title_fight_driver_ids = within_10pct['driverId'].tolist()
    else:
        title_fight_driver_ids = standings.iloc[:2]['driverId'].tolist()

    # Prepare cumulative points for qualifying drivers
    race_number_col = 'round' if 'round' in season_results.columns else None
    if race_number_col is not None:
        season_results['race_number'] = season_results[race_number_col]
        season_results = season_results.sort_values(by=['race_number', 'positionOrder'])
    else:
        season_results = season_results.sort_values(by=['year', 'raceId', 'positionOrder'])
        season_results['race_number'] = season_results.groupby('year')['raceId'].rank(method='dense').astype(int)

    season_results['driver_label'] = season_results.apply(lambda row: f"{row['forename'][0]}. {row['surname']}", axis=1)
    season_results['cumulative_points'] = season_results.groupby(['driver_label'])['adjusted_points'].cumsum()
    season_results_filtered = season_results[season_results['driverId'].isin(title_fight_driver_ids)]

    # Build serializable traces (plain Python lists) to avoid binary-packed arrays
    traces = []
    # Sort drivers by final cumulative points descending so legend is ordered by points
    driver_order = (
        season_results_filtered.groupby('driver_label')['cumulative_points']
        .max()
        .sort_values(ascending=False)
        .index
        .tolist()
    )
    for driver_label in driver_order:
        grp = season_results_filtered[season_results_filtered['driver_label'] == driver_label]
        x = grp['race_number'].astype(int).tolist()
        y = grp['cumulative_points'].astype(float).tolist()
        traces.append({
            'x': x,
            'y': y,
            'mode': 'lines+markers',
            'name': driver_label,
            'type': 'scatter',
            'marker': {'symbol': 'circle'},
            'line': {'dash': 'solid'}
        })

    _style_traces_by_team(traces, season_results_filtered, 'driver_label')

    layout = {
        'title': f'Title Fight: Cumulative Points for Top Contenders in {season_year} ({points_system_name})',
        'height': 400,
        'showlegend': True,
        'legend': dict(orientation="v", yanchor="top", y=1, xanchor="left", x=1.02),
        'xaxis': {'title': 'Race Number'},
        'yaxis': {'title': 'Cumulative Points'},
    }
    return json.dumps({'data': traces, 'layout': layout}, cls=PlotlyJSONEncoder)

def create_cumulative_points_chart(adjusted_results_with_races, season_year, points_system_name, selected_driver_ids: Optional[List[int]] = None):
    """Create a cumulative points chart using Plotly"""
    season_results = adjusted_results_with_races[adjusted_results_with_races['year'] == season_year].copy()
    
    if season_results.empty:
        return None
    
    # Use 'round' column if available, otherwise create race numbers from raceId
    if 'round' in season_results.columns:
        season_results = season_results.sort_values(by=['round', 'driverId'])
        season_results['race_number'] = season_results['round']
    else:
        # Create consistent race numbering
        race_order = season_results[['raceId']].drop_duplicates().sort_values('raceId').reset_index(drop=True)
        race_order['race_number'] = race_order.index + 1
        season_results = pd.merge(season_results, race_order, on='raceId')
        season_results = season_results.sort_values(by=['race_number', 'driverId'])
    
    # Calculate cumulative points for each driver
    season_results = season_results.sort_values(['driverId', 'race_number'])
    season_results['cumulative_points'] = season_results.groupby('driverId')['adjusted_points'].cumsum()
    
    # Determine which drivers to include
    if selected_driver_ids:
        top_drivers_list = selected_driver_ids
    else:
        # Get top 10 drivers by total points
        driver_totals = (
            season_results.groupby('driverId')['adjusted_points']
            .sum()
            .sort_values(ascending=False)
            .head(10)
        )
        top_drivers_list = driver_totals.index.tolist()
    
    # Filter for selected drivers
    season_results_filtered = season_results[season_results['driverId'].isin(top_drivers_list)].copy()
    
    # Create driver label for legend
    season_results_filtered['driver_label'] = season_results_filtered['forename'] + ' ' + season_results_filtered['surname']
    
    # Sort by race number for proper line plotting
    season_results_filtered = season_results_filtered.sort_values(['driver_label', 'race_number'])
    
    # Create the plot
    fig = px.line(
        season_results_filtered,
        x='race_number',
        y='cumulative_points',
        color='driver_label',
        title=f'Cumulative Points - {season_year} Season ({points_system_name})',
        labels={'race_number': 'Race Number', 'cumulative_points': 'Cumulative Points', 'driver_label': 'Driver'},
        markers=True
    )
    fig.update_layout(
        height=600,
        showlegend=True,
        legend=dict(orientation="v", yanchor="top", y=1, xanchor="left", x=1.02),
        xaxis_title='Race Number',
        yaxis_title='Cumulative Points',
        template='plotly_white'
    )
    
    # Build serializable traces (plain Python lists) to avoid binary-packed arrays
    traces = []
    # Sort drivers by final cumulative points descending so legend is ordered by points
    driver_order = (
        season_results_filtered.groupby('driver_label')['cumulative_points']
        .max()
        .sort_values(ascending=False)
        .index
        .tolist()
    )
    for driver_label in driver_order:
        grp = season_results_filtered[season_results_filtered['driver_label'] == driver_label]
        x = grp['race_number'].astype(int).tolist()
        y = grp['cumulative_points'].astype(float).tolist()
        traces.append({
            'x': x,
            'y': y,
            'mode': 'lines+markers',
            'name': driver_label,
            'type': 'scatter',
            'marker': {'symbol': 'circle'},
            'line': {'dash': 'solid'}
        })
    _style_traces_by_team(traces, season_results_filtered, 'driver_label')

    layout = fig.to_dict().get('layout', {})
    return json.dumps({'data': traces, 'layout': layout}, cls=PlotlyJSONEncoder)


def create_what_if_battle_chart(promoted_results_with_races, top_10_driver_ids, season_year, points_system_name):
    """Create a cumulative points chart tracking the new top 10 championship battle round-by-round."""
    season_results = promoted_results_with_races[
        (promoted_results_with_races['year'] == season_year) &
        (promoted_results_with_races['driverId'].isin(top_10_driver_ids))
    ].copy()

    if season_results.empty:
        return None

    # Sort races by round or raceId
    if 'round' in season_results.columns:
        season_results['race_number'] = season_results['round']
    else:
        race_order = season_results[['raceId']].drop_duplicates().sort_values('raceId').reset_index(drop=True)
        race_order['race_number'] = race_order.index + 1
        season_results = pd.merge(season_results, race_order, on='raceId')

    season_results = season_results.sort_values(by=['driverId', 'race_number'])
    season_results['cumulative_points'] = season_results.groupby('driverId')['adjusted_points'].cumsum()
    season_results['driver_label'] = season_results['forename'] + ' ' + season_results['surname']

    # Order drivers by final cumulative points descending
    driver_final_pts = (
        season_results.groupby(['driverId', 'driver_label'])['cumulative_points']
        .max()
        .sort_values(ascending=False)
        .reset_index()
    )

    palette = [
        "#e10600", "#ffd700", "#00d2be", "#0600ef", "#ff8700",
        "#0090ff", "#9000c0", "#229971", "#52e252", "#ffffff"
    ]

    traces = []
    for idx, row in driver_final_pts.iterrows():
        driver_label = row['driver_label']
        d_id = row['driverId']
        grp = season_results[season_results['driverId'] == d_id].sort_values('race_number')
        x = grp['race_number'].astype(int).tolist()
        y = grp['cumulative_points'].astype(float).tolist()
        color = palette[idx % len(palette)]

        traces.append({
            'x': x,
            'y': y,
            'mode': 'lines+markers',
            'name': f"P{idx+1}: {driver_label}",
            'type': 'scatter',
            'marker': {'symbol': 'circle', 'size': 6, 'color': color},
            'line': {'color': color, 'width': 2.5}
        })
    _style_traces_by_team(traces, season_results, 'driver_label')

    layout = {
        'title': f'What-If Championship Battle: New Top 10 Drivers ({season_year} - {points_system_name})',
        'height': 550,
        'paper_bgcolor': 'rgba(30, 30, 30, 0.95)',
        'plot_bgcolor': 'rgba(20, 20, 20, 0.8)',
        'font': {'color': '#ffffff', 'family': 'Segoe UI, sans-serif'},
        'xaxis': {
            'title': 'Race Round',
            'gridcolor': 'rgba(255, 255, 255, 0.1)',
            'dtick': 1,
            'color': '#ffffff'
        },
        'yaxis': {
            'title': 'Cumulative Points',
            'gridcolor': 'rgba(255, 255, 255, 0.1)',
            'color': '#ffffff'
        },
        'legend': {
            'orientation': 'v',
            'yanchor': 'top',
            'y': 1,
            'xanchor': 'left',
            'x': 1.02,
            'font': {'color': '#ffffff'}
        },
        'hovermode': 'x unified'
    }

    return json.dumps({'data': traces, 'layout': layout}, cls=PlotlyJSONEncoder)


def create_points_distribution_chart(standings, season_year, points_system_name):
    """Create a points distribution chart showing top drivers' total points"""
    if standings.empty:
        return None
    
    # Take top 15 drivers and create full name label
    top_standings = standings.head(15).copy()
    top_standings['driver_name'] = top_standings['forename'] + ' ' + top_standings['surname']
    
    # Ensure bars are sorted by points descending
    top_standings = top_standings.sort_values(by='adjusted_points', ascending=False)
    fig = px.bar(
        top_standings,
        x='driver_name',
        y='adjusted_points',
        title=f'Final Points Distribution - {season_year} Season ({points_system_name})',
        labels={'driver_name': 'Driver', 'adjusted_points': 'Total Points'},
        color='adjusted_points',
        color_continuous_scale='Viridis',
        text='adjusted_points'
    )
    
    fig.update_traces(texttemplate='%{text:.1f}', textposition='outside')
    
    fig.update_layout(
        height=500,
        xaxis_tickangle=-45,
        showlegend=False,
        xaxis_title='Driver',
        yaxis_title='Total Points',
        template='plotly_white'
    )
    
    # Build serializable bar trace and layout
    x = top_standings['driver_name'].tolist()
    y = top_standings['adjusted_points'].astype(float).tolist()
    bar = {
        'x': x,
        'y': y,
        'type': 'bar',
        'text': y
    }
    if 'constructor_name' in top_standings.columns:
        bar['marker'] = {'color': [team_color(c) for c in top_standings['constructor_name']]}
    traces = [bar]
    layout = fig.to_dict().get('layout', {})
    return json.dumps({'data': traces, 'layout': layout}, cls=PlotlyJSONEncoder)

def create_constructors_cumulative_chart(adjusted_results_with_races, season_year, points_system_name):
    """Create constructors cumulative points chart over the season."""
    season_results = adjusted_results_with_races[adjusted_results_with_races['year'] == season_year].copy()
    if season_results.empty or 'constructor_name' not in season_results.columns:
        return None

    # Use 'round' column if available, otherwise create race numbers
    if 'round' in season_results.columns:
        season_results['race_number'] = season_results['round']
    else:
        # Create consistent race numbering
        race_order = season_results[['raceId']].drop_duplicates().sort_values('raceId').reset_index(drop=True)
        race_order['race_number'] = race_order.index + 1
        season_results = pd.merge(season_results, race_order, on='raceId')

    # Sum all drivers' points per constructor per race
    constructor_race_points = season_results.groupby(['race_number', 'constructor_name'], as_index=False)['adjusted_points'].sum()
    constructor_race_points = constructor_race_points.sort_values(by=['constructor_name', 'race_number'])
    
    # Calculate cumulative sum for each constructor
    constructor_race_points['cumulative_points'] = constructor_race_points.groupby('constructor_name')['adjusted_points'].cumsum()
    
    # Get top 10 constructors by final total points
    final_totals = constructor_race_points.groupby('constructor_name')['cumulative_points'].max().sort_values(ascending=False).head(10)
    top_constructors = final_totals.index.tolist()
    
    constructor_filtered = constructor_race_points[constructor_race_points['constructor_name'].isin(top_constructors)]

    fig = px.line(
        constructor_filtered,
        x='race_number',
        y='cumulative_points',
        color='constructor_name',
        title=f'Constructors Cumulative Points - {season_year} Season ({points_system_name})',
        labels={'race_number': 'Race Number', 'cumulative_points': 'Cumulative Points', 'constructor_name': 'Constructor'},
        markers=True
    )
    fig.update_layout(
        height=600,
        showlegend=True,
        legend=dict(orientation="v", yanchor="top", y=1, xanchor="left", x=1.02),
        xaxis_title='Race Number',
        yaxis_title='Cumulative Points',
        template='plotly_white'
    )
    # Build serializable traces for constructors cumulative chart, ordered by final totals descending
    traces = []
    for constructor_name in final_totals.index.tolist():
        grp = constructor_filtered[constructor_filtered['constructor_name'] == constructor_name]
        x = grp['race_number'].astype(int).tolist()
        y = grp['cumulative_points'].astype(float).tolist()
        traces.append({
            'x': x,
            'y': y,
            'mode': 'lines+markers',
            'name': constructor_name,
            'type': 'scatter',
            'marker': {'symbol': 'circle'},
            'line': {'dash': 'solid'}
        })
    _style_traces_by_team(traces, constructor_filtered, 'constructor_name')

    layout = fig.to_dict().get('layout', {})
    return json.dumps({'data': traces, 'layout': layout}, cls=PlotlyJSONEncoder)


def create_race_results_timeline_chart(adjusted_results_with_races, season_year, selected_driver_ids: Optional[List[int]] = None):
    """Create a race results timeline chart showing finishing positions across the season."""
    season_results = adjusted_results_with_races[adjusted_results_with_races['year'] == season_year].copy()
    
    if season_results.empty:
        return None
    
    # Where to plot a car that did not finish. A fixed 20 put DNFs *ahead* of
    # classified finishers in any season with a bigger grid -- 22 to 26 through
    # the 1990s, 30-odd in the 1950s. Use one place behind the last entrant of
    # that particular race instead, computed before the driver filter below so
    # it reflects the whole field rather than the drivers on screen.
    entrants_per_race = season_results.groupby('raceId')['driverId'].nunique()
    dnf_position = season_results['raceId'].map(entrants_per_race).fillna(20) + 1
    season_results['plot_position'] = (
        scoring.classified_position(season_results).fillna(dnf_position).astype(int)
    )

    # Use 'round' column if available
    if 'round' in season_results.columns:
        season_results['race_number'] = season_results['round']
    else:
        race_order = season_results[['raceId']].drop_duplicates().sort_values('raceId').reset_index(drop=True)
        race_order['race_number'] = race_order.index + 1
        season_results = pd.merge(season_results, race_order, on='raceId')

    # Create driver label
    season_results['driver_label'] = season_results['forename'] + ' ' + season_results['surname']
    
    # Filter by selected drivers or get top 10
    if selected_driver_ids:
        season_results = season_results[season_results['driverId'].isin(selected_driver_ids)]
    else:
        # Get top 10 by total points
        driver_totals = (
            season_results.groupby('driverId')['adjusted_points']
            .sum()
            .sort_values(ascending=False)
            .head(10)
        )
        season_results = season_results[season_results['driverId'].isin(driver_totals.index)]
    
    # Sort by race number and position
    season_results = season_results.sort_values(['driver_label', 'race_number'])
    
    # Create line chart with positions (inverted Y-axis so 1st place is at top)
    fig = px.line(
        season_results,
        x='race_number',
        y='plot_position',
        color='driver_label',
        title=f'Race Results Timeline - {season_year} Season',
        labels={'race_number': 'Race Number', 'plot_position': 'Finishing Position', 'driver_label': 'Driver'},
        markers=True
    )
    
    fig.update_layout(
        height=500,
        yaxis=dict(autorange='reversed'),  # Invert so P1 is at top
        showlegend=True,
        legend=dict(orientation="v", yanchor="top", y=1, xanchor="left", x=1.02),
        xaxis_title='Race Number',
        yaxis_title='Finishing Position',
        template='plotly_white'
    )
    
    # Build serializable traces
    traces = []
    for driver_label in season_results['driver_label'].unique():
        grp = season_results[season_results['driver_label'] == driver_label]
        x = grp['race_number'].astype(int).tolist()
        y = grp['plot_position'].astype(int).tolist()
        traces.append({
            'x': x,
            'y': y,
            'mode': 'lines+markers',
            'name': driver_label,
            'type': 'scatter',
            'marker': {'symbol': 'circle'},
            'line': {'dash': 'solid'}
        })
    _style_traces_by_team(traces, season_results, 'driver_label')

    layout = fig.to_dict().get('layout', {})
    return json.dumps({'data': traces, 'layout': layout}, cls=PlotlyJSONEncoder)
