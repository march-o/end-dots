'''Execute production QML command handlers against slow/failing background reads.'''
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

QML=Path(__file__).resolve().parents[3]/'dots/.config/quickshell/ii/services/LivingRoomSpotify.qml'

@unittest.skipUnless(shutil.which('node'),'Node is required to execute QML JavaScript handlers')
class MediaLanes(unittest.TestCase):
    def evaluate(self,expression,native=False):
        qml=QML.read_text();methods=[]
        for name in ['controlRoom','drainControls','completeTransport','refreshPlayback','playInLivingRoom','togglePlayback']:
            match=re.search(r'^    function '+name+r'\((.*?)\) \{(.*?)^    \}',qml,re.M|re.S)
            self.assertIsNotNone(match,name)
            methods.append('function '+name+'('+match[1]+'){'+match[2]+'}\nroot.'+name+'='+name+';')
        setup='''const calls=[];
const root={requestedSource:'',pendingControls:[],pendingRoomPlay:false,roomPlayback:{active:true},connectError:''};
const connect={running:true,command:['status']};const transportWrite={running:false,command:[]};
const transport={revision:0,dispatch:(a,v)=>{NATIVE}};
const nativeRefresh={restart:()=>calls.push('refresh')};
const Qt={callLater:f=>f()};const Quickshell={shellPath:p=>p};
'''.replace('NATIVE',"calls.push(a);return true;" if native else 'return false;')
        source=setup+'\n'.join(methods)+'\nconsole.log(JSON.stringify((()=>{'+expression+'})()));'
        return json.loads(subprocess.check_output(['node','-e',source],text=True))

    def test_skip_dispatches_while_status_is_still_running(self):
        result=self.evaluate("controlRoom('next');return [transportWrite.running,transportWrite.command,connect.command,root.requestedSource,root.pendingControls];")
        self.assertTrue(result[0]);self.assertEqual(result[1][-2:],['room-control','next'])
        self.assertEqual(result[2],['status']);self.assertEqual(result[3:],['',[]])

    def test_failed_transport_surfaces_error_without_requesting_playback(self):
        self.assertEqual(self.evaluate("completeTransport(1,{ok:false,error:'Offline'});return [root.connectError,root.requestedSource];"),['Offline',''])

    def test_native_transport_never_waits_for_status_or_starts_remote_worker(self):
        self.assertEqual(self.evaluate("controlRoom('next');return [calls,transportWrite.running,connect.command];",native=True),[['next'],False,['status']])

    def test_rapid_transport_clicks_are_kept_once_in_order(self):
        result=self.evaluate("transportWrite.running=true;controlRoom('next');controlRoom('previous');controlRoom('next');transportWrite.running=false;drainControls();return [transportWrite.command.at(-1),root.pendingControls.map(c=>c.action)];")
        self.assertEqual(result,['next',['previous','next']])

    def test_seek_coalesces_without_dropping_skip_clicks(self):
        result=self.evaluate("transportWrite.running=true;controlRoom('seek',3);controlRoom('next');controlRoom('seek',8);return root.pendingControls;")
        self.assertEqual(result,[{'action':'next'},{'action':'seek','value':8}])

    def test_controls_wait_during_explicit_living_room_activation(self):
        self.assertEqual(self.evaluate("root.requestedSource='Living Room';controlRoom('next');return [transportWrite.running,root.pendingControls];"),[False,[]])

    def test_living_room_activation_is_retained_during_status_poll(self):
        self.assertTrue(self.evaluate("playInLivingRoom();return root.pendingRoomPlay;"))

    def test_idle_widget_cannot_dispatch_transport(self):
        self.assertEqual(self.evaluate("root.roomPlayback.active=false;controlRoom('next');return [calls,transportWrite.running];",native=True),[[],False])

    def test_play_button_on_idle_requests_living_room_resume(self):
        result = self.evaluate("connect.running=false;root.roomPlayback.active=false;togglePlayback();return [root.requestedSource,connect.command.at(-1),transportWrite.running];")
        self.assertEqual(result, ['Living Room', 'play-room', False])

if __name__=='__main__':unittest.main()
