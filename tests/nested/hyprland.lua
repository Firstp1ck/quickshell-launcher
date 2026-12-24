-- Compositor for the nested test session. It must start nothing on its own and
-- draw the same pixels on every run.

-- The empty output name matches every output, so the nested window and headless
-- outputs added later share one predictable geometry.
hl.monitor({
    output = "",
    mode = "1920x1080@60",
    position = "auto",
    scale = 1,
})

hl.config({
    general = { gaps_in = 0, gaps_out = 0, border_size = 0 },
    decoration = {
        rounding = 0,
        dim_around = 0.4,
        blur = { enabled = false },
        shadow = { enabled = false },
    },
    animations = { enabled = false },
    input = { kb_layout = "us", follow_mouse = 1 },
    misc = {
        disable_hyprland_logo = true,
        disable_splash_rendering = true,
        background_color = "rgb(405060)",
        force_default_wallpaper = 0,
        -- A test that edits a file must not reload the compositor under itself.
        disable_autoreload = true,
        disable_hyprland_guiutils_check = true,
        disable_watchdog_warning = true,
        disable_xdg_env_checks = true,
        disable_scale_notification = true,
    },
    ecosystem = { no_update_news = true, no_donation_nag = true },
    -- The sandbox hides the X11 socket directory, and nothing under test needs X11.
    xwayland = { enabled = false },
    debug = { disable_logs = false },
})

hl.layer_rule({
    name = "launcher-dim-around",
    match = { namespace = "quickshell-launcher" },
    dim_around = true,
})
