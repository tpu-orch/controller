import json
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from fastapi.testclient import TestClient

from src.travel_api import AVIA, ORCH, TRANSFER, app


KEY = "3534b80e-a3dc-4cce-bd45-5b2ab756dd1d"
ORDER_ID = 2**53 + 1
BOOKINGS = "/api/composite-bookings"


class UpstreamResponse(BytesIO):
    def __init__(self, status, payload):
        super().__init__(json.dumps(payload).encode())
        self.code = status


class ControllerTests(TestCase):
    def setUp(self):
        self.client = TestClient(app)
        upstream = patch("src.travel_api.urlopen")
        self.urlopen = upstream.start()
        self.addCleanup(upstream.stop)

    def test_create_status_and_cancel(self):
        booking = {
            "id": ORDER_ID,
            "status": "IN_PROGRESS",
            "createdAt": "2027-01-10T09:00:00Z",
            "updatedAt": "2027-01-10T09:00:00Z",
            "steps": [{"service": "ticket", "status": "RESERVED", "serviceBookingId": ORDER_ID + 1}],
        }
        self.urlopen.side_effect = [
            UpstreamResponse(202, booking),
            UpstreamResponse(200, {**booking, "status": "COMPLETED"}),
            UpstreamResponse(202, {**booking, "status": "CANCELLATION_IN_PROGRESS"}),
        ]

        created = self.client.post(
            BOOKINGS,
            json={"ticketId": 10},
            headers={"Idempotency-Key": KEY, "Origin": "http://localhost:4200"},
        )
        self.assertEqual(created.status_code, 202)
        location = created.headers["Location"]
        self.assertIn("Location", created.headers["Access-Control-Expose-Headers"])
        self.assertEqual(location, f"{BOOKINGS}/{ORDER_ID}")
        self.assertEqual(created.json()["id"], str(ORDER_ID))
        self.assertEqual(created.json()["steps"][0]["serviceBookingId"], str(ORDER_ID + 1))

        self.assertEqual(self.client.get(location).json()["status"], "COMPLETED")
        cancelled = self.client.post(f"{location}/cancellation")
        self.assertEqual(cancelled.status_code, 202)
        self.assertEqual(cancelled.json()["status"], "CANCELLATION_IN_PROGRESS")

        create, status, cancel = (call.args[0] for call in self.urlopen.call_args_list)
        self.assertEqual(create.get_method(), "POST")
        self.assertEqual(create.full_url, f"{ORCH}/composite-bookings")
        self.assertEqual(create.get_header("Idempotency-key"), KEY)
        self.assertEqual(json.loads(create.data), {"ticketId": 10})
        self.assertEqual(status.full_url, f"{ORCH}/composite-bookings/{ORDER_ID}")
        self.assertEqual(status.get_method(), "GET")
        self.assertEqual(cancel.full_url, f"{ORCH}/composite-bookings/{ORDER_ID}/cancellation")
        self.assertEqual(cancel.get_method(), "POST")
        self.assertIsNone(cancel.data)

    def test_invalid_create_never_reaches_orchestrator(self):
        responses = [
            self.client.post(BOOKINGS, json={"ticketId": 10}),
            self.client.post(BOOKINGS, json={}, headers={"Idempotency-Key": KEY}),
            self.client.post(
                BOOKINGS, json={"ticketId": 10, "insurance": {}}, headers={"Idempotency-Key": KEY}
            ),
        ]
        self.assertEqual([response.status_code for response in responses], [422, 422, 422])
        self.urlopen.assert_not_called()

    def test_orchestrator_conflict_is_forwarded(self):
        payload = {"code": "CONFLICT", "message": "Order cannot be cancelled"}
        self.urlopen.side_effect = HTTPError(
            f"{ORCH}/composite-bookings/42/cancellation",
            409,
            "Conflict",
            {},
            BytesIO(json.dumps(payload).encode()),
        )
        response = self.client.post(f"{BOOKINGS}/42/cancellation")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), payload)

    def test_provider_search_and_unavailable_response(self):
        self.urlopen.side_effect = [
            UpstreamResponse(200, [{"id": 10}]),
            URLError("unavailable"),
        ]
        request = {"from": "Saint Petersburg", "to": "Moscow"}
        result = self.client.get("/api/tickets", params=request)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), [{"id": 10}])
        self.assertEqual(
            self.urlopen.call_args.args[0].full_url,
            f"{AVIA}/tickets?from=Saint+Petersburg&to=Moscow",
        )

        unavailable = self.client.get("/api/hotels", params={"city": "Moscow"})
        self.assertEqual(unavailable.status_code, 503)

    def test_transfer_quote_normalizes_date(self):
        self.urlopen.return_value = UpstreamResponse(200, {"tariffs": []})
        route = {
            "start_datetime": "2027-01-10T12:00:00+03:00",
            "start_latitude": 55.8,
            "start_longitude": 37.6,
            "end_latitude": 55.9,
            "end_longitude": 37.7,
        }
        response = self.client.post("/api/transfers/quote", json=route)
        self.assertEqual(response.status_code, 200)
        request = self.urlopen.call_args.args[0]
        self.assertEqual(request.full_url, f"{TRANSFER}/transfers/quote")
        self.assertEqual(json.loads(request.data), {**route, "start_datetime": "2027-01-10T09:00:00Z"})

    def test_angular_can_send_create_headers(self):
        response = self.client.options(
            BOOKINGS,
            headers={
                "Origin": "http://localhost:4200",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,idempotency-key",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Access-Control-Allow-Origin"], "http://localhost:4200")
