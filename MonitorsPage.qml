import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// The panel's Monitors page: every connected monitor on a small map, and for
// the one picked its on/off, resolution, refresh rate, scale, rotation and
// place. Edits stay a draft until Apply, which sends all of them to
// `w-manager monitors apply` in one go; the old settings come back after 15 s
// unless Keep is pressed (bin/wm_monitors.py).
Column {
  id: page
  required property var host       // the Panel (cli, bar, close())
  required property var tr
  property bool active: false

  readonly property color fg: host.bar.foreground
  readonly property string font: host.bar.fontFamily

  property var info: null           // `w-manager monitors --json`
  property var draft: []            // one entry per monitor, edited here
  property string selected: ""
  property string error: ""
  property bool busy: false
  property int secondsLeft: 0              // seconds until the old settings come back

  readonly property var features: info ? info.features : ({ scale: true, rotate: true, primary: false, enable: "all" })
  readonly property var monitors: info ? info.monitors : []
  readonly property var current: {
    for (var i = 0; i < draft.length; i++) if (draft[i].name === selected) return draft[i]
    return draft.length > 0 ? draft[0] : null
  }
  readonly property var live: {
    if (!current) return null
    for (var i = 0; i < monitors.length; i++) if (monitors[i].name === current.name) return monitors[i]
    return null
  }
  readonly property bool dirty: {
    for (var i = 0; i < draft.length; i++) if (changed(draft[i])) return true
    return false
  }

  width: parent ? parent.width : 0
  spacing: Style.space(8)

  onActiveChanged: if (active) { error = ""; load() }

  function load() { if (!listProc.running) listProc.running = true }

  function num(v, fallback) { var n = Number(v); return isFinite(n) ? n : fallback }

  // Only what the panel shows, in bounds, from the CLI's JSON.
  function fromInfo(data) {
    var out = []
    var list = Array.isArray(data.monitors) ? data.monitors.slice(0, 16) : []
    for (var i = 0; i < list.length; i++) {
      var m = list[i]
      if (!m || typeof m.name !== "string") continue
      var modes = (Array.isArray(m.modes) ? m.modes : []).slice(0, 80).filter(function(x) {
        return x && isFinite(x.width) && isFinite(x.height) && Array.isArray(x.rates)
      })
      var place = m.place && typeof m.place.of === "string" ? m.place : null
      // The rate as the mode list spells it, so the Hz list shows it picked.
      var refresh = num(m.refresh, 60)
      var own = modes.find(function(x) { return x.width === m.width && x.height === m.height })
      if (own && own.rates.length > 0)
        refresh = own.rates.reduce(function(a, b) { return Math.abs(b - refresh) < Math.abs(a - refresh) ? b : a })
      out.push({
        name: m.name.slice(0, 40), label: String(m.label || m.name).slice(0, 80),
        enabled: m.enabled === true, internal: m.internal === true, primary: m.primary === true,
        width: num(m.width, 0), height: num(m.height, 0), refresh: refresh,
        scale: num(m.scale, 1), transform: num(m.transform, 0) % 4,
        x: Math.round(num(m.x, 0)), y: Math.round(num(m.y, 0)),
        pos: place ? place.side + ":" + place.of : "xy", offset: place ? num(place.offset, 0) : 0,
        modes: modes
      })
    }
    return out
  }

  function sizeKey(m) { return m.width + "x" + m.height }

  function changed(d) {
    var o = null
    for (var i = 0; i < monitors.length; i++) if (monitors[i].name === d.name) o = monitors[i]
    if (!o) return false
    var place = o.place ? o.place.side + ":" + o.place.of : "xy"
    if (d.enabled !== o.enabled) return true
    if (!d.enabled) return false
    return d.width !== o.width || d.height !== o.height || Math.abs(d.refresh - o.refresh) > 0.05
      || Math.abs(d.scale - o.scale) > 0.001 || d.transform !== o.transform || d.pos !== place
      || (d.pos === "xy" && (d.x !== o.x || d.y !== o.y)) || d.primary !== (o.primary === true)
  }

  function edit(fn) {
    var copy = draft.map(function(d) { return Object.assign({}, d) })
    for (var i = 0; i < copy.length; i++) if (copy[i].name === current.name) fn(copy[i], copy)
    draft = copy
  }

  function rateLabel(r) { return (Math.round(r * 100) / 100) + " Hz" }

  readonly property var sizeOptions: {
    if (!current) return []
    var out = current.modes.map(function(m) { return { value: m.width + "x" + m.height, label: m.width + " × " + m.height } })
    if (!out.some(function(o) { return o.value === sizeKey(current) })) out.unshift({ value: sizeKey(current), label: current.width + " × " + current.height })
    return out
  }

  readonly property var rateOptions: {
    if (!current) return []
    var mode = current.modes.find(function(m) { return m.width === current.width && m.height === current.height })
    var rates = mode ? mode.rates : [current.refresh]
    return rates.map(function(r) { return { value: String(r), label: rateLabel(r) } })
  }

  readonly property var scaleOptions: {
    var list = [1, 1.25, 1.333333, 1.5, 1.6, 1.666667, 1.75, 2, 2.5, 3]
    var out = list.map(function(s) { return { value: String(s), label: Math.round(s * 100) + " %" } })
    if (current && !list.some(function(s) { return Math.abs(s - current.scale) < 0.002 }))
      out.unshift({ value: String(current.scale), label: Math.round(current.scale * 100) + " %" })
    return out
  }

  function scaleValue() {
    if (!current) return ""
    var opts = scaleOptions
    for (var i = 0; i < opts.length; i++) if (Math.abs(Number(opts[i].value) - current.scale) < 0.002) return opts[i].value
    return String(current.scale)
  }

  readonly property var posOptions: {
    var out = [{ value: "xy", label: tr.t("mon.pos.xy") }]
    if (!current) return out
    for (var i = 0; i < draft.length; i++) {
      var o = draft[i]
      if (o.name === current.name || !o.enabled) continue
      ;["right", "left", "above", "below"].forEach(function(side) {
        out.push({ value: side + ":" + o.name, label: tr.t("mon.pos." + side).arg(o.name) })
      })
    }
    return out
  }

  function apply() {
    var changes = draft.map(function(d) {
      var c = { name: d.name, enabled: d.enabled }
      if (!d.enabled) return c
      c.mode = d.width + "x" + d.height + "@" + d.refresh
      c.transform = d.transform
      if (features.scale) c.scale = d.scale
      if (features.primary && d.primary) c.primary = true
      if (d.pos === "xy") { c.x = d.x; c.y = d.y }
      else {
        var parts = d.pos.split(":")
        c.place = { side: parts[0], of: parts.slice(1).join(":"), offset: d.offset }
      }
      return c
    })
    error = ""
    busy = true
    applyProc.command = host.cli.concat(["monitors", "apply", JSON.stringify(changes)])
    applyProc.running = true
  }

  function answer(keepIt) {
    answerProc.command = host.cli.concat(["monitors", keepIt ? "keep" : "revert"])
    answerProc.running = true
    secondsLeft = 0
  }

  Process {
    id: listProc
    command: page.host.cli.concat(["monitors", "--json"])
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        try {
          var data = JSON.parse(String(text || "").slice(0, 400000))
          page.info = data
          page.draft = page.fromInfo(data)
          if (!page.draft.some(function(d) { return d.name === page.selected })) {
            var on = page.draft.filter(function(d) { return d.enabled })
            page.selected = on.length > 0 ? on[0].name : (page.draft.length > 0 ? page.draft[0].name : "")
          }
          page.secondsLeft = data.pending && isFinite(data.pending.left) ? Math.round(data.pending.left) : 0
        } catch (e) {}
      }
    }
    stderr: StdioCollector { id: listErr; waitForEnd: true }
    onExited: function(code) { if (code !== 0) page.error = String(listErr.text || "").replace(/^w-manager: /, "").trim().slice(0, 300) }
  }

  Process {
    id: applyProc
    stderr: StdioCollector { id: applyErr; waitForEnd: true }
    onExited: function(code) {
      page.busy = false
      if (code !== 0) page.error = String(applyErr.text || "").replace(/^w-manager: /, "").trim().slice(0, 300)
      // Hyprland takes a moment to settle on a new mode.
      reload.restart()
    }
  }

  Process { id: answerProc; onExited: reload.restart() }

  Timer { id: reload; interval: 700; onTriggered: page.load() }

  Timer {
    interval: 1000
    repeat: true
    running: page.secondsLeft > 0
    onTriggered: {
      page.secondsLeft = page.secondsLeft - 1
      if (page.secondsLeft <= 0) reload.restart()
    }
  }

  // Monitors change on their own too (plugged, unplugged).
  Timer { interval: 5000; repeat: true; running: page.active && !page.dirty && !page.busy; onTriggered: page.load() }

  PanelSectionHeader {
    text: page.tr.t("section.monitors")
    foreground: page.fg
    fontFamily: page.font
  }

  // ---------- Map ----------
  Item {
    id: map
    width: parent.width
    height: Style.space(120)
    visible: page.monitors.some(function(m) { return m.enabled })

    readonly property var boxes: {
      var out = []
      for (var i = 0; i < page.monitors.length; i++) {
        var m = page.monitors[i]
        if (!m.enabled) continue
        var s = m.scale || 1
        var w = Math.round(m.width / s), h = Math.round(m.height / s)
        if (m.transform % 2 === 1) { var t = w; w = h; h = t }
        out.push({ name: m.name, x: m.x, y: m.y, w: w, h: h })
      }
      return out
    }
    readonly property var bounds: {
      var minX = 1e9, minY = 1e9, maxX = -1e9, maxY = -1e9
      boxes.forEach(function(b) { minX = Math.min(minX, b.x); minY = Math.min(minY, b.y); maxX = Math.max(maxX, b.x + b.w); maxY = Math.max(maxY, b.y + b.h) })
      return { x: minX, y: minY, w: Math.max(1, maxX - minX), h: Math.max(1, maxY - minY) }
    }
    readonly property real k: Math.min((width - 8) / bounds.w, (height - 8) / bounds.h)

    Repeater {
      model: map.boxes
      Rectangle {
        required property var modelData
        readonly property bool picked: modelData.name === (page.current ? page.current.name : "")
        x: (map.width - map.bounds.w * map.k) / 2 + (modelData.x - map.bounds.x) * map.k
        y: (map.height - map.bounds.h * map.k) / 2 + (modelData.y - map.bounds.y) * map.k
        width: Math.max(4, modelData.w * map.k - 2)
        height: Math.max(4, modelData.h * map.k - 2)
        radius: Style.space(4)
        color: picked ? Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.22)
                      : Qt.rgba(page.fg.r, page.fg.g, page.fg.b, boxMouse.containsMouse ? 0.12 : 0.06)
        border.width: Math.max(1, Style.normalBorderWidth)
        border.color: picked ? Commons.Color.accent : Qt.rgba(page.fg.r, page.fg.g, page.fg.b, 0.4)

        Text {
          anchors.centerIn: parent
          width: parent.width - 4
          horizontalAlignment: Text.AlignHCenter
          textFormat: Text.PlainText
          text: modelData.name
          color: page.fg
          elide: Text.ElideRight
          font.family: page.font
          font.pixelSize: Style.font.caption
          font.bold: parent.picked
        }

        MouseArea {
          id: boxMouse
          anchors.fill: parent
          hoverEnabled: true
          cursorShape: Qt.PointingHandCursor
          onClicked: page.selected = modelData.name
        }
      }
    }
  }

  // Every monitor, the ones that are off too.
  ButtonGroup {
    width: parent.width
    visible: page.draft.length > 1
    options: page.draft.map(function(d) { return { value: d.name, label: d.enabled ? d.name : d.name + " ○" } })
    value: page.current ? page.current.name : ""
    foreground: page.fg
    fontFamily: page.font
    fontSize: Style.font.bodySmall
    onChanged: function(v) { page.selected = v }
  }

  Text {
    width: parent.width
    visible: page.current !== null
    textFormat: Text.PlainText
    text: page.current ? page.current.label : ""
    color: page.fg
    opacity: 0.6
    elide: Text.ElideRight
    font.family: page.font
    font.pixelSize: Style.font.caption
  }

  Text {
    width: parent.width
    visible: page.info !== null && page.draft.length === 0
    textFormat: Text.PlainText
    text: page.tr.t("mon.none")
    color: page.fg
    opacity: 0.6
    font.family: page.font
    font.pixelSize: Style.font.bodySmall
  }

  // ---------- The picked monitor ----------
  Column {
    width: parent.width
    spacing: Style.space(6)
    visible: page.current !== null

    Toggle {
      width: parent.width
      visible: page.current && (page.features.enable === "all" || (page.features.enable === "internal" && page.current.internal))
      label: page.tr.t("mon.enabled")
      description: page.features.enable === "internal" ? page.tr.t("mon.enabled.laptop") : ""
      foreground: page.fg
      fontFamily: page.font
      checked: page.current ? page.current.enabled : false
      onClicked: page.edit(function(d) { d.enabled = !d.enabled })
    }

    Grid {
      id: fields
      width: parent.width
      visible: page.current ? page.current.enabled : false
      columns: 2
      columnSpacing: Style.space(8)
      rowSpacing: Style.space(6)
      readonly property real cellWidth: (width - columnSpacing) / 2

      Dropdown {
        width: fields.cellWidth
        label: page.tr.t("mon.resolution")
        options: page.sizeOptions
        value: page.current ? page.sizeKey(page.current) : ""
        fontFamily: page.font
        onChanged: function(v) {
          var p = v.split("x")
          page.edit(function(d) {
            d.width = Number(p[0]); d.height = Number(p[1])
            var mode = d.modes.find(function(m) { return m.width === d.width && m.height === d.height })
            if (mode && mode.rates.length > 0)
              d.refresh = mode.rates.some(function(r) { return Math.abs(r - d.refresh) < 0.05 }) ? d.refresh : mode.rates[0]
          })
        }
      }

      Dropdown {
        width: fields.cellWidth
        label: page.tr.t("mon.refresh")
        options: page.rateOptions
        value: page.current ? String(page.current.refresh) : ""
        fontFamily: page.font
        onChanged: function(v) { page.edit(function(d) { d.refresh = Number(v) }) }
      }

      Dropdown {
        width: fields.cellWidth
        visible: page.features.scale === true
        label: page.tr.t("mon.scale")
        options: page.scaleOptions
        value: page.scaleValue()
        fontFamily: page.font
        onChanged: function(v) { page.edit(function(d) { d.scale = Number(v) }) }
      }

      Dropdown {
        width: fields.cellWidth
        label: page.tr.t("mon.rotate")
        options: [
          { value: "0", label: "0°" }, { value: "1", label: "90°" },
          { value: "2", label: "180°" }, { value: "3", label: "270°" }
        ]
        value: page.current ? String(page.current.transform) : "0"
        fontFamily: page.font
        onChanged: function(v) { page.edit(function(d) { d.transform = Number(v) }) }
      }
    }

    Dropdown {
      width: parent.width
      visible: page.current ? page.current.enabled : false
      label: page.tr.t("mon.position")
      options: page.posOptions
      value: page.current ? page.current.pos : "xy"
      fontFamily: page.font
      onChanged: function(v) { page.edit(function(d) { d.pos = v; d.offset = 0 }) }
    }

    Row {
      width: parent.width
      spacing: Style.space(8)
      visible: page.current ? page.current.enabled && page.current.pos === "xy" : false

      NumberField {
        width: (parent.width - parent.spacing) / 2
        label: "X"
        from: -20000
        to: 20000
        stepSize: 10
        value: page.current ? page.current.x : 0
        foreground: page.fg
        fontFamily: page.font
        onModified: function(v) { page.edit(function(d) { d.x = v }) }
      }

      NumberField {
        width: (parent.width - parent.spacing) / 2
        label: "Y"
        from: -20000
        to: 20000
        stepSize: 10
        value: page.current ? page.current.y : 0
        foreground: page.fg
        fontFamily: page.font
        onModified: function(v) { page.edit(function(d) { d.y = v }) }
      }
    }

    Toggle {
      width: parent.width
      visible: page.features.primary === true && page.current !== null && page.current.enabled
      label: page.tr.t("mon.primary")
      foreground: page.fg
      fontFamily: page.font
      checked: page.current ? page.current.primary : false
      onClicked: page.edit(function(d, all) {
        var on = !d.primary
        all.forEach(function(o) { o.primary = false })
        d.primary = on
      })
    }
  }

  Text {
    visible: page.error !== ""
    width: parent.width
    textFormat: Text.PlainText
    text: page.error
    wrapMode: Text.Wrap
    color: Commons.Color.urgent
    font.family: page.font
    font.pixelSize: Style.font.bodySmall
  }

  // ---------- Keep the new settings? ----------
  Rectangle {
    width: parent.width
    visible: page.secondsLeft > 0
    height: keepColumn.implicitHeight + Style.space(16)
    radius: Style.space(8)
    color: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.14)
    border.width: Math.max(1, Style.normalBorderWidth)
    border.color: Commons.Color.accent

    Column {
      id: keepColumn
      anchors.centerIn: parent
      width: parent.width - Style.space(16)
      spacing: Style.space(6)

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: page.tr.t("mon.keep.question").arg(page.secondsLeft)
        wrapMode: Text.Wrap
        color: page.fg
        font.family: page.font
        font.pixelSize: Style.font.bodySmall
        font.bold: true
      }

      Row {
        width: parent.width
        spacing: Style.space(6)

        Button {
          width: (parent.width - parent.spacing) / 2
          iconText: "󰄬"
          text: page.tr.t("mon.keep")
          fontSize: Style.font.bodySmall
          foreground: page.fg
          fontFamily: page.font
          bordered: true
          active: true
          onClicked: page.answer(true)
        }

        Button {
          width: (parent.width - parent.spacing) / 2
          iconText: "󰕌"
          text: page.tr.t("mon.revert")
          fontSize: Style.font.bodySmall
          foreground: page.fg
          fontFamily: page.font
          bordered: true
          onClicked: page.answer(false)
        }
      }
    }
  }

  Row {
    width: parent.width
    spacing: Style.space(6)
    visible: page.secondsLeft <= 0

    Button {
      width: (parent.width - parent.spacing) / 2
      iconText: "󰄬"
      text: page.busy ? page.tr.t("mon.applying") : page.tr.t("mon.apply")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      active: page.dirty
      enabled: page.dirty && !page.busy
      onClicked: page.apply()
    }

    Button {
      width: (parent.width - parent.spacing) / 2
      iconText: "󰑐"
      text: page.tr.t("mon.reset")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      enabled: page.dirty && !page.busy
      onClicked: page.draft = page.fromInfo(page.info || {})
    }
  }

  Text {
    width: parent.width
    textFormat: Text.PlainText
    text: !page.info ? "" : page.info.store === "omarchy" ? page.tr.t("mon.help.omarchy")
        : page.info.store === "conf" ? page.tr.t("mon.help.conf")
        : page.info.store === "registry" ? page.tr.t("mon.help.windows") : page.tr.t("mon.help.none")
    wrapMode: Text.Wrap
    color: page.fg
    opacity: 0.55
    font.family: page.font
    font.pixelSize: Style.font.caption
  }
}
