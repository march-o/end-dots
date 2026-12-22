pragma ComponentBehavior: Bound
import qs
import qs.services
import qs.modules.common
import qs.modules.common.widgets
import qs.modules.common.functions
import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io

Item {
    id: root
    readonly property var activePlayer: LivingRoomSpotify.activePlayer
    readonly property var lastTrack: LivingRoomSpotify.lastTrack
    readonly property string trackArtist: activePlayer ? activePlayer.trackArtist : (lastTrack?.artist ?? "")
    readonly property string trackArtUrl: activePlayer ? activePlayer.trackArtUrl : (lastTrack?.art ?? "")
    readonly property string cleanedTitle: StringUtils.cleanMusicTitle(activePlayer ? activePlayer.trackTitle : lastTrack?.title) || Translation.tr("Spotify")

    Timer {
        interval: 1000
        running: root.expanded && !!root.activePlayer?.isPlaying
        repeat: true
        onTriggered: LivingRoomSpotify.updatePosition()
    }

    property Item glassFrame
    property bool expanded: false
    property real expansionProgress: expanded ? 1 : 0
    Behavior on expansionProgress { NumberAnimation { duration: 280; easing.type: Easing.OutCubic } }
    WallpaperIconColor { id: localColors; target: root }
    readonly property var iconStates: localColors.statePalette
    readonly property var textStates: localColors.textStatePalette
    Layout.preferredHeight: 30
    Layout.alignment: Qt.AlignVCenter
    Layout.minimumWidth: 100
    implicitWidth: 240
    implicitHeight: 30
    function closeCard() { expanded = false; openTimer.stop(); closeTimer.stop() }

    property double spotifyLaunchDeadline: 0
    function openSpotifyWorkspace() {
        root.closeCard()
        if (!spotifyClients.running && !spotifyWorkspace.running && !spotifyLaunchPoll.running)
            spotifyClients.running = true
    }

    Timer {
        id: spotifyLaunchPoll
        interval: 250
        onTriggered: spotifyClients.running = true
    }
    Process {
        id: spotifyClients
        command: ["hyprctl", "clients", "-j"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    if (GlobalStates.screenLocked) {
                        root.spotifyLaunchDeadline = 0
                        return
                    }
                    const spotify = JSON.parse(text).find(client => client.mapped
                        && /^spotify$/i.test(client.class)
                        && client.workspace?.name === "special:spotify")
                    if (spotify) {
                        root.spotifyLaunchDeadline = 0
                        spotifyWorkspace.running = true
                    } else if (root.spotifyLaunchDeadline === 0) {
                        // The Hyprland Spotify rule places the app silently in special:spotify.
                        // An empty special workspace cannot be shown until a window maps there.
                        root.spotifyLaunchDeadline = Date.now() + 10000
                        spotifyDispatch.exec(["hyprctl", "dispatch", 'hl.dsp.exec_cmd("spotify")'])
                        spotifyLaunchPoll.start()
                    } else if (Date.now() < root.spotifyLaunchDeadline) {
                        spotifyLaunchPoll.start()
                    } else {
                        root.spotifyLaunchDeadline = 0
                    }
                } catch (e) {
                    root.spotifyLaunchDeadline = 0
                    console.warn("Unable to find Spotify window:", e)
                }
            }
        }
    }
    Process {
        id: spotifyWorkspace
        command: ["hyprctl", "monitors", "-j"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    const monitors = JSON.parse(text)
                    if (!GlobalStates.screenLocked && monitors.some(m => m.focused)
                        && !monitors.some(m => m.specialWorkspace?.name === "special:spotify"))
                        spotifyDispatch.exec(["hyprctl", "dispatch", 'hl.dsp.workspace.toggle_special("spotify")'])
                } catch (e) {
                    console.warn("Unable to open Spotify workspace:", e)
                }
            }
        }
    }
    Process { id: spotifyDispatch }
    Timer { id: openTimer; interval: 180; onTriggered: root.expanded = true }
    Timer { id: closeTimer; interval: 350; onTriggered: { if (!nameHover.hovered && !card.hovered) root.expanded = false } }
    RowLayout {
        opacity: 1 - root.expansionProgress
        // Preserve layout during the crossfade instead of rebuilding it on return.
        enabled: !root.expanded && root.expansionProgress < 0.01
        anchors.fill: parent
        anchors.leftMargin: 5
        anchors.rightMargin: 5
        spacing: 8
        MediaArtwork {
            objectName: "mediaCover"
            activeFocusOnTab: true
            Accessible.role: Accessible.Button
            Accessible.name: "Open Spotify workspace"
            Accessible.onPressAction: root.openSpotifyWorkspace()
            Keys.onReturnPressed: root.openSpotifyWorkspace()
            Keys.onEnterPressed: root.openSpotifyWorkspace()
            Keys.onSpacePressed: root.openSpotifyWorkspace()
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: root.openSpotifyWorkspace()
            }
            Layout.preferredWidth: 26
            Layout.preferredHeight: 26
            Layout.minimumWidth: 26
            Layout.maximumWidth: 26
            Layout.minimumHeight: 26
            Layout.maximumHeight: 26
            // Image implicit size participates in RowLayout sizing. Keep the
            // decode size independent of that feedback, especially at 1.5 DPR.
            sourceSize: Qt.size(52, 52)
            source: root.trackArtUrl
            fallbackColor: root.iconStates.off
        }
        StyledText {
            HoverHandler {
                id: nameHover
                onHoveredChanged: {
                    if (hovered) { closeTimer.stop(); openTimer.restart() }
                    else { openTimer.stop(); closeTimer.restart() }
                }
            }
            Layout.fillWidth: true
            elide: Text.ElideRight
            font.pixelSize: Appearance.font.pixelSize.small
            font.weight: Font.Medium
            text: root.cleanedTitle
            color: root.activePlayer?.isPlaying ? root.textStates.on : root.textStates.off
        }
        GlassButton {
            statePalette: root.iconStates
            implicitWidth: 25
            implicitHeight: 30
            enabled: root.activePlayer?.canGoPrevious ?? false
            onClicked: LivingRoomSpotify.previousTrack()
            GlassIcon { text: "skip_previous"; iconSize: 21 }
        }
        GlassButton {
            statePalette: root.iconStates
            implicitWidth: 25
            implicitHeight: 30
            toggled: root.activePlayer?.isPlaying ?? false
            enabled: LivingRoomSpotify.canTogglePlayback
            Accessible.name: root.activePlayer?.isPlaying ? "Pause Spotify" : "Resume Spotify in Living Room"
            onClicked: LivingRoomSpotify.togglePlayback()
            GlassIcon { text: root.activePlayer?.isPlaying ? "pause" : "play_arrow"; iconSize: 22 }
        }
        GlassButton {
            statePalette: root.iconStates
            implicitWidth: 25
            implicitHeight: 30
            enabled: root.activePlayer?.canGoNext ?? false
            onClicked: LivingRoomSpotify.nextTrack()
            GlassIcon { text: "skip_next"; iconSize: 21 }
        }
    }
    MediaCard {
        id: card
        media: root
        x: (root.width - width) / 2
        y: -5
        width: 320
        height: 438
        opacity: root.expansionProgress
        visible: opacity > 0.01
        scale: 0.92 + root.expansionProgress * 0.08
        transformOrigin: Item.Top
        onHoveredChanged: { if (hovered) { root.expanded = true; closeTimer.stop() } else closeTimer.restart() }
    }
}
