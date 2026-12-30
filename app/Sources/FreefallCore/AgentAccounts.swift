import Foundation

/// "Signed in on this Mac": which agent CLIs are installed and signed in,
/// found by running each CLI's own status command. Onboarding shows these
/// first, so a user with a plan already set up does not paste a key.
///
/// Same boundary as `ChatGPTPlan`: Freefall finds the CLI in the usual
/// install folders and absolute PATH folders, runs it only if `trustedExecutable`
/// passes, with a trimmed environment (no keys) and the home folder as working
/// folder. It never reads, copies or opens another tool's credential files or
/// tokens; the CLI keeps its own state. The status output is reduced to a
/// category and thrown away (it can hold an email address or a masked key).
/// The probes run at the same time, each with its own deadline.
public enum AgentCLI: String, CaseIterable, Sendable {
    case codex, claude, antigravity

    /// The executable's file name.
    public var binary: String {
        switch self {
        case .codex: return "codex"
        case .claude: return "claude"
        case .antigravity: return "agy"
        }
    }

    /// The CLI's own sign-in check. Never a login, never an interactive prompt.
    public var statusArguments: [String] {
        switch self {
        case .codex: return ["login", "status"]
        case .claude: return ["auth", "status"]
        case .antigravity: return ["login", "--status"]
        }
    }

    /// What the account is called on the card.
    public var accountName: String {
        switch self {
        case .codex: return "ChatGPT"
        case .claude: return "Claude"
        case .antigravity: return "Antigravity"
        }
    }

    /// An explicit path for this CLI (absolute; nothing else is tried).
    public var explicitVariable: String? {
        switch self {
        case .codex: return "FREEFALL_CODEX_BIN"
        case .antigravity: return "FREEFALL_AGY_BIN"
        case .claude: return nil
        }
    }

    /// What the card's button does.
    public var route: AgentRoute {
        switch self {
        case .codex: return .provider(ChatGPTPlan.providerName)
        // Anthropic's terms do not let other apps route requests through a
        // Claude Free, Pro, Max or Ultra plan, so a signed-in Claude Code
        // leads to the Anthropic API key instead (docs/onboarding.md).
        case .claude: return .manual("Anthropic")
        case .antigravity: return .provider("Antigravity")
        }
    }

    /// The card's one line under "Signed in on this Mac".
    public var cardLine: String {
        switch self {
        case .codex: return "Your ChatGPT plan through the Codex CLI. No API key."
        case .claude: return "Anthropic lets only its own apps use a Claude plan. Add an Anthropic API key instead."
        case .antigravity: return "Your Antigravity account through the agy CLI (ACP). No API key."
        }
    }

    /// The card's button.
    public var buttonTitle: String {
        switch self {
        case .codex: return "Use ChatGPT"
        case .claude: return "Add Anthropic key"
        case .antigravity: return "Use Antigravity"
        }
    }

    /// Status output -> a category. The text itself is never kept.
    public func classify(exitCode: Int32, output: String) -> AgentAccount {
        switch self {
        case .codex:
            switch ChatGPTPlan.classify(exitCode: exitCode, output: output) {
            case .chatgpt: return .signedIn
            case .apiKey: return .apiKeyOnly
            case .signedOut: return .signedOut
            default: return .unknown
            }
        case .claude:
            guard exitCode == 0 else { return .signedOut }
            // `claude auth status` prints JSON with a boolean loggedIn. Only that is read.
            guard let start = output.firstIndex(of: "{"), let end = output.lastIndex(of: "}"),
                  let data = String(output[start...end]).data(using: .utf8),
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let loggedIn = obj["loggedIn"] as? Bool
            else { return .unknown }
            return loggedIn ? .signedIn : .signedOut
        case .antigravity:
            return exitCode == 0 ? .signedIn : .signedOut
        }
    }
}

/// What the card's button does.
public enum AgentRoute: Equatable, Sendable {
    /// Switch to this provider now (no key needed).
    case provider(String)
    /// Open Configure manually with this provider's key field.
    case manual(String)
}

public enum AgentAccount: Equatable, Sendable {
    case checking, missing, signedIn, apiKeyOnly, signedOut, unknown, timedOut

    /// Shown under "Signed in on this Mac".
    public var signedIn: Bool { self == .signedIn }
}

/// Runs a short status command and keeps at most `limit` bytes of its output.
///
/// The CLI starts in a process group of its own (posix_spawn with
/// POSIX_SPAWN_SETPGROUP), so a timeout stops the whole group: a child it
/// left behind is stopped too, as `run_status` does in src/freefall/accounts.py.
/// No other descriptor of this app reaches it (POSIX_SPAWN_CLOEXEC_DEFAULT).
public enum CLIProbe {
    public struct Result: Equatable, Sendable {
        public var exitCode: Int32
        public var output: String
    }

    /// nil when it could not start or ran past `timeout` (its whole process
    /// group is then stopped). `onStart` gets the process id (tests).
    public static func run(_ executable: String, _ arguments: [String], environment: [String: String],
                           directory: String, timeout: TimeInterval, limit: Int = 64 * 1024,
                           onStart: (pid_t) -> Void = { _ in }) -> Result? {
        var fds: [Int32] = [-1, -1]
        guard pipe(&fds) == 0 else { return nil }
        let (readEnd, writeEnd) = (fds[0], fds[1])

        var actions: posix_spawn_file_actions_t?
        posix_spawn_file_actions_init(&actions)
        defer { posix_spawn_file_actions_destroy(&actions) }
        posix_spawn_file_actions_addopen(&actions, 0, "/dev/null", O_RDONLY, 0)
        posix_spawn_file_actions_adddup2(&actions, writeEnd, 1)
        posix_spawn_file_actions_adddup2(&actions, writeEnd, 2)
        posix_spawn_file_actions_addchdir_np(&actions, directory)

        var attr: posix_spawnattr_t?
        posix_spawnattr_init(&attr)
        defer { posix_spawnattr_destroy(&attr) }
        posix_spawnattr_setpgroup(&attr, 0)  // a new group led by the CLI
        var none = sigset_t(), all = sigset_t()
        sigemptyset(&none)
        sigfillset(&all)
        posix_spawnattr_setsigmask(&attr, &none)
        posix_spawnattr_setsigdefault(&attr, &all)
        posix_spawnattr_setflags(&attr, Int16(POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_SETSIGMASK
                                                | POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_CLOEXEC_DEFAULT))

        let argv = ([executable] + arguments).map { strdup($0) } + [nil]
        let envp = environment.map { strdup("\($0.key)=\($0.value)") } + [nil]
        defer { (argv + envp).forEach { free($0) } }
        var pid: pid_t = 0
        let spawned = posix_spawn(&pid, executable, &actions, &attr, argv, envp)
        close(writeEnd)
        guard spawned == 0 else {
            close(readEnd)
            return nil
        }
        onStart(pid)

        // Read until EOF (every holder of the pipe gone), and wait for the exit, on their own threads.
        let lock = NSLock()
        var buffer = Data()
        let eof = DispatchSemaphore(value: 0), ended = DispatchSemaphore(value: 0)
        var status: Int32 = 0
        Thread.detachNewThread {
            var chunk = [UInt8](repeating: 0, count: 4096)
            while true {
                let n = read(readEnd, &chunk, chunk.count)
                if n > 0 {
                    lock.lock()
                    if buffer.count < limit { buffer.append(contentsOf: chunk[0..<min(n, limit - buffer.count)]) }
                    lock.unlock()
                } else if n < 0 && errno == EINTR {
                    continue
                } else {
                    break
                }
            }
            close(readEnd)
            eof.signal()
        }
        Thread.detachNewThread {
            var s: Int32 = 0
            while waitpid(pid, &s, 0) == -1 && errno == EINTR {}
            lock.lock()
            status = s
            lock.unlock()
            ended.signal()
        }

        if ended.wait(timeout: .now() + timeout) == .timedOut {
            stopGroup(pid, waitingFor: ended)
            _ = eof.wait(timeout: .now() + 1)
            return nil
        }
        // Exited. A child it left behind may still hold the pipe: give it a
        // moment, then stop the group so nothing stays running.
        if eof.wait(timeout: .now() + 0.3) == .timedOut {
            killpg(pid, SIGKILL)
            _ = eof.wait(timeout: .now() + 1)
        }
        lock.lock()
        defer { lock.unlock() }
        let exited = status & 0x7f == 0
        return Result(exitCode: exited ? (status >> 8) & 0xff : 128 + (status & 0x7f),
                      output: String(decoding: buffer, as: UTF8.self))
    }

    /// SIGKILL to the whole group while its leader is not reaped yet (so the
    /// group id cannot belong to anything else), then wait for the leader.
    static func stopGroup(_ pid: pid_t, waitingFor ended: DispatchSemaphore) {
        if killpg(pid, SIGKILL) != 0 { kill(pid, SIGKILL) }
        _ = ended.wait(timeout: .now() + 1)
    }
}

public enum AgentAccounts {
    /// Seconds each status command may take. A CLI that hangs (a network
    /// check, a prompt) becomes `.timedOut` and never holds up the others.
    public static let timeout: TimeInterval = 5

    /// The first trusted executable for `cli`, as `ChatGPTPlan.find` does for Codex.
    public static func find(_ cli: AgentCLI, path: String?, home: String, explicit: String? = nil,
                            nvmBins: [String] = [], cwd: String? = FileManager.default.currentDirectoryPath,
                            isTrusted: (String) -> Bool) -> String? {
        if let explicit, !explicit.trimmingCharacters(in: .whitespaces).isEmpty {
            let p = (explicit as NSString).expandingTildeInPath
            return p.hasPrefix("/") && isTrusted(p) ? p : nil
        }
        var seen = Set<String>()
        for dir in ChatGPTPlan.candidateDirectories(home: home, nvmBins: nvmBins)
            + ChatGPTPlan.pathDirectories(path, cwd: cwd)
        where dir.hasPrefix("/") && seen.insert(dir).inserted {
            let candidate = (dir as NSString).appendingPathComponent(cli.binary)
            if isTrusted(candidate) { return candidate }
        }
        return nil
    }

    /// Environment variables a CLI keeps besides `ChatGPTPlan.childEnvironment`'s:
    /// where it keeps its own settings. Never a key.
    static let configVariables = ["CLAUDE_CONFIG_DIR"]

    /// The status of one CLI: find it, run its status command, classify.
    public static func check(_ cli: AgentCLI, env: [String: String], home: String, nvmBins: [String] = [],
                             timeout: TimeInterval = timeout,
                             isTrusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) }) -> AgentAccount {
        let explicit = cli.explicitVariable.flatMap { env[$0] }
        guard let exe = find(cli, path: env["PATH"], home: home, explicit: explicit, nvmBins: nvmBins, isTrusted: isTrusted)
        else { return .missing }
        var child = ChatGPTPlan.childEnvironment(env, codex: exe, home: home, nvmBins: nvmBins)
        for k in configVariables { if let v = env[k] { child[k] = v } }
        guard let r = CLIProbe.run(exe, cli.statusArguments, environment: child, directory: home, timeout: timeout)
        else { return .timedOut }
        return cli.classify(exitCode: r.exitCode, output: r.output)
    }

    /// Every CLI at once; returns when all answered or ran out of time.
    public static func detect(_ clis: [AgentCLI] = AgentCLI.allCases, env: [String: String], home: String,
                              nvmBins: [String] = [], timeout: TimeInterval = timeout,
                              isTrusted: @escaping @Sendable (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) })
        -> [AgentCLI: AgentAccount] {
        let lock = NSLock()
        let group = DispatchGroup()
        var out: [AgentCLI: AgentAccount] = [:]
        // One thread each, so a busy queue never runs them one after another.
        for cli in clis {
            group.enter()
            Thread.detachNewThread {
                let r = check(cli, env: env, home: home, nvmBins: nvmBins, timeout: timeout, isTrusted: isTrusted)
                lock.lock()
                out[cli] = r
                lock.unlock()
                group.leave()
            }
        }
        group.wait()
        return out
    }

    /// The cards under "Signed in on this Mac", in a fixed order.
    public static func signedIn(_ found: [AgentCLI: AgentAccount]) -> [AgentCLI] {
        // A subscription sign-in cannot authorize the API used by this app.
        AgentCLI.allCases.filter { $0 != .claude && found[$0]?.signedIn == true }
    }

    public struct ACPModel: Identifiable, Equatable, Sendable {
        public let id: String
        public let name: String
        public init(id: String, name: String) { self.id = id; self.name = name }
    }

    public struct ACPModelEffort: Identifiable, Equatable, Sendable {
        /// Full ACP `modelId` (e.g. `gemini-4-neon-low`).
        public let id: String
        /// Effort key (e.g. `low`, `medium`, `high`, `xhigh`).
        public let effort: String
        /// Short display label (e.g. `Low`, `Medium`, `High`, `XHigh`).
        public let label: String
        public init(id: String, effort: String, label: String) {
            self.id = id; self.effort = effort; self.label = label
        }
    }

    public struct ACPModelGroup: Identifiable, Equatable, Sendable {
        /// Base model id (e.g. `gemini-4-neon`), or the full `modelId` when it has no effort variants.
        public let id: String
        /// Clean display name without trailing effort suffix (e.g. `Gemini Neon`).
        public let name: String
        public let efforts: [ACPModelEffort]
        public init(id: String, name: String, efforts: [ACPModelEffort]) {
            self.id = id; self.name = name; self.efforts = efforts
        }
    }

    private static let effortSuffixes: [(suffix: String, effort: String, label: String)] = [
        ("-xhigh", "xhigh", "XHigh"),
        ("-high", "high", "High"),
        ("-medium", "medium", "Medium"),
        ("-low", "low", "Low"),
        ("-none", "none", "None"),
        ("-max", "max", "Max"),
    ]

    /// Groups flat ACP `modelId` entries (like `gemini-4-neon-low`, `gemini-4-neon-high`)
    /// into clean base models with a separate effort list.
    public static func groupAntigravityModels(_ models: [ACPModel]) -> [ACPModelGroup] {
        var order: [String] = []
        var names: [String: String] = [:]
        var efforts: [String: [ACPModelEffort]] = [:]

        for m in models {
            if let match = effortSuffixes.first(where: { m.id.lowercased().hasSuffix($0.suffix) }) {
                let baseId = String(m.id.dropLast(match.suffix.count))
                let baseName: String = {
                    if let open = m.name.range(of: " (", options: .backwards), m.name.hasSuffix(")") {
                        return String(m.name[..<open.lowerBound])
                    }
                    return m.name
                }()
                if names[baseId] == nil {
                    order.append(baseId)
                    names[baseId] = baseName
                    efforts[baseId] = []
                }
                efforts[baseId]?.append(ACPModelEffort(id: m.id, effort: match.effort, label: match.label))
            } else {
                if names[m.id] == nil {
                    order.append(m.id)
                    names[m.id] = m.name
                    efforts[m.id] = []
                }
            }
        }
        return order.map { id in
            ACPModelGroup(id: id, name: names[id] ?? id, efforts: efforts[id] ?? [])
        }
    }

    /// Finds which base model group owns `modelId` (or `"default"`).
    public static func antigravityGroup(for modelId: String, in groups: [ACPModelGroup]) -> ACPModelGroup? {
        if modelId.isEmpty || modelId == "default" { return nil }
        return groups.first { g in g.id == modelId || g.efforts.contains { $0.id == modelId } }
    }

    /// Parses `session/new` JSON-RPC result from `agy acp` and returns available
    /// models excluding orchestrator models.
    public static func parseAntigravityACPModels(from output: String) -> [ACPModel] {
        for rawLine in output.components(separatedBy: .newlines) {
            let line = rawLine.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !line.isEmpty,
                  let data = line.data(using: .utf8),
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let idNum = obj["id"] as? Int, idNum == 2,
                  let result = obj["result"] as? [String: Any],
                  let models = result["models"] as? [String: Any],
                  let list = models["availableModels"] as? [[String: Any]]
            else { continue }
            var out: [ACPModel] = []
            for item in list {
                guard let modelId = item["modelId"] as? String, !modelId.isEmpty else { continue }
                let displayName = (item["name"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
                let label = (displayName?.isEmpty == false) ? displayName! : modelId
                if modelId.localizedCaseInsensitiveContains("orchestrator")
                    || label.localizedCaseInsensitiveContains("orchestrator") {
                    continue
                }
                out.append(ACPModel(id: modelId, name: label))
            }
            return out
        }
        return []
    }

    /// Queries the trusted `agy` CLI over ACP stdio (`initialize` + `session/new`)
    /// to populate the model picker, excluding orchestrator models.
    public static func fetchAntigravityModels(
        env: [String: String],
        home: String,
        nvmBins: [String] = [],
        timeout: TimeInterval = 12,
        isTrusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) }
    ) -> [ACPModel] {
        let explicit = AgentCLI.antigravity.explicitVariable.flatMap { env[$0] }
        guard let exe = find(.antigravity, path: env["PATH"], home: home, explicit: explicit,
                             nvmBins: nvmBins, isTrusted: isTrusted)
        else { return [] }
        let child = ChatGPTPlan.childEnvironment(env, codex: exe, home: home, nvmBins: nvmBins)
        let tmpDir = FileManager.default.temporaryDirectory.appendingPathComponent("freefall-agy-models-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: tmpDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmpDir) }

        let p = Process()
        p.executableURL = URL(fileURLWithPath: exe)
        p.arguments = ["acp", "--stdio", "--sandbox", "--include-default-customizations=false"]
        p.environment = child
        p.currentDirectoryURL = tmpDir
        let stdinPipe = Pipe()
        let stdoutPipe = Pipe()
        p.standardInput = stdinPipe
        p.standardOutput = stdoutPipe
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return [] }

        let initReq: [String: Any] = [
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": ["protocolVersion": 1, "clientCapabilities": [String: Any](),
                       "clientInfo": ["name": "freefall", "version": "0.6.0"]]
        ]
        let newReq: [String: Any] = [
            "jsonrpc": "2.0", "id": 2, "method": "session/new",
            "params": ["cwd": tmpDir.path, "mcpServers": [Any]()]
        ]
        for req in [initReq, newReq] {
            if let data = try? JSONSerialization.data(withJSONObject: req) {
                stdinPipe.fileHandleForWriting.write(data)
                stdinPipe.fileHandleForWriting.write(Data([0x0A]))
            }
        }

        let collected = NSLock()
        var buffer = ""
        var parsed: [ACPModel] = []
        let doneSem = DispatchSemaphore(value: 0)
        let handle = stdoutPipe.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async {
            while true {
                let chunk = handle.availableData
                if chunk.isEmpty { break }
                let text = String(decoding: chunk, as: UTF8.self)
                collected.lock()
                buffer += text
                let models = parseAntigravityACPModels(from: buffer)
                collected.unlock()
                if !models.isEmpty {
                    parsed = models
                    doneSem.signal()
                    break
                }
            }
            doneSem.signal()
        }
        _ = doneSem.wait(timeout: .now() + timeout)
        try? stdinPipe.fileHandleForWriting.close()
        if p.isRunning { p.terminate() }
        return parsed
    }
}
