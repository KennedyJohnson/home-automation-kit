// Upcoming events from the Pi's calendars, as a panel widget: click the icon for the list (grouped by day, with
// time, location and notes). Data comes from pi-calendar.py (Pi /frame.json through the pi-tunnel SSH tunnel).
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as QQC
import org.kde.plasma.plasmoid
import org.kde.plasma.components as PlasmaComponents
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasma5support as Plasma5Support

PlasmoidItem {
    id: root

    readonly property string cmd: "/usr/bin/python3 \"$HOME/home-automation-kit/desktop-tweaks/pi-calendar.py\""
    property var events: []
    property string error: ""
    property bool loaded: false

    toolTipMainText: "Pi calendar"
    toolTipSubText: events.length ? events.length + " upcoming" : ""
    Plasmoid.icon: "view-calendar"

    function dayKey(ev) { return ev.start.substring(0, 10); }

    function dayLabel(key) {
        var d = new Date(key + "T12:00:00"), t = new Date();
        var diff = Math.round((new Date(key + "T00:00:00") - new Date(t.getFullYear(), t.getMonth(), t.getDate())) / 86400000);
        var name = d.toLocaleDateString(Qt.locale(), "dddd, MMMM d");
        return diff === 0 ? "Today · " + name : diff === 1 ? "Tomorrow · " + name : name;
    }

    function timeLabel(ev) {
        if (ev.all_day) return "All day";
        var f = function (s) { return new Date(s).toLocaleTimeString(Qt.locale(), "h:mm AP"); };
        return f(ev.start) + (ev.end ? " – " + f(ev.end) : "");
    }

    function rebuild(list) {
        var rows = [], last = "";
        for (var i = 0; i < list.length; i++) {
            var k = dayKey(list[i]);
            if (k !== last) { rows.push({ header: true, text: dayLabel(k) }); last = k; }
            rows.push({ header: false, ev: list[i] });
        }
        model.clear();
        for (var j = 0; j < rows.length; j++) model.append(rows[j]);
    }

    function refresh() { runner.connectSource(cmd); }

    Plasma5Support.DataSource {
        id: runner
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            try {
                var r = JSON.parse(data["stdout"]);
                if (r.ok) { root.events = r.events; root.error = ""; root.rebuild(r.events); }
                else root.error = "Can't reach the Pi (" + r.error + ")";
            } catch (e) { root.error = "Can't reach the Pi"; }
            root.loaded = true;
        }
    }

    ListModel { id: model }

    Timer { interval: 600000; running: true; repeat: true; triggeredOnStart: true; onTriggered: root.refresh() }
    onExpandedChanged: if (expanded) refresh()

    fullRepresentation: ColumnLayout {
        Layout.minimumWidth: Kirigami.Units.gridUnit * 22
        Layout.minimumHeight: Kirigami.Units.gridUnit * 24
        spacing: Kirigami.Units.smallSpacing

        PlasmaComponents.Label {
            visible: root.error !== "" || (root.loaded && model.count === 0)
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            text: root.error !== "" ? root.error : "No upcoming events"
            opacity: 0.7
        }

        QQC.ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            ListView {
                model: model
                spacing: Kirigami.Units.smallSpacing
                clip: true
                delegate: ColumnLayout {
                    width: ListView.view.width - Kirigami.Units.largeSpacing
                    spacing: 0
                    Kirigami.Heading {
                        visible: model.header
                        level: 4
                        Layout.topMargin: Kirigami.Units.largeSpacing
                        text: model.header ? model.text : ""
                        color: Kirigami.Theme.highlightColor
                    }
                    ColumnLayout {
                        visible: !model.header
                        spacing: 0
                        Layout.leftMargin: Kirigami.Units.smallSpacing
                        PlasmaComponents.Label {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            font.bold: true
                            text: model.header ? "" : model.ev.title
                        }
                        PlasmaComponents.Label {
                            text: model.header ? "" : root.timeLabel(model.ev)
                            opacity: 0.75
                        }
                        PlasmaComponents.Label {
                            visible: !model.header && model.ev.where !== ""
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            text: model.header ? "" : "📍 " + model.ev.where.replace(/\n/g, ", ")
                            opacity: 0.75
                        }
                        PlasmaComponents.Label {
                            visible: !model.header && model.ev.desc !== ""
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            text: model.header ? "" : model.ev.desc
                            opacity: 0.6
                        }
                    }
                }
            }
        }
    }
}
