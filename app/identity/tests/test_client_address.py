from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from app.identity.services.client_address import client_address

PROXY_ADDRESS = "10.0.0.5"


@override_settings(CLIENT_ADDRESS_HEADER="HTTP_CF_CONNECTING_IP")
class HostedClientAddressTests(SimpleTestCase):
    def address(self, **headers: str) -> str:
        return client_address(RequestFactory().get("/", REMOTE_ADDR=PROXY_ADDRESS, **headers))

    def test_uses_the_visitor_address_reported_by_the_hosting_edge(self) -> None:
        self.assertEqual(self.address(HTTP_CF_CONNECTING_IP="203.0.113.7"), "203.0.113.7")

    def test_ignores_the_forwarded_chain_that_visitors_can_forge(self) -> None:
        self.assertEqual(self.address(HTTP_X_FORWARDED_FOR="198.51.100.9"), PROXY_ADDRESS)

    def test_malformed_address_falls_back_to_the_connection(self) -> None:
        self.assertEqual(self.address(HTTP_CF_CONNECTING_IP="not-an-address"), PROXY_ADDRESS)

    def test_one_ipv6_network_shares_an_allowance(self) -> None:
        # A single subscriber controls a whole /64, so rotating inside it must not help.
        first = self.address(HTTP_CF_CONNECTING_IP="2001:db8:1:2::1")
        self.assertEqual(first, self.address(HTTP_CF_CONNECTING_IP="2001:db8:1:2:ffff::9"))
        self.assertNotEqual(first, self.address(HTTP_CF_CONNECTING_IP="2001:db8:1:3::1"))

    def test_ipv4_visitors_written_as_ipv6_keep_separate_allowances(self) -> None:
        self.assertEqual(self.address(HTTP_CF_CONNECTING_IP="::ffff:203.0.113.7"), "203.0.113.7")


class LocalClientAddressTests(SimpleTestCase):
    def test_edge_header_is_untrusted_without_the_hosting_opt_in(self) -> None:
        request = RequestFactory().get(
            "/", REMOTE_ADDR="127.0.0.1", HTTP_CF_CONNECTING_IP="203.0.113.7"
        )
        self.assertEqual(client_address(request), "127.0.0.1")


@override_settings(CLIENT_ADDRESS_HEADER="HTTP_CF_CONNECTING_IP")
class SharedProxyLimitTests(TestCase):
    def login(self, attempt: int, visitor: str) -> int:
        return (
            APIClient()
            .post(
                "/api/v1/auth/login/",
                {"email": f"visitor{attempt}@example.com", "password": "Wrong phrase"},
                format="json",
                REMOTE_ADDR=PROXY_ADDRESS,
                HTTP_CF_CONNECTING_IP=visitor,
            )
            .status_code
        )

    def test_one_visitor_cannot_use_up_the_sign_in_attempts_of_another(self) -> None:
        for attempt in range(30):
            self.assertEqual(self.login(attempt, "203.0.113.7"), 401)
        self.assertEqual(self.login(30, "203.0.113.7"), 429)
        self.assertEqual(self.login(31, "198.51.100.9"), 401)
