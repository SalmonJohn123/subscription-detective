import XCTest

final class AppFlowTests: XCTestCase {
    @MainActor func testRegistrationCRUDAndNavigationAgainstLocalAPI() throws {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-ui-testing"]
        app.launch()
        XCTAssertTrue(app.buttons["toggleRegister"].waitForExistence(timeout: 20))
        app.buttons["toggleRegister"].tap()
        let username = "ios_" + UUID().uuidString.prefix(8).lowercased()
        app.textFields["username"].tap(); app.textFields["username"].typeText(username)
        app.secureTextFields["password"].tap(); app.secureTextFields["password"].typeText("LocalTest-2026!")
        app.swipeUp()
        app.buttons["authenticate"].tap()
        XCTAssertTrue(app.buttons["addPlan"].waitForExistence(timeout: 20))
        capture(app, "01-home-empty")
        app.buttons["addPlan"].tap()
        XCTAssertTrue(app.textFields["serviceName"].waitForExistence(timeout: 5))
        app.textFields["serviceName"].tap(); app.textFields["serviceName"].typeText("Netflix")
        app.textFields["planAmount"].tap(); app.textFields["planAmount"].typeText("15.49")
        app.swipeUp()
        app.buttons["saveSubscription"].tap()
        XCTAssertTrue(app.buttons["tabPlans"].waitForExistence(timeout: 10))
        app.buttons["tabPlans"].tap()
        XCTAssertTrue(app.buttons["plan-Netflix"].waitForExistence(timeout: 10))
        capture(app, "02-plans")
        app.buttons["plan-Netflix"].tap()
        XCTAssertTrue(app.buttons["editSubscription"].waitForExistence(timeout: 5))
        capture(app, "03-detail")
        app.swipeUp()
        app.buttons["editSubscription"].tap()
        let amount = app.textFields["planAmount"]
        XCTAssertTrue(amount.waitForExistence(timeout: 15)); amount.tap()
        amount.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 5) + "19.99")
        app.swipeUp(); app.buttons["saveSubscription"].tap()
        XCTAssertTrue(app.staticTexts["$19.99"].waitForExistence(timeout: 10))
        app.swipeUp(); app.buttons["removeSubscription"].tap(); app.buttons["Remove plan"].tap()
        XCTAssertTrue(app.buttons["tabCalendar"].waitForExistence(timeout: 10))
        app.buttons["tabCalendar"].tap(); capture(app, "04-calendar")
        XCTAssertTrue(app.buttons["appleCalendarSync"].waitForExistence(timeout: 10))
        app.buttons["appleCalendarSync"].tap()
        XCTAssertTrue(app.buttons["enableCalendarSync"].waitForExistence(timeout: 10))
        capture(app, "06-apple-calendar-sync")
        // Permission is deliberately left to the user; tests never grant access
        // to their calendars or create real Calendar events.
        app.buttons["Done"].tap()
        app.buttons["tabInsights"].tap(); capture(app, "05-insights")
        app.buttons["Settings"].tap()
        app.swipeUp()
        if !app.buttons["signOut"].isHittable { app.swipeUp() }
        XCTAssertTrue(app.buttons["signOut"].waitForExistence(timeout: 15))
        app.buttons["signOut"].tap()
        XCTAssertTrue(app.buttons["authenticate"].waitForExistence(timeout: 10))
        app.textFields["username"].tap(); app.textFields["username"].typeText(username)
        app.secureTextFields["password"].tap(); app.secureTextFields["password"].typeText("LocalTest-2026!")
        app.swipeUp(); app.buttons["authenticate"].tap()
        XCTAssertTrue(app.buttons["addPlan"].waitForExistence(timeout: 15))
    }
    @MainActor private func capture(_ app: XCUIApplication, _ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot()); attachment.name = name; attachment.lifetime = .keepAlways; add(attachment)
    }
}
