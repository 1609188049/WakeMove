import AppKit
import Combine
import Foundation

@MainActor
final class Controller: ObservableObject {
    @Published private(set) var flow = WakeFlow()
    @Published private(set) var board: BoardStatus?
    @Published private(set) var preview: CGImage?
    @Published private(set) var pose: BodyPose?
    @Published private(set) var cameraStarting = false
    @Published private(set) var cameraMessage = "Start the camera and frame your whole body."
    @Published private(set) var history: [HistoryItem] = []
    @Published private(set) var notice: String?
    @Published private(set) var wakeAt: Date?
    @Published private(set) var now = Date.now
    @Published private(set) var run: UUID?
    @Published var useClock = false
    @Published var scheduledDate = Date.now.addingTimeInterval(60)
    @Published var zone = CGRect(x: 0.06, y: 0.20, width: 0.42, height: 0.70)

    private let usb = USBLink()
    private let camera = Camera()
    private let preferredPort = ProcessInfo.processInfo.environment["WAKEMOVE_PORT"]
    private let historyStore: History?
    private var timer: Timer?
    private var activity: NSObjectProtocol?
    private var lastAttempt: TimeInterval = -10
    private var lastPing: TimeInterval = -10
    private var lastReply: TimeInterval = -10
    private var lastFrame: TimeInterval = -10
    private var pending: (phase: WakePhase, reps: Int, expires: TimeInterval)?
    private var awaitingCamera = false

    var canArm: Bool { board != nil && preview != nil && run == nil && board?.phase.active == false }
    var secondsRemaining: Int { max(0, Int(ceil(wakeAt?.timeIntervalSince(now) ?? 0))) }
    var historyPath: URL? { historyStore?.file }

    init() {
        let environment = ProcessInfo.processInfo.environment
        let directory = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let file = environment["WAKEMOVE_DB"].map { URL(fileURLWithPath: $0) }
            ?? directory.appendingPathComponent("WakeMove/history.sqlite")
        historyStore = try? History(file: file)
        history = historyStore?.recent() ?? []
        if historyStore == nil { notice = "Could not open the local history database." }

        camera.onFrame = { [weak self] image, body, stamp in
            self?.handleFrame(image, body, stamp)
        }
        camera.onError = { [weak self] error in
            self?.awaitingCamera = false
            self?.cameraStarting = false
            self?.cameraMessage = error
            if CommandLine.arguments.contains("--camera-check") {
                print("CAMERA_ERROR \(error)")
                fflush(stdout)
            }
        }
        let timer = Timer(timeInterval: 0.1, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.poll() }
        }
        RunLoop.main.add(timer, forMode: .common)
        self.timer = timer
    }

    func startCamera() {
        guard preview == nil, !cameraStarting else { return }
        awaitingCamera = true
        cameraStarting = true
        cameraMessage = "Connecting to the built-in camera…"
        lastFrame = ProcessInfo.processInfo.systemUptime
        camera.start()
    }

    func stopCamera() {
        guard run == nil else { return }
        awaitingCamera = false
        camera.stop()
        preview = nil
        pose = nil
        cameraStarting = false
        cameraMessage = "Camera off"
    }

    private func handleFrame(_ image: CGImage, _ pose: BodyPose?, _ stamp: TimeInterval) {
        guard awaitingCamera else { return }
        if preview == nil, CommandLine.arguments.contains("--camera-check") {
            print("CAMERA_FRAME \(image.width)x\(image.height)")
            fflush(stdout)
        }
        lastFrame = stamp
        cameraStarting = false
        preview = image
        self.pose = pose
        guard pending == nil else { return }
        if let event = flow.ingest(pose, at: stamp) { send(event) }
    }

    func arm(at requestedDate: Date) {
        guard canArm else { return }
        let date = max(requestedDate, Date.now.addingTimeInterval(2))
        flow.arm(for: date, area: zone)
        run = UUID()
        wakeAt = date
        notice = historyStore == nil ? "Could not open the local history database." : nil
        now = .now
        activity = ProcessInfo.processInfo.beginActivity(options: [.idleSystemSleepDisabled], reason: "WakeMove alarm armed")
        let clock = date.formatted(.dateTime.locale(Locale(identifier: "en_GB")).hour().minute().second())
        if command("ARM \(clock)", expecting: .armed, reps: 0) { log("Alarm armed") }
    }

    private func send(_ event: WakeEvent) {
        guard command(event.command, expecting: flow.phase, reps: flow.reps) else { return }
        switch event {
        case .ring: log("Alarm ringing")
        case .bedExit: log("Bed exit verified")
        case .rep: break
        }
    }

    @discardableResult
    private func command(_ command: String, expecting phase: WakePhase, reps: Int) -> Bool {
        guard usb.send(command) else {
            finish(.lost, event: "Connection lost")
            return false
        }
        pending = (phase, reps, ProcessInfo.processInfo.systemUptime + 2.5)
        return true
    }

    func stopAlarm() {
        guard run != nil, pending?.phase != .done else { return }
        command("STOP", expecting: .stopped, reps: flow.reps)
    }

    private func poll() {
        now = .now
        let stamp = ProcessInfo.processInfo.systemUptime
        if awaitingCamera, preview != nil, stamp - lastFrame > 2 {
            preview = nil
            pose = nil
            cameraMessage = "Waiting for the built-in camera."
            if run != nil { _ = flow.ingest(nil, at: stamp) }
        } else if cameraStarting, stamp - lastFrame > 12 {
            cameraStarting = false
            cameraMessage = "Waiting for camera access. Check the macOS permission prompt."
        }

        if !usb.isOpen, stamp - lastAttempt >= 1 {
            lastAttempt = stamp
            if usb.connect(preferred: preferredPort) {
                lastReply = stamp
                lastPing = -10
            }
        }

        if usb.isOpen, stamp - lastPing >= 0.8 {
            _ = usb.send("HELLO")
            lastPing = stamp
        }
        for message in usb.receive() {
            lastReply = stamp
            accept(message)
        }
        if !usb.isOpen || stamp - lastReply > 3.5 {
            if usb.isOpen { usb.close() }
            if board != nil { board = nil }
            if run != nil { finish(.lost, event: "Connection lost") }
        }
        if let pending, stamp > pending.expires {
            _ = usb.send("STOP")
            notice = "The ESP32 did not acknowledge the alarm state."
            finish(.lost, event: "Connection lost")
        }
        if pending == nil, let event = flow.tick(at: now) { send(event) }
    }

    private func accept(_ message: BoardStatus) {
        if message.phase != board?.phase || message.reps != board?.reps || message.screen != board?.screen {
            board = message
        }
        guard run != nil else {
            if message.phase.active { _ = usb.send("STOP") }
            return
        }
        if let pending {
            if message.phase == pending.phase, message.reps == pending.reps {
                self.pending = nil
            } else if pending.phase == .armed || (message.phase != .stopped && message.phase != .lost) {
                return
            }
        }
        switch message.phase {
        case .done where flow.reps == WakeFlow.target:
            finish(.done, event: "Completed")
        case .stopped:
            finish(.stopped, event: "Manually stopped")
        case .lost, .ready:
            finish(.lost, event: "Connection lost")
        default:
            break
        }
    }

    private func log(_ event: String) {
        guard let run, let historyStore else { return }
        do {
            try historyStore.add(run: run, event: event, reps: flow.reps)
        } catch {
            notice = "This event could not be saved to local history."
        }
    }

    private func finish(_ phase: WakePhase, event: String) {
        flow.end(as: phase)
        log(event)
        run = nil
        wakeAt = nil
        pending = nil
        history = historyStore?.recent() ?? []
        if let activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = nil
    }

    func shutDown() {
        if run != nil {
            _ = usb.send("STOP")
            finish(.stopped, event: "Interrupted")
        }
        usb.close()
        stopCamera()
        timer?.invalidate()
    }
}
