'''Exercise fast widget transport and canonical state without credentials/network.'''
import ast
import copy
from concurrent.futures import ThreadPoolExecutor
import fcntl
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest.mock import Mock, patch

SCRIPT=Path(__file__).resolve().parents[3]/'dots/.config/quickshell/ii/scripts/media/spotify-connect.py'
spec=importlib.util.spec_from_file_location('spotify_connect',SCRIPT)
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class PlaybackPolicy(unittest.TestCase):
    def setUp(self):
        tree=ast.parse(module.REMOTE)
        tree.body=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.ClassDef))]
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ns={'time':time,'urllib':urllib,'subprocess':subprocess,'fcntl':fcntl,'json':json,
                 'cache_path':Path(temp.name)/'offline.json',
                 'room_entity':'media_player.room','room_name':'Living Room',
                 'music':{'account_entity':'media_player.spotifyplus','preparation_device':'ash-music'},
                 'params':{},'cache':{'room_mode':True}}
        exec(compile(tree,'remote-policy','exec'),self.ns)
        self.speaker={'state':'playing','source':'Spotify Connect','uri':'spotify:track:ROOM',
                      'title':'Truncated title','artist':'Artist','art':'cover','position':0,
                      'duration':100,'volume':.4,'actions':['Next','Previous','SeekTime']}
        self.playback={'spotify':{'playing':True,'device':'Living Room','track_uri':'spotify:track:ROOM',
                                 'title':'Complete title','progress_ms':21000},
                       'sonos':{'source':'Spotify Connect','track_uri':'spotify:track:ROOM'}}
        self.call=Mock(return_value=[])
        self.ns.update(call=self.call,room=Mock(side_effect=lambda:copy.deepcopy(self.speaker)),
                       save=Mock(wraps=self.ns['save']),devices=Mock(return_value=['Living Room','PC']))

    def test_transport_uses_sonos_coordinator_without_home_access(self):
        speaker = Mock(player_name='Living Room')
        soco = Mock()
        soco.SoCo.return_value = speaker
        target = speaker.group.coordinator
        target.get_current_track_info.return_value = {'uri': 'x-sonos-vli:room,spotify:track:ROOM'}
        target.get_current_transport_info.return_value = {'current_transport_state': 'PAUSED_PLAYBACK'}
        self.ns['cache']['speaker_ip'] = '192.0.2.1'

        def run(args, input, **kwargs):
            with patch.object(sys, 'argv', args[5:]), patch.dict(sys.modules, soco=soco):
                exec(input, {})
            return subprocess.CompletedProcess(args, 0)

        with patch.object(subprocess, 'run', side_effect=run) as worker:
            for action in ['next', 'pause', 'previous', 'play']:
                self.assertTrue(self.ns['control'](action)['ok'])
            self.ns['control']('seek', 72.5)
            self.assertEqual(worker.call_count, 5)
            target.get_current_track_info.return_value = {'uri': 'x-sonos-htastream:room'}
            with self.assertRaisesRegex(RuntimeError, 'No Spotify Connect'):
                self.ns['control']('play')
        target.play.assert_called_once_with()
        target.next.assert_called_once_with()
        target.pause.assert_called_once_with()
        target.previous.assert_called_once_with()
        target.seek.assert_called_once_with('00:01:12')
        soco.discover.assert_not_called()
        self.call.assert_not_called()
        self.ns['room'].assert_not_called()

    def test_uncertain_skip_is_not_retried(self):
        with patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('docker', 8)) as worker:
            with self.assertRaisesRegex(self.ns['DeviceError'], 'timed out'):
                self.ns['control']('next')
            worker.assert_called_once()
        self.call.assert_not_called()

    def test_idle_play_uses_canonical_resume_and_selection_uses_transfer(self):
        self.call.return_value={'service_response':{'verified':True}}
        self.ns['play_room'](resume=True);self.ns['select']('Living Room')
        self.assertEqual([x.args[0] for x in self.call.call_args_list],
            ['services/home_music/resume?return_response','services/home_music/transfer?return_response'])

    def test_unconfirmed_resume_does_not_claim_success(self):
        self.call.return_value={'service_response':{'verified':False,'reason':'Session unconfirmed'}}
        with self.assertRaisesRegex(self.ns['DeviceError'],'unconfirmed'):self.ns['play_room'](resume=True)
        self.assertEqual(self.call.call_count,1)

    def test_other_devices_use_modern_authorization_owner(self):
        self.ns['select']('PC')
        self.assertEqual(self.call.call_args.args[1]['entity_id'],'media_player.spotifyplus')
        self.ns['save'].assert_called_once_with({'room_mode':False})

    def test_status_uses_canonical_identity_and_real_speaker_volume(self):
        self.call.return_value={'service_response':{'ready':True,'playback':self.playback}}
        result=self.ns['output']()
        self.assertTrue(result['room']['connected'])
        self.assertEqual(result['room']['title'],'Complete title')
        self.assertEqual(result['room']['uri'],'spotify:track:ROOM')
        self.assertEqual(result['room']['position'],21)
        self.assertEqual(result['room']['volume'],.4)
        self.assertEqual(result['room']['artist'],'Artist')

    def test_unknown_confirmation_does_not_mean_disconnected_or_paused(self):
        self.call.side_effect=self.ns['DeviceError']('Cloud unavailable')
        result=self.ns['output']()
        self.assertIsNone(result['room']['connected'])
        self.assertTrue(result['room']['playing'])
        self.assertEqual(result['room']['uri'],'spotify:track:ROOM')
        self.assertIn('unavailable',result['warning'])

    def test_budget_is_shared_across_processes_and_keeps_speaker_reads_fresh(self):
        self.call.return_value = {'service_response': {'playback': self.playback}}
        with patch.object(time, 'time', return_value=1000) as clock:
            self.assertTrue(self.ns['output']()['room']['connected'])
            self.ns['cache'] = {}
            self.speaker.update(state='paused', position=37, volume=.6)
            for offset in (0, .6, 5, 299):
                clock.return_value = 1000 + offset
                room = self.ns['output']()['room']
                self.assertIsNone(room['connected'])
                self.assertTrue(room['active'] and room['can_next'])
                self.assertFalse(room['playing'])
                self.assertEqual((room['position'], room['volume']), (37, .6))
            self.call.assert_called_once()
            clock.return_value = 1300
            self.assertTrue(self.ns['output']()['room']['connected'])
            self.assertEqual(self.call.call_count, 2)
            self.assertEqual(self.ns['room'].call_count, 6)

    def test_failed_attempt_consumes_budget_but_idle_resume_is_independent(self):
        self.call.side_effect = self.ns['DeviceError']('Unavailable')
        self.ns['output']()
        self.ns['output']()
        self.call.assert_called_once()
        self.call.side_effect = None
        self.call.return_value = {'service_response': {'verified': True}}
        self.ns['play_room'](resume=True)
        self.assertEqual(self.call.call_count, 2)
        self.assertEqual(self.call.call_args.args[0], 'services/home_music/resume?return_response')

    def test_overlap_reserves_one_request_before_network_work(self):
        started = threading.Event()
        release = threading.Event()

        def delayed_status(*args):
            started.set()
            self.assertTrue(release.wait(2))
            return {'service_response': {'playback': self.playback}}

        self.call.side_effect = delayed_status
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.ns['output'])
            try:
                self.assertTrue(started.wait(2))
                second = pool.submit(self.ns['output']).result(timeout=1)['room']
                self.assertTrue(second['active'])
                self.assertIsNone(second['connected'])
            finally:
                release.set()
            self.assertTrue(first.result()['room']['connected'])
        self.call.assert_called_once()

    def test_paused_connect_stream_keeps_transport_when_spotify_omits_device(self):
        self.speaker['state'] = 'paused'
        self.playback['spotify'] = {'playing': False, 'device': None, 'track_uri': None}
        self.call.return_value = {'service_response': {'ready': True, 'playback': self.playback}}
        room = self.ns['output']()['room']
        self.assertTrue(room['active'])
        self.assertFalse(room['playing'])
        self.assertTrue(room['can_next'])
        self.assertIsNone(room['connected'])
        self.assertEqual(room['uri'], self.speaker['uri'])

    def test_stale_cloud_track_does_not_disable_transport_or_pair_wrong_player(self):
        self.speaker['uri'] = 'spotify:track:NEW'
        self.call.return_value = {'service_response': {'ready': True, 'playback': self.playback}}
        room = self.ns['output']()['room']
        self.assertTrue(room['active'])
        self.assertIsNone(room['connected'])
        self.assertEqual(room['uri'], self.speaker['uri'])

    def test_stale_selected_room_does_not_activate_an_empty_speaker(self):
        self.speaker.update(state='paused',uri='',title='')
        self.call.side_effect=self.ns['DeviceError']('Cloud unavailable')
        result=self.ns['output']()
        self.assertFalse(result['room']['active'])

    def test_local_spotify_queue_does_not_activate_during_cloud_outage(self):
        self.speaker['source'] = ''
        self.call.side_effect = self.ns['DeviceError']('Cloud unavailable')
        self.assertFalse(self.ns['output']()['room']['active'])

    def test_partial_cloud_state_is_useful_when_speaker_readiness_is_false(self):
        self.ns['cache']['last_room_track'] = {'title': 'Previous'}
        self.playback['spotify']['device']='PC'
        self.call.return_value={'service_response':{'ready':False,'playback':self.playback}}
        self.assertFalse(self.ns['output']()['room']['active'])
        self.ns['cache'] = {'last_room_track': {'title': 'Previous'}}
        self.assertFalse(self.ns['output']()['room']['active'])
        self.call.assert_called_once()
        self.call.return_value = {'service_response': {'verified': True}}
        self.ns['play_room'](resume=True)
        self.assertTrue(self.ns['output']()['room']['active'])
        self.assertEqual(self.call.call_count, 2)

    def test_an_orphaned_local_queue_is_not_claimed_as_connect(self):
        self.playback['sonos']['source']='Spotify'
        self.call.return_value={'service_response':{'ready':True,'playback':self.playback}}
        result=self.ns['output']()
        self.assertFalse(result['room']['connected'])
        self.assertFalse(result['room']['active'])
        self.assertIn('reconnect',result['warning'])

    def test_idle_uses_verified_last_track_without_activating_transport(self):
        track = {'title': 'Last Spotify track', 'artist': 'Artist', 'art': 'cover'}
        self.ns['cache']['last_room_track'] = track
        self.speaker.update(state='paused', uri='', source='', title='')
        self.call.return_value = {'service_response': {'playback': {'spotify': {}, 'sonos': {}}}}
        room = self.ns['output']()['room']
        self.assertFalse(room['active'])
        self.assertEqual(room['last_track'], track)
        self.call.assert_not_called()

    def test_history_seeds_only_living_room_spotify_connect_tracks(self):
        self.call.return_value = [[
            {'attributes': {'media_title': 'Spotify song', 'media_artist': 'Artist', 'source': 'Spotify Connect'}},
            {'attributes': {'media_title': 'TV', 'source': 'TV'}},
        ]]
        track = self.ns['last_track'](None)
        self.assertEqual(track, {'title': 'Spotify song', 'artist': 'Artist', 'art': ''})
        self.assertIn('filter_entity_id=media_player.room', self.call.call_args.args[0])

    def test_device_listing_hides_the_silent_preparer_and_caches_cloud_reads(self):
        self.ns['cache']={}
        self.call.return_value={'service_response':{'result':[{'name':'ash-music'},{'name':'PC'}]}}
        # Restore the actual function, whose global save/call dependencies stay mocked.
        self.ns.pop('devices')
        tree=ast.parse(module.REMOTE)
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='devices')
        exec(compile(ast.Module(body=[node],type_ignores=[]),'devices','exec'),self.ns)
        self.assertEqual(self.ns['devices'](),['Living Room','PC'])
        self.ns['cache']={'devices':['Living Room','PC'],'devices_at':time.time()}
        self.call.reset_mock()
        self.assertEqual(self.ns['devices'](),['Living Room','PC'])
        self.call.assert_not_called()

    def test_transport_has_no_widget_specific_spotify_credential_lifecycle(self):
        for retired in ['core.config_entries','application_credentials','spotify-desktop-auth.json','refresh_token','activate_connect']:
            self.assertNotIn(retired,module.REMOTE)

    def test_cli_rejects_nonfinite_seek_without_ssh(self):
        with patch.object(sys,'argv',['spotify-connect.py','room-control','seek','nan']),patch.object(module.subprocess,'run') as run:
            with self.assertRaises(ValueError):module.main()
            run.assert_not_called()

if __name__=='__main__':unittest.main()
