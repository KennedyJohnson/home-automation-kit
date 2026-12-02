// Moves Plasma's on-screen popups (volume, brightness, etc.) to the bottom middle of their screen.
var BOTTOM_GAP = 50; // px between popup and bottom edge of the screen

function place(w) {
    if (!w.onScreenDisplay || w.resourceClass !== "org.kde.plasmashell") return;
    var area = workspace.clientArea(KWin.FullScreenArea, w);
    var g = w.frameGeometry;
    var x = Math.round(area.x + (area.width - g.width) / 2);
    var y = Math.round(area.y + area.height - g.height - BOTTOM_GAP);
    if (g.x === x && g.y === y) return;
    w.frameGeometry = { x: x, y: y, width: g.width, height: g.height };
}

workspace.windowAdded.connect(function (w) {
    place(w);
    w.frameGeometryChanged.connect(function () { place(w); });
});
