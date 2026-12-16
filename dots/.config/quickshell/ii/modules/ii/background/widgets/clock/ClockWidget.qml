import QtQuick
import QtQuick.Layouts
import Qt5Compat.GraphicalEffects
import qs
import qs.services
import qs.modules.common
import qs.modules.common.functions
import qs.modules.common.widgets
import qs.modules.common.widgets.widgetCanvas
import qs.modules.ii.background.widgets
import qs.modules.ii.bar as Bar

AbstractBackgroundWidget {
    id: root

    configEntryName: "clock"

    implicitHeight: lockLayout.implicitHeight
    implicitWidth: lockLayout.implicitWidth

    readonly property var spotify: GlobalStates.screenLocked && shouldShow ? MprisController.playingSpotify : null
    readonly property bool mediaBesideClock: screenWidth >= contentColumn.implicitWidth + 576

    readonly property string clockStyle: GlobalStates.screenLocked ? Config.options.background.widgets.clock.styleLocked : Config.options.background.widgets.clock.style
    readonly property bool forceCenter: (GlobalStates.screenLocked && Config.options.lock.centerClock)
    readonly property bool shouldShow: (!Config.options.background.widgets.clock.showOnlyWhenLocked || GlobalStates.screenLocked)
    property bool wallpaperSafetyTriggered: false
    needsColText: clockStyle === "digital"
    x: forceCenter ? ((root.screenWidth - root.width) / 2) : spotify ? Math.min(targetX, Math.max(0, screenWidth - width)) : targetX
    y: forceCenter ? ((root.screenHeight - root.height) / 2) : spotify ? Math.min(targetY, Math.max(0, screenHeight - height)) : targetY
    visibleWhenLocked: true

    property var textHorizontalAlignment: {
        if (!Config.options.background.widgets.clock.digital.adaptiveAlignment || root.forceCenter || Config.options.background.widgets.clock.digital.vertical) 
            return Text.AlignHCenter;
        if (root.x < root.scaledScreenWidth / 3)
            return Text.AlignLeft;
        if (root.x > root.scaledScreenWidth * 2 / 3)
            return Text.AlignRight;
        return Text.AlignHCenter;
    }

    GridLayout {
        id: lockLayout
        anchors.centerIn: parent
        columns: root.mediaBesideClock ? 2 : 1
        columnSpacing: 48
        rowSpacing: 24

        Column {
            id: contentColumn
            Layout.alignment: Qt.AlignCenter
            spacing: 10

            FadeLoader {
                id: cookieClockLoader
                anchors.horizontalCenter: parent.horizontalCenter
                shown: root.clockStyle === "cookie" && (root.shouldShow)
                fade: false
                sourceComponent: Column {
                    spacing: 10
                    CookieClock {
                        anchors.horizontalCenter: parent.horizontalCenter
                    }
                    FadeLoader {
                        anchors.horizontalCenter: parent.horizontalCenter
                        shown: Config.options.background.widgets.clock.quote.enable && Config.options.background.widgets.clock.quote.text !== ""
                        sourceComponent: CookieQuote {}
                    }
                }
            }

            FadeLoader {
                id: digitalClockLoader
                anchors.horizontalCenter: parent.horizontalCenter
                shown: root.clockStyle === "digital" && (root.shouldShow)
                fade: false
                sourceComponent: DigitalClock {
                    colText: root.colText
                    textHorizontalAlignment: root.textHorizontalAlignment
                }
            }
            StatusRow {
                anchors.horizontalCenter: parent.horizontalCenter
            }
        }

        Loader {
            active: root.spotify !== null
            visible: active
            Layout.alignment: Qt.AlignCenter
            Layout.preferredWidth: Math.min(496, Math.max(0, root.screenWidth - 48))
            Layout.preferredHeight: Math.min(256, Layout.preferredWidth * 0.6)
            sourceComponent: GlassPanel {
                id: albumPanel
                contentPadding: 16
                wallpaperAmount: 0
                radius: 24

                RowLayout {
                    anchors.fill: parent
                    spacing: 20

                    Item {
                        id: coverFrame
                        Layout.preferredWidth: Math.min(albumPanel.contentItem.height, albumPanel.contentItem.width * 0.48)
                        Layout.preferredHeight: width
                        layer.enabled: true
                        layer.effect: OpacityMask {
                            maskSource: Rectangle {
                                width: coverFrame.width
                                height: coverFrame.height
                                radius: 14
                            }
                        }

                        Bar.MediaArtwork {
                            anchors.fill: parent
                            source: root.spotify?.trackArtUrl ?? ""
                            sourceSize: Qt.size(512, 512)
                            fallbackSize: 64
                            fallbackColor: albumPanel.textStatePalette.off
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 8

                        StyledText {
                            Layout.fillWidth: true
                            color: albumPanel.textStatePalette.off
                            font.pixelSize: Appearance.font.pixelSize.normal
                            text: "Spotify"
                        }

                        StyledText {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            maximumLineCount: 3
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                            color: albumPanel.textStatePalette.off
                            font.pixelSize: Appearance.font.pixelSize.huge
                            font.weight: Font.DemiBold
                            text: root.spotify?.trackTitle ?? ""
                        }

                        StyledText {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                            color: albumPanel.textStatePalette.off
                            font.pixelSize: Appearance.font.pixelSize.large
                            text: root.spotify?.trackArtist ?? ""
                        }
                    }
                }
            }
        }
    }

    component StatusRow: Item {
        id: statusText
        implicitHeight: statusTextBg.implicitHeight
        implicitWidth: statusTextBg.implicitWidth
        StyledRectangularShadow {
            target: statusTextBg
            visible: statusTextBg.visible && root.clockStyle === "cookie"
            opacity: statusTextBg.opacity
        }
        Rectangle {
            id: statusTextBg
            anchors.centerIn: parent
            clip: true
            opacity: (safetyStatusText.shown || lockStatusText.shown) ? 1 : 0
            visible: opacity > 0
            implicitHeight: statusTextRow.implicitHeight + 5 * 2
            implicitWidth: statusTextRow.implicitWidth + 5 * 2
            radius: Appearance.rounding.small
            color: ColorUtils.transparentize(Appearance.colors.colSecondaryContainer, root.clockStyle === "cookie" ? 0 : 1)

            Behavior on implicitWidth {
                animation: Appearance.animation.elementResize.numberAnimation.createObject(this)
            }
            Behavior on implicitHeight {
                animation: Appearance.animation.elementResize.numberAnimation.createObject(this)
            }
            Behavior on opacity {
                animation: Appearance.animation.elementMoveFast.numberAnimation.createObject(this)
            }

            RowLayout {
                id: statusTextRow
                anchors.centerIn: parent
                spacing: 14
                Item {
                    Layout.fillWidth: root.textHorizontalAlignment !== Text.AlignLeft
                    implicitWidth: 1
                }
                ClockStatusText {
                    id: safetyStatusText
                    shown: root.wallpaperSafetyTriggered
                    statusIcon: "hide_image"
                    statusText: Translation.tr("Wallpaper safety enforced")
                }
                ClockStatusText {
                    id: lockStatusText
                    shown: GlobalStates.screenLocked && Config.options.lock.showLockedText
                    statusIcon: "lock"
                    statusText: Translation.tr("Locked")
                }
                Item {
                    Layout.fillWidth: root.textHorizontalAlignment !== Text.AlignRight
                    implicitWidth: 1
                }
            }
        }
    }

    component ClockStatusText: Row {
        id: statusTextRow
        property alias statusIcon: statusIconWidget.text
        property alias statusText: statusTextWidget.text
        property bool shown: true
        property color textColor: root.clockStyle === "cookie" ? Appearance.colors.colOnSecondaryContainer : root.colText
        opacity: shown ? 1 : 0
        visible: opacity > 0
        Behavior on opacity {
            animation: Appearance.animation.elementMoveFast.numberAnimation.createObject(this)
        }
        spacing: 4
        MaterialSymbol {
            id: statusIconWidget
            anchors.verticalCenter: statusTextRow.verticalCenter
            iconSize: Appearance.font.pixelSize.huge
            color: statusTextRow.textColor
            style: Text.Raised
            styleColor: Appearance.colors.colShadow
        }
        ClockText {
            id: statusTextWidget
            color: statusTextRow.textColor
            horizontalAlignment: root.textHorizontalAlignment
            anchors.verticalCenter: statusTextRow.verticalCenter
            font {
                pixelSize: Appearance.font.pixelSize.large
                weight: Font.Normal
            }
            style: Text.Raised
            styleColor: Appearance.colors.colShadow
        }
    }
}
