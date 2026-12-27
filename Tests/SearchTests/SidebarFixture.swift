import Foundation
@testable import Search

/// These gestures target specific rows. A new window can restore the last
/// test's tabs from the shared space even when given a new WindowRecord.
@MainActor
func emptySidebarBrowser() -> Browser {
    var record = WindowRecord()
    record.rows[record.space.uuidString] = Session.Shape(tabs: [], active: -1)
    return Browser(record: record)
}
