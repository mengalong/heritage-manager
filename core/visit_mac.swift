import AppKit
import CryptoKit
import ImageIO
import Vision

func send(_ value: Any) throws {
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject:value))
}

func error(_ message: String) -> NSError {
    NSError(domain:"文博足迹",code:1,userInfo:[NSLocalizedDescriptionKey:message])
}

func identity(_ url: URL) throws -> [String] {
    let attributes = try FileManager.default.attributesOfItem(atPath:url.path)
    guard attributes[.type] as? FileAttributeType == .typeRegular else { throw error("源文件已变更") }
    return [.systemNumber,.systemFileNumber,.size,.modificationDate].map {
        String(describing:attributes[$0] ?? "")
    }
}

func trash(_ filename: String, digest: String) throws {
    let url = URL(fileURLWithPath:filename)
    let before = try identity(url)
    let file = try FileHandle(forReadingFrom:url)
    defer { try? file.close() }
    var hash = SHA256()
    while let bytes = try file.read(upToCount:1024 * 1024), !bytes.isEmpty { hash.update(data:bytes) }
    guard hash.finalize().map({String(format:"%02x",$0)}).joined() == digest,
          try identity(url) == before else { throw error("源文件内容已变更，保留原文件") }
    try FileManager.default.trashItem(at:url,resultingItemURL:nil)
}

func vision(_ filename: String) throws -> (String,Double,VNFeaturePrintObservation?) {
    guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath:filename) as CFURL,nil),
          let image = CGImageSourceCreateThumbnailAtIndex(source,0,[
              kCGImageSourceCreateThumbnailFromImageAlways:true,
              kCGImageSourceCreateThumbnailWithTransform:true,
              kCGImageSourceThumbnailMaxPixelSize:1800
          ] as CFDictionary) else { throw error("无法读取图片") }
    let ocr = VNRecognizeTextRequest()
    ocr.recognitionLevel = .accurate
    let supported = try ocr.supportedRecognitionLanguages()
    ocr.recognitionLanguages = ["zh-Hans","zh-Hant","en-US"].filter { supported.contains($0) }
    let feature = VNGenerateImageFeaturePrintRequest()
    try VNImageRequestHandler(cgImage:image).perform([ocr,feature])
    let lines = ocr.results?.compactMap { $0.topCandidates(1).first } ?? []
    let confidence = lines.isEmpty ? 0 : lines.reduce(0.0) { $0 + Double($1.confidence) } / Double(lines.count)
    return (lines.map { $0.string }.joined(separator:"\n"),confidence,feature.results?.first)
}

do {
    let args = CommandLine.arguments
    switch args[1] {
    case "choose":
        NSApplication.shared.setActivationPolicy(.accessory)
        NSApplication.shared.activate(ignoringOtherApps:true)
        let panel = NSOpenPanel()
        panel.title = "选择参观照片目录"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        let selection = panel.runModal() == .OK ? panel.url?.path : nil
        try send(["path":selection ?? ""])
    case "trash":
        try trash(args[2],digest:args[3])
        try send(["ok":true])
    case "vision":
        let data = FileHandle.standardInput.readDataToEndOfFile()
        let filenames = try JSONDecoder().decode([String].self,from:data)
        var recent: [(Int,VNFeaturePrintObservation)] = []
        for (index,filename) in filenames.enumerated() {
            do {
                let (text,confidence,feature) = try vision(filename)
                var matches: [[String:Any]] = []
                if let feature {
                    for (previous,reference) in recent where index-previous <= 4 {
                        var distance: Float = 0
                        try feature.computeDistance(&distance,to:reference)
                        if distance.isFinite { matches.append(["index":previous,"distance":distance]) }
                    }
                    recent.append((index,feature))
                    recent.removeAll { index-$0.0 >= 4 }
                }
                try send(["index":index,"text":text,"confidence":confidence,"matches":matches])
            } catch {
                try send(["index":index,"error":error.localizedDescription])
            }
            FileHandle.standardOutput.write(Data([10]))
        }
    default:
        throw error("未知的本机操作")
    }
} catch {
    FileHandle.standardError.write(Data(error.localizedDescription.utf8))
    exit(1)
}
