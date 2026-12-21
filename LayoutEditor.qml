import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// The panel's layout editor: a layout drawn as its zones on a small screen.
// Pick a zone to split it in two (side by side or one above the other),
// remove it (a neighbour with the same edge takes its room) or change its
// number (the order Alt + Shift + N and auto arrange use); drag the line
// between zones to resize them. Save sends the zones to
// `w-manager layout save`, which writes them to layouts.json.
Column {
  id: page
  required property var host       // the Panel (cli, bar, run(), layouts)
  required property var tr

  readonly property color fg: host.bar.foreground
  readonly property string font: host.bar.fontFamily
  readonly property color accent: Commons.Color.accent
  // Smallest zone side, as a fraction of the screen.
  readonly property real minSide: 0.05
  readonly property real eps: 0.002

  property string editId: ""        // "" = a new layout
  property string name: ""
  property var zones: [[0, 0, 1, 1]]
  property int selected: 0
  property string template: ""

  width: parent ? parent.width : 0
  spacing: Style.space(8)

  // Open the editor on a layout (or on a copy of one, as a new layout).
  function open(layout, asNew) {
    page.editId = asNew || !layout ? "" : layout.id
    page.name = layout ? (asNew ? page.tr.t("editor.copy").arg(layout.name) : layout.name) : ""
    page.zones = layout ? copy(layout.zones) : [[0, 0, 0.5, 1], [0.5, 0, 0.5, 1]]
    page.selected = 0
    page.template = ""
    nameField.text = page.name
  }

  function copy(list) { return list.map(function(z) { return z.slice() }) }
  function near(a, b) { return Math.abs(a - b) < page.eps }
  function round(v) { return Math.round(v * 10000) / 10000 }
  function pct(v) { return Commons.I18n.formatNumber(Math.round(v * 100)) + "%" }

  // ---------- Zone edits ----------

  function split(vertical) {
    var z = page.zones[page.selected]
    if (!z) return
    var list = copy(page.zones)
    var a, b
    if (vertical) {
      if (z[2] / 2 < page.minSide) return
      var w = round(z[2] / 2)
      a = [z[0], z[1], w, z[3]]
      b = [round(z[0] + w), z[1], round(z[2] - w), z[3]]
    } else {
      if (z[3] / 2 < page.minSide) return
      var h = round(z[3] / 2)
      a = [z[0], z[1], z[2], h]
      b = [z[0], round(z[1] + h), z[2], round(z[3] - h)]
    }
    list.splice(page.selected, 1, a, b)
    page.zones = list
  }

  function canSplit(vertical) {
    var z = page.zones[page.selected]
    return !!z && (vertical ? z[2] : z[3]) / 2 >= page.minSide
  }

  // Remove the picked zone; a neighbour that shares its whole edge grows into
  // its room, otherwise the room stays empty.
  function removeZone() {
    if (page.zones.length <= 1) return
    var z = page.zones[page.selected]
    var list = copy(page.zones)
    var grown = -1
    for (var i = 0; i < list.length && grown < 0; i++) {
      if (i === page.selected) continue
      var n = list[i]
      if (near(n[1], z[1]) && near(n[3], z[3])) {
        if (near(n[0] + n[2], z[0])) { n[2] = round(n[2] + z[2]); grown = i }
        else if (near(z[0] + z[2], n[0])) { n[0] = z[0]; n[2] = round(n[2] + z[2]); grown = i }
      } else if (near(n[0], z[0]) && near(n[2], z[2])) {
        if (near(n[1] + n[3], z[1])) { n[3] = round(n[3] + z[3]); grown = i }
        else if (near(z[1] + z[3], n[1])) { n[1] = z[1]; n[3] = round(n[3] + z[3]); grown = i }
      }
    }
    list.splice(page.selected, 1)
    page.zones = list
    page.selected = grown < 0 ? Math.min(page.selected, list.length - 1) : (grown > page.selected ? grown - 1 : grown)
  }

  // Change the picked zone's number by one (swap with its neighbour in the list).
  function reorder(delta) {
    var j = page.selected + delta
    if (j < 0 || j >= page.zones.length) return
    var list = copy(page.zones)
    var t = list[j]; list[j] = list[page.selected]; list[page.selected] = t
    page.zones = list
    page.selected = j
  }

  // ---------- Dragging a line between zones ----------
  // The line is zone `index`'s right (vertical) or bottom edge. Every zone
  // that ends or starts on that line, and touches the part of it already
  // found, moves with it, so the whole straight line between zones follows.
  property var drag: null

  function startDrag(index, vertical) {
    var z = page.zones[index]
    var p = vertical ? 0 : 1            // position axis
    var s = vertical ? 1 : 0            // span axis
    var v = z[p] + z[p + 2]
    var lo = z[s], hi = z[s] + z[s + 2]
    var before = [], after = []
    var grew = true
    while (grew) {
      grew = false
      for (var i = 0; i < page.zones.length; i++) {
        if (before.indexOf(i) >= 0 || after.indexOf(i) >= 0) continue
        var n = page.zones[i]
        var nlo = n[s], nhi = n[s] + n[s + 2]
        if (nhi <= lo + page.eps || nlo >= hi - page.eps) continue
        if (near(n[p] + n[p + 2], v)) before.push(i)
        else if (near(n[p], v)) after.push(i)
        else continue
        lo = Math.min(lo, nlo); hi = Math.max(hi, nhi)
        grew = true
      }
    }
    var min = 0, max = 1
    before.forEach(function(i) { min = Math.max(min, page.zones[i][p] + page.minSide) })
    after.forEach(function(i) { max = Math.min(max, page.zones[i][p] + page.zones[i][p + 2] - page.minSide) })
    page.drag = { p: p, before: before, after: after, min: min, max: max, start: copy(page.zones) }
  }

  function moveDrag(v) {
    var d = page.drag
    if (!d) return
    // Whole percents, and thirds when close to one.
    var snapped = Math.round(v * 100) / 100
    ;[1 / 3, 2 / 3].forEach(function(t) { if (Math.abs(v - t) < 0.012) snapped = t })
    snapped = round(Math.max(d.min, Math.min(d.max, snapped)))
    var list = copy(d.start)
    var p = d.p
    d.before.forEach(function(i) { list[i][p + 2] = round(snapped - list[i][p]) })
    d.after.forEach(function(i) {
      var end = list[i][p] + list[i][p + 2]
      list[i][p] = snapped
      list[i][p + 2] = round(end - snapped)
    })
    page.zones = list
  }

  // ---------- Templates ----------

  readonly property var templates: [
    { value: "cols2", label: page.tr.t("editor.tpl.cols2"), zones: [[0, 0, 0.5, 1], [0.5, 0, 0.5, 1]] },
    { value: "cols3", label: page.tr.t("editor.tpl.cols3"), zones: [[0, 0, 0.3333, 1], [0.3333, 0, 0.3334, 1], [0.6667, 0, 0.3333, 1]] },
    { value: "rows2", label: page.tr.t("editor.tpl.rows2"), zones: [[0, 0, 1, 0.5], [0, 0.5, 1, 0.5]] },
    { value: "grid", label: page.tr.t("editor.tpl.grid"), zones: [[0, 0, 0.5, 0.5], [0.5, 0, 0.5, 0.5], [0, 0.5, 0.5, 0.5], [0.5, 0.5, 0.5, 0.5]] },
    { value: "main", label: page.tr.t("editor.tpl.main"), zones: [[0, 0, 0.6, 1], [0.6, 0, 0.4, 0.5], [0.6, 0.5, 0.4, 0.5]] },
    { value: "one", label: page.tr.t("editor.tpl.one"), zones: [[0, 0, 1, 1]] }
  ]

  readonly property var templateOptions: {
    var out = [{ value: "", label: page.tr.t("editor.start") }]
    out = out.concat(templates.map(function(t) { return { value: t.value, label: t.label } }))
    var list = page.host.layouts
    for (var i = 0; i < list.length; i++) out.push({ value: "layout:" + list[i].id, label: list[i].name })
    return out
  }

  function applyTemplate(value) {
    page.template = value
    if (value === "") return
    var zones = null
    for (var i = 0; i < templates.length; i++) if (templates[i].value === value) zones = templates[i].zones
    if (!zones && value.indexOf("layout:") === 0) {
      var id = value.slice(7)
      var list = page.host.layouts
      for (var j = 0; j < list.length; j++) if (list[j].id === id) zones = list[j].zones
    }
    if (!zones) return
    page.zones = copy(zones)
    page.selected = 0
  }

  function save() {
    var name = nameField.text.trim()
    if (name === "") { nameField.forceActiveFocus(); return }
    var args = ["layout", "save", name, JSON.stringify(page.zones)]
    if (page.editId !== "") args = args.concat(["--id", page.editId])
    page.host.run(args)
    page.host.showEditor = false
  }

  function removeLayout() {
    if (page.editId === "") return
    page.host.run(["layout", "remove", page.editId])
    page.host.showEditor = false
  }

  // ---------- UI ----------

  PanelSectionHeader {
    text: page.editId === "" ? page.tr.t("editor.title.new") : page.tr.t("editor.title.edit")
    foreground: page.fg
    fontFamily: page.font
  }

  Row {
    width: parent.width
    spacing: Style.space(6)

    TextField {
      id: nameField
      width: (parent.width - parent.spacing) * 0.5
      placeholderText: page.tr.t("add.name")
      maximumLength: 60
      foreground: page.fg
      font.family: page.font
      font.pixelSize: Style.font.body
      onAccepted: page.save()
      Keys.onEscapePressed: function(event) { page.host.showEditor = false; event.accepted = true }
    }

    Dropdown {
      width: (parent.width - parent.spacing) * 0.5
      showLabel: false
      label: page.tr.t("editor.start")
      options: page.templateOptions
      value: page.template
      fontFamily: page.font
      onChanged: function(v) { page.applyTemplate(v) }
    }
  }

  // The screen, with the zones on it.
  Rectangle {
    id: screen
    width: parent.width
    height: Math.round(width * 9 / 16)
    radius: Style.space(6)
    color: Qt.rgba(page.fg.r, page.fg.g, page.fg.b, 0.04)
    border.width: Math.max(1, Style.normalBorderWidth)
    border.color: Qt.rgba(page.fg.r, page.fg.g, page.fg.b, 0.25)

    Item {
      id: canvas
      anchors.fill: parent
      anchors.margins: Style.space(4)
      readonly property real gap: Style.space(4)

      Repeater {
        model: page.zones.length
        Rectangle {
          id: zone
          required property int index
          readonly property var box: page.zones[index] || [0, 0, 0, 0]
          readonly property bool picked: index === page.selected
          x: box[0] * canvas.width + canvas.gap / 2
          y: box[1] * canvas.height + canvas.gap / 2
          width: Math.max(1, box[2] * canvas.width - canvas.gap)
          height: Math.max(1, box[3] * canvas.height - canvas.gap)
          radius: Style.space(4)
          color: picked ? Qt.rgba(page.accent.r, page.accent.g, page.accent.b, 0.22)
                        : Qt.rgba(page.fg.r, page.fg.g, page.fg.b, zoneMouse.containsMouse ? 0.10 : 0.05)
          border.width: picked ? 2 : Math.max(1, Style.normalBorderWidth)
          border.color: picked ? page.accent : Qt.rgba(page.fg.r, page.fg.g, page.fg.b, 0.45)

          Column {
            anchors.centerIn: parent
            spacing: Style.space(1)
            Text {
              anchors.horizontalCenter: parent.horizontalCenter
              textFormat: Text.PlainText
              text: Commons.I18n.formatNumber(zone.index + 1)
              color: zone.picked ? page.accent : page.fg
              font.family: page.font
              font.pixelSize: Style.font.subtitle
              font.bold: true
            }
            Text {
              anchors.horizontalCenter: parent.horizontalCenter
              visible: zone.width > Style.space(52) && zone.height > Style.space(34)
              textFormat: Text.PlainText
              text: page.pct(zone.box[2]) + " × " + page.pct(zone.box[3])
              color: page.fg
              opacity: 0.6
              font.family: page.font
              font.pixelSize: Style.font.caption
            }
          }

          MouseArea {
            id: zoneMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: page.selected = zone.index
          }
        }
      }

      // A grip on every inner right and bottom edge, drawn above the zones.
      Repeater {
        model: page.zones.length * 2
        Item {
          id: grip
          required property int index
          readonly property int zoneIndex: Math.floor(index / 2)
          readonly property bool vertical: index % 2 === 0
          readonly property var box: page.zones[zoneIndex] || [0, 0, 0, 0]
          readonly property real edge: vertical ? box[0] + box[2] : box[1] + box[3]
          readonly property real thick: Style.space(10)
          visible: edge < 1 - page.eps
          x: vertical ? edge * canvas.width - thick / 2 : box[0] * canvas.width + canvas.gap
          y: vertical ? box[1] * canvas.height + canvas.gap : edge * canvas.height - thick / 2
          width: vertical ? thick : Math.max(1, box[2] * canvas.width - canvas.gap * 2)
          height: vertical ? Math.max(1, box[3] * canvas.height - canvas.gap * 2) : thick

          Rectangle {
            anchors.centerIn: parent
            width: grip.vertical ? Style.space(4) : Math.min(parent.width, Style.space(28))
            height: grip.vertical ? Math.min(parent.height, Style.space(28)) : Style.space(4)
            radius: Style.space(2)
            color: gripMouse.pressed || gripMouse.containsMouse ? page.accent : page.fg
            opacity: gripMouse.pressed || gripMouse.containsMouse ? 1 : 0.35
          }

          MouseArea {
            id: gripMouse
            anchors.fill: parent
            hoverEnabled: true
            preventStealing: true
            cursorShape: grip.vertical ? Qt.SplitHCursor : Qt.SplitVCursor
            onPressed: page.startDrag(grip.zoneIndex, grip.vertical)
            onPositionChanged: function(mouse) {
              if (!pressed) return
              var p = mapToItem(canvas, mouse.x, mouse.y)
              page.moveDrag(grip.vertical ? p.x / canvas.width : p.y / canvas.height)
            }
            onReleased: page.drag = null
            onCanceled: page.drag = null
          }
        }
      }
    }
  }

  Text {
    width: parent.width
    textFormat: Text.PlainText
    text: {
      var z = page.zones[page.selected]
      if (!z) return ""
      return page.tr.t("editor.zone").arg(Commons.I18n.formatNumber(page.selected + 1)).arg(page.pct(z[2])).arg(page.pct(z[3]))
    }
    color: page.fg
    font.family: page.font
    font.pixelSize: Style.font.bodySmall
    font.bold: true
  }

  Grid {
    id: tools
    width: parent.width
    columns: 3
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing * (columns - 1)) / columns

    Button {
      width: tools.cellWidth
      iconText: "󰤼"
      text: page.tr.t("editor.split.v")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      enabled: page.canSplit(true) && page.zones.length < 32
      onClicked: page.split(true)
    }

    Button {
      width: tools.cellWidth
      iconText: "󰤻"
      text: page.tr.t("editor.split.h")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      enabled: page.canSplit(false) && page.zones.length < 32
      onClicked: page.split(false)
    }

    Button {
      width: tools.cellWidth
      iconText: "󰆴"
      text: page.tr.t("editor.zone.remove")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      enabled: page.zones.length > 1
      onClicked: page.removeZone()
    }

    Button {
      width: tools.cellWidth
      iconText: "󰁍"
      text: page.tr.t("editor.order.prev")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      enabled: page.selected > 0
      onClicked: page.reorder(-1)
    }

    Button {
      width: tools.cellWidth
      iconText: "󰁔"
      text: page.tr.t("editor.order.next")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      enabled: page.selected < page.zones.length - 1
      onClicked: page.reorder(1)
    }

    Button {
      width: tools.cellWidth
      iconText: "󰗨"
      text: page.tr.t("editor.delete")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      enabled: page.editId !== "" && page.host.layouts.length > 1
      onClicked: page.removeLayout()
    }
  }

  Text {
    width: parent.width
    textFormat: Text.PlainText
    text: page.tr.t("editor.help")
    wrapMode: Text.Wrap
    color: page.fg
    opacity: 0.55
    font.family: page.font
    font.pixelSize: Style.font.caption
  }

  Row {
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing) / 2

    Button {
      width: parent.cellWidth
      text: page.tr.t("editor.cancel")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      onClicked: page.host.showEditor = false
    }

    Button {
      width: parent.cellWidth
      iconText: "󰆓"
      text: page.tr.t("editor.save")
      fontSize: Style.font.bodySmall
      foreground: page.fg
      fontFamily: page.font
      bordered: true
      active: true
      onClicked: page.save()
    }
  }
}
