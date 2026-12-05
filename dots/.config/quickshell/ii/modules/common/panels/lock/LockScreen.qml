pragma ComponentBehavior: Bound
import qs
import qs.services
import qs.modules.common
import qs.modules.common.functions
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland

Scope {
    id: root

    required property Component lockSurface
    property alias context: lockContext
    property bool screenOffRequested: false
    readonly property bool displayPowerOffAllowed: Config.options.lock.allowDisplayPowerOff
    readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR")
    readonly property string compositor: Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE")
    property bool recoveryEnabled: false
    property bool lockStateSaved: false

    FileView {
        id: recoveryState
        path: root.runtimeDir && root.compositor ? root.runtimeDir + "/hypr/" + root.compositor + "/quickshell-lock-state" : ""
        blockLoading: true
        blockWrites: true
        printErrors: false
        onSaved: root.lockStateSaved = true
    }

    Component.onCompleted: {
        const state = recoveryState.path ? recoveryState.text() : "";
        root.recoveryEnabled = !!state;
        if (state === "pending")
            recoveryState.setText("unlocked");
    }

    function requestLock(): bool {
        if (root.recoveryEnabled) {
            root.lockStateSaved = recoveryState.text() === "locked";
            if (!root.lockStateSaved)
                recoveryState.setText("locked");
            if (!root.lockStateSaved) {
                // Fall back to the independent locker if recovery cannot track this lock.
                Quickshell.execDetached(["hyprlock"]);
                return false;
            }
        }
        GlobalStates.screenLocked = true;
        return true;
    }

    function finishUnlock() {
        if (!GlobalStates.screenLocked) return;
        GlobalStates.screenLocked = false;
        if (root.recoveryEnabled)
            recoveryState.setText("unlocked");
        // Run once per successful unlock, after releasing the lock surfaces.
        Quickshell.execDetached([FileUtils.trimFileProtocol(`${Directories.home}/.local/bin/wallpaper-next`), "--random"]);
    }

    function turnOffScreen() {
        root.screenOffRequested = false;
        if (!root.displayPowerOffAllowed) return;
        const keepAwake = Config.options.lock.keepAwakeMonitor;
        if (!keepAwake) {
            Quickshell.execDetached(["hyprctl", "dispatch", 'hl.dsp.dpms({ action = "disable" })']);
            return;
        }
        Quickshell.execDetached(["hyprctl", "eval", `
            for _, monitor in ipairs(hl.get_monitors()) do
                if monitor.description ~= ${JSON.stringify(keepAwake)} then
                    hl.dispatch(hl.dsp.dpms({ action = "disable", monitor = monitor.name }))
                end
            end
        `]);
    }

    function requestScreenOff() {
        if (!root.displayPowerOffAllowed || !GlobalStates.screenLocked) return;
        root.screenOffRequested = true;
        root.turnOffScreenWhenReady();
    }

    function turnOffScreenWhenReady() {
        if (!root.screenOffRequested || !GlobalStates.screenLocked) return;
        if (Config.options.lock.security.passwordless) {
            // Let the overlay render before powering off the displays.
            screenOffTimer.restart();
        } else if (lock.secure) {
            root.turnOffScreen();
        }
    }

    function lockAndTurnOffScreen() {
        if (root.requestLock()) root.requestScreenOff();
    }

    Timer {
        id: screenOffTimer
        interval: 200
        repeat: false
        onTriggered: {
            if (!root.screenOffRequested || !GlobalStates.screenLocked || !Config.options.lock.security.passwordless) return;
            root.turnOffScreen();
        }
    }

    onDisplayPowerOffAllowedChanged: {
        if (!root.displayPowerOffAllowed) {
            root.screenOffRequested = false;
            screenOffTimer.stop();
        }
    }

    Connections {
        target: GlobalStates
        function onScreenLockedChanged() {
            if (!GlobalStates.screenLocked) {
                root.screenOffRequested = false;
                screenOffTimer.stop();
            }
        }
    }
    property Component sessionLockSurface: WlSessionLockSurface {
        id: sessionLockSurface
        color: "transparent"
        Loader {
            active: GlobalStates.screenLocked
            anchors.fill: parent
            opacity: active ? 1 : 0
            Behavior on opacity {
                animation: Appearance.animation.elementMoveFast.colorAnimation.createObject(this)
            }
            sourceComponent: root.lockSurface
        }
    }

    Process {
        id: unlockKeyringProc
        onExited: (exitCode, exitStatus) => {
            KeyringStorage.fetchKeyringData();
        }
    }
    function unlockKeyring() {
        unlockKeyringProc.exec({
            environment: ({
                "UNLOCK_PASSWORD": lockContext.currentText
            }),
            command: ["bash", "-c", Quickshell.shellPath("scripts/keyring/unlock.sh")]
        })
    }

    // This stores all the information shared between the lock surfaces on each screen.
    // https://github.com/quickshell-mirror/quickshell-examples/tree/master/lockscreen
    LockContext {
        id: lockContext
        onTurnOffScreenRequested: root.requestScreenOff()

        Connections {
            target: GlobalStates
            function onScreenLockedChanged() {
                if (GlobalStates.screenLocked) {
                    lockContext.reset();
                    lockContext.tryFingerUnlock();
                }
            }
        }

        onUnlocked: (targetAction) => {
            // Perform the target action if it's not just unlocking
            if (targetAction == LockContext.ActionEnum.Poweroff) {
                Session.poweroff();
                return;
            } else if (targetAction == LockContext.ActionEnum.Reboot) {
                Session.reboot();
                return;
            }

            // Unlock the keyring if configured to do so
            if (Config.options.lock.security.unlockKeyring) root.unlockKeyring(); // Async

            // Unlock the screen before exiting, or the compositor will display a
            // fallback lock you can't interact with.
            root.finishUnlock();

            // Reset
            lockContext.reset();

            // Post-unlock actions
            if (lockContext.alsoInhibitIdle) {
                lockContext.alsoInhibitIdle = false;
                Idle.toggleInhibit(true);
            }
        }
    }

    WlSessionLock {
        id: lock
        // A passwordless screen must not leave the compositor locked if this
        // shell crashes. Only the password-protected mode uses session lock.
        locked: GlobalStates.screenLocked && !Config.options.lock.security.passwordless
        surface: root.sessionLockSurface
        onSecureStateChanged: root.turnOffScreenWhenReady()
    }

    Variants {
        model: Quickshell.screens
        delegate: PanelWindow {
            required property ShellScreen modelData
            screen: modelData
            visible: GlobalStates.screenLocked && Config.options.lock.security.passwordless
            color: "transparent"
            exclusionMode: ExclusionMode.Ignore
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive
            WlrLayershell.namespace: "quickshell:passwordlessLock"
            anchors {
                top: true
                bottom: true
                left: true
                right: true
            }

            Loader {
                active: GlobalStates.screenLocked && Config.options.lock.security.passwordless
                anchors.fill: parent
                sourceComponent: root.lockSurface
            }
        }
    }

    function lock() {
        if (Config.options.lock.useHyprlock) {
            Quickshell.execDetached(["bash", "-c", "pidof hyprlock || hyprlock"]);
            return;
        }
        root.requestLock();
    }

    IpcHandler {
        target: "lock"

        function activate(): void {
            root.lock();
        }
        function activateAndTurnOffScreen(): void {
            root.lockAndTurnOffScreen();
        }
        function deactivate(): void {
            if (Config.options.lock.security.passwordless)
                root.finishUnlock();
        }
        function isActive(): bool {
            return GlobalStates.screenLocked;
        }
        function focus(): void {
            lockContext.shouldReFocus();
        }
    }

    GlobalShortcut {
        name: "lock"
        description: "Locks the screen"

        onPressed: {
            root.lock()
        }
    }

    GlobalShortcut {
        name: "lockFocus"
        description: "Re-focuses the lock screen. This is because Hyprland after waking up for whatever reason"
            + "decides to keyboard-unfocus the lock screen"

        onPressed: {
            lockContext.shouldReFocus();
        }
    }

    function initIfReady() {
        if (!Config.ready || !Persistent.ready) return;
        if (Config.options.lock.launchOnStartup && Persistent.isNewHyprlandInstance) {
            root.lock();
        } else {
            KeyringStorage.fetchKeyringData();
        }
    }
    Connections {
        target: Config
        function onReadyChanged() {
            root.initIfReady();
        }
    }
    Connections {
        target: Persistent
        function onReadyChanged() {
            root.initIfReady();
        }
    }
}
