import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// `open "X"` where X is an app's name written a little differently. Only
/// spacing, case, accents, hyphens or apostrophes differ ("text edit"): the
/// app opens. Misspelled or misheard ("Calculatr", "goole chrome"): nothing
/// opens, and the refusal carries one guess, `open_not_found:
/// did_you_mean=<name>`, which the brain turns into "did you mean …?" (an
/// instant open) or a bounded recovery turn (a planner task):
/// `dispatch.did_you_mean`, suite case real-109.
@Suite struct OpenGuessTests {
    static let modes = [InputMode.dryRun, .background, .drive]

    /// Metadata only. The test bundles contain no executable.
    @discardableResult
    private func writeApp(in directory: URL, name: String, id: String = "example.\(UUID().uuidString)") throws -> URL {
        let url = directory.appendingPathComponent("\(name).app")
        let contents = url.appendingPathComponent("Contents")
        try FileManager.default.createDirectory(at: contents, withIntermediateDirectories: true)
        let info = ["CFBundleIdentifier": id, "CFBundlePackageType": "APPL"]
        try PropertyListSerialization.data(fromPropertyList: info, format: .xml, options: 0)
            .write(to: contents.appendingPathComponent("Info.plist"))
        return url
    }

    /// A folder of its own holding these apps, removed after `body`.
    private func withApps(_ names: [String], _ body: (URL) throws -> Void) throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        for name in names { try writeApp(in: dir, name: name) }
        try body(dir)
    }

    private final class Opened { var names: [String] = [] }

    /// What `open "query"` answers, and the apps it opened.
    private func open(_ query: String, in dirs: URL..., mode: InputMode = .drive,
                      target: String? = nil) -> (error: String?, opened: [String]) {
        let ex = Executor(mode: mode, targetApp: target, poster: RecordingPoster())
        let folders = dirs.map(\.path)
        ex.resolveOpen = { try ApplicationNames.find($0, directories: folders) }
        let opened = Opened()
        ex.performOpen = { target, _ in
            if case .app(let path) = target {
                opened.names.append(URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent)
            }
            return nil
        }
        ex.runningPID = { _ in nil }
        return (ex.open(query).error, opened.names)
    }

    private func guess(_ name: String) -> String { "open_not_found: did_you_mean=\(name)" }

    // MARK: - Only spacing, case or punctuation differ: it opens

    @Test func aNameThatDiffersOnlyInSpacingCaseOrPunctuationOpens() throws {
        try withApps(["TextEdit", "Freeform", "VoiceOver Utility", "Baldur's Gate", "Wi-Fi Explorer", "Café Timer"]) { dir in
            for (query, app) in [("text edit", "TextEdit"), ("free form", "Freeform"), ("Text-Edit", "TextEdit"),
                                 ("text_edit", "TextEdit"), ("text edit.app", "TextEdit"),
                                 ("voice over utility", "VoiceOver Utility"), ("baldurs gate", "Baldur's Gate"),
                                 ("Baldur’s Gate", "Baldur's Gate"), ("wifi explorer", "Wi-Fi Explorer"),
                                 ("cafe timer", "Café Timer")] {
                for mode in Self.modes {
                    let out = open(query, in: dir, mode: mode)
                    #expect(out.error == nil, "\(mode) open \(query)")
                    #expect(out.opened == (mode == .dryRun ? [] : [app]), "\(mode) open \(query)")
                }
            }
        }
    }

    @Test func aFileLikeNameNeverCollapsesIntoAnApp() throws {
        try withApps(["Index HTML", "NotesTxt", "Notes", "Mail", "Keynote", "TextEdit", "Calculator"]) { dir in
            for query in ["index.html", "notes.txt", "notes.c", "mail.h", "keynote.h", "textedit.c", "calculator.py"] {
                let out = open(query, in: dir)
                #expect(out.error == "open_not_found", "open \(query)")
                #expect(out.opened.isEmpty, "open \(query)")
            }
        }
    }

    @Test func aNormalizedNameNeedsFourLettersOrDigits() throws {
        try withApps(["A-B C", "AB-CD"]) { dir in
            #expect(open("abc", in: dir).error == "open_not_found")
            #expect(open("ab cd", in: dir).opened == ["AB-CD"])
        }
    }

    @Test func aNormalizedNameComesBeforeAWholeWordMatch() throws {
        try withApps(["PhotoLab", "Pro Photo Lab"]) { dir in
            #expect(open("photo lab", in: dir).opened == ["PhotoLab"])
            #expect(open("lab", in: dir).opened == ["Pro Photo Lab"])
        }
    }

    // MARK: - Misspelled or misheard: one guess, never opened

    @Test func aMisspelledOrMisheardNameOpensNothingAndCarriesOneGuess() throws {
        try withApps(["Calculator", "Google Chrome", "Visual Studio Code", "Notes", "Safari"]) { dir in
            for (query, app) in [("Calculatr", "Calculator"), ("calculater", "Calculator"), ("goole chrome", "Google Chrome"),
                                 ("Visual Studo Code", "Visual Studio Code"), ("Safar", "Safari"), ("nodes", "Notes"),
                                 ("Ntoes", "Notes"), ("Calcltor", "Calculator")] {
                for mode in Self.modes {
                    let out = open(query, in: dir, mode: mode)
                    #expect(out.error == guess(app), "\(mode) open \(query)")
                    #expect(out.opened.isEmpty, "\(mode) open \(query) must not open a guess")
                }
            }
        }
    }

    @Test func noGuessWhenNothingIsCloseOrTwoAppsAreEquallyClose() throws {
        try withApps(["Notes", "Nodes", "Calculator", "Maps"]) { dir in
            // Far from every app; one letter from two apps; too short; three
            // letters; another first letter; two edits in a short name; paths.
            for query in ["Zebra Paint", "Nores", "x", "Map", "Kalculator", "Mpas s", "~/Calculatr", "Folder/Calculatr"] {
                let out = open(query, in: dir)
                #expect(out.error == "open_not_found", "open \(query)")
                #expect(out.opened.isEmpty)
            }
        }
    }

    @Test func privateModeNeverCarriesAGuess() throws {
        try withApps(["Calculator", "Notes"]) { dir in
            for mode in Self.modes {
                for query in ["Calculatr", "Ntoes"] {  // close to the shared app; close to another
                    let out = open(query, in: dir, mode: mode, target: "Calculator")
                    #expect(out.error == "open_not_found", "\(mode) open \(query)")
                    #expect(out.opened.isEmpty)
                }
            }
        }
    }

    // MARK: - A tier that found two apps ends the lookup

    @Test func noGuessAfterAnAmbiguousExactName() throws {
        try withApps(["Notes", "Nodes"]) { one in
            try withApps(["Notes"]) { two in
                #expect(open("Notes", in: one, two).error == "open_not_found")
            }
        }
    }

    @Test func noGuessAfterAnAmbiguousAlias() throws {
        // "vscode" stands for Visual Studio Code, here twice; VSCodec is close.
        try withApps(["Visual Studio Code", "VSCodec"]) { one in
            try withApps(["Visual Studio Code"]) { two in
                #expect(open("vscode", in: one, two).error == "open_not_found")
                #expect(open("vscode", in: two).opened == ["Visual Studio Code"])
            }
        }
    }

    @Test func noGuessAfterAnAmbiguousNormalizedName() throws {
        try withApps(["TextEdit", "Text-Edit", "Text Edits"]) { dir in
            let out = open("text edit", in: dir)
            #expect(out.error == "open_not_found")
            #expect(out.opened.isEmpty)
        }
    }

    @Test func noGuessAfterAnAmbiguousWholeWord() throws {
        try withApps(["Alpha Paint", "Beta Paint", "Paints"]) { dir in
            #expect(open("Paint", in: dir).error == "open_not_found")
        }
    }

    @Test func noGuessAfterAnAmbiguousSpotlightName() throws {
        try withApps(["Faraday"]) { dir in
            try withApps(["Farady"]) { one in
                try withApps(["Farady"]) { two in
                    let deep = [one, two].map { $0.appendingPathComponent("Farady.app") }
                    try #expect(ApplicationNames.find("Farady", directories: [dir.path], search: { _ in deep }) == nil)
                    #expect(throws: ApplicationNames.DidYouMean(name: "Faraday")) {
                        try ApplicationNames.find("Farady", directories: [dir.path])
                    }
                }
            }
        }
    }

    // MARK: - Copies, and names safe to send

    @Test func copiesOfOneAppAreOneGuess() throws {
        try withApps(["Calculator"]) { one in
            try withApps(["Calculator"]) { two in
                #expect(open("Calculatr", in: one, two).error == guess("Calculator"))
            }
        }
        try withApps([]) { dir in  // one bundle id under two file names, equally close
            try writeApp(in: dir, name: "Painter", id: "example.paint")
            try writeApp(in: dir, name: "Paintex", id: "example.paint")
            #expect(open("Paintez", in: dir).error == guess("Painter"))
            try writeApp(in: dir, name: "Painted", id: "example.other")
            #expect(open("Paintez", in: dir).error == "open_not_found")
        }
    }

    @Test func theGuessedNameIsCleanAndOpensTheApp() throws {
        // An invisible mark (WhatsApp's file name has one), a newline, quotes.
        for (file, shown, typo) in [("\u{200E}WhatsApp", "WhatsApp", "Whatsapo"), ("Line\nBreaker", "LineBreaker", "Line Breakr"),
                                    ("The \"Best\" App", "The Best App", "The Bst App"), ("“Quoted” One", "Quoted One", "Quotd One")] {
            try withApps([file]) { dir in
                #expect(open(typo, in: dir).error == guess(shown), "open \(typo)")
                #expect(open(shown, in: dir).opened == [file], "the guess \(shown) opens the app")
            }
        }
        // 80 characters is the most the brain reads: a longer name would be
        // cut and open nothing.
        let long = String(repeating: "a", count: 80)
        try withApps([long]) { #expect(open(long + "b", in: $0).error == guess(long)) }
        try withApps([long + "c"]) { #expect(open(long + "b", in: $0).error == "open_not_found") }
        // Read as a link or path, never as an app's name.
        try withApps(["Mailto:me"]) { #expect(open("Mailtome", in: $0).error == "open_not_found") }
    }

    @Test func theEditDistance() {
        func d(_ a: String, _ b: String, _ limit: Int) -> Int? { ApplicationNames.distance(Array(a), Array(b), atMost: limit) }
        #expect(d("calculatr", "calculator", 2) == 1)
        #expect(d("ab", "ba", 1) == 1)  // a swap of neighbours is one edit
        #expect(d("abc", "abc", 1) == 0)
        #expect(d("abcdef", "ghijkl", 2) == nil)
        #expect(d("abc", "abcdef", 2) == nil)
    }
}
