pragma Singleton
pragma ComponentBehavior: Bound

import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.Mpris
import qs.modules.ii.bar as Bar

Singleton {
    id: root

    // One Living Room session for all bars and the lock screen.
    readonly property MprisPlayer spotifyPlayer: Mpris.players.values.find(p => p.dbusName?.toLowerCase().includes("spotify")) ?? null
    readonly property var activePlayer: roomPlayback.active ? roomPlayer : null
    readonly property var lastTrack: roomPlayback.last_track ?? null
    readonly property bool canTogglePlayback: !connectBusy && (activePlayer?.canControl ?? true)
    readonly property bool canChangeVolume: !!(activePlayer?.volumeSupported && activePlayer?.canControl)
    readonly property real volumeLevel: volumeControl.value
    property var roomPlayback: ({})
    property real roomUpdatedAt: 0
    property real positionClock: Date.now()
    function updatePosition() {
        positionClock = Date.now()
        transport.player?.positionChanged()
    }

    Bar.MediaTransportControl {
        id: transport
        nativePlayer: root.spotifyPlayer
        room: root.roomPlayback
        enabled: !root.requestedSource && !transportWrite.running && root.pendingControls.length === 0
        onDispatched: { root.connectError = ""; nativeRefresh.restart() }
    }
    Timer { id: nativeRefresh; interval: 600; onTriggered: root.refreshPlayback() }
    QtObject {
        id: roomPlayer
        readonly property string trackTitle: transport.player?.trackTitle ?? root.roomPlayback.title ?? ""
        readonly property string trackArtist: transport.player?.trackArtist ?? root.roomPlayback.artist ?? ""
        readonly property string trackArtUrl: transport.player?.trackArtUrl || root.roomPlayback.art || ""
        readonly property bool isPlaying: transport.player?.isPlaying ?? root.roomPlayback.playing ?? false
        readonly property bool canControl: !!root.roomPlayback.available
        readonly property bool canGoNext: transport.player?.canGoNext ?? (canControl && !!root.roomPlayback.can_next)
        readonly property bool canGoPrevious: transport.player?.canGoPrevious ?? (canControl && !!root.roomPlayback.can_previous)
        readonly property bool canSeek: transport.player ? transport.player.canSeek && transport.player.positionSupported : canControl && !!root.roomPlayback.can_seek && length > 0
        readonly property bool volumeSupported: canControl
        readonly property real volume: root.roomPlayback.volume ?? 0
        readonly property bool lengthSupported: length > 0
        readonly property real length: transport.player?.length ?? root.roomPlayback.duration ?? 0
        readonly property bool positionSupported: true
        readonly property real position: transport.player?.position ?? Math.min(length, (root.roomPlayback.position ?? 0) + (isPlaying ? Math.max(0, root.positionClock - root.roomUpdatedAt) / 1000 : 0))
    }
    function controlRoom(action, value) {
        if (!root.roomPlayback.active || root.requestedSource) return
        if (transport.dispatch(action, value)) { Qt.callLater(root.drainControls); return }
        if (transportWrite.running) {
            let queue = root.pendingControls.slice()
            if (action === "seek") queue = queue.filter(c => c.action !== action)
            queue.push({ action: action, value: value })
            root.pendingControls = queue
            return
        }
        // Transport has its own lane: a background status request must never
        // delay a click or turn it into a device-selection error.
        transport.revision++
        root.connectError = ""
        transportWrite.command = ["python3", Quickshell.shellPath("scripts/media/spotify-connect.py"), "room-control", action]
        if (value !== undefined) transportWrite.command = [...transportWrite.command, String(value)]
        transportWrite.running = true
    }
    function drainControls() {
        if (transportWrite.running || !root.pendingControls.length) return
        const queue = root.pendingControls.slice()
        const control = queue.shift()
        root.pendingControls = queue
        root.controlRoom(control.action, control.value)
    }
    function completeTransport(exitCode, reply) {
        const ok = exitCode === 0 && reply?.ok === true
        root.connectError = ok ? "" : (reply?.error ?? "Playback command could not be confirmed")
        nativeRefresh.restart()
        root.drainControls()
    }
    Process {
        id: transportWrite
        property var reply: null
        onStarted: reply = null
        stdout: StdioCollector {
            onStreamFinished: {
                try { transportWrite.reply = JSON.parse(text) } catch (e) { transportWrite.reply = null }
            }
        }
        onExited: (exitCode, exitStatus) => Qt.callLater(() => root.completeTransport(exitCode, transportWrite.reply))
    }
    function togglePlayback() {
        if (root.connectBusy) return
        if (!root.roomPlayback.active) {
            playInLivingRoom()
            return
        }
        if (!transport.toggle()) controlRoom(roomPlayer.isPlaying ? "pause" : "play")
    }
    function nextTrack() { controlRoom("next") }
    function previousTrack() { controlRoom("previous") }
    function seekRoom(position) { controlRoom("seek", position) }
    function setVolume(value) { volumeControl.request(value) }
    Bar.MediaVolumeControl {
        id: volumeControl
        available: root.canChangeVolume
        observedValue: Math.max(0, Math.min(1, root.activePlayer?.volume ?? 0))
        sourceKey: root.roomPlayback.active ? "Living Room" : ""
        onWriteRequested: value => {
            volumeWrite.command = ["python3", Quickshell.shellPath("scripts/media/spotify-connect.py"), "room-volume", String(value)]
            volumeWrite.running = true
        }
    }
    Process {
        id: volumeWrite
        property var reply: null
        onStarted: reply = null
        stdout: StdioCollector {
            onStreamFinished: {
                try { volumeWrite.reply = JSON.parse(text) } catch (e) { volumeWrite.reply = null }
            }
        }
        onExited: (exitCode, exitStatus) => {
            // Collectors finish during process teardown; handle the result afterward.
            Qt.callLater(() => {
                const data = volumeWrite.reply
                const ok = exitCode === 0 && data?.ok === true
                if (ok && root.roomPlayback.active) {
                    root.roomPlayback = Object.assign({}, root.roomPlayback, { volume: data.volume })
                    root.connectError = ""
                } else if (!ok) root.connectError = data?.error ?? "Could not change speaker volume"
                volumeControl.complete(ok)
            })
        }
    }
    property string connectError: ""
    property string connectWarning: ""
    property string requestedSource: ""
    property bool pendingRoomPlay: false
    property var pendingControls: []
    function refreshPlayback() {
        if (connect.running) return
        connect.command = ["python3", Quickshell.shellPath("scripts/media/spotify-connect.py"), "status"]
        connect.running = true
    }
    function playInLivingRoom() {
        if (connect.running) { root.pendingRoomPlay = true; return }
        root.requestedSource = "Living Room"
        root.connectError = ""
        connect.command = ["python3", Quickshell.shellPath("scripts/media/spotify-connect.py"), "play-room"]
        connect.running = true
    }
    readonly property bool connectBusy: !!requestedSource || pendingRoomPlay
    Process {
        id: connect
        property int volumeSnapshot: -1
        property int transportSnapshot: -1
        onStarted: {
            volumeSnapshot = volumeControl.pendingValue >= 0 ? -1 : volumeControl.revision
            transportSnapshot = transport.revision
        }
        onRunningChanged: {
            if (!running) Qt.callLater(() => {
                if (!connect.running && root.pendingRoomPlay) {
                    root.pendingRoomPlay = false
                    root.playInLivingRoom()
                }
            })
        }
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    const data = JSON.parse(text)
                    if (data.ok && data.room) {
                        const room = data.room ?? {}
                        if (!transport.acceptSnapshot(room, connect.transportSnapshot)) {
                            nativeRefresh.restart()
                            return
                        }
                        root.connectError = ""
                        // A fresh Sonos snapshot still supports transport when
                        // the cloud cannot confirm the native Spotify player.
                        root.connectWarning = room.active ? "" : (data.warning ?? "")
                        // A status request started before a volume write must not
                        // undo that write when its older snapshot arrives later.
                        if (room.active && connect.volumeSnapshot !== volumeControl.revision)
                            room.volume = root.roomPlayback.volume ?? room.volume
                        root.roomPlayback = room
                        root.roomUpdatedAt = Date.now(); root.positionClock = root.roomUpdatedAt
                    }
                    else if (data.ok) { root.connectError = ""; root.requestedSource = ""; nativeRefresh.restart() }
                    else root.connectError = data.error
                } catch (e) { root.connectError = "Device connection unavailable" }
                if (root.connectError && root.roomPlayback.active) {
                    transport.invalidate()
                    // Preserve the last observation; a failed read does not mean paused.
                    root.connectWarning = root.connectError
                }
                if (root.connectError || root.roomPlayback.active) root.requestedSource = ""
            }
        }
    }
    Timer { interval: root.roomPlayback.active ? 5000 : 15000; running: true; repeat: true; onTriggered: root.refreshPlayback() }
    Component.onCompleted: refreshPlayback()
}
