import QtQuick
import qs.services
import qs.modules.common as C

NestableObject {
    id: root

    required property string screenName
    readonly property var liveMonitorData: HyprlandData.monitors.find(m => m.name === screenName)
    readonly property int activeWorkspace: liveMonitorData?.activeWorkspace?.id ?? 0
    readonly property int shownCount: Math.max(1, C.Config.options.bar.workspaces.shown)
    readonly property int group: Math.floor((Math.max(1, activeWorkspace) - 1) / shownCount)
    readonly property var specialWorkspace: liveMonitorData?.specialWorkspace
    readonly property string specialWorkspaceName: specialWorkspace?.name?.replace("special:", "") ?? ""
    readonly property bool specialWorkspaceActive: specialWorkspaceName !== ""
    readonly property list<int> workspaceIds: {
        if (!liveMonitorData)
            return [];

        return Array.from({ length: shownCount }, (_, index) => group * shownCount + index + 1)
            .filter(id => {
                const owner = HyprlandData.workspaceById[id]?.monitor;
                return id === activeWorkspace || !owner || owner === screenName;
            });
    }
}
