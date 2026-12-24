-- Quickshell launcher: key binding, dimming and login start for Hyprland 0.57 (Lua configuration).
-- docs/integration.md has the lines that load it from hyprland.lua.

-- The checkout to run from. Hyprland starts the launcher from here, so it must stay in place.
local repository = "/mnt/SSD_NVME_4TB/GitHub/quickshell-launcher"
-- A free combination for the trial. Change it to "SUPER + SPACE" once the Wofi binding is disabled:
-- Hyprland runs every binding of a combination, so both launchers would open.
local keys = "SUPER + ALT + SPACE"

-- One word for the shell, whatever the text holds.
local function quoted(text)
	return "'" .. text:gsub("'", "'\\''") .. "'"
end

local launcher = quoted(repository .. "/bin/quickshell-launcher")

-- A function, because the monitor has to be the one under the pointer at the moment of the key press.
hl.bind(keys, function()
	local monitor = hl.get_monitor_at_cursor()
	hl.exec_cmd(launcher .. " toggle " .. quoted(monitor and monitor.name or ""))
end, { description = "Open app launcher and tools" })

-- The strength is decoration.dim_around, which the rule for Wofi uses as well.
hl.layer_rule({
	name = "quickshell-launcher-dim-around",
	match = { namespace = "^quickshell-launcher$" },
	dim_around = true,
})

-- Only at login, not when the configuration is reloaded.
hl.on("hyprland.start", function()
	-- Without this the first opening has to start the launcher.
	hl.exec_cmd(launcher .. " start")
	-- As late as the refresh of the Wofi launcher. The shell waits, because a reload drops Hyprland's timers.
	hl.exec_cmd("sleep 70; " .. launcher .. " refresh-data")
end)
