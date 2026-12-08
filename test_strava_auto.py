from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
import time

from streamlit.testing.v1 import AppTest

SCRIPT = """
from pathlib import Path
import streamlit as st
from strava_sync import strava_panel
st.session_state.setdefault('saved_connections', {})
strava_panel(Path('.'), None)
"""


class AutoSyncTest(TestCase):
    def test_authorize_save_and_sync_once(self):
        with patch('strava_sync.Authorization') as start, patch('strava_sync.exchange') as exchange, \
                patch('connections.read_connections', return_value={}), patch('connections.save_connections') as save, \
                patch('strava_sync.sync_activities', return_value=(12, 3)) as sync:
            auth = SimpleNamespace(code=None, denied=False, deadline=time.monotonic()+600, url='https://www.strava.com')
            start.return_value = auth
            exchange.return_value = dict(access_token='test', refresh_token='test', expires_at=1)
            a = AppTest.from_string(SCRIPT).run()
            a.text_input[0].input('100')
            a.text_input[1].input('example')
            a.button[0].click().run()
            self.assertFalse(a.exception)
            sync.assert_not_called()
            auth.code = 'approved'
            a.run()
            self.assertFalse(a.exception)
            save.assert_called_once()
            self.assertIn('strava', a.session_state.saved_connections)
            self.assertIn('12 matched runs', a.success[0].value)
            a.run()
            sync.assert_called_once()
            exchange.assert_called_once()

    def test_saved_session_retries_only_on_request(self):
        with patch('strava_sync.sync_activities', side_effect=[OSError(), (5, 1)]) as sync:
            a = AppTest.from_string(SCRIPT)
            a.session_state.saved_connections = {'strava': {'client': '1', 'secret': 'example'}}
            a.session_state.strava_token = {}
            a.run()
            self.assertIn('failed', a.error[0].value)
            a.run()
            sync.assert_called_once()
            next(x for x in a.button if x.label=='Sync Strava activities').click().run()
            self.assertIn('5 matched runs', a.success[0].value)
            self.assertEqual(sync.call_count, 2)

    def test_keychain_failure_keeps_session(self):
        with patch('strava_sync.remember', side_effect=OSError()), patch('strava_sync.exchange', return_value={}), \
                patch('strava_sync.sync_activities', return_value=(1, 1)) as sync:
            a = AppTest.from_string(SCRIPT)
            a.session_state.strava_auth = SimpleNamespace(code='test', denied=False, deadline=time.monotonic()+60)
            a.session_state.strava_pending = ('1','test',True)
            a.run()
            self.assertFalse(a.exception)
            sync.assert_called_once()
            self.assertTrue(any('Session only' in x.value for x in a.caption))
