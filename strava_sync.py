"""Read-only, single-athlete Strava import for the local Streamlit app."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import secrets
import sqlite3
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import pandas as pd
import requests
import streamlit as st

from mechanics import MILE
from strength import lifting_row, save_lifts, ZONE
from connections import read_connections, save_connections, sync_lock, remember

API = 'https://www.strava.com/api/v3'


class Authorization:
    def __init__(self, client_id):
        self.code = None
        self.denied = False
        self.client_id = client_id
        self.deadline = time.monotonic() + 600
        state = secrets.token_urlsafe(32)
        auth = self

        class Callback(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                params = parse_qs(url.query)
                if url.path != '/callback' or params.get('state') != [state]:
                    self.send_error(400)
                    return
                auth.code = params.get('code', [None])[0]
                auth.denied = not auth.code
                self.send_response(200)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                if auth.denied:
                    self.wfile.write(b'Authorization declined. Return to the dashboard to try again.')
                    return
                self.wfile.write(b'Return to Running Mechanics Lab. The dashboard will finish connecting and sync automatically.')

        server = HTTPServer(('127.0.0.1', 0), Callback)
        server.timeout = 1
        self.url = 'https://www.strava.com/oauth/authorize?' + urlencode({
            'client_id': client_id, 'response_type': 'code', 'state': state,
            'redirect_uri': f'http://127.0.0.1:{server.server_port}/callback',
            'scope': 'activity:read_all', 'approval_prompt': 'force',
        })

        def receive():
            with server:
                while not self.denied and not self.code and time.monotonic() < self.deadline:
                    server.handle_request()

        threading.Thread(target=receive, daemon=True).start()


def exchange(client, secret, **grant):
    response = requests.post('https://www.strava.com/oauth/token', timeout=20,
                             data={'client_id': client, 'client_secret': secret, **grant})
    response.raise_for_status()
    payload = response.json()
    return {key: payload[key] for key in ('access_token', 'refresh_token', 'expires_at')}


def import_runs(directory, runs, token):
    with requests.Session() as session:
        session.headers['Authorization'] = 'Bearer ' + token
        gear = {}
        matches = {}
        lifts = {}
        now = pd.Timestamp.now(tz=ZONE)
        after = min(runs.date.min().tz_convert(ZONE).normalize(), now - pd.Timedelta(days=365))
        page = 1
        while True:
            response = session.get(API + '/athlete/activities', timeout=30, params={
                'after': int(after.timestamp()) - 120,
                'before': int(now.timestamp()) + 1, 'page': page, 'per_page': 200,
            })
            response.raise_for_status()
            activities = response.json()
            if not activities:
                break
            for activity in activities:
                lift = lifting_row(activity)
                if lift:
                    lifts[lift[0]] = lift
                    continue
                if activity.get('type') != 'Run' and activity.get('sport_type') not in ('Run', 'TrailRun', 'VirtualRun'):
                    continue
                delta = (runs.date - pd.Timestamp(activity['start_date'])).abs()
                miles = activity['distance'] / MILE
                candidates = runs[(delta <= pd.Timedelta(seconds=60)) &
                                  ((runs.distance_mi - miles).abs() <= max(.1, miles * .05))]
                if len(candidates) != 1:
                    continue
                run_id = candidates.id.iloc[0]
                shoe = activity.get('gear_id')
                if shoe and shoe not in gear:
                    info = session.get(API + '/gear/' + shoe, timeout=15)
                    gear[shoe] = (info.json().get('name') if info.ok else None) or shoe
                matches[run_id] = (run_id, str(activity['id']), activity.get('name') or '',
                                   int(activity.get('workout_type') == 1), gear.get(shoe, ''))
            page += 1
    with closing(sqlite3.connect(directory / 'strava.sqlite')) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, activity TEXT, name TEXT, race INTEGER, shoe TEXT)')
        db.executemany('INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?, ?)', matches.values())
        save_lifts(db, lifts.values(), now.strftime('%b %d, %Y %H:%M'))
    return len(matches), len(lifts)


def imported_runs(directory):
    path = directory / 'strava.sqlite'
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path)) as db:
        return {key: dict(strava_id=activity, name=name, is_race=bool(race), shoe=shoe)
                for key, activity, name, race, shoe in db.execute('SELECT * FROM runs')}


def sync_activities(directory, runs, client, secret):
    state = st.session_state
    with sync_lock():
        saved = read_connections(directory) if 'strava' in state.saved_connections else {}
        account = saved.get('strava')
        token = account['token'] if account else state.strava_token
        if token['expires_at'] <= time.time() + 60:
            token = exchange(client, secret, refresh_token=token['refresh_token'], grant_type='refresh_token')
            state.strava_token = token
            if account:
                account['token'] = token
                save_connections(directory, saved)
                state.saved_connections = saved
        return import_runs(directory, runs, token['access_token'])


@st.fragment(run_every=2)
def wait_for_strava():
    """Poll only the local callback while the authorization tab is open."""
    state = st.session_state
    auth = state.get('strava_auth')
    if not auth:
        return
    if auth.code or auth.denied or time.monotonic() >= auth.deadline:
        st.rerun()
    st.link_button('Authorize on Strava', auth.url, type='primary')
    st.caption('Leave this dashboard open. Return here after approving access to see the sync result.')
    if st.button('Cancel connection'):
        auth.denied = True
        state.pop('strava_auth', None)
        state.pop('strava_pending', None)
        st.rerun()


def finish_authorization(directory):
    state = st.session_state
    auth = state.pop('strava_auth')
    pending = state.pop('strava_pending', None)
    if not pending or auth.denied or time.monotonic() >= auth.deadline or not auth.code:
        st.error('Authorization was declined or expired. Start a new connection.')
        return
    client, secret, persist = pending
    try:
        token = exchange(client, secret, code=auth.code, grant_type='authorization_code')
    except (OSError, ValueError, KeyError, TypeError):
        st.error('Strava could not complete authorization. Check the client ID and secret and try again.')
        return
    state.strava_token = token
    state.strava_session = dict(client=client, secret=secret)
    state.pop('strava_attempted', None)
    if persist:
        try:
            remember(directory, 'strava', dict(client=client, secret=secret, token=token))
        except Exception:
            # Keep the authenticated session usable even when Keychain is locked.
            pass
    st.rerun()


def strava_panel(directory, runs, automatic=False):
    state = st.session_state
    account = state.saved_connections.get('strava')
    with st.sidebar.expander('Connect Strava', expanded='strava_token' not in state):
        auth = state.get('strava_auth')
        if auth:
            if auth.code or auth.denied or time.monotonic() >= auth.deadline:
                finish_authorization(directory)
            else:
                wait_for_strava()
                return
        if 'strava_token' not in state:
            st.caption('Authorize once to sync run names, races, shoes and lifting automatically. The import covers at least a year.')
            st.markdown('[Strava API settings](https://www.strava.com/settings/api) · Callback domain `127.0.0.1`')
            with st.form('strava_setup'):
                client = os.getenv('STRAVA_CLIENT_ID') or st.text_input('Strava client ID').strip()
                secret = os.getenv('STRAVA_CLIENT_SECRET') or st.text_input('Strava client secret', type='password').strip()
                persist = st.checkbox('Save Strava in macOS Keychain and sync on open', value=True)
                submit = st.form_submit_button('Start connection')
            if submit:
                if not client.isdecimal() or not secret:
                    st.error('Enter the numeric client ID and client secret from your Strava API settings.')
                else:
                    try:
                        state.strava_auth = Authorization(client)
                        state.strava_pending = (client, secret, persist)
                        st.rerun()
                    except OSError:
                        st.error('Could not start the local callback. Try again.')
            return
        creds = account or state.get('strava_session')
        if not creds:
            st.warning('This older session needs a fresh authorization.')
            if st.button('Reconnect Strava'):
                state.pop('strava_token', None)
                st.rerun()
            return
        client, secret = creds['client'], creds['secret']
        if not account:
            st.caption('Session only. Save in Keychain to reconnect automatically on open.')
            if st.button('Save Strava and enable sync'):
                try:
                    remember(directory, 'strava', dict(client=client, secret=secret, token=state.strava_token))
                    st.rerun()
                except Exception:
                    st.error('Keychain unavailable. This session can still sync.')
        if st.button('Disconnect Strava'):
            try:
                with sync_lock():
                    if account:
                        saved = read_connections(directory)
                        saved.pop('strava', None)
                        if saved:
                            save_connections(directory, saved)
                        else:
                            from connections import forget_connections
                            forget_connections(directory)
                        state.saved_connections = saved
                for field in ('strava_token', 'strava_session', 'strava_attempted', 'strava_result'):
                    state.pop(field, None)
                st.rerun()
            except Exception:
                st.error('Could not remove the Strava connection from Keychain.')
        manual = st.button('Sync Strava activities')
    if manual or automatic or not state.get('strava_attempted'):
        state.strava_attempted = True
        state.strava_result = None
        try:
            with st.sidebar, st.spinner('Syncing Strava runs and strength…'):
                state.strava_result = sync_activities(directory, runs, client, secret)
        except Exception as exc:
            code = getattr(getattr(exc, 'response', None), 'status_code', None)
            state.strava_error = {
                401: 'Reconnect Strava to renew access.',
                403: 'Reconnect Strava and allow activity access.',
                429: 'Strava rate limit reached. Retry later.',
            }.get(code, 'Check your connection and retry with Sync Strava activities.')
    result = state.get('strava_result')
    if result is not None:
        st.sidebar.success(f'Strava synced · {result[0]} matched runs · {result[1]} strength and workout entries')
    else:
        st.sidebar.error('Strava sync failed. ' + state.get('strava_error', 'Retry in Connect Strava.'))
