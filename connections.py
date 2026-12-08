"""Local Keychain storage and refresh coordination for one dashboard."""
import hashlib
import json
import sys
from threading import RLock

import streamlit as st


@st.cache_resource
def sync_lock():
    return RLock()


def keychain(directory):
    if sys.platform != 'darwin':
        raise OSError('macOS Keychain unavailable')
    from keyring.backends.macOS import Keyring
    account = hashlib.sha256(str(directory.resolve()).encode()).hexdigest()[:24]
    return Keyring(), 'Running Mechanics Lab', account


def read_connections(directory):
    store, service, account = keychain(directory)
    encoded = store.get_password(service, account)
    return json.loads(encoded) if encoded else {}


def save_connections(directory, credentials):
    store, service, account = keychain(directory)
    store.set_password(service, account, json.dumps(credentials))
    if read_connections(directory) != credentials:
        raise OSError('Keychain verification failed')


def forget_connections(directory):
    store, service, account = keychain(directory)
    if store.get_password(service, account):
        store.delete_password(service, account)


def restore(directory):
    state = st.session_state
    if 'saved_connections' not in state:
        try:
            state.saved_connections = read_connections(directory) if sys.platform == 'darwin' else {}
        except Exception:
            st.sidebar.warning('Keychain unavailable. You can still sync manually.')
            state.saved_connections = {}
        if 'strava' in state.saved_connections:
            state.strava_token = state.saved_connections['strava']['token']
    return state.saved_connections


def sync_step(label, operation):
    try:
        with st.spinner(f'Syncing {label}…'), sync_lock():
            return operation()
    except Exception as exc:
        st.sidebar.warning(f'{label} sync failed ({type(exc).__name__}). Retry with Sync now.')
        return None


def remember(directory, provider, credentials):
    """Merge a single connection without replacing another provider's refreshed token."""
    with sync_lock():
        current = read_connections(directory)
        updated = {**current, provider: credentials}
        save_connections(directory, updated)
        st.session_state.saved_connections = updated
