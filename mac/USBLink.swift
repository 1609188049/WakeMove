import Darwin
import Foundation

struct BoardStatus {
    var phase: WakePhase
    var reps: Int
    var screen: String?

    init?(_ line: String) {
        let parts = line.split(separator: " ")
        guard parts.count == 4, parts[0] == "WM1",
              let phase = WakePhase(rawValue: String(parts[1])),
              let reps = Int(parts[2]), (0...WakeFlow.target).contains(reps) else { return nil }
        self.phase = phase
        self.reps = reps
        screen = parts[3] == "-" ? nil : "0x\(parts[3])"
    }
}

final class USBLink {
    private var fd: Int32 = -1
    private var incoming: [UInt8] = []
    private(set) var path: String?

    var isOpen: Bool { fd >= 0 }

    func connect(preferred: String? = nil) -> Bool {
        guard !isOpen else { return true }
        let names = (try? FileManager.default.contentsOfDirectory(atPath: "/dev")) ?? []
        let candidates = names.filter { $0.hasPrefix("cu.usbserial") }.sorted()
        guard let device = preferred ?? (candidates.count == 1 ? "/dev/\(candidates[0])" : nil) else { return false }
        let file = Darwin.open(device, O_RDWR | O_NOCTTY | O_NONBLOCK)
        guard file >= 0 else { return false }
        var options = termios()
        guard flock(file, LOCK_EX | LOCK_NB) == 0, tcgetattr(file, &options) == 0 else {
            Darwin.close(file)
            return false
        }
        cfmakeraw(&options)
        options.c_cflag |= tcflag_t(CLOCAL | CREAD)
        options.c_cflag &= ~tcflag_t(HUPCL)
        cfsetspeed(&options, speed_t(B115200))
        guard tcsetattr(file, TCSANOW, &options) == 0 else {
            Darwin.close(file)
            return false
        }
        tcflush(file, TCIOFLUSH)
        fd = file
        path = device
        return true
    }

    func send(_ command: String) -> Bool {
        guard isOpen else { return false }
        let bytes = Array("WM \(command)\n".utf8)
        let written = bytes.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) }
        if written == bytes.count { return true }
        close()
        return false
    }

    func receive() -> [BoardStatus] {
        guard isOpen else { return [] }
        var buffer = [UInt8](repeating: 0, count: 1024)
        let size = buffer.count
        let length = buffer.withUnsafeMutableBytes { Darwin.read(fd, $0.baseAddress, size) }
        if length == 0 || (length < 0 && errno != EAGAIN && errno != EINTR) {
            close()
            return []
        }
        guard length > 0 else { return [] }
        var messages: [BoardStatus] = []
        for byte in buffer.prefix(length) {
            if byte == 10 || byte == 13 {
                if let text = String(bytes: incoming, encoding: .utf8), let status = BoardStatus(text) {
                    messages.append(status)
                }
                incoming.removeAll(keepingCapacity: true)
            } else if incoming.count < 256 {
                incoming.append(byte)
            }
        }
        return messages
    }

    func close() {
        if fd >= 0 { Darwin.close(fd) }
        fd = -1
        path = nil
        incoming.removeAll()
    }

    deinit { close() }
}
