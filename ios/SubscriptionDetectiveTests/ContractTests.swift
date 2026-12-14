import XCTest
@testable import SubscriptionDetective

final class ContractTests: XCTestCase {
    func testMoneyDecodesDecimalStringsExactly() throws {
        let value = try JSONDecoder().decode(Money.self, from: Data("\"12345.67\"".utf8))
        XCTAssertEqual(value.value, Decimal(string: "12345.67"))
        XCTAssertEqual(value.formatted, "$12,345.67")
        XCTAssertEqual(try JSONDecoder().decode(Money.self, from: Data("15.49".utf8)).value, Decimal(string: "15.49"))
        XCTAssertThrowsError(try JSONDecoder().decode(Money.self, from: Data("\"not money\"".utf8)))
    }
    @MainActor func testServerAddressRejectsInsecureRemoteCredentialsAndPaths() throws {
        XCTAssertEqual(try APIClient.validate("http://127.0.0.1:8000").port, 8000)
        XCTAssertEqual(try APIClient.validate("https://api.example.com").host, "api.example.com")
        for address in ["http://example.com", "https://user:secret@example.com", "https://example.com/api", "https://example.com?key=x", "file:///tmp/test"] { XCTAssertThrowsError(try APIClient.validate(address), address) }
    }
    @MainActor func testBackendSubscriptionContract() throws {
        let client = APIClient(address: APIClient.defaultAddress)
        let json = #"{"id":1,"name":"Netflix","cost":"15.49","billing_cycle":"monthly","category":"Entertainment","next_payment":"2026-01-31","notes":null,"monthly_cost":"15.49","annual_cost":"185.88"}"#
        let sub = try client.decoder.decode(Subscription.self, from: Data(json.utf8))
        XCTAssertEqual(sub.nextPayment, "2026-01-31")
        XCTAssertEqual(sub.monthlyCost.value, Decimal(string: "15.49"))
        XCTAssertEqual(sub.billingCycle, "monthly")
        XCTAssertNil(sub.notes)
    }
    @MainActor func testEmailEvidenceDecodesLinks() throws {
        let client = APIClient(address: APIClient.defaultAddress)
        let json = #"{"date":"2026-11-15","sender":"Netflix","subject":"Your receipt","message_id":"a@b.com","link":"https://mail.google.com/mail/u/?authuser=me%40gmail.com#search/rfc822msgid%3Aa%40b.com","mail_app_link":"message://%3Ca%40b.com%3E"}"#
        let mail = try client.decoder.decode(EmailEvidence.self, from: Data(json.utf8))
        XCTAssertEqual(mail.messageId, "a@b.com")
        XCTAssertEqual(mail.link?.host, "mail.google.com")
        XCTAssertEqual(mail.mailAppLink?.scheme, "message")
        let old = try client.decoder.decode(EmailEvidence.self, from: Data(#"{"date":"2026-11-15","sender":"Netflix","subject":"Your receipt","link":null}"#.utf8))
        XCTAssertNil(old.link); XCTAssertNil(old.mailAppLink)
    }
    @MainActor func testScanStatusContract() throws {
        let client = APIClient(address: APIClient.defaultAddress)
        let running = try client.decoder.decode(ScanStatus.self, from: Data(#"{"state":"running","stage":"Downloading emails","done":12,"total":300,"seconds":95,"error":"","result":null}"#.utf8))
        XCTAssertEqual(running.state, "running"); XCTAssertEqual(running.total, 300); XCTAssertNil(running.result)
        let done = try client.decoder.decode(ScanStatus.self, from: Data(#"{"state":"done","stage":"","done":0,"total":0,"seconds":410,"error":"","result":{"emails_checked":5,"since":"2025-12-06","suggestions":[],"ai_check":{"model":"qwen3:4b","checked":3,"skipped":"","rejected":[{"date":"2026-11-30","sender":"Spotify","subject":"Start your free trial","kind":"promotion","reason":"An ad."}]}}}"#.utf8))
        XCTAssertEqual(done.result?.emailsChecked, 5); XCTAssertEqual(done.result?.aiCheck?.rejected.count, 1)
        let none = try client.decoder.decode(ScanStatus.self, from: Data(#"{"state":"none"}"#.utf8))
        XCTAssertEqual(none.state, "none")
    }
    @MainActor func testSubscriptionTrialContract() throws {
        let client = APIClient(address: APIClient.defaultAddress)
        let json = #"{"id":2,"name":"Duolingo","cost":"12.99","billing_cycle":"monthly","category":"Education","next_payment":"2026-12-20","trial_ends":"2026-12-20","notes":null,"monthly_cost":"12.99","annual_cost":"155.88"}"#
        XCTAssertEqual(try client.decoder.decode(Subscription.self, from: Data(json.utf8)).trialEnds, "2026-12-20")
    }
    @MainActor func testTrialDaysLeft() throws {
        let client = APIClient(address: APIClient.defaultAddress)
        let json = #"{"id":2,"name":"Duolingo","cost":"12.99","billing_cycle":"monthly","category":"Education","next_payment":"2026-12-20","trial_ends":"2026-12-20","notes":null,"monthly_cost":"12.99","annual_cost":"155.88"}"#
        let sub = try client.decoder.decode(Subscription.self, from: Data(json.utf8))
        XCTAssertEqual(sub.trialDaysLeft(today: Dates.parse("2026-12-14")), 6)
        XCTAssertEqual(sub.trialDaysLeft(today: Dates.parse("2026-12-20")), 0)        // still a trial on its last day
        XCTAssertNil(sub.trialDaysLeft(today: Dates.parse("2026-12-21")))             // over: a paid plan now
        XCTAssertEqual(Subscription.trialCountdown(1), "Trial ends tomorrow")
    }
    func testDateOnlyRoundTripDoesNotShiftDay() { for key in ["2026-01-31", "2028-02-29", "2026-12-31"] { XCTAssertEqual(Dates.key(Dates.parse(key)), key) } }
}
