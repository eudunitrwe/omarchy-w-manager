-- W_Manager (plugin eudunitrwe.w-manager): zone layouts with the Alt keys.
local wm = os.getenv("HOME") .. "/.local/bin/w-manager"
o.bind("ALT + LEFT", "W_Manager: zone left", wm .. " move left")
o.bind("ALT + RIGHT", "W_Manager: zone right", wm .. " move right")
o.bind("ALT + UP", "W_Manager: zone up / maximize", wm .. " move up")
o.bind("ALT + DOWN", "W_Manager: zone down / back", wm .. " move down")
o.bind("ALT + F", "W_Manager: full screen", wm .. " fullscreen")
o.bind("ALT + R", "W_Manager: back to normal size", wm .. " restore")
o.bind("ALT + Q", "W_Manager: close window", wm .. " close")
o.bind("ALT + M", "W_Manager: minimize", wm .. " minimize")
o.bind("ALT + SHIFT + M", "W_Manager: bring back minimized", wm .. " unminimize")
o.bind("ALT + L", "W_Manager: next layout", wm .. " layout next")
o.bind("ALT + SHIFT + L", "W_Manager: previous layout", wm .. " layout prev")
o.bind("ALT + A", "W_Manager: arrange windows", wm .. " arrange")
o.bind("ALT + SHIFT + LEFT", "W_Manager: monitor left", wm .. " monitor left")
o.bind("ALT + SHIFT + RIGHT", "W_Manager: monitor right", wm .. " monitor right")
o.bind("ALT + CTRL + LEFT", "W_Manager: focus window left", wm .. " focus left")
o.bind("ALT + CTRL + RIGHT", "W_Manager: focus window right", wm .. " focus right")
o.bind("ALT + CTRL + UP", "W_Manager: focus window up", wm .. " focus up")
o.bind("ALT + CTRL + DOWN", "W_Manager: focus window down", wm .. " focus down")
-- Omarchy's Alt+Tab cycles one workspace only; these go through every monitor.
o.rebind("ALT + TAB", "W_Manager: next window (all monitors)", wm .. " focus next")
o.rebind("ALT + SHIFT + TAB", "W_Manager: previous window (all monitors)", wm .. " focus prev")
for n = 1, 9 do
  o.bind("ALT + SHIFT + code:" .. (9 + n), "W_Manager: zone " .. n, wm .. " zone " .. n)
end
o.bind("SUPER + ALT + Z", "W_Manager settings", { panel = "eudunitrwe.w-manager" })
