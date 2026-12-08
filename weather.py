"""Optional hourly outdoor conditions from Open-Meteo, cached by local run ID."""
from contextlib import closing
from pathlib import Path
import sqlite3

import pandas as pd
import requests

from mechanics import number


def cached_weather(directory):
    path = Path(directory) / 'weather.sqlite'
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path)) as db:
        return {key: (temp, humidity, wind) for key, temp, humidity, wind in
                db.execute('SELECT id, temp_f, humidity, wind_mph FROM conditions')}


def fetch_weather(directory, runs):
    pending = runs[runs.weather_cell.notna() & ~runs.id.isin(cached_weather(directory))].copy()
    pending['hour'] = pending.date.dt.round('h')
    count = 0
    with requests.Session() as session, closing(sqlite3.connect(Path(directory) / 'weather.sqlite')) as db:
        db.execute('CREATE TABLE IF NOT EXISTS conditions (id TEXT PRIMARY KEY, temp_f REAL, humidity REAL, wind_mph REAL)')
        for (lat, lon), group in pending.groupby('weather_cell', sort=False):
            params = {
                'latitude': lat, 'longitude': lon, 'timezone': 'GMT',
                'start_date': group.hour.min().date().isoformat(),
                'end_date': group.hour.max().date().isoformat(),
                'hourly': 'temperature_2m,relative_humidity_2m,wind_speed_10m',
                'temperature_unit': 'fahrenheit', 'wind_speed_unit': 'mph',
            }
            response = session.get('https://archive-api.open-meteo.com/v1/archive', params=params, timeout=30)
            response.raise_for_status()
            hourly = response.json()['hourly']
            data = dict(zip(hourly['time'], zip(hourly['temperature_2m'],
                                                hourly['relative_humidity_2m'], hourly['wind_speed_10m'])))
            with db:
                for run in group.itertuples():
                    conditions = data.get(run.hour.strftime('%Y-%m-%dT%H:%M'))
                    if conditions is None or number(conditions[0]) is None:
                        continue
                    db.execute('INSERT OR REPLACE INTO conditions VALUES (?, ?, ?, ?)',
                               (run.id, *map(number, conditions)))
                    count += 1
    return count


def weather_label(values):
    if values is None:
        return ''
    temp, humidity, wind = values
    parts = [f'{temp:.0f}°F']
    if humidity is not None:
        parts.append(f'{humidity:.0f}% humidity')
    if wind is not None:
        parts.append(f'{wind:.0f} mph wind')
    return ' · '.join(parts) + '<br>'
