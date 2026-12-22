pragma ComponentBehavior: Bound
import qs
import qs.services
import qs.modules.common
import qs.modules.common.widgets
import QtQuick
import QtQuick.Layouts
import Qt5Compat.GraphicalEffects

Item {
    id: root
    required property Item media
    readonly property bool hovered: cardHover.hovered
    readonly property string connectError: LivingRoomSpotify.connectError || LivingRoomSpotify.connectWarning
    property real phase: 0
    // Share the bar's palette-colored glass and backdrop-bound contrast checks.
    readonly property color textColor: BarGlassPalette.glassTextTone
    readonly property var statePalette: BarGlassPalette.islandButtonColors(BarGlassPalette.glassTint)
    onVisibleChanged: { if (visible) LivingRoomSpotify.refreshPlayback() }
    Timer { interval: 33; running: root.visible && !!root.media.activePlayer?.isPlaying; repeat: true; onTriggered: root.phase += 0.055 }
    Item {
        id: face
        anchors.fill: parent
        anchors.margins: 2
        HoverHandler { id: cardHover; enabled: root.visible && root.media.expanded }
        Item {
            x: 8; y: parent.height - 100; width: parent.width - 16; height: 90
            WaveVisualizer {
                points: Array.from({length: 24}, (_, i) => 70 + 45 * Math.sin(root.phase + i * 0.32))
                live: root.media.activePlayer?.isPlaying ?? false
                color: root.statePalette.on
                maxVisualizerValue: 200
                opacity: 0.55
            }
        }
        Canvas {
            id: bassRings
            anchors.fill: parent
            Connections { target: root; function onPhaseChanged() { bassRings.requestPaint() } }
            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                if (!root.media.activePlayer?.isPlaying) return
                const col = root.statePalette.on
                for (let i = 0; i < 3; ++i) {
                    const radius = 92 + i * 24 + 1.8 + Math.sin(root.phase * 0.8 - i * 0.5) * 4
                    ctx.beginPath()
                    ctx.arc(width * 0.40, height * 0.40, radius, 0, Math.PI * 2)
                    ctx.strokeStyle = Qt.rgba(col.r, col.g, col.b, (0.087) * (1 - i * 0.22))
                    ctx.lineWidth = 1.2
                    ctx.stroke()
                }
            }
        }
        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 18
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                StyledText { id: headerText; text: root.media.activePlayer ? "NOW PLAYING" : (root.media.lastTrack ? "LAST PLAYED" : "SPOTIFY"); font.pixelSize: 10; font.letterSpacing: 1.5; color: root.textColor; Layout.fillWidth: true }
                MaterialSymbol { id: activityGlyph; text: "graphic_eq"; iconSize: 18; color: root.statePalette.on }
                GlassButton {
                    id: closeControl
                    statePalette: root.statePalette
                    implicitHeight: 22
                    implicitWidth: 22
                    onClicked: root.media.closeCard()
                    GlassIcon { text: "close"; iconSize: 18 }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 14
                Rectangle {
                    id: artwork
                    activeFocusOnTab: true
                    Accessible.role: Accessible.Button
                    Accessible.name: "Open Spotify workspace"
                    Accessible.onPressAction: root.media.openSpotifyWorkspace()
                    Keys.onReturnPressed: root.media.openSpotifyWorkspace()
                    Keys.onEnterPressed: root.media.openSpotifyWorkspace()
                    Keys.onSpacePressed: root.media.openSpotifyWorkspace()
                    Layout.preferredWidth: 220.8
                    Layout.maximumWidth: 220.8
                    Layout.minimumWidth: 220.8
                    Layout.preferredHeight: 220.8
                    radius: 16
                    color: "transparent"
                    scale: root.media.activePlayer?.isPlaying ? 1 + 0.012 * Math.sin(root.phase) : 1
                    Behavior on scale { NumberAnimation { duration: 80 } }
                    layer.enabled: true
                    layer.effect: OpacityMask { maskSource: Rectangle { width: artwork.width; height: artwork.height; radius: artwork.radius } }
                    MediaArtwork {
                        anchors.fill: parent
                        source: root.media.trackArtUrl
                        sourceSize: Qt.size(512, 512)
                        fallbackSize: 60
                        fallbackColor: root.statePalette.off
                    }
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.media.openSpotifyWorkspace()
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignVCenter
                    spacing: 3
                    MediaVolumeSlider {
                        id: volumeSlider
                        Layout.alignment: Qt.AlignHCenter
                        vertical: true
                        available: LivingRoomSpotify.canChangeVolume
                        value: LivingRoomSpotify.volumeLevel
                        statePalette: root.statePalette
                        Layout.preferredHeight: 180.8
                        onMoved: volume => LivingRoomSpotify.setVolume(volume)
                    }
                    StyledText { id: volumeText; Layout.alignment: Qt.AlignHCenter; text: LivingRoomSpotify.canChangeVolume ? Math.round(LivingRoomSpotify.volumeLevel * 100) + "%" : "—"; font.pixelSize: 10; color: root.textColor }
                    MaterialSymbol { id: volumeGlyph; Layout.alignment: Qt.AlignHCenter; text: "volume_up"; iconSize: 18; color: root.statePalette.off }
                }
            }
            StyledText { id: titleText; Layout.fillWidth: true; text: root.media.cleanedTitle; elide: Text.ElideRight; font.pixelSize: 17; font.weight: Font.DemiBold; color: root.textColor }
            StyledText { id: artistText; Layout.fillWidth: true; text: root.media.trackArtist; elide: Text.ElideRight; font.pixelSize: 12; color: root.textColor }
            MediaProgress {
                id: songProgress
                player: root.media.activePlayer
                seekHandler: root.media.activePlayer ? LivingRoomSpotify.seekRoom : null
                foreground: root.textColor
                accent: root.statePalette.on
                active: root.visible && !!root.media.activePlayer?.isPlaying
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 9
                GlassButton {
                    id: previousControl
                    statePalette: root.statePalette
                    enabled: root.media.activePlayer?.canGoPrevious ?? false
                    onClicked: LivingRoomSpotify.previousTrack()
                    GlassIcon { text: "skip_previous"; iconSize: 26 }
                }
                GlassButton {
                    id: pauseControl
                    statePalette: root.statePalette
                    toggled: root.media.activePlayer?.isPlaying ?? false
                    enabled: LivingRoomSpotify.canTogglePlayback
                    Accessible.name: root.media.activePlayer?.isPlaying ? "Pause Spotify" : "Resume Spotify in Living Room"
                    onClicked: LivingRoomSpotify.togglePlayback()
                    GlassIcon { text: root.media.activePlayer?.isPlaying ? "pause" : "play_arrow"; iconSize: 32 }
                }
                GlassButton {
                    id: nextControl
                    statePalette: root.statePalette
                    enabled: root.media.activePlayer?.canGoNext ?? false
                    onClicked: LivingRoomSpotify.nextTrack()
                    GlassIcon { text: "skip_next"; iconSize: 26 }
                }
                Item { Layout.fillWidth: true }
            }
            StyledText {
                id: footerText
                Layout.fillWidth: true
                elide: Text.ElideRight
                text: LivingRoomSpotify.connectBusy ? "Connecting to Living Room…" : root.connectError || "Spotify · Living Room"
                font.pixelSize: 10
                color: root.textColor
            }
        }
    }
}
