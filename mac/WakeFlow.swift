import CoreGraphics
import Foundation

enum Joint: CaseIterable {
    case nose, leftShoulder, rightShoulder, leftElbow, rightElbow
    case leftWrist, rightWrist, leftHip, rightHip, leftKnee, rightKnee, leftAnkle, rightAnkle
}

struct BodyPose {
    var points: [Joint: CGPoint]

    var hipCenter: CGPoint? {
        midpoint(.leftHip, .rightHip)
    }

    private func midpoint(_ left: Joint, _ right: Joint) -> CGPoint? {
        guard let a = points[left], let b = points[right] else { return nil }
        return CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2)
    }

    private var torso: (shoulders: CGPoint, hips: CGPoint, height: CGFloat)? {
        guard let shoulders = midpoint(.leftShoulder, .rightShoulder), let hips = hipCenter else { return nil }
        let height = hypot(hips.x - shoulders.x, hips.y - shoulders.y)
        return height >= 0.07 ? (shoulders, hips, height) : nil
    }

    var isStanding: Bool {
        guard let torso, let ankles = midpoint(.leftAnkle, .rightAnkle),
              let left = kneeAngle(.leftHip, .leftKnee, .leftAnkle),
              let right = kneeAngle(.rightHip, .rightKnee, .rightAnkle) else { return false }
        return torso.hips.y - torso.shoulders.y >= 0.75 * torso.height
            && ankles.y - torso.hips.y >= 0.75 * torso.height
            && abs(ankles.x - torso.hips.x) <= 0.9 * torso.height
            && min(left, right) >= 145
    }

    private func kneeAngle(_ hip: Joint, _ knee: Joint, _ ankle: Joint) -> CGFloat? {
        guard let a = points[hip], let b = points[knee], let c = points[ankle] else { return nil }
        let leg = CGPoint(x: a.x - b.x, y: a.y - b.y)
        let shin = CGPoint(x: c.x - b.x, y: c.y - b.y)
        let lengthProduct = hypot(leg.x, leg.y) * hypot(shin.x, shin.y)
        guard lengthProduct > 0.0001 else { return nil }
        let cosine = (leg.x * shin.x + leg.y * shin.y) / lengthProduct
        return acos(max(-1, min(1, cosine))) * 180 / .pi
    }

    enum JackStance { case closed, open }

    var jackStance: JackStance? {
        guard let torso, let leftWrist = points[.leftWrist], let rightWrist = points[.rightWrist],
              let leftAnkle = points[.leftAnkle], let rightAnkle = points[.rightAnkle],
              let leftShoulder = points[.leftShoulder], let rightShoulder = points[.rightShoulder] else { return nil }
        let shoulders = abs(leftShoulder.x - rightShoulder.x)
        guard shoulders >= 0.045,
              min(leftAnkle.y, rightAnkle.y) > torso.hips.y + 0.55 * torso.height else { return nil }
        let feet = abs(leftAnkle.x - rightAnkle.x)
        if min(leftWrist.y, rightWrist.y) > torso.shoulders.y + 0.55 * torso.height,
           feet <= 0.8 * shoulders {
            return .closed
        }
        if max(leftWrist.y, rightWrist.y) < torso.shoulders.y - 0.30 * torso.height,
           feet >= 1.35 * shoulders {
            return .open
        }
        return nil
    }
}

enum WakePhase: String {
    case ready = "READY", armed = "ARMED", bed = "BED", move = "MOVE", done = "DONE"
    case stopped = "STOPPED", lost = "LOST"

    var active: Bool { self == .armed || self == .bed || self == .move }
}

enum WakeEvent: Equatable {
    case ring, bedExit, rep(Int)

    var command: String {
        switch self {
        case .ring: "RING"
        case .bedExit: "EXIT"
        case .rep(let count): "REP \(count)"
        }
    }
}

struct WakeFlow {
    static let target = 5
    private(set) var phase = WakePhase.ready
    private(set) var reps = 0
    private(set) var sawBed = false
    private var wakeAt: Date?
    private var area = CGRect(x: 0.06, y: 0.20, width: 0.42, height: 0.70)
    private var zoneEnteredAt: TimeInterval?
    private var stoodOutAt: TimeInterval?
    private var lastTrackedAt: TimeInterval?
    private var stance: BodyPose.JackStance?
    private var stanceSince: TimeInterval = 0
    private var jackCycle = JackCycle.waitingForClosed

    private enum JackCycle { case waitingForClosed, waitingForOpen, waitingForReturn }

    mutating func arm(for date: Date, area: CGRect) {
        self = WakeFlow()
        phase = .armed
        wakeAt = date
        self.area = area
    }

    mutating func tick(at now: Date) -> WakeEvent? {
        guard phase == .armed, let wakeAt, now >= wakeAt else { return nil }
        phase = .bed
        return .ring
    }

    mutating func end(as phase: WakePhase) {
        guard !phase.active else { return }
        self.phase = phase
    }

    mutating func ingest(_ pose: BodyPose?, at now: TimeInterval) -> WakeEvent? {
        guard phase.active else { return nil }
        if let lastTrackedAt, now - lastTrackedAt > 0.55 {
            zoneEnteredAt = nil
            stoodOutAt = nil
            stance = nil
            jackCycle = .waitingForClosed
        }

        guard let pose, let hip = pose.hipCenter else {
            zoneEnteredAt = nil
            stoodOutAt = nil
            stance = nil
            return nil
        }
        lastTrackedAt = now

        if phase == .armed || phase == .bed {
            if area.contains(hip) {
                zoneEnteredAt = zoneEnteredAt ?? now
                if let zoneEnteredAt, now - zoneEnteredAt >= 0.35 { sawBed = true }
            } else {
                zoneEnteredAt = nil
            }
            guard phase == .bed, sawBed,
                  !area.insetBy(dx: -0.035, dy: -0.035).contains(hip), pose.isStanding else {
                stoodOutAt = nil
                return nil
            }
            stoodOutAt = stoodOutAt ?? now
            guard let stoodOutAt, now - stoodOutAt >= 0.6 else { return nil }
            phase = .move
            return .bedExit
        }

        guard !area.contains(hip), let sample = pose.jackStance else {
            stance = nil
            return nil
        }
        if stance != sample {
            stance = sample
            stanceSince = now
            return nil
        }
        guard now - stanceSince >= 0.07 else { return nil }
        switch (jackCycle, sample) {
        case (.waitingForClosed, .closed):
            jackCycle = .waitingForOpen
        case (.waitingForOpen, .open):
            jackCycle = .waitingForReturn
        case (.waitingForReturn, .closed):
            jackCycle = .waitingForOpen
            reps += 1
            if reps == Self.target { phase = .done }
            return .rep(reps)
        default:
            break
        }
        return nil
    }
}
