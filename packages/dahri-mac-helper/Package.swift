// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "DahriMacHelper",
    platforms: [
        .macOS(.v15),
    ],
    products: [
        .library(name: "DahriHelperCore", targets: ["DahriHelperCore"]),
        .executable(name: "DahriHelperCLI", targets: ["DahriHelperCLI"]),
        .executable(name: "MenuBarLauncher", targets: ["MenuBarLauncher"]),
    ],
    dependencies: [],
    targets: [
        .target(
            name: "DahriHelperCore",
            path: "Sources/DahriHelperCore",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("Foundation"),
                .linkedFramework("CoreServices"),
                .linkedFramework("Vision"),
                .linkedFramework("PDFKit"),
                .linkedFramework("CryptoKit"),
                .linkedFramework("ImageIO"),
                .linkedFramework("IOKit"),
            ]
        ),
        .executableTarget(
            name: "DahriHelperCLI",
            dependencies: ["DahriHelperCore"],
            path: "Sources/DahriHelperCLI"
        ),
        .target(
            name: "MenuBarCore",
            path: "Sources/MenuBarCore",
            linkerSettings: [
                .linkedFramework("Foundation"),
            ]
        ),
        .executableTarget(
            name: "MenuBarLauncher",
            dependencies: ["MenuBarCore"],
            path: "Sources/MenuBarLauncher",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("Foundation"),
                .linkedFramework("WebKit"),
                .linkedFramework("UserNotifications"),
                .linkedFramework("ServiceManagement"),
            ]
        ),
        .testTarget(name: "MenuBarLauncherTests", dependencies: ["MenuBarCore", "MenuBarLauncher"]),
        .testTarget(name: "DahriHelperTests", dependencies: ["DahriHelperCore"]),
        .testTarget(
            name: "DahriHelperCLITests",
            dependencies: ["DahriHelperCore"],
            path: "Tests/DahriHelperCLITests"
        ),
    ]
)
