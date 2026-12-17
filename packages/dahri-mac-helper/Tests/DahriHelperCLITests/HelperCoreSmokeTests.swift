import XCTest
@testable import DahriHelperCore

final class HelperCoreSmokeTests: XCTestCase {
    func testHostGovernorReadsValidBounds() {
        let gov = HostGovernor.read()
        XCTAssertNotNil(gov["ram_total_bytes"] as? Int64)
        XCTAssertNotNil(gov["memory_pressure"] as? String)
        XCTAssertNotNil(gov["thermal_state"] as? String)
    }
}
