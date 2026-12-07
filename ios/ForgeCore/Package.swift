// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "ForgeCore",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [.library(name: "ForgeCore", targets: ["ForgeCore"])],
    targets: [
        .target(name: "ForgeCore", swiftSettings: [.swiftLanguageMode(.v5)]),
        .testTarget(
            name: "ForgeCoreTests",
            dependencies: ["ForgeCore"],
            resources: [.copy("Fixtures")],
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
    ]
)
