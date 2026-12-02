// iPhone now playing, as a panel widget: hover the icon and a small controller opens (song, play/pause,
// previous/next, skip 15 s, volume). Data and commands go through phoneinfo on the Pi (127.0.0.1:5136, forwarded
// by pi-tunnel.service). The iPhone's Bluetooth media service (AMS) has no "jump to time" and only steps volume
// up/down, so the volume slider is sent as steps and the progress bar is read-only.
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasma5support as Plasma5Support

PlasmoidItem {
    id: root

    readonly property string api: "http://127.0.0.1:5136"
    readonly property string openCmd: "/usr/bin/python3 \"$HOME/home-automation-kit/desktop-app/linux/phone-tray-linux.py\" --open"
    readonly property int volSteps: 16  // iOS volume has 16 steps
    property var st: null
    property real fetchedAt: 0
    property real now: Date.now() / 1000
    property bool compactHover: false
    property bool fullHover: false
    property bool dragging: false
    property real holdUntil: 0      // ignore polls until then: they can still carry the state from before a click
    property real sentVolume: -1    // volume we have asked the phone for while steps are on their way
    property int pendingSteps: 0
    property bool volBusy: false

    readonly property var player: st && st.player ? st.player : ({})
    readonly property var track: st && st.track ? st.track : ({})
    readonly property bool connected: !!(st && st.connected)
    readonly property bool hasTrack: connected && !!track.title
    readonly property bool playing: player.state === "playing"
    readonly property real duration: track.duration || 0
    readonly property real elapsed: {
        var e = player.elapsed || 0;
        if (playing) e += (now - fetchedAt) * (player.rate || 1);
        return duration > 0 ? Math.min(e, duration) : e;
    }
    readonly property real volume: player.volume !== undefined && player.volume !== "" ? parseFloat(player.volume) : -1

    toolTipMainText: ""   // the hover popup replaces the tooltip
    toolTipSubText: ""
    Plasmoid.icon: playing ? "media-playback-start" : "smartphone"

    function fmt(s) {
        s = Math.max(0, Math.floor(s));
        var m = Math.floor(s / 60), r = s % 60;
        return m + ":" + (r < 10 ? "0" : "") + r;
    }

    function refresh() {
        var x = new XMLHttpRequest();
        x.open("GET", api + "/status");
        x.onreadystatechange = function () {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            if (Date.now() < holdUntil) return;
            if (x.status === 200) {
                try { st = JSON.parse(x.responseText); fetchedAt = Date.now() / 1000; now = fetchedAt; sentVolume = -1; } catch (e) { st = null; }
            } else {
                st = null;
            }
        };
        x.send();
    }

    function send(cmd) {
        var x = new XMLHttpRequest();
        x.open("POST", api + "/media/" + cmd);
        x.setRequestHeader("X-Phonelink", "1");  // phoneinfo refuses commands without it
        x.onreadystatechange = function () { if (x.readyState === XMLHttpRequest.DONE) refreshSoon.restart(); };
        x.send();
    }

    // Show a click's result at once; the phone confirms it a moment later.
    function local(changes) {
        if (!st) return;
        var copy = JSON.parse(JSON.stringify(st));
        if (!copy.player) copy.player = {};
        var e = player.elapsed || 0;
        if (playing) e += (Date.now() / 1000 - fetchedAt) * (player.rate || 1);
        copy.player.elapsed = e;
        for (var k in changes) copy.player[k] = changes[k];
        fetchedAt = now = Date.now() / 1000;
        holdUntil = Date.now() + 1500;
        st = copy;
    }
    function act(cmd) {
        if (cmd === "toggle") local({state: playing ? "paused" : "playing"});
        else if (cmd === "next" || cmd === "previous") local({elapsed: 0});
        else if (cmd === "skipfwd") local({elapsed: Math.min(duration, elapsed + 15)});
        else if (cmd === "skipback") local({elapsed: Math.max(0, elapsed - 15)});
        send(cmd);
    }

    // Volume: AMS only steps up/down (16 steps). Steps go out while the slider moves, batched into one request,
    // with at most one request in flight.
    function volumeTo(target) {
        if (volume < 0) return;
        var base = sentVolume >= 0 ? sentVolume : volume;
        var n = Math.round((Math.max(0, Math.min(1, target)) - base) * volSteps);
        if (!n) return;
        sentVolume = base + n / volSteps;
        local({volume: String(sentVolume)});
        pendingSteps += n;
        if (!volBusy) flushVolume();
    }
    function flushVolume() {
        var n = Math.max(-16, Math.min(16, pendingSteps));
        if (!n) { volBusy = false; return; }
        pendingSteps -= n;
        volBusy = true;
        holdUntil = Date.now() + 1500;
        var x = new XMLHttpRequest();
        x.open("POST", api + "/media/volume/" + n);
        x.setRequestHeader("X-Phonelink", "1");
        x.onreadystatechange = function () {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            holdUntil = Date.now() + 600;  // let the phone's own volume report arrive
            flushVolume();
        };
        x.send();
    }

    Timer { id: refreshSoon; interval: 250; onTriggered: root.refresh() }
    Timer {  // poll often while open, rarely otherwise (keeps the icon's play state roughly current)
        interval: root.expanded ? 1000 : 10000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: root.refresh()
    }
    Timer {  // move the progress bar between polls
        interval: 500
        running: root.expanded && root.playing
        repeat: true
        onTriggered: root.now = Date.now() / 1000
    }

    // Hover: open after a short pause, close a moment after the pointer leaves both the icon and the popup.
    Timer { id: openTimer; interval: 250; onTriggered: if (root.compactHover) root.expanded = true }
    Timer { id: closeTimer; interval: 700; onTriggered: if (!root.compactHover && !root.fullHover && !root.dragging) root.expanded = false }
    readonly property bool hovering: compactHover || fullHover
    onHoveringChanged: {
        if (hovering) { closeTimer.stop(); openTimer.restart(); }
        else { openTimer.stop(); closeTimer.restart(); }
    }

    // Battery: exact % when the LE link has it, else the last reading; null = unknown (grey "?").
    readonly property var battery: !connected ? null
        : st.battery !== null && st.battery !== undefined ? st.battery
        : st.battery_last ? st.battery_last.value : null

    Plasma5Support.DataSource {  // click: open the Home Automation app window (same as the tray icon)
        id: runner
        engine: "executable"
        onNewData: (source) => disconnectSource(source)
    }

    // Same look as the Phone tray's icon: battery outline, fill colored by level (green/amber/red).
    compactRepresentation: MouseArea {
        id: compact
        hoverEnabled: true
        onEntered: root.compactHover = true
        onExited: root.compactHover = false
        onClicked: runner.connectSource(root.openCmd)
        Layout.minimumWidth: Kirigami.Units.iconSizes.small
        Layout.preferredWidth: height * 0.75

        Item {
            id: icon
            readonly property real s: Math.min(compact.width / 0.75, compact.height) * 0.8
            width: s * 0.6
            height: s
            anchors.centerIn: parent
            readonly property color light: "#ebebf2"
            readonly property color fillColor: root.battery === null ? "#6e6e7d"
                : root.battery <= 20 ? "#eb5757" : root.battery <= 40 ? "#f0b43c" : "#50c878"
            Rectangle {  // nub
                width: parent.width * 0.45; height: parent.height * 0.1
                anchors.horizontalCenter: parent.horizontalCenter
                color: icon.light
            }
            Rectangle {  // body
                id: body
                y: parent.height * 0.1
                width: parent.width; height: parent.height * 0.9
                color: "transparent"
                border.color: icon.light
                border.width: Math.max(1.5, icon.s * 0.075)
                radius: 1
                Rectangle {
                    visible: root.battery !== null
                    readonly property real inner: body.height - body.border.width * 2 - 2
                    x: body.border.width + 1
                    width: body.width - x * 2
                    height: Math.max(1, inner * Math.min(100, Math.max(0, root.battery || 0)) / 100)
                    y: body.height - body.border.width - 1 - height
                    color: icon.fillColor
                }
                PlasmaComponents.Label {
                    visible: root.battery === null
                    anchors.centerIn: parent
                    text: "?"
                    font.bold: true
                    color: icon.fillColor
                }
            }
        }
    }

    fullRepresentation: Item {
        Layout.preferredWidth: Kirigami.Units.gridUnit * 18
        Layout.preferredHeight: col.implicitHeight + Kirigami.Units.largeSpacing * 2
        Layout.minimumWidth: Kirigami.Units.gridUnit * 14

        HoverHandler { onHoveredChanged: root.fullHover = hovered }

        ColumnLayout {
            id: col
            anchors.fill: parent
            anchors.margins: Kirigami.Units.largeSpacing
            spacing: Kirigami.Units.smallSpacing

            PlasmaComponents.Label {
                visible: root.connected
                text: "iPhone" + (root.battery !== null ? " " + Math.round(root.battery) + "%" : "")
                font: Kirigami.Theme.smallFont
                opacity: 0.6
            }
            PlasmaComponents.Label {
                visible: !root.hasTrack
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
                opacity: 0.7
                text: !root.st ? "Pi not reachable (is pi-tunnel running?)"
                    : !root.connected ? "iPhone not connected to the Pi"
                    : "Nothing playing"
            }

            PlasmaComponents.Label {
                visible: root.hasTrack
                Layout.fillWidth: true
                text: (root.track.title || "").trim()
                font.bold: true
                elide: Text.ElideRight
            }
            PlasmaComponents.Label {
                visible: root.hasTrack
                Layout.fillWidth: true
                text: [root.track.artist, root.track.album].filter(function (s) { return s; }).join(" — ")
                elide: Text.ElideRight
                opacity: 0.8
            }
            PlasmaComponents.Label {
                visible: root.hasTrack && !!root.player.name
                text: root.player.name || ""
                font: Kirigami.Theme.smallFont
                opacity: 0.6
            }

            // Progress (read-only: the iPhone's media service has no "jump to time")
            ColumnLayout {
                visible: root.hasTrack && root.duration > 0
                Layout.fillWidth: true
                spacing: 0
                PlasmaComponents.ProgressBar {
                    Layout.fillWidth: true
                    from: 0
                    to: Math.max(1, root.duration)
                    value: root.elapsed
                }
                RowLayout {
                    Layout.fillWidth: true
                    PlasmaComponents.Label { text: root.fmt(root.elapsed); font: Kirigami.Theme.smallFont; opacity: 0.7 }
                    Item { Layout.fillWidth: true }
                    PlasmaComponents.Label { text: "-" + root.fmt(root.duration - root.elapsed); font: Kirigami.Theme.smallFont; opacity: 0.7 }
                }
            }

            RowLayout {
                visible: root.hasTrack
                Layout.alignment: Qt.AlignHCenter
                PlasmaComponents.ToolButton {
                    icon.name: "media-seek-backward"
                    onClicked: root.act("skipback")
                    PlasmaComponents.ToolTip { text: "Back 15 s (if the app supports it)" }
                }
                PlasmaComponents.ToolButton { icon.name: "media-skip-backward"; onClicked: root.act("previous") }
                PlasmaComponents.ToolButton {
                    icon.name: root.playing ? "media-playback-pause" : "media-playback-start"
                    icon.width: Kirigami.Units.iconSizes.medium
                    icon.height: Kirigami.Units.iconSizes.medium
                    onClicked: root.act("toggle")
                }
                PlasmaComponents.ToolButton { icon.name: "media-skip-forward"; onClicked: root.act("next") }
                PlasmaComponents.ToolButton {
                    icon.name: "media-seek-forward"
                    onClicked: root.act("skipfwd")
                    PlasmaComponents.ToolTip { text: "Forward 15 s (if the app supports it)" }
                }
            }

            RowLayout {
                visible: root.connected
                Layout.fillWidth: true
                PlasmaComponents.ToolButton { icon.name: "audio-volume-low"; onClicked: root.volumeTo(root.volume - 1 / root.volSteps) }
                PlasmaComponents.Slider {
                    id: vol
                    Layout.fillWidth: true
                    visible: root.volume >= 0
                    from: 0
                    to: 1
                    stepSize: 1 / root.volSteps
                    value: root.volume
                    onPressedChanged: root.dragging = pressed
                    onMoved: root.volumeTo(value)
                    Binding on value { when: !vol.pressed; value: root.volume }
                }
                Item { Layout.fillWidth: true; visible: root.volume < 0 }
                PlasmaComponents.ToolButton { icon.name: "audio-volume-high"; onClicked: root.volumeTo(root.volume + 1 / root.volSteps) }
            }
        }
    }
}
