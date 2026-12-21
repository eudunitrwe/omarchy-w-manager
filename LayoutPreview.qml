import QtQuick

// A layout drawn as its zones: one outlined box per zone, at its fractions of
// the screen. Used for the bar icon and for the cards in the panel.
Item {
  id: root

  property var zones: []
  property color color: "white"
  property color fill: "transparent"
  property real stroke: 1.5
  property real inset: Math.max(1, Math.round(Math.min(width, height) * 0.04))
  property real radius: Math.max(1, Math.round(Math.min(width, height) * 0.06))

  Repeater {
    model: root.zones || []
    Rectangle {
      required property var modelData
      x: modelData[0] * root.width + root.inset / 2
      y: modelData[1] * root.height + root.inset / 2
      width: Math.max(1, modelData[2] * root.width - root.inset)
      height: Math.max(1, modelData[3] * root.height - root.inset)
      radius: root.radius
      color: root.fill
      border.width: root.stroke
      border.color: root.color
    }
  }
}
