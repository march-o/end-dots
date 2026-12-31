hl.bind("CTRL+SUPER+ALT+Slash", hl.dsp.exec_cmd("xdg-open ~/.config/hypr/custom/keybinds.lua"), {description = "Edit user keybinds"} )

-- A bare Super tap toggles on release. Native release-bind shadowing prevents
-- Super chords from opening the overview; keep workspaceNumber holds separate.
hl.unbind("SUPER + SUPER_L")
hl.unbind("SUPER + SUPER_R")
hl.unbind("SUPER + Space")
for _, key in ipairs({ "SUPER_L", "SUPER_R" }) do
    -- The global dispatcher inherits a release event here, while searchToggle
    -- listens for presses. IPC toggles once without a QML modifier-release flag.
    hl.bind("SUPER + " .. key, hl.dsp.exec_cmd("qs -c ii ipc call search toggle"),
        { release = true, description = "Shell: Toggle workspace overview" })
end

local align_key = "SUPER + Space"
if is_file_exists(HOME .. "/.local/bin/sonos-duck") then
    local held = false
    local voice_timer

    -- Kitty titles are conversation names. Check the foreground PTY process.
    local function foreground_agent(pid)
        local pending = { pid }
        local agent
        while #pending > 0 do
            local child = table.remove(pending)
            local proc = "/proc/" .. child
            local children = io.open(proc .. "/task/" .. child .. "/children", "r")
            if children then
                for id in children:read("*a"):gmatch("%d+") do
                    table.insert(pending, id)
                end
                children:close()
            end
            local stat = io.open(proc .. "/stat", "r")
            if stat then
                local name, group, tty, foreground = stat:read("*a"):match(
                    "^%d+ %((.*)%) %S+ %d+ (%d+) %d+ (%d+) (%-?%d+)")
                stat:close()
                if (name == "claude" or name == "codex") and tty ~= "0" and group == foreground then
                    if agent then return nil end
                    agent = name
                end
            end
        end
        return agent
    end

    local function stop_voice()
        if voice_timer then
            voice_timer:set_enabled(false)
            voice_timer = nil
        end
    end

    local function claude_voice(window)
        -- Claude's meta+k starts immediately and needs repeated presses to stay active.
        local function repeat_key()
            local active = hl.get_active_window()
            if not active or active.address ~= window.address then
                stop_voice()
                return
            end
            hl.dispatch(hl.dsp.send_key_state({ mods = "ALT", key = "k", state = "down" }))
            hl.dispatch(hl.dsp.send_key_state({ mods = "ALT", key = "k", state = "up" }))
        end
        repeat_key()
        voice_timer = hl.timer(repeat_key, { timeout = 75, type = "repeat" })
    end

    hl.bind("SUPER + Space", function()
        if held then return end
        held = true
        local window = hl.get_active_window()
        local pid = window and window.class:lower() == "kitty" and window.pid or 0
        local agent = pid > 0 and foreground_agent(pid)
        hl.exec_cmd("$HOME/.local/bin/sonos-duck press " .. (agent == "codex" and pid or 0))
        if agent == "claude" then
            claude_voice(window)
        end
    end, { description = "Hold: Duck Sonos to 10% and dictate in Codex or Claude Code" })

    -- Release either key first, even if the modifier mask has already changed.
    -- Hyprland reports XKB keycodes for Space, Super_L and Super_R.
    hl.on("input.keyboard.key", function(code, _, state)
        if held and state == 0 and (code == 65 or code == 133 or code == 134) then
            held = false
            stop_voice()
            hl.exec_cmd("$HOME/.local/bin/sonos-duck release")
        end
    end)
    align_key = "SUPER + SHIFT + Space"
end
hl.bind(align_key, require("custom.workspace-alignment"),
    { description = "Workspace: Align occupied workspaces" })

if is_file_exists(HOME .. "/.config/hypr/.laptop-keyboard") then
    hl.bind("CTRL + SUPER + ALT + R", hl.dsp.exec_cmd("$HOME/.config/hypr/custom/scripts/reset-touchpad.sh"),
        { description = "Input: Reset touchpad" })
end

hl.bind("CTRL + SUPER + SHIFT + S", hl.dsp.workspace.toggle_special("spotify"),
    { description = "Spotify: Toggle window" })

-- Exit the desktop process if ChatGPT stops responding to window close requests.
hl.bind("SUPER + SHIFT + Q", function()
    local window = hl.get_active_window()
    if window and window.class:lower() == "chatgpt" and window.pid > 0 then
        local command = [[test "$(readlink /proc/%d/exe)" = /usr/lib/chatgpt/ChatGPT]] ..
            " && exec /usr/bin/kill --timeout 2000 KILL --signal TERM %d"
        hl.exec_cmd(command:format(window.pid, window.pid))
    end
end, { description = "ChatGPT: Force quit focused app" })

-- Emergency exit if the passwordless QuickShell lock overlay stops responding.
-- Killing the shell removes the overlay; the compositor remains unlocked.
hl.bind("CTRL + ALT + SUPER + Escape",
    hl.dsp.exec_cmd("pkill -x quickshell; sleep 1; quickshell -c ii"),
    { locked = true, description = "Lock screen: Recover QuickShell" })

-- Treat Super+arrows as a 2D canvas. First focus a window in the requested
-- direction on the current workspace; only at that edge fall back to the
-- neighboring monitor or workspace.
local function canvas_window(direction)
    local active = hl.get_active_window()
    local workspace = hl.get_active_workspace()
    local candidates = workspace and hl.get_workspace_windows(workspace) or {}
    local best_window = nil
    local best_score = math.huge

    if active then
        local active_x = active.at.x + active.size.x / 2
        local active_y = active.at.y + active.size.y / 2

        for _, candidate in ipairs(candidates) do
            if candidate ~= active and candidate.mapped and candidate.visible
                and candidate.monitor and active.monitor
                and candidate.monitor.id == active.monitor.id then
                local candidate_x = candidate.at.x + candidate.size.x / 2
                local candidate_y = candidate.at.y + candidate.size.y / 2
                local primary, secondary

                if direction == "l" and candidate_x < active_x then
                    primary = active_x - candidate_x
                    secondary = math.abs(active_y - candidate_y)
                elseif direction == "r" and candidate_x > active_x then
                    primary = candidate_x - active_x
                    secondary = math.abs(active_y - candidate_y)
                elseif direction == "u" and candidate_y < active_y then
                    primary = active_y - candidate_y
                    secondary = math.abs(active_x - candidate_x)
                elseif direction == "d" and candidate_y > active_y then
                    primary = candidate_y - active_y
                    secondary = math.abs(active_x - candidate_x)
                end

                if primary then
                    local score = primary + secondary * 2
                    if score < best_score then
                        best_score = score
                        best_window = candidate
                    end
                end
            end
        end
    end

    return active, best_window
end

local function overview_is_open()
    for _, layer in ipairs(hl.get_layers({ namespace = "quickshell:glass-overview" })) do
        if layer.mapped and layer.interactivity > 0 then return true end
    end
    return false
end

local function focus_canvas(direction)
    local _, best_window = canvas_window(direction)

    if best_window then
        hl.dispatch(hl.dsp.focus({ window = best_window }))
    elseif direction == "u" then
        hl.dispatch(hl.dsp.focus({ workspace = "r-1" }))
    elseif direction == "d" then
        hl.dispatch(hl.dsp.focus({ workspace = "r+1" }))
    elseif #hl.get_monitors() > 1 then
        hl.dispatch(hl.dsp.focus({ monitor = direction }))
    end
end

local function move_canvas(direction)
    local active, best_window = canvas_window(direction)
    if not active then
        return
    end

    if best_window then
        hl.dispatch(hl.dsp.window.move({ direction = direction, window = active }))
    elseif direction == "u" then
        hl.dispatch(hl.dsp.window.move({ workspace = "r-1", window = active, follow = true }))
    elseif direction == "d" then
        hl.dispatch(hl.dsp.window.move({ workspace = "r+1", window = active, follow = true }))
    elseif #hl.get_monitors() > 1 then
        hl.dispatch(hl.dsp.window.move({ monitor = direction, window = active, follow = true }))
    end
end

for _, direction in ipairs({
    { key = "Left", direction = "l", description = "Canvas: Focus left" },
    { key = "Right", direction = "r", description = "Canvas: Focus right" },
    { key = "Up", direction = "u", description = "Canvas: Focus up" },
    { key = "Down", direction = "d", description = "Canvas: Focus down" }
}) do
    hl.unbind("SUPER + " .. direction.key)
    hl.bind("SUPER + " .. direction.key, function()
        if overview_is_open() then
            hl.dispatch(hl.dsp.global("quickshell:overviewNavigate" .. direction.key))
        else
            focus_canvas(direction.direction)
        end
    end, { description = direction.description })

    local move_description = direction.description:gsub("Focus", "Move")
    hl.unbind("SUPER + SHIFT + " .. direction.key)
    hl.bind("SUPER + SHIFT + " .. direction.key, function()
        move_canvas(direction.direction)
    end, { description = move_description })
end

-- Replace end-4's folder-relative random choice with a deterministic cycle
-- through the wallpapers in the dotfiles checkout.
hl.unbind("CTRL + SUPER + ALT + T")
hl.bind("CTRL + SUPER + ALT + T", hl.dsp.exec_cmd("$HOME/.local/bin/wallpaper-next"),
    { description = "Shell: Next wallpaper" })

-- Launch the configured terminal directly instead of using the upstream fallback.
for _, key in ipairs({ "SUPER + Return", "SUPER + T", "CTRL + ALT + T" }) do
    hl.unbind(key)
    hl.bind(key, function()
        if key == "SUPER + Return" and overview_is_open() then
            hl.dispatch(hl.dsp.global("quickshell:overviewActivate"))
        else
            hl.dispatch(hl.dsp.exec_cmd("kitty"))
        end
    end, { description = "App: Kitty terminal" })
end

-- Use the bar's region selector, then open the annotation editor.
hl.unbind("Print")
hl.bind("Print", hl.dsp.global("quickshell:regionScreenshot"),
    { description = "Utilities: Select screenshot region and annotate" })

-- PrintScreen is the screenshot shortcut. Remove both upstream snip bindings.
hl.unbind("SUPER + SHIFT + S")

-- Twelve workspaces retain 1–0 and add the two keys beside the number row.
-- Move screen zoom to Ctrl+Super so these workspace shortcuts stay contiguous.
for _, entry in ipairs({ { key = "Minus", id = 11 }, { key = "Equal", id = 12 } }) do
    hl.unbind("SUPER + " .. entry.key)
    hl.bind("SUPER + " .. entry.key, function()
        hl.dispatch(hl.dsp.focus({ workspace = workspace_in_group(entry.id) }))
    end, { description = "Workspace: Focus " .. entry.id })
    hl.bind("SUPER + ALT + " .. entry.key, function()
        hl.dispatch(hl.dsp.window.move({ workspace = workspace_in_group(entry.id), follow = false }))
    end, { description = "Window: Send to workspace " .. entry.id })
end
for _, entry in ipairs({ { key = "Minus", delta = -0.3 }, { key = "Equal", delta = 0.3 } }) do
    hl.bind("CTRL + SUPER + " .. entry.key, function()
        local zoom = hl.get_config("cursor:zoom_factor")
        hl.config({ cursor = { zoom_factor = math.max(1.0, math.min(3.0, zoom + entry.delta)) } })
    end, { repeating = true, description = "Screen: Zoom" })
end
