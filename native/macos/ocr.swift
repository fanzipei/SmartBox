import Foundation
import Vision
import AVFoundation
import AppKit

// Produce the same local OCR input as the Windows and Linux readers.
if CommandLine.arguments.count == 4 && CommandLine.arguments[1] == "--frame" {
    let asset = AVURLAsset(url: URL(fileURLWithPath: CommandLine.arguments[2]))
    let generator = AVAssetImageGenerator(asset: asset)
    generator.appliesPreferredTrackTransform = true
    generator.maximumSize = CGSize(width: 1800, height: 1800)
    for seconds in [1.5, 0.0] {
        if let frame = try? generator.copyCGImage(at: CMTime(seconds: seconds, preferredTimescale: 600), actualTime: nil),
           let png = NSBitmapImageRep(cgImage: frame).representation(using: .png, properties: [:]) {
            try png.write(to: URL(fileURLWithPath: CommandLine.arguments[3]))
            exit(0)
        }
    }
    exit(1)
}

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
