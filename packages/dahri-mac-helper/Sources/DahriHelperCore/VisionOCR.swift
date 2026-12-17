import Foundation
import ImageIO
@preconcurrency import Vision

public enum VisionOCR {
    private struct RecognizedBox {
        let text: String
        let minX: CGFloat
        let midY: CGFloat
        let height: CGFloat
    }

    public static func runNativeOCR(params: [String: Any]) throws -> [String: Any] {
        guard let imagePath = (params["image_path"] as? String) ?? (params["path"] as? String),
              !imagePath.isEmpty else {
            throw RPCError.invalidParams("run_native_ocr requires 'image_path' or 'path'")
        }
        let languages = (params["languages"] as? [String]).flatMap { $0.isEmpty ? nil : $0 }
            ?? ["ko-KR", "en-US"]

        let anchor = try FileOpsEngine.statIdentity(path: imagePath)
        if anchor.isDataless {
            throw RPCError.dataless("Refusing OCR on SF_DATALESS placeholder: \(imagePath)")
        }
        if anchor.entryKind != "file" {
            throw RPCError.invalidParams("run_native_ocr expects a regular image file: \(imagePath)")
        }

        let startNs = DispatchTime.now().uptimeNanoseconds

        let imageURL = URL(fileURLWithPath: imagePath)
        guard let source = CGImageSourceCreateWithURL(imageURL as CFURL, nil),
              let cgImage = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
            throw RPCError.invalidParams("Unable to decode image at path: \(imagePath)")
        }

        return try recognize(cgImage, languages: languages, startNs: startNs)
    }

    public static func recognize(
        _ cgImage: CGImage,
        languages: [String] = ["ko-KR", "en-US"],
        startNs: UInt64 = DispatchTime.now().uptimeNanoseconds
    ) throws -> [String: Any] {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = languages
        request.usesLanguageCorrection = false

        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        do {
            try handler.perform([request])
        } catch {
            throw RPCError.internalError("Vision OCR failed: \(error.localizedDescription)")
        }

        let observations = request.results ?? []
        let boxes: [RecognizedBox] = observations.compactMap { obs in
            guard let top = obs.topCandidates(1).first else { return nil }
            let trimmed = top.string.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return nil }
            let bb = obs.boundingBox
            return RecognizedBox(
                text: trimmed,
                minX: bb.minX,
                midY: bb.midY,
                height: max(bb.height, 0.005)
            )
        }

        // Group observations into visual lines (Vision Y origin is bottom-left: higher midY = higher on page)
        let sortedByY = boxes.sorted { lhs, rhs in
            if lhs.midY != rhs.midY { return lhs.midY > rhs.midY }
            return lhs.minX < rhs.minX
        }

        var lines: [[RecognizedBox]] = []
        for box in sortedByY {
            if let lastIdx = lines.indices.last {
                let ref = lines[lastIdx][0]
                let tolerance = max(min(ref.height, box.height) * 0.55, 0.01)
                if abs(ref.midY - box.midY) <= tolerance {
                    lines[lastIdx].append(box)
                    continue
                }
            }
            lines.append([box])
        }

        let renderedLines: [String] = lines.map { line in
            line.sorted { $0.minX < $1.minX }
                .map(\.text)
                .joined(separator: " ")
        }

        let fullText = renderedLines.joined(separator: "\n")
        let elapsedNs = DispatchTime.now().uptimeNanoseconds &- startNs
        let latencyMs = Int(elapsedNs / 1_000_000)

        return [
            "text": fullText,
            "line_count": renderedLines.count,
            "char_count": fullText.count,
            "latency_ms": latencyMs,
        ]
    }
}
