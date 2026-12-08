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
    func testDateOnlyRoundTripDoesNotShiftDay() { for key in ["2026-01-31", "2028-02-29", "2026-12-31"] { XCTAssertEqual(Dates.key(Dates.parse(key)), key) } }
}
