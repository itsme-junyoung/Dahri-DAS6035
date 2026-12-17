import AppKit
import Foundation
import PDFKit

public enum PdfExtractor {
    private static func openDocument(params: [String: Any]) throws -> PDFDocument {
        guard let pdfPath = (params["pdf_path"] as? String) ?? (params["path"] as? String),
              !pdfPath.isEmpty else {
            throw RPCError.invalidParams("extract_pdf_text requires 'pdf_path' or 'path'")
        }
        let anchor = try FileOpsEngine.statIdentity(path: pdfPath)
        if anchor.isDataless {
            throw RPCError.dataless("Refusing PDF extraction on SF_DATALESS placeholder: \(pdfPath)")
        }

        let url = URL(fileURLWithPath: pdfPath)
        guard let document = PDFDocument(url: url) else {
            throw RPCError.invalidParams("Unable to open PDF document: \(pdfPath)")
        }

        return document
    }

    public static func renderFirstPage(params: [String: Any]) throws -> [String: Any] {
        let document = try openDocument(params: params)
        guard let page = document.page(at: 0) else {
            throw RPCError.invalidParams("PDF 첫 장을 읽을 수 없어요.")
        }
        let thumbnail = page.thumbnail(of: CGSize(width: 1280, height: 1280), for: .cropBox)
        guard let image = thumbnail.cgImage(forProposedRect: nil, context: nil, hints: nil),
              max(image.width, image.height) <= 1280,
              let jpeg = NSBitmapImageRep(cgImage: image).representation(
                  using: .jpeg, properties: [.compressionFactor: 0.85]) else {
            throw RPCError.invalidParams("PDF 첫 장을 변환할 수 없어요.")
        }
        let recognized = try VisionOCR.recognize(image)
        return ["text": recognized["text"] as? String ?? "", "jpeg": jpeg.base64EncodedString()]
    }

    public static func extractPDFText(params: [String: Any]) throws -> [String: Any] {
        let document = try openDocument(params: params)
        let maxPages: Int
        if let n = params["max_pages"] as? Int, n > 0 {
            maxPages = n
        } else if let n = (params["max_pages"] as? NSNumber)?.intValue, n > 0 {
            maxPages = n
        } else {
            maxPages = 10
        }

        let pageCount = document.pageCount
        let limit = min(pageCount, maxPages)
        var chunks: [String] = []
        chunks.reserveCapacity(limit)

        for idx in 0..<limit {
            if let page = document.page(at: idx), let pageText = page.string {
                let trimmed = pageText.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty {
                    chunks.append(trimmed)
                }
            }
        }

        let combined = chunks.joined(separator: "\n")
        let isImageOnly = (pageCount > 0) && combined.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty

        return [
            "text": combined,
            "page_count": pageCount,
            "is_image_only": isImageOnly,
        ]
    }
}
