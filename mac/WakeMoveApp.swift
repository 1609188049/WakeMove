import AppKit
import SwiftUI

@main
struct WakeMoveApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var controller = Controller()

    var body: some Scene {
        WindowGroup("WakeMove") {
            Dashboard(model: controller)
                .frame(minWidth: 900, minHeight: 620)
                .preferredColorScheme(.dark)
                .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in
                    controller.shutDown()
                }
        }
        .defaultSize(width: 1060, height: 680)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

private let ink = Color(red: 0.055, green: 0.08, blue: 0.105)
private let panel = Color(red: 0.10, green: 0.135, blue: 0.17)
private let line = Color.white.opacity(0.095)
private let mint = Color(red: 0.65, green: 0.93, blue: 0.79)
private let amber = Color(red: 1, green: 0.71, blue: 0.45)

private struct Dashboard: View {
    @ObservedObject var model: Controller

    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            HStack {
                Label("WakeMove", systemImage: "sun.horizon.fill")
                    .font(.system(size: 29, weight: .semibold))
                    .foregroundStyle(mint)
                Spacer()
                hardware
            }

            HStack(alignment: .top, spacing: 22) {
                VStack(alignment: .leading, spacing: 13) {
                    HStack {
                        Text("MacBook camera").font(.headline)
                        Spacer()
                        if model.preview != nil {
                            Button("Turn off") { model.stopCamera() }.disabled(model.run != nil)
                        }
                    }
                    CameraPreview(image: model.preview, pose: model.pose, zone: $model.zone,
                                  canEdit: model.run == nil)
                        .overlay {
                            if model.preview == nil {
                                VStack(spacing: 12) {
                                    Image(systemName: "video").font(.system(size: 27, weight: .light))
                                    Text(model.cameraMessage).foregroundStyle(.secondary)
                                        .multilineTextAlignment(.center)
                                    Button("Enable camera") { model.startCamera() }
                                        .disabled(model.cameraStarting)
                                }
                                .padding()
                            }
                        }
                    Text(model.run == nil
                         ? "Drag a box around the bed or demo chair. Keep your head and feet in frame."
                         : "Step outside the highlighted area. Keep your hands and feet in frame.")
                        .foregroundStyle(.secondary)
                        .font(.callout)
                }
                .frame(maxWidth: .infinity)

                VStack(alignment: .leading, spacing: 15) {
                    alarmPanel
                    historyPanel
                }
                .frame(width: 310)
            }

            Spacer(minLength: 0)
            if let notice = model.notice {
                Label(notice, systemImage: "exclamationmark.circle")
                    .foregroundStyle(amber)
                    .font(.callout)
            }
        }
        .padding(26)
        .background(ink)
        .task {
            if CommandLine.arguments.contains("--camera-check") { model.startCamera() }
        }
    }

    private var hardware: some View {
        HStack(spacing: 16) {
            indicator(model.board == nil ? "Looking for ESP32" : "ESP32 connected",
                      ready: model.board != nil, systemImage: "cable.connector")
            if let board = model.board {
                indicator(board.screen.map { "OLED \($0)" } ?? "OLED undetected",
                          ready: board.screen != nil, systemImage: "display")
            }
        }
        .padding(.horizontal, 13)
        .padding(.vertical, 9)
        .background(panel, in: RoundedRectangle(cornerRadius: 8))
        .accessibilityElement(children: .contain)
    }

    private func indicator(_ title: String, ready: Bool, systemImage: String) -> some View {
        Label(title, systemImage: systemImage)
            .font(.callout.weight(.medium))
            .foregroundStyle(ready ? mint : amber)
    }

    private var alarmPanel: some View {
        VStack(alignment: .leading, spacing: 13) {
            Text("ALARM").font(.caption.weight(.semibold)).tracking(1.6).foregroundStyle(.secondary)
            Text(heading).font(.system(size: 24, weight: .semibold)).contentTransition(.numericText())
            Text(instruction)
                .font(.callout)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if model.flow.phase == .move || model.flow.reps > 0 {
                HStack(spacing: 7) {
                    ForEach(1...WakeFlow.target, id: \.self) { rep in
                        Capsule().fill(rep <= model.flow.reps ? mint : line).frame(height: 6)
                    }
                    Text("\(model.flow.reps)/\(WakeFlow.target)").font(.caption.monospacedDigit())
                }
                .accessibilityLabel("\(model.flow.reps) of \(WakeFlow.target) jumping jacks")
            }
            Divider()
            if model.run != nil {
                Button {
                    model.stopAlarm()
                } label: {
                    Text("Stop manually").frame(maxWidth: .infinity)
                }
                .keyboardShortcut(.escape, modifiers: [])
            } else {
                Toggle("Set a wake time", isOn: $model.useClock)
                    .toggleStyle(.switch)
                if model.useClock {
                    DatePicker("Wake time", selection: $model.scheduledDate, in: Date.now...,
                               displayedComponents: [.date, .hourAndMinute])
                }
                Button {
                    model.arm(at: model.useClock ? model.scheduledDate : Date.now.addingTimeInterval(10))
                } label: {
                    Text(model.useClock ? "Arm alarm" : "Start 10-second demo")
                        .font(.callout.weight(.semibold))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 5)
                }
                .buttonStyle(.borderedProminent)
                .tint(mint)
                .foregroundStyle(ink)
                .disabled(!model.canArm)
            }
        }
        .padding(17)
        .background(panel, in: RoundedRectangle(cornerRadius: 12))
    }

    private var historyPanel: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Text("RECENT RUNS").font(.caption.weight(.semibold)).tracking(1.6).foregroundStyle(.secondary)
                Spacer()
                if !model.history.isEmpty, let path = model.historyPath {
                    Button {
                        NSWorkspace.shared.activateFileViewerSelecting([path])
                    } label: {
                        Image(systemName: "folder")
                    }
                    .buttonStyle(.plain)
                    .help("Show the local history database in Finder")
                    .accessibilityLabel("Show local history database")
                }
            }
            if model.history.isEmpty {
                Text("No finished runs yet").font(.callout).foregroundStyle(.secondary)
            }
            ForEach(model.history.prefix(4)) { entry in
                HStack {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(entry.event).font(.callout.weight(.medium))
                        Text(entry.date, format: .dateTime.month().day().hour().minute())
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Text("\(entry.reps)/5").font(.caption.monospacedDigit()).foregroundStyle(mint)
                }
                .padding(.vertical, 2)
            }
        }
        .padding(17)
        .background(panel, in: RoundedRectangle(cornerRadius: 12))
    }

    private var heading: String {
        switch model.flow.phase {
        case .ready: "Ready to wake"
        case .armed: "Rings in \(formattedCountdown)"
        case .bed: "Time to get up"
        case .move: "Do 5 jumping jacks"
        case .done: model.run == nil ? "Alarm dismissed" : "Dismissing alarm…"
        case .stopped: "Alarm stopped"
        case .lost: "ESP32 connection lost"
        }
    }

    private var formattedCountdown: String {
        let seconds = model.secondsRemaining
        if seconds < 60 { return "\(seconds)s" }
        if seconds < 3600 { return "\(seconds / 60)m \(seconds % 60)s" }
        return "\(seconds / 3600)h \((seconds % 3600) / 60)m"
    }

    private var instruction: String {
        switch model.flow.phase {
        case .ready: "Set the bed zone, then start a demo or schedule a wake time."
        case .armed: model.flow.sawBed ? "Bed zone detected. Stay there until the alarm rings."
            : "Sit on the bed or demo chair with your hips inside the marked zone."
        case .bed: model.flow.sawBed ? "Stand up and move fully outside the marked zone."
            : "Start inside the marked bed zone so the camera can verify your exit."
        case .move: "Face the camera. Raise both hands and spread your feet, then return to the starting stance."
        case .done: model.run == nil ? "Five jumping jacks verified." : "Waiting for the ESP32."
        case .stopped: "The manual override ended this run."
        case .lost: "Reconnect USB to start another run."
        }
    }
}

private struct CameraPreview: View {
    var image: CGImage?
    var pose: BodyPose?
    @Binding var zone: CGRect
    var canEdit: Bool
    @GestureState private var draft: CGRect? = nil

    private let bones: [(Joint, Joint)] = [
        (.leftShoulder, .rightShoulder), (.leftShoulder, .leftElbow), (.leftElbow, .leftWrist),
        (.rightShoulder, .rightElbow), (.rightElbow, .rightWrist),
        (.leftShoulder, .leftHip), (.rightShoulder, .rightHip), (.leftHip, .rightHip),
        (.leftHip, .leftKnee), (.leftKnee, .leftAnkle), (.rightHip, .rightKnee), (.rightKnee, .rightAnkle),
    ]

    var body: some View {
        GeometryReader { frame in
            ZStack {
                Color.black.opacity(0.38)
                if let image {
                    let size = fitted(image, in: frame.size)
                    ZStack {
                        Image(decorative: image, scale: 1).resizable().interpolation(.medium)
                        Canvas { graphics, size in
                            let box = (draft ?? zone).applying(CGAffineTransform(scaleX: size.width, y: size.height))
                            let shape = Path(roundedRect: box, cornerRadius: 7)
                            graphics.fill(shape, with: .color(amber.opacity(0.12)))
                            graphics.stroke(shape, with: .color(amber),
                                            style: StrokeStyle(lineWidth: 2, dash: [7, 5]))
                            graphics.draw(Text("BED ZONE").font(.caption2.weight(.bold)).foregroundStyle(amber),
                                          at: CGPoint(x: box.minX + 9, y: box.minY + 9), anchor: .topLeading)
                            if let pose { draw(pose: pose, into: graphics, size: size) }
                        }
                        .allowsHitTesting(false)
                    }
                    .frame(width: size.width, height: size.height)
                    .clipped()
                    .contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 4)
                        .updating($draft) { value, draft, _ in
                            guard canEdit else { return }
                            draft = box(from: value.startLocation, to: value.location, in: size)
                        }
                        .onEnded { value in
                            let region = box(from: value.startLocation, to: value.location, in: size)
                            if canEdit, region.width >= 0.10, region.height >= 0.12 { zone = region }
                        })
                }
            }
        }
        .frame(height: 395)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay {
            RoundedRectangle(cornerRadius: 12).strokeBorder(line)
                .allowsHitTesting(false)
        }
    }

    private func fitted(_ image: CGImage, in bounds: CGSize) -> CGSize {
        let scale = min(bounds.width / CGFloat(image.width), bounds.height / CGFloat(image.height))
        return CGSize(width: CGFloat(image.width) * scale, height: CGFloat(image.height) * scale)
    }

    private func box(from start: CGPoint, to end: CGPoint, in size: CGSize) -> CGRect {
        let x = max(0, min(1, min(start.x, end.x) / size.width))
        let y = max(0, min(1, min(start.y, end.y) / size.height))
        let right = max(0, min(1, max(start.x, end.x) / size.width))
        let bottom = max(0, min(1, max(start.y, end.y) / size.height))
        return CGRect(x: x, y: y, width: right - x, height: bottom - y)
    }

    private func draw(pose: BodyPose, into graphics: GraphicsContext, size: CGSize) {
        let scale = CGAffineTransform(scaleX: size.width, y: size.height)
        var skeleton = Path()
        for (a, b) in bones {
            if let a = pose.points[a], let b = pose.points[b] {
                skeleton.move(to: a.applying(scale))
                skeleton.addLine(to: b.applying(scale))
            }
        }
        graphics.stroke(skeleton, with: .color(mint.opacity(0.80)), lineWidth: 2)
        for point in pose.points.values {
            let p = point.applying(scale)
            graphics.fill(Path(ellipseIn: CGRect(x: p.x - 2.5, y: p.y - 2.5, width: 5, height: 5)),
                          with: .color(mint))
        }
    }
}
