import Foundation
import SkyhandCore

/// The Claude or ChatGPT plan the user already pays for. The maker's official
/// program (claude, codex) owns the sign-in; this runs the brain's
/// `skyhand plan status|connect <id> --json` (src/skyhand/cli.py) and reads its
/// JSON lines, so the Mac app and the Windows app share one implementation.
public final class PlanLink {
    public struct Status: Equatable, Sendable {
        public var installed = false
        public var signedIn = false
        public var message = ""
        public var busy = false
        public init() {}
    }

    public static let shared = PlanLink()
    private let queue = DispatchQueue(label: "ai.skyhand.plan")

    public init() {}

    private func command(_ args: [String]) throws -> BrainLaunch.Command {
        try BrainLaunch.tool(install: BrainProcess.readInstall(), bundlePath: Bundle.main.bundlePath,
                             uvCandidates: BrainProcess.uvCandidates, arguments: args,
                             exists: { FileManager.default.fileExists(atPath: $0) })
    }

    /// Run a plan command; each JSON line goes to `line` on the main queue.
    private func run(_ args: [String], line: @escaping ([String: Any]) -> Void, done: @escaping (Bool) -> Void) {
        queue.async { [self] in
            let cmd: BrainLaunch.Command
            do { cmd = try command(args) } catch {
                DispatchQueue.main.async {
                    line(["ok": false, "message": BrainLaunch.notInstalledMessage])
                    done(false)
                }
                return
            }
            let p = Process()
            p.executableURL = URL(fileURLWithPath: cmd.executable)
            p.arguments = cmd.arguments
            var env = ProcessInfo.processInfo.environment
            env["PYTHONUNBUFFERED"] = "1"
            p.environment = env
            let out = Pipe()
            p.standardOutput = out
            p.standardError = FileHandle.nullDevice
            p.standardInput = FileHandle.nullDevice
            do { try p.run() } catch {
                DispatchQueue.main.async {
                    line(["ok": false, "message": "Could not start Skyhand's plan helper: \(error.localizedDescription)"])
                    done(false)
                }
                return
            }
            var buffer = Data()
            let handle = out.fileHandleForReading
            while true {
                let chunk = handle.availableData
                if chunk.isEmpty { break }
                buffer.append(chunk)
                while let nl = buffer.firstIndex(of: 0x0A) {
                    let row = buffer.subdata(in: buffer.startIndex..<nl)
                    buffer.removeSubrange(buffer.startIndex...nl)
                    if let obj = (try? JSONSerialization.jsonObject(with: row)) as? [String: Any] {
                        DispatchQueue.main.async { line(obj) }
                    }
                }
            }
            p.waitUntilExit()
            let ok = p.terminationStatus == 0
            DispatchQueue.main.async { done(ok) }
        }
    }

    /// Installed? Signed in with a plan (not an API key)?
    public func status(_ vendor: String, _ update: @escaping (Status) -> Void) {
        var st = Status()
        st.busy = true
        update(st)
        run(["plan", "status", vendor, "--json"], line: { obj in
            st.installed = obj["installed"] as? Bool ?? false
            st.signedIn = obj["signed_in"] as? Bool ?? false
            st.message = obj["message"] as? String ?? ""
        }, done: { _ in
            st.busy = false
            update(st)
        })
    }

    /// Install the official program if needed, then its own sign-in in the browser.
    public func connect(_ vendor: String, _ update: @escaping (Status) -> Void) {
        var st = Status()
        st.busy = true
        st.message = "Connecting…"
        update(st)
        run(["plan", "connect", vendor, "--json"], line: { obj in
            if let m = obj["message"] as? String { st.message = m }
            if let s = obj["signed_in"] as? Bool { st.signedIn = s }
            if let i = obj["installed"] as? Bool { st.installed = i }
            update(st)
        }, done: { ok in
            st.busy = false
            if ok { st.signedIn = true; st.installed = true }
            update(st)
        })
    }
}
