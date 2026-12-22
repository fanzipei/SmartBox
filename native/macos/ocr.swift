import Foundation
import Vision

// Return results in input order, including a blank entry for an unreadable page.
let pages = CommandLine.arguments.dropFirst().map { path -> String in
    autoreleasepool {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = true
        request.recognitionLanguages = ["zh-Hans", "en-US", "ja"]
        do {
            try VNImageRequestHandler(url: URL(fileURLWithPath: path), options: [:]).perform([request])
            return (request.results ?? []).compactMap {
                $0.topCandidates(1).first?.string
            }.joined(separator: "\n")
        } catch {
            return ""
        }
    }
}
FileHandle.standardOutput.write(try JSONEncoder().encode(pages))
