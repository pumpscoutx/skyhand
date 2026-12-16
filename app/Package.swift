// swift-tools-version: 6.0
// Skyhand macOS client. Builds with Command Line Tools only (no Xcode):
//   swift build && swift test
import Foundation
import PackageDescription

let v5: [SwiftSetting] = [.swiftLanguageMode(.v5)]

// With Command Line Tools only, swift-testing's Testing.framework lives outside
// the default search path. Add it when present (no-op under full Xcode).
let cltFrameworks = "/Library/Developer/CommandLineTools/Library/Developer/Frameworks"
let hasCLTTesting = FileManager.default.fileExists(atPath: cltFrameworks + "/Testing.framework")
// The CLT copy of _Testing_Foundation ships without a module, so the
// Testing+Foundation cross-import overlay is turned off.
let testSwift: [SwiftSetting] = v5 + (hasCLTTesting
    ? [.unsafeFlags(["-F", cltFrameworks, "-Xfrontend", "-disable-cross-import-overlays"])] : [])
let testLink: [LinkerSetting] = hasCLTTesting ? [.unsafeFlags(["-F", cltFrameworks, "-Xlinker", "-rpath", "-Xlinker", cltFrameworks])] : []

let package = Package(
    name: "Skyhand",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "SkyhandCore", targets: ["SkyhandCore"]),
        .library(name: "SkyhandClient", targets: ["SkyhandClient"]),
        .executable(name: "SkyhandApp", targets: ["SkyhandApp"]),
        .executable(name: "skyhand-client", targets: ["skyhand-client"]),
        .executable(name: "FixtureApp", targets: ["FixtureApp"]),
    ],
    targets: [
        // Pure Foundation: protocol, parser, mapping, event planning, kill switch.
        .target(name: "SkyhandCore", swiftSettings: v5),
        // macOS frameworks: capture, audio, executor, input tap, overlay, session.
        .target(
            name: "SkyhandClient",
            dependencies: ["SkyhandCore"],
            swiftSettings: v5,
            linkerSettings: [
                .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("ApplicationServices"),
                .linkedFramework("AppKit"),
                .linkedFramework("Carbon"),
            ]
        ),
        .executableTarget(
            name: "SkyhandApp",
            dependencies: ["SkyhandCore", "SkyhandClient"],
            swiftSettings: v5,
            linkerSettings: [.linkedFramework("Carbon"), .linkedFramework("Security")]
        ),
        .executableTarget(name: "skyhand-client", dependencies: ["SkyhandCore", "SkyhandClient"], swiftSettings: v5),
        .executableTarget(name: "FixtureApp", swiftSettings: v5),
        .testTarget(name: "SkyhandAppTests", dependencies: ["SkyhandApp"], swiftSettings: testSwift, linkerSettings: testLink),
        .testTarget(name: "SkyhandCoreTests", dependencies: ["SkyhandCore"], swiftSettings: testSwift, linkerSettings: testLink),
        .testTarget(
            name: "SkyhandClientTests", dependencies: ["SkyhandCore", "SkyhandClient"],
            swiftSettings: testSwift, linkerSettings: testLink),
    ]
)
