-- Optional app HyprGlass. Use the build for the current Hyprland release.
-- The bar paints wallpaper-only glass itself, independent of this plugin.
local plugin_dir = HOME .. "/.local/share/hyprglass/"
local version = hl.version()
local legacy = version:find("0.56.2", 1, true) ~= nil
local plugin
if version:find("0.57.2", 1, true) then
    plugin = plugin_dir .. "hyprglass-0.57.2.so"
elseif legacy then
    plugin = plugin_dir .. "hyprglass.so"
else
    return
end
-- Declare it on every parse, even when loaded: Hyprland unloads config plugins
-- omitted from the next parse, which would otherwise cause a reload loop.
if is_file_exists(plugin) then hl.plugin.load(plugin) end
if not hl.plugin.hyprglass then return end

local hg = hl.plugin.hyprglass
hg.config({
    enabled = false,
    manage_window_blur = false,
    default_preset = "default",
    -- A light softening preserves wallpaper detail; refraction and highlights
    -- provide the glass character instead of heavy frosting.
    blur_strength = 0.34,
    blur_iterations = 1,
    refraction_strength = 0.50,
    refraction_flow = 0.7,
    refraction_spread = 0.20,
    lens_distortion = 0.13,
    chromatic_aberration = 0.025,
    fresnel_strength = 0.18,
    fresnel_tint = 0.65,
    specular_strength = 0.30,
    glass_opacity = 1.0,
    tint_color = 0x00000000,
    dark = { brightness = 1.0, contrast = 1.04, saturation = 1.08,
        vibrancy = 0.08, adaptive_dim = 0.0, adaptive_boost = 0.0 },
    light = { brightness = 1.0, contrast = 1.04, saturation = 1.08,
        vibrancy = 0.08, adaptive_dim = 0.0, adaptive_boost = 0.0 },
    layers = {
        -- The tall hover surface refracts application edges into compact pills.
        -- Keep compositor layer glass off; Quickshell owns the wallpaper crop.
        enabled = false,
        namespaces = legacy and "quickshell:bar" or nil,
        mask_mode = "alpha",
        manage_blur = true,
        live_resample = true,
        live_resample_fps = 30,
    },
})
hg.layer("quickshell:bar", { mask_threshold = 0.01, mask_mode = "alpha" })

-- A separate cached blur for browser/chat windows; other windows stay native.
hg.preset("app_frost", {
    blur_strength = 2.5,
    blur_iterations = 1,
    refraction_strength = 0.0,
    lens_distortion = 0.0,
    chromatic_aberration = 0.0,
    fresnel_strength = 0.0,
    specular_strength = 0.0,
    glass_opacity = 1.0,
    tint_color = 0x00000000,
    dark = { brightness = 1.0, contrast = 1.0, saturation = 1.0,
        vibrancy = 0.0, adaptive_dim = 0.0, adaptive_boost = 0.0 },
    light = { brightness = 1.0, contrast = 1.0, saturation = 1.0,
        vibrancy = 0.0, adaptive_dim = 0.0, adaptive_boost = 0.0 },
})
local app_class = "^(google-chrome|Chatgpt|ChatGPT|chatgpt)$"
hl.window_rule({ match = { class = app_class }, tag = "+hyprglass_enabled" })
hl.window_rule({ match = { class = app_class }, tag = "+hyprglass_preset_app_frost", no_blur = true })
hl.window_rule({ match = { class = app_class, fullscreen = true }, tag = "+hyprglass_disabled" })
-- Explicitly clear the fullscreen opt-out on return: a dynamic tag can linger
-- after its adding rule stops matching, leaving Chrome unblurred.
hl.window_rule({ match = { class = app_class, fullscreen = false }, tag = "-hyprglass_disabled" })
