"""Daily Garmin wellness summaries for the local training dashboard."""
from datetime import date, timedelta
from pathlib import Path
import sqlite3
from contextlib import closing

import pandas as pd
import requests

from garmin_sync import BASE, authenticate
from mechanics import number


FIELDS = {'rhr': 'Resting heart rate (bpm)', 'hrv': 'Overnight HRV (ms)', 'sleep': 'Sleep score'}


def daily_values(payload, metric):
    if isinstance(payload, dict):
        for field in ('data', 'hrvSummaries', 'dailySleepSummaries', 'sleepSummaries'):
            if field in payload:
                payload = payload[field]
                break
    if not isinstance(payload, list):
        raise ValueError('Unexpected Garmin summary format')
    for row in payload:
        if not isinstance(row, dict):
            continue
        day = row.get('calendarDate') or row.get('date') or row.get('summaryDate')
        if not day:
            continue
        if metric == 'sleep':
            value = row.get('sleepScore')
            if value is None:
                value = ((row.get('sleepScores') or {}).get('overall') or {}).get('value')
            if isinstance(value, dict):
                value = value.get('value')
        elif metric == 'hrv':
            value = row.get('lastNightAvg')
        else:
            value = resting_rate(row)
        value = number(value)
        if value is not None and value > 0 and (metric != 'sleep' or value <= 100):
            yield date.fromisoformat(day), metric, value


def resting_rate(row):
    for key in ('restingHeartRate', 'restingHeartRateInBeatsPerMinute', 'restingHeartRateBpm'):
        value = number(row.get(key))
        if value is not None and value > 0:
            return value
    return None


def fill_resting_rates(session, headers, today, rows, directory):
    known = {day for day, metric, _ in rows if metric == 'rhr'}
    path = Path(directory) / 'recovery.sqlite'
    if path.exists():
        with closing(sqlite3.connect(path)) as db:
            known.update(day for day, in db.execute("SELECT day FROM readings WHERE metric='rhr' AND day < ?", (today.isoformat(),)))
    for offset in range(35):
        day = (today - timedelta(days=offset)).isoformat()
        if day in known:
            continue
        try:
            response = session.get(BASE + '/wellness-service/wellness/dailyHeartRate',
                                   headers=headers, params={'date': day}, timeout=20)
            if response.status_code in (204, 404):
                continue
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError):
            return 'Daily heart-rate lookup failed. Check Garmin access and retry later.'
        if isinstance(payload, dict) and isinstance(payload.get('data'), dict):
            payload = payload['data']
        if not isinstance(payload, dict) or payload.get('calendarDate', day) != day:
            continue
        value = resting_rate(payload)
        if value is not None:
            rows.append((day, 'rhr', value))
            known.add(day)
    if not known:
        return 'Garmin returned no recognizable resting heart rate in either daily summaries or daily heart-rate data.'


def sync_recovery(key, directory, today):
    rows = []
    missing = set()
    with requests.Session() as session:
        headers = authenticate(session, key)
        for offset in range(0, 35, 7):
            end = today - timedelta(days=offset)
            start = end - timedelta(days=6)
            dates = {'startDate': start.isoformat(), 'endDate': end.isoformat()}
            endpoints = {
                'rhr': ('/usersummary-service/v2/dailysummaries', dates),
                'hrv': (f'/hrv-service/hrv/daily/{start}/{end}', None),
                'sleep': ('/sleep-service/sleep/dailySleepSummariesByDate', dates),
            }
            for metric, (path, params) in endpoints.items():
                response = session.get(BASE + path, headers=headers, params=params, timeout=30)
                if response.status_code in (204, 403, 404):
                    missing.add(metric)
                    continue
                response.raise_for_status()
                try:
                    values = list(daily_values(response.json(), metric))
                except (ValueError, TypeError, AttributeError):
                    missing.add(metric)
                    continue
                rows.extend((d.isoformat(), m, v) for d, m, v in values if start <= d <= end)
        rhr_issue = fill_resting_rates(session, headers, today, rows, directory)
    if rows:
        with closing(sqlite3.connect(Path(directory) / 'recovery.sqlite')) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS readings (day TEXT, metric TEXT, value REAL, PRIMARY KEY(day, metric))')
            db.executemany('INSERT OR REPLACE INTO readings VALUES (?, ?, ?)', rows)
    missing.update(set(FIELDS) - {m for _, m, _ in rows})
    missing.discard('rhr')
    return len(rows), sorted(FIELDS[m] for m in missing), rhr_issue


def recovery_trends(directory, today):
    path = Path(directory) / 'recovery.sqlite'
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path)) as db:
        records = pd.read_sql_query(
            'SELECT day, metric, value FROM readings WHERE day BETWEEN ? AND ?',
            db, params=((today - timedelta(days=34)).isoformat(), today.isoformat()),
            parse_dates=['day'],
        )
    trends = {}
    for metric, group in records.groupby('metric'):
        series = group.set_index('day').value.sort_index()
        cutoff = pd.Timestamp(today) - pd.Timedelta(days=6)
        recent = series[series.index >= cutoff]
        prior = series[series.index < cutoff]
        if recent.empty:
            continue
        comparable = len(prior) >= 14 and len(recent) >= 4 and (pd.Timestamp(today) - recent.index.max()).days <= 1
        median = recent.median()
        trends[metric] = {
            'median': median, 'days': len(recent), 'latest': recent.index.max().date(),
            'baseline': prior.median() if comparable else None,
            'flag': comparable and (median > prior.quantile(.75) if metric == 'rhr' else median < prior.quantile(.25)),
        }
    return trends
