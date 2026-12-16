pragma ComponentBehavior: Bound
import qs
import qs.services
import qs.modules.common
import qs.modules.common.models
import qs.modules.common.widgets
import qs.modules.common.functions
import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland

ButtonMouseArea {
    id: root
    objectName: "workspaceStrip"
    readonly property string screenName: root.QsWindow.window?.screen?.name ?? ""
    WorkspaceModel { id: wsModel; screenName: root.screenName }
    WallpaperIconColor { id: localColors; target: root }
    property bool vertical: Config.options.bar.vertical
    readonly property string referenceMonitorName: HyprlandData.focusedMonitorName
        || HyprlandData.monitors.find(m => m.focused)?.name || root.screenName
    readonly property bool focusedMonitor: screenName !== "" && screenName === referenceMonitorName
    property real workspaceButtonWidth: 32.5
    property real workspaceIconSize: Appearance.font.pixelSize.large * 1.25
    readonly property real barThickness: vertical ? Appearance.sizes.verticalBarWidth : Appearance.sizes.barHeight
    implicitWidth: vertical ? barThickness : workspaceLayout.implicitWidth
    implicitHeight: vertical ? workspaceLayout.implicitHeight : barThickness
    acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.BackButton
    property int hoverIndex: Math.floor((vertical ? mouseY : mouseX) / workspaceButtonWidth)

    function dispatchOnMonitor(action) {
        if (!wsModel.liveMonitorData)
            return;
        if (root.focusedMonitor) {
            Hyprland.dispatch(action);
        } else {
            // Run both dispatchers together so relative and empty-workspace
            // actions resolve against the display that received the input.
            Quickshell.execDetached(["hyprctl", "eval",
                `hl.dispatch(hl.dsp.focus({monitor = ${JSON.stringify(root.screenName)}})); hl.dispatch(${action})`]);
        }
    }

    function switchWorkspaceToHovered() {
        const id = wsModel.workspaceIds[hoverIndex];
        if (id !== undefined)
            dispatchOnMonitor(`hl.dsp.focus({workspace = ${id}})`);
    }

    function toggleSpecial() {
        dispatchOnMonitor('hl.dsp.workspace.toggle_special("special")');
    }
    onPressed: mouse => {
        if (mouse.button === Qt.LeftButton) switchWorkspaceToHovered()
        else if (mouse.button === Qt.RightButton) GlobalStates.overviewOpen = !GlobalStates.overviewOpen
        else if (mouse.button === Qt.BackButton) toggleSpecial()
    }
    onWheel: event => {
        dispatchOnMonitor(`hl.dsp.focus({workspace = "${event.angleDelta.y < 0 ? 'r+1' : 'r-1'}"})`)
    }

    Box {
        id: workspaceLayout
        anchors.centerIn: parent
        vertical: root.vertical
        rowSpacing: 0
        columnSpacing: 0
        opacity: wsModel.specialWorkspaceActive && !root.containsMouse ? 0.25 : 1
        Repeater {
            model: wsModel.workspaceIds
            delegate: Item {
                id: workspace
                objectName: "workspaceCell"
                required property int index
                required property int modelData
                readonly property int wsId: modelData
                readonly property bool active: wsId === wsModel.activeWorkspace
                readonly property string monitorName: HyprlandData.workspaceById[wsId]?.monitor ?? ""
                readonly property var assignedMonitor: HyprlandData.monitors.find(m => m.name === monitorName) ?? null
                readonly property int displayIndex: HyprlandData.monitors.slice().sort((a, b) => a.id - b.id)
                    .findIndex(m => m.name === monitorName)
                readonly property bool focused: active && root.focusedMonitor
                readonly property color backgroundTint: active
                    ? BarGlassPalette.highlightTint(GlassColors.monitorColor(focused), hovered ? 0.50 : 0.40)
                    : "transparent"
                readonly property color effectiveTint: BarGlassPalette.overlayTint(backgroundTint)
                readonly property var iconStates: BarGlassPalette.islandButtonColors(effectiveTint)
                readonly property var textStates: BarGlassPalette.islandButtonColors(effectiveTint, 4.5)
                readonly property bool occupied: HyprlandData.workspaceIds.includes(wsId)
                readonly property var biggestWindow: HyprlandData.biggestWindowForWorkspace(wsId)
                readonly property bool hovered: root.containsMouse && root.hoverIndex === index
                readonly property bool showingNumber: Config.options.bar.workspaces.alwaysShowNumbers &&
                    (!Config.options.bar.workspaces.showAppIcons || !biggestWindow)
                readonly property bool showingApp: !showingNumber && !!biggestWindow && Config.options.bar.workspaces.showAppIcons
                property color iconColor: active
                    ? (hovered ? workspace.iconStates.onHover : workspace.iconStates.on)
                    : (hovered ? workspace.iconStates.offHover : workspace.iconStates.off)
                property color textColor: active
                    ? (hovered ? workspace.textStates.onHover : workspace.textStates.on)
                    : (hovered ? workspace.textStates.offHover : workspace.textStates.off)
                implicitWidth: root.vertical ? root.barThickness : root.workspaceButtonWidth
                implicitHeight: root.vertical ? root.workspaceButtonWidth : root.barThickness

                Rectangle {
                    anchors.centerIn: parent
                    width: 26
                    height: 25
                    radius: 7
                    color: workspace.backgroundTint
                    visible: workspace.active
                }

                Image {
                    id: appIcon
                    objectName: "workspaceAppIcon"
                    anchors.centerIn: parent
                    width: NumberUtils.roundToEven(root.workspaceIconSize)
                    height: width
                    sourceSize: Qt.size(64, 64)
                    fillMode: Image.PreserveAspectFit
                    // Theme icons are tiny; resolve them on the GUI thread.
                    asynchronous: false
                    cache: false
                    // FreeCAD can be installed after the shell starts. Its reverse-domain
                    // icon stays absent in Qt's process-wide theme cache across reloads.
                    source: !workspace.biggestWindow ? ""
                        : workspace.biggestWindow.class.toLowerCase() === "org.freecad.freecad"
                            ? "file:///usr/share/icons/hicolor/scalable/apps/org.freecad.FreeCAD.svg"
                            : Quickshell.iconPath(AppSearch.guessIcon(workspace.biggestWindow.class))
                    visible: workspace.showingApp && !Config.options.bar.workspaces.monochromeIcons
                }
                Colorizer {
                    anchors.fill: appIcon
                    source: appIcon
                    visible: workspace.showingApp && Config.options.bar.workspaces.monochromeIcons
                    colorizationColor: workspace.iconColor
                    // Keep app artwork recognizable; a heavy tint and brightness
                    // lift erase the chrome/terminal details at this small size.
                    colorization: 0.2
                    brightness: BarGlassPalette.luminance(localColors.sampledBackground) < 0.4 ? 0.06 : -0.04
                    contrast: 0.15
                    saturation: 0.1
                }
                StyledText {
                    anchors.centerIn: parent
                    visible: workspace.showingNumber
                    text: Config.options.bar.workspaces.numberMap[workspace.wsId - 1] || workspace.wsId
                    color: workspace.textColor
                    font.pixelSize: Appearance.font.pixelSize.normal
                    font.weight: workspace.active ? Font.DemiBold : Font.Medium
                    font.family: Config.options.bar.workspaces.useNerdFont ? Appearance.font.family.iconNerd : defaultFont
                }
                Rectangle {
                    anchors.centerIn: parent
                    visible: !workspace.showingNumber && !workspace.showingApp
                    width: workspace.active ? 7 : workspace.occupied ? 6 : 4
                    height: width
                    radius: width / 2
                    color: workspace.iconColor
                }
                Rectangle {
                    // Mark the keyboard-focused workspace independently of its artwork.
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: (root.barThickness - Appearance.sizes.baseBarHeight) / 2 + 6
                    width: 14
                    height: 2
                    radius: 1
                    visible: workspace.focused
                    color: workspace.iconColor
                }
                PopupToolTip {
                    extraVisibleCondition: workspace.hovered && !GlobalStates.overviewOpen
                    anchorEdges: Config.options.bar.bottom ? Edges.Top : Edges.Bottom
                    text: Translation.tr("Workspace") + " " + workspace.wsId + "\n"
                        + (workspace.assignedMonitor ? Translation.tr(HyprlandData.isLaptopMonitor(workspace.monitorName) ? "Laptop" : "Display")
                            + " " + (workspace.displayIndex + 1) + " · " + workspace.monitorName
                            : Translation.tr("No display assigned"))
                }
            }
        }
    }
    StyledText {
        anchors.centerIn: parent
        visible: wsModel.specialWorkspaceActive && !root.containsMouse
        text: root.vertical ? "S" : wsModel.specialWorkspaceName
        color: localColors.textStatePalette.on
        font.pixelSize: Appearance.font.pixelSize.normal
        font.weight: Font.Medium
    }
}
