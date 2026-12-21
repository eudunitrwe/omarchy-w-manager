import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Bar widget for W_Manager (CLI in bin/), the zone window manager helper.
// It sits in the bar's tray and its panel is the settings: layouts, the
// shortcuts, and updates from GitHub (a git pull of this folder).
//
// The keys live in Hyprland (~/.config/hypr/bindings.lua) and call the w-manager
// CLI; this widget only shows the active layout and is a quicker way to pick
// one, arrange the windows, add a layout, or set up auto arrange (it also
// keeps `w-manager watch` running, which arranges windows as they open). Everything goes through the CLI,
// so the layouts file stays the same one the Windows version reads:
//   ~/.config/w-manager/layouts.json   layouts and keys
//   ~/.local/state/w-manager/state.json  active layout
// Both are watched, so a change from the keyboard or an editor shows up here.
Panel {
  id: root
  moduleName: "eudunitrwe.w-manager"
  ipcTarget: "eudunitrwe.w-manager"

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  readonly property string home: Quickshell.env("HOME") || ""
  // The program in this folder, so the widget works without ~/.local/bin.
  readonly property string script: String(Qt.resolvedUrl("bin/w_manager.py")).replace(/^file:\/\//, "")
  readonly property var cli: ["python3", script]
  readonly property string configFile: home + "/.config/w-manager/layouts.json"
  readonly property string stateFile: home + "/.local/state/w-manager/state.json"

  property var layouts: []
  property string activeId: ""
  property string error: ""
  property string version: ""
  // "", checking, available, current, installing, done, failed
  property string updateState: ""
  property string latestVersion: ""
  property string updateMessage: ""
  property int cursorIndex: 0
  property bool cursorActive: false
  // The panel shows the key binds instead of the settings.
  property bool showKeys: false
  // The panel shows the monitors instead of the settings.
  property bool showMonitors: false
  // The panel shows the layout editor instead of the settings.
  property bool showEditor: false
  readonly property bool showPage: showKeys || showMonitors || showEditor
  // Auto arrange options (layouts.json "auto"), as `w-manager status` reports them.
  property var auto: ({ enabled: true, mode: "count", steps: ["halves", "halves", "thirds", "grid"], on_close: true, exclude: [] })
  property string fullName: "Maximized"
  property bool titlebars: true
  property bool titlebarsSupported: false
  // Window opacity (`w-manager opacity`), as `w-manager status` reports it.
  property var winOpacity: ({ enabled: false, active: 1, inactive: 0.95, terminal: 0.8, terminal_text: 1, kitty: false })

  readonly property var activeLayout: {
    for (var i = 0; i < layouts.length; i++) if (layouts[i].id === activeId) return layouts[i]
    return layouts.length > 0 ? layouts[0] : null
  }
  readonly property var activeZones: activeLayout ? activeLayout.zones : [[0, 0, 0.5, 1], [0.5, 0, 0.5, 1]]

  // Accept only what the panel draws: bounded lists of 4-number zones.
  function cleanLayouts(list) {
    var out = []
    if (!Array.isArray(list)) return out
    for (var i = 0; i < list.length && out.length < 64; i++) {
      var l = list[i]
      if (!l || typeof l.id !== "string" || !Array.isArray(l.zones)) continue
      var zones = []
      for (var j = 0; j < l.zones.length && zones.length < 32; j++) {
        var z = l.zones[j]
        if (Array.isArray(z) && z.length === 4 && z.every(function(v) { return typeof v === "number" && isFinite(v) && v >= 0 && v <= 1 }))
          zones.push(z)
      }
      if (zones.length > 0) out.push({ id: l.id.slice(0, 40), name: String(l.name || l.id).slice(0, 60), zones: zones })
    }
    return out
  }

  function cleanAuto(a) {
    var out = { enabled: true, mode: "count", steps: ["halves"], on_close: true, exclude: [] }
    if (!a || typeof a !== "object") return out
    out.enabled = a.enabled === true
    out.on_close = a.on_close === true
    out.mode = a.mode === "active" ? "active" : "count"
    if (Array.isArray(a.steps)) {
      var steps = a.steps.filter(function(x) { return typeof x === "string" }).slice(0, 9).map(function(x) { return x.slice(0, 40) })
      if (steps.length > 0) out.steps = steps
    }
    if (Array.isArray(a.exclude)) out.exclude = a.exclude.filter(function(x) { return typeof x === "string" }).slice(0, 50).map(function(x) { return x.slice(0, 100) })
    return out
  }

  // Layouts an auto step can use: every layout plus "full" (maximized).
  readonly property var stepOptions: {
    var out = layouts.map(function(l) { return { value: l.id, label: l.name } })
    out.push({ value: "full", label: strings.t("auto.full") })
    return out
  }

  function setStep(index, value) {
    var steps = root.auto.steps.slice()
    steps[index] = value
    run(["auto", "steps"].concat(steps))
  }

  function addStep() {
    var steps = root.auto.steps.slice()
    if (steps.length >= 9) return
    steps.push(steps[steps.length - 1])
    run(["auto", "steps"].concat(steps))
  }

  function removeStep() {
    var steps = root.auto.steps.slice()
    if (steps.length <= 1) return
    steps.pop()
    run(["auto", "steps"].concat(steps))
  }

  function stepLabel(index) {
    var n = index + 1
    var last = index === root.auto.steps.length - 1
    return (last ? strings.tn("auto.windows.more", n) : strings.tn("auto.windows", n)).arg(Commons.I18n.formatNumber(n))
  }

  function refresh() { if (!statusProc.running) statusProc.running = true; else refreshAgain.restart() }

  function cleanOpacity(o) {
    var out = { enabled: false, active: 1, inactive: 0.95, terminal: 0.8, terminal_text: 1, kitty: false }
    if (!o || typeof o !== "object") return out
    out.enabled = o.enabled === true
    out.kitty = o.kitty === true
    var keys = ["active", "inactive", "terminal", "terminal_text"]
    for (var i = 0; i < keys.length; i++) {
      var v = Number(o[keys[i]])
      if (isFinite(v)) out[keys[i]] = Math.max(0.1, Math.min(1, v))
    }
    return out
  }

  // Set one opacity (percent): shown at once, saved and applied.
  function setOpacity(key, percent) {
    var next = Object.assign({}, root.winOpacity)
    next[key] = percent / 100
    next.enabled = true
    root.winOpacity = next
    root.run(["opacity", "set", key, String(percent / 100)])
  }

  function run(args) {
    root.error = ""
    actionProc.command = root.cli.concat(args)
    actionProc.running = true
  }

  // Open the layout editor on a layout; asNew edits a copy saved as a new layout.
  function openEditor(layout, asNew) {
    var editor = panel.loadedContent ? panel.loadedContent.editor : null
    if (!editor) return
    editor.open(layout, asNew)
    root.cursorActive = false
    root.showKeys = false
    root.showMonitors = false
    root.showEditor = true
    panel.loadedContent.scrollArea.contentItem.contentY = 0
  }

  function choose(index) {
    if (index < 0 || index >= layouts.length) return
    root.activeId = layouts[index].id
    run(["layout", "set", layouts[index].id])
  }

  function moveCursor(dx, dy) {
    if (root.showPage) {
      var flick = panel.loadedContent ? panel.loadedContent.scrollArea.contentItem : null
      if (flick && dy !== 0) flick.contentY = Math.max(0, Math.min(flick.contentHeight - flick.height, flick.contentY + dy * Style.space(40)))
      return
    }
    if (layouts.length === 0) return
    if (!root.cursorActive) {
      root.cursorActive = true
      root.cursorIndex = Math.max(0, layouts.findIndex(function(l) { return l.id === root.activeId }))
      return
    }
    var step = dx !== 0 ? dx : dy * grid.columns
    root.cursorIndex = Math.max(0, Math.min(layouts.length - 1, root.cursorIndex + step))
  }

  Process {
    id: statusProc
    command: root.cli.concat(["status"])
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        try {
          var data = JSON.parse(String(text || "").slice(0, 200000))
          root.layouts = root.cleanLayouts(data.layouts)
          root.activeId = typeof data.active === "string" ? data.active : ""
          if (typeof data.version === "string" && /^\d+\.\d+\.\d+$/.test(data.version)) root.version = data.version
          root.auto = root.cleanAuto(data.auto)
          root.titlebars = data.titlebars !== false
          root.titlebarsSupported = data.titlebars_supported === true
          root.winOpacity = root.cleanOpacity(data.opacity)
        } catch (e) {}
      }
    }
    onExited: function(code) { if (code === 127) root.error = strings.t("error.missing") }
  }

  Process {
    id: actionProc
    stderr: StdioCollector { id: actionErr; waitForEnd: true }
    onExited: function(code) {
      if (code === 127) root.error = strings.t("error.missing")
      else if (code !== 0) root.error = strings.t("error.failed").arg(String(actionErr.text || "").trim().slice(0, 300))
      root.refresh()
    }
  }

  Process { id: editorProc }

  // Auto arrange listens to Hyprland's events while the bar runs. Only one
  // listener runs per session (a lock); a second one exits with 3 and this
  // tries again later, so a reload or a second bar hands over cleanly.
  Process {
    id: watchProc
    command: root.cli.concat(["watch"])
    onExited: function(code) {
      if (code === 127) return
      watchRestart.interval = code === 3 ? 30000 : 5000
      watchRestart.restart()
    }
  }

  Timer { id: watchRestart; interval: 5000; onTriggered: watchProc.running = true }

  function checkUpdates() {
    if (updateCheckProc.running || updateInstallProc.running) return
    root.updateState = "checking"
    root.updateMessage = ""
    updateCheckProc.running = true
  }

  function installUpdate() {
    if (updateInstallProc.running) return
    root.updateState = "installing"
    updateInstallProc.running = true
  }

  Process {
    id: updateCheckProc
    command: root.cli.concat(["update", "check", "--json"])
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        try {
          var info = JSON.parse(String(text || "").slice(0, 100000))
          if (typeof info.error === "string") {
            root.updateState = "failed"
            root.updateMessage = info.error.slice(0, 300)
          } else {
            root.latestVersion = /^\d+\.\d+\.\d+$/.test(String(info.latest)) ? String(info.latest) : ""
            root.updateState = info.newer === true ? "available" : "current"
          }
        } catch (e) {
          root.updateState = "failed"
          root.updateMessage = strings.t("update.error")
        }
      }
    }
  }

  Process {
    id: updateInstallProc
    // Omarchy's plugin updater applies it: fast-forward of this git folder,
    // manifest validation with rollback, then a reload of the shell plugins.
    command: ["omarchy", "plugin", "update", "eudunitrwe.w-manager", "--yes"]
    stderr: StdioCollector { id: updateErr; waitForEnd: true }
    onExited: function(code) {
      if (code === 0) {
        root.updateState = "done"
        root.refresh()
      } else {
        root.updateState = "failed"
        root.updateMessage = String(updateErr.text || "").replace(/^(omarchy-plugin-update|w-manager): /gm, "").trim().slice(0, 300)
      }
    }
  }

  function updateText() {
    switch (root.updateState) {
    case "checking": return strings.t("update.checking")
    case "available": return strings.t("update.available").arg(root.latestVersion)
    case "current": return strings.t("update.current")
    case "installing": return strings.t("update.installing")
    case "done": return strings.t("update.done")
    case "failed": return root.updateMessage || strings.t("update.error")
    }
    return strings.t("update.source")
  }

  Timer { id: refreshAgain; interval: 150; onTriggered: root.refresh() }

  FileView {
    path: root.configFile
    watchChanges: true
    printErrors: false
    onFileChanged: root.refresh()
  }

  FileView {
    path: root.stateFile
    watchChanges: true
    printErrors: false
    onFileChanged: root.refresh()
  }

  Component.onCompleted: {
    refresh()
    watchProc.running = true
  }

  onOpenedChanged: {
    if (!opened) return
    root.cursorActive = false
    root.showKeys = false
    root.showMonitors = false
    root.showEditor = false
    root.error = ""
    refresh()
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    tooltipText: strings.t("tooltip").arg(root.activeLayout ? root.activeLayout.name : "")
    iconComponent: Component {
      Item {
        LayoutPreview {
          width: Math.round(button.iconSize * 1.05)
          height: Math.round(button.iconSize * 0.8)
          x: (parent.width - width) / 2
          y: (parent.height - height) / 2
          zones: root.activeZones
          color: root.barForeground
          stroke: Math.max(1.2, Math.round(button.iconSize * 0.08 * 2) / 2)
        }
      }
    }
    onPressed: function(b) {
      if (b === Qt.RightButton) root.run(["layout", "next"])
      else if (b === Qt.MiddleButton) root.run(["arrange"])
      else root.toggle()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: panel.loadedContent
    // Compact enough for a 1280x720 screen; anything taller scrolls.
    contentWidth: panel.fittedContentWidth(Style.space(360))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight, Style.space(600))

    content: PanelKeyCatcher {
      property alias scrollArea: scrollArea
      property alias editor: layoutEditor
      anchors.fill: parent
      implicitHeight: column.implicitHeight
      onMoveRequested: function(dx, dy) { root.moveCursor(dx, dy) }
      onActivateRequested: if (root.cursorActive) root.choose(root.cursorIndex)
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      ScrollView {
        id: scrollArea
        anchors.fill: parent
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical.policy: column.implicitHeight > height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff
        Binding {
          target: scrollArea.contentItem
          property: "interactive"
          value: column.implicitHeight > scrollArea.height
        }

      Column {
        id: column
        // Room for the scroll bar when there is one.
        width: scrollArea.availableWidth - (column.implicitHeight > scrollArea.height ? Style.space(10) : 0)
        spacing: Style.space(10)

        // ---------- Hero ----------
        Item {
          width: parent.width
          implicitHeight: Style.space(36)

          LayoutPreview {
            id: heroPreview
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            width: Style.space(50)
            height: Style.space(32)
            zones: root.activeZones
            color: root.bar.foreground
            fill: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.18)
            stroke: 1.5
          }

          Column {
            anchors.left: heroPreview.right
            anchors.leftMargin: Style.space(10)
            anchors.right: monitorsButton.visible ? monitorsButton.left : keysButton.left
            anchors.rightMargin: Style.space(6)
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.space(2)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: root.activeLayout ? root.activeLayout.name : "W_Manager"
              color: root.bar.foreground
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.title
              font.bold: true
              elide: Text.ElideRight
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.tn("zones", root.activeZones.length).arg(Commons.I18n.formatNumber(root.activeZones.length)).toUpperCase()
              color: Qt.darker(root.bar.foreground, 1.4)
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              font.letterSpacing: 1.2
              elide: Text.ElideRight
            }
          }

          Button {
            id: monitorsButton
            visible: !root.showPage
            anchors.right: keysButton.left
            anchors.rightMargin: Style.space(6)
            anchors.verticalCenter: parent.verticalCenter
            iconText: "󰍹"
            tooltipText: strings.t("action.monitors")
            fontSize: Style.font.bodySmall
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
            bordered: true
            onClicked: {
              root.showMonitors = true
              scrollArea.contentItem.contentY = 0
            }
          }

          Button {
            id: keysButton
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            readonly property bool back: root.showPage
            iconText: back ? "󰁍" : "󰌌"
            text: back ? strings.t("action.back") : ""
            tooltipText: back ? "" : strings.t("action.keys")
            fontSize: Style.font.bodySmall
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
            bordered: true
            onClicked: {
              if (back) { root.showKeys = false; root.showMonitors = false; root.showEditor = false }
              else root.showKeys = true
              scrollArea.contentItem.contentY = 0
            }
          }
        }

        Text {
          visible: root.error !== ""
          width: parent.width
          textFormat: Text.PlainText
          text: root.error
          wrapMode: Text.Wrap
          color: Commons.Color.urgent
          font.family: root.bar.fontFamily
          font.pixelSize: Style.font.bodySmall
        }

        // ---------- Settings (hidden while the key binds show) ----------
        Column {
          width: parent.width
          spacing: Style.space(10)
          visible: !root.showPage

        // ---------- Layouts ----------
        Column {
          width: parent.width
          spacing: Style.space(6)

          PanelSectionHeader {
            text: strings.t("section.layouts")
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
          }

          Grid {
            id: grid
            width: parent.width
            columns: 4
            spacing: Style.space(6)
            readonly property real cellWidth: (width - spacing * (columns - 1)) / columns

            Repeater {
              model: root.layouts
              Item {
                id: card
                required property var modelData
                required property int index
                readonly property bool selected: modelData.id === root.activeId
                readonly property bool hot: cardMouse.containsMouse || (root.cursorActive && root.cursorIndex === index)
                width: grid.cellWidth
                height: cardColumn.implicitHeight + Style.space(10)

                Rectangle {
                  anchors.fill: parent
                  radius: Style.space(8)
                  color: card.selected
                    ? Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.16)
                    : Qt.rgba(root.bar.foreground.r, root.bar.foreground.g, root.bar.foreground.b, card.hot ? 0.08 : 0)
                  border.width: Math.max(1, Style.normalBorderWidth)
                  border.color: card.selected ? Commons.Color.accent
                    : Qt.rgba(root.bar.foreground.r, root.bar.foreground.g, root.bar.foreground.b, card.hot ? 0.5 : 0.18)
                  Behavior on color { ColorAnimation { duration: Style.duration(120) } }
                }

                Column {
                  id: cardColumn
                  anchors.centerIn: parent
                  width: parent.width - Style.space(10)
                  spacing: Style.space(4)

                  LayoutPreview {
                    width: parent.width
                    height: Math.round(width * 0.5)
                    zones: card.modelData.zones
                    color: card.selected ? Commons.Color.accent : root.bar.foreground
                    stroke: 1.2
                  }

                  Text {
                    width: parent.width
                    textFormat: Text.PlainText
                    text: card.modelData.name
                    horizontalAlignment: Text.AlignHCenter
                    color: root.bar.foreground
                    font.family: root.bar.fontFamily
                    font.pixelSize: Style.font.caption
                    font.bold: card.selected
                    elide: Text.ElideRight
                  }
                }

                MouseArea {
                  id: cardMouse
                  anchors.fill: parent
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  acceptedButtons: Qt.LeftButton | Qt.RightButton
                  onEntered: { root.cursorActive = true; root.cursorIndex = card.index }
                  // Right click opens the layout in the editor.
                  onClicked: function(mouse) {
                    if (mouse.button === Qt.RightButton) root.openEditor(card.modelData, false)
                    else root.choose(card.index)
                  }
                }
              }
            }
          }

          Row {
            width: parent.width
            spacing: Style.space(6)
            readonly property real cellWidth: (width - spacing * 2 - editButton.width) / 2

            Button {
              width: parent.cellWidth
              iconText: "󰕴"
              text: strings.t("action.arrange")
              fontSize: Style.font.bodySmall
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
              bordered: true
              onClicked: { root.close(); root.run(["arrange"]) }
            }

            // Every window of the workspace back to its normal size (Alt + R does one).
            Button {
              width: parent.cellWidth
              iconText: "󰊓"
              text: strings.t("action.restore")
              fontSize: Style.font.bodySmall
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
              bordered: true
              onClicked: { root.close(); root.run(["restore", "all"]) }
            }

            Button {
              id: editButton
              iconText: "󰏫"
              tooltipText: strings.t("action.edit")
              fontSize: Style.font.bodySmall
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
              bordered: true
              onClicked: {
                editorProc.command = ["omarchy-launch-editor", root.configFile]
                editorProc.startDetached()
                root.close()
              }
            }
          }
        }

        PanelSeparator { foreground: root.bar.foreground }

        // ---------- New layout ----------
        Column {
          width: parent.width
          spacing: Style.space(6)

          PanelSectionHeader {
            text: strings.t("section.add")
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
          }

          Row {
            width: parent.width
            spacing: Style.space(6)
            readonly property real cellWidth: (width - spacing) / 2

            Button {
              width: parent.cellWidth
              iconText: "󰐕"
              text: strings.t("editor.new")
              fontSize: Style.font.bodySmall
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
              bordered: true
              onClicked: root.openEditor(root.activeLayout, true)
            }

            Button {
              width: parent.cellWidth
              iconText: "󰏫"
              text: strings.t("editor.customize")
              fontSize: Style.font.bodySmall
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
              bordered: true
              enabled: root.activeLayout !== null
              onClicked: root.openEditor(root.activeLayout, false)
            }
          }

          Text {
            width: parent.width
            textFormat: Text.PlainText
            text: strings.t("editor.intro")
            wrapMode: Text.Wrap
            color: root.bar.foreground
            opacity: 0.55
            font.family: root.bar.fontFamily
            font.pixelSize: Style.font.caption
          }
        }

        PanelSeparator { foreground: root.bar.foreground }

        // ---------- Auto arrange ----------
        Column {
          id: autoSection
          width: parent.width
          spacing: Style.space(6)

          PanelSectionHeader {
            text: strings.t("section.auto")
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
          }

          Toggle {
            width: parent.width
            label: strings.t("auto.enabled")
            description: strings.t("auto.enabled.help")
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
            checked: root.auto.enabled
            onClicked: root.run(["auto", root.auto.enabled ? "off" : "on"])
          }

          Column {
            width: parent.width
            spacing: Style.space(6)
            visible: root.auto.enabled

            ButtonGroup {
              width: parent.width
              options: [
                { value: "count", label: strings.t("auto.mode.count") },
                { value: "active", label: strings.t("auto.mode.active") }
              ]
              value: root.auto.mode
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
              fontSize: Style.font.bodySmall
              onChanged: function(v) { root.run(["auto", "mode", v]) }
            }

            Grid {
              id: stepGrid
              visible: root.auto.mode === "count"
              width: parent.width
              columns: 2
              columnSpacing: Style.space(8)
              rowSpacing: Style.space(6)
              readonly property real cellWidth: (width - columnSpacing) / 2

              Repeater {
                model: root.auto.steps.length
                Dropdown {
                  required property int index
                  width: stepGrid.cellWidth
                  label: root.stepLabel(index)
                  options: root.stepOptions
                  value: root.auto.steps[index] || ""
                  fontFamily: root.bar.fontFamily
                  onChanged: function(v) { root.setStep(index, v) }
                }
              }
            }

            Row {
              visible: root.auto.mode === "count"
              width: parent.width
              spacing: Style.space(6)
              readonly property real cellWidth: (width - spacing) / 2

              Button {
                width: parent.cellWidth
                iconText: "󰐕"
                text: strings.t("auto.step.add")
                fontSize: Style.font.bodySmall
                foreground: root.bar.foreground
                fontFamily: root.bar.fontFamily
                bordered: true
                enabled: root.auto.steps.length < 9
                onClicked: root.addStep()
              }

              Button {
                width: parent.cellWidth
                iconText: "󰍴"
                text: strings.t("auto.step.remove")
                fontSize: Style.font.bodySmall
                foreground: root.bar.foreground
                fontFamily: root.bar.fontFamily
                bordered: true
                enabled: root.auto.steps.length > 1
                onClicked: root.removeStep()
              }
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: root.auto.mode === "count" ? strings.t("auto.mode.count.help") : strings.t("auto.mode.active.help")
              wrapMode: Text.Wrap
              color: root.bar.foreground
              opacity: 0.55
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.caption
            }

            Toggle {
              width: parent.width
              label: strings.t("auto.onclose")
              description: strings.t("auto.onclose.help")
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
              checked: root.auto.on_close
              onClicked: root.run(["auto", "on-close", root.auto.on_close ? "off" : "on"])
            }

            TextField {
              id: excludeField
              width: parent.width
              placeholderText: strings.t("auto.exclude")
              text: root.auto.exclude.join(", ")
              maximumLength: 400
              foreground: root.bar.foreground
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.body
              onAccepted: root.run(["auto", "exclude"].concat(text.split(",").map(function(x) { return x.trim() }).filter(function(x) { return x !== "" })))
              Keys.onEscapePressed: function(event) { root.close(); event.accepted = true }
            }

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: strings.t("auto.exclude.help")
              wrapMode: Text.Wrap
              color: root.bar.foreground
              opacity: 0.55
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.caption
            }
          }
        }

        PanelSeparator { foreground: root.bar.foreground; visible: root.titlebarsSupported }

        // ---------- Windows ----------
        Column {
          width: parent.width
          spacing: Style.space(6)
          visible: root.titlebarsSupported

          PanelSectionHeader {
            text: strings.t("section.windows")
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
          }

          Toggle {
            width: parent.width
            label: strings.t("titlebars")
            description: strings.t("titlebars.help")
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
            checked: root.titlebars
            onClicked: {
              root.titlebars = !root.titlebars
              root.run(["titlebars", root.titlebars ? "on" : "off"])
            }
          }

          Toggle {
            width: parent.width
            label: strings.t("opacity")
            description: strings.t("opacity.help")
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
            checked: root.winOpacity.enabled
            onClicked: {
              var next = Object.assign({}, root.winOpacity)
              next.enabled = !next.enabled
              root.winOpacity = next
              root.run(["opacity", next.enabled ? "on" : "off"])
            }
          }

          Repeater {
            model: root.winOpacity.enabled ? [
              { key: "active", label: strings.t("opacity.active") },
              { key: "inactive", label: strings.t("opacity.inactive") },
              { key: "terminal", label: strings.t("opacity.terminal") },
              { key: "terminal_text", label: strings.t("opacity.text") }
            ].filter(function(r) { return r.key !== "terminal" || root.winOpacity.kitty }) : []

            // A number in percent, typed or stepped with the arrow keys; the
            // mouse wheel scrolls the panel and never changes it.
            delegate: Item {
              id: opacityRow
              required property var modelData
              readonly property int percent: Math.round(root.winOpacity[modelData.key] * 100)
              width: parent.width
              implicitHeight: Math.max(opacityLabel.implicitHeight, opacityField.implicitHeight)

              Text {
                id: opacityLabel
                anchors.left: parent.left
                anchors.right: opacityField.left
                anchors.rightMargin: Style.space(8)
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: opacityRow.modelData.label
                elide: Text.ElideRight
                color: root.bar.foreground
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.body
              }

              NumberField {
                id: opacityField
                anchors.right: percentSign.left
                anchors.rightMargin: Style.space(4)
                anchors.verticalCenter: parent.verticalCenter
                fieldWidth: Style.space(72)
                from: 10
                to: 100
                stepSize: 5
                value: opacityRow.percent
                foreground: root.bar.foreground
                fontFamily: root.bar.fontFamily
                field.wheelEnabled: false
                onModified: function(v) { applyTimer.restart() }
                Keys.onEscapePressed: function(event) { root.close(); event.accepted = true }
              }

              // Arrow keys step several times in a row: apply once they stop.
              Timer {
                id: applyTimer
                interval: 400
                onTriggered: {
                  var p = Math.max(10, Math.min(100, opacityField.field.value))
                  if (p !== opacityRow.percent) root.setOpacity(opacityRow.modelData.key, p)
                }
              }

              Text {
                id: percentSign
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: "%"
                color: root.bar.foreground
                opacity: 0.7
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.body
              }
            }
          }

          Text {
            width: parent.width
            visible: root.winOpacity.enabled
            textFormat: Text.PlainText
            text: !root.winOpacity.kitty ? strings.t("opacity.terminal.nokitty")
                : root.winOpacity.terminal > root.winOpacity.terminal_text ? strings.t("opacity.terminal.capped")
                : strings.t("opacity.terminal.help")
            wrapMode: Text.Wrap
            color: root.bar.foreground
            opacity: 0.55
            font.family: root.bar.fontFamily
            font.pixelSize: Style.font.caption
          }
        }

        PanelSeparator { foreground: root.bar.foreground }

        // ---------- Updates ----------
        Column {
          width: parent.width
          spacing: Style.space(6)

          Item {
            width: parent.width
            implicitHeight: updatesHeader.implicitHeight

            PanelSectionHeader {
              id: updatesHeader
              anchors.left: parent.left
              text: strings.t("section.updates")
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
            }

            Text {
              anchors.right: parent.right
              anchors.verticalCenter: updatesHeader.verticalCenter
              textFormat: Text.PlainText
              text: root.version !== "" ? "v" + root.version : ""
              color: root.bar.foreground
              opacity: 0.6
              font.family: root.bar.fontFamily
              font.pixelSize: Style.font.bodySmall
            }
          }

          Text {
            width: parent.width
            textFormat: Text.PlainText
            text: root.updateText()
            wrapMode: Text.Wrap
            color: root.updateState === "failed" ? Commons.Color.urgent : root.bar.foreground
            opacity: root.updateState === "failed" ? 1 : 0.7
            font.family: root.bar.fontFamily
            font.pixelSize: Style.font.caption
          }

          Row {
            width: parent.width
            spacing: Style.space(6)
            readonly property real cellWidth: (width - spacing) / 2

            Button {
              width: parent.cellWidth
              iconText: "󰑐"
              text: strings.t("update.check")
              fontSize: Style.font.bodySmall
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
              bordered: true
              enabled: root.updateState !== "checking" && root.updateState !== "installing"
              onClicked: root.checkUpdates()
            }

            Button {
              width: parent.cellWidth
              iconText: "󰚰"
              text: strings.t("update.install")
              fontSize: Style.font.bodySmall
              foreground: root.bar.foreground
              fontFamily: root.bar.fontFamily
              bordered: true
              active: root.updateState === "available"
              enabled: root.updateState === "available"
              onClicked: root.installUpdate()
            }
          }
        }

        }

        // ---------- Layout editor (New layout / Customize) ----------
        LayoutEditor {
          id: layoutEditor
          width: parent.width
          visible: root.showEditor
          host: root
          tr: strings
        }

        // ---------- Monitors (the hero's Monitors button) ----------
        MonitorsPage {
          width: parent.width
          visible: root.showMonitors
          active: root.showMonitors && root.opened
          host: root
          tr: strings
        }

        // ---------- Key binds (the hero's Key binds button) ----------
        Column {
          width: parent.width
          spacing: Style.space(8)
          visible: root.showKeys

          PanelSectionHeader {
            text: strings.t("section.keys")
            foreground: root.bar.foreground
            fontFamily: root.bar.fontFamily
          }

          Repeater {
            model: [
              ["Alt + ← → ↑ ↓", "key.move"],
              ["Alt + Shift + 1…9", "key.zone"],
              ["Alt + Shift + ← →", "key.monitor"],
              ["Alt + Ctrl + ← → ↑ ↓", "key.focus"],
              ["Alt + Tab / Shift", "key.cycle"],
              ["Alt + R", "key.restore"],
              ["Alt + L / Shift", "key.layout"],
              ["Alt + A", "key.arrange"],
              ["Alt + F", "key.fullscreen"],
              ["Alt + Q", "key.close"],
              ["Alt + M / Shift", "key.minimize"],
              ["Super + Alt + Z", "key.panel"]
            ]
            Item {
              required property var modelData
              width: parent.width
              implicitHeight: Math.max(keyCap.implicitHeight, descText.implicitHeight)

              Rectangle {
                id: keyCap
                implicitWidth: keyText.implicitWidth + Style.space(10)
                implicitHeight: keyText.implicitHeight + Style.space(4)
                width: implicitWidth
                height: implicitHeight
                radius: Style.space(4)
                color: Qt.rgba(root.bar.foreground.r, root.bar.foreground.g, root.bar.foreground.b, 0.08)
                border.width: Math.max(1, Style.normalBorderWidth)
                border.color: Qt.rgba(root.bar.foreground.r, root.bar.foreground.g, root.bar.foreground.b, 0.25)

                Text {
                  id: keyText
                  anchors.centerIn: parent
                  textFormat: Text.PlainText
                  text: modelData[0]
                  color: root.bar.foreground
                  font.family: root.bar.fontFamily
                  font.pixelSize: Style.font.caption
                  font.bold: true
                }
              }

              Text {
                id: descText
                anchors.left: parent.left
                anchors.leftMargin: Style.space(132)
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.topMargin: Style.space(2)
                textFormat: Text.PlainText
                text: strings.t(modelData[1])
                wrapMode: Text.Wrap
                color: root.bar.foreground
                opacity: 0.7
                font.family: root.bar.fontFamily
                font.pixelSize: Style.font.caption
              }
            }
          }

          Text {
            width: parent.width
            textFormat: Text.PlainText
            text: strings.t("keys.help")
            wrapMode: Text.Wrap
            color: root.bar.foreground
            opacity: 0.55
            font.family: root.bar.fontFamily
            font.pixelSize: Style.font.caption
          }
        }
      }
      }
    }
  }
}
