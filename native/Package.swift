// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "NewsAgg",
    platforms: [.macOS(.v13)],
    targets: [.executableTarget(name: "NewsAgg", path: "Sources/NewsAgg")]
)
