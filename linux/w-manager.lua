-- >>> W_Manager keys (written by linux/install.sh, replaced on every install;
-- put your own changes outside this block)
-- The same keys as linux/w-manager.conf, for Hyprland configured in Lua
-- (Omarchy, hyprland.lua). Layouts live in ~/.config/w-manager/layouts.json.
local wm = os.getenv("HOME") .. "/.local/bin/w-manager"

-- Move the window to the zone in that direction (Up with nothing above
-- maximizes, Down with nothing below puts it back).
o.bind("ALT + LEFT", "W_Manager: zone left", wm .. " move left")
o.bind("ALT + RIGHT", "W_Manager: zone right", wm .. " move right")
o.bind("ALT + UP", "W_Manager: zone up / maximize", wm .. " move up")
o.bind("ALT + DOWN", "W_Manager: zone down / back", wm .. " move down")

-- Full screen on / off, back to the normal size, close, minimize / bring back.
o.bind("ALT + F", "W_Manager: full screen", hl.dsp.window.fullscreen({ mode = "fullscreen" }))
o.bind("ALT + R", "W_Manager: normal size", wm .. " restore")
o.bind("ALT + Q", "W_Manager: close window", hl.dsp.window.close())
o.bind("ALT + M", "W_Manager: minimize", wm .. " minimize")
o.bind("ALT + SHIFT + M", "W_Manager: bring back minimized", wm .. " unminimize")

-- Layouts: next / previous, arrange every window of the workspace.
o.bind("ALT + L", "W_Manager: next layout", wm .. " layout next")
o.bind("ALT + SHIFT + L", "W_Manager: previous layout", wm .. " layout prev")
o.bind("ALT + A", "W_Manager: arrange all", wm .. " arrange")

-- Window to the monitor on that side, into the same zone there.
o.bind("ALT + SHIFT + LEFT", "W_Manager: monitor left", wm .. " monitor left")
o.bind("ALT + SHIFT + RIGHT", "W_Manager: monitor right", wm .. " monitor right")

-- Window to zone 1..9 (number row keys, any keyboard layout).
for n = 1, 9 do
  o.bind("ALT + SHIFT + code:" .. (n + 9), "W_Manager: zone " .. n, wm .. " zone " .. n)
end

-- The W_Manager panel in the bar.
o.bind("SUPER + ALT + Z", "W_Manager panel", { panel = "yuki.w-manager" })

-- Window opacity set in the W_Manager panel.
pcall(dofile, os.getenv("HOME") .. "/.config/hypr/w-manager-opacity.lua")
-- <<< W_Manager keys
