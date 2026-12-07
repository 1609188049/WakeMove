import AVFoundation
import CoreImage
import Foundation
import Vision

final class Camera: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    var onFrame: ((CGImage, BodyPose?, TimeInterval) -> Void)?
    var onError: ((String) -> Void)?

    private let captureQueue = DispatchQueue(label: "wakemove.capture")
    private let frameQueue = DispatchQueue(label: "wakemove.vision")
    private let session = AVCaptureSession()
    private let context = CIContext()
    private let request = VNDetectHumanBodyPoseRequest()
    private var lastFrame: TimeInterval = 0
    private var configured = false

    private static let joints: [(Joint, VNHumanBodyPoseObservation.JointName)] = [
        (.nose, .nose),
        (.leftShoulder, .leftShoulder), (.rightShoulder, .rightShoulder),
        (.leftElbow, .leftElbow), (.rightElbow, .rightElbow),
        (.leftWrist, .leftWrist), (.rightWrist, .rightWrist),
        (.leftHip, .leftHip), (.rightHip, .rightHip),
        (.leftKnee, .leftKnee), (.rightKnee, .rightKnee),
        (.leftAnkle, .leftAnkle), (.rightAnkle, .rightAnkle),
    ]

    func start() {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            startSession()
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { [weak self] allowed in
                if allowed { self?.startSession() }
                else { self?.fail("Camera permission is required.") }
            }
        default:
            fail("Allow WakeMove in System Settings → Privacy & Security → Camera.")
        }
    }

    func stop() {
        captureQueue.async { [self] in
            if session.isRunning { session.stopRunning() }
        }
    }

    private func fail(_ message: String) {
        DispatchQueue.main.async { [weak self] in self?.onError?(message) }
    }

    private func startSession() {
        captureQueue.async { [self] in
            do {
                if !configured { try configure() }
                if !session.isRunning { session.startRunning() }
                if !session.isRunning { fail("Could not start the MacBook camera.") }
            } catch {
                fail(error.localizedDescription)
            }
        }
    }

    private func configure() throws {
        let discovery = AVCaptureDevice.DiscoverySession(
            deviceTypes: [.builtInWideAngleCamera], mediaType: .video, position: .unspecified
        )
        guard let device = discovery.devices.first else {
            throw CameraError.unavailable("No built-in MacBook camera was found.")
        }
        let input = try AVCaptureDeviceInput(device: device)
        let output = AVCaptureVideoDataOutput()
        output.alwaysDiscardsLateVideoFrames = true
        output.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
        output.setSampleBufferDelegate(self, queue: frameQueue)
        session.beginConfiguration()
        defer { session.commitConfiguration() }
        if session.canSetSessionPreset(.vga640x480) { session.sessionPreset = .vga640x480 }
        guard session.canAddInput(input), session.canAddOutput(output) else {
            throw CameraError.unavailable("The MacBook camera cannot provide a preview.")
        }
        session.addInput(input)
        session.addOutput(output)
        configured = true
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sample: CMSampleBuffer,
                       from connection: AVCaptureConnection) {
        let now = ProcessInfo.processInfo.systemUptime
        guard now - lastFrame >= 0.075, let pixels = sample.imageBuffer else { return }
        lastFrame = now
        let image = CIImage(cvPixelBuffer: pixels)
        guard let preview = context.createCGImage(image, from: image.extent) else { return }

        var pose: BodyPose?
        if (try? VNImageRequestHandler(cvPixelBuffer: pixels, orientation: .up)
            .perform([request])) != nil,
           let observations = request.results, observations.count == 1,
           let points = try? observations[0].recognizedPoints(.all) {
            var coordinates: [Joint: CGPoint] = [:]
            for (joint, visionName) in Self.joints {
                if let point = points[visionName], point.confidence >= 0.35 {
                    coordinates[joint] = CGPoint(x: point.location.x, y: 1 - point.location.y)
                }
            }
            let body = BodyPose(points: coordinates)
            if body.hipCenter != nil { pose = body }
        }
        DispatchQueue.main.async { [weak self] in self?.onFrame?(preview, pose, now) }
    }
}

private enum CameraError: LocalizedError {
    case unavailable(String)

    var errorDescription: String? {
        switch self {
        case .unavailable(let message): message
        }
    }
}
