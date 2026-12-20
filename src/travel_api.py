import json
import os
from datetime import date, datetime
from typing import Annotated
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Path, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel

from src.models import BookingStatus, CompositeBookingRequest, Error, OperationStatus, Service, TransferRoute


app = FastAPI(title="Travel Controller")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:4200", "http://127.0.0.1:4200"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Idempotency-Key"],
    expose_headers=["Location"],
)

AVIA = os.getenv("AVIA_URL", "http://avia:8080")
HOTEL = os.getenv("HOTEL_URL", "http://hotel:8000")
TRANSFER = os.getenv("TRANSFER_URL", "http://transfer:8000")
ORCH = os.getenv("ORCH_URL", "http://orch:8000")
BookingId = Annotated[str, Path(pattern=r"^[1-9][0-9]{0,18}$")]
CityQuery = Annotated[str | None, Query(min_length=1, max_length=100)]


class TravelStep(BaseModel):
    service: Service
    status: OperationStatus
    serviceBookingId: str | None = None
    error: Error | None = None


class TravelBooking(BaseModel):
    id: str
    status: BookingStatus
    createdAt: datetime
    updatedAt: datetime
    steps: list[TravelStep]


def forward(base: str, path: str, *, query: dict | None = None,
            body: dict | None = None, post: bool = False, key: UUID | None = None):
    url = base.rstrip("/") + path
    if query:
        url += "?" + urlencode(query)
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if key is not None:
        headers["Idempotency-Key"] = str(key)
    request = Request(url, json.dumps(body).encode() if body is not None else None,
                      headers, method="POST" if post else "GET")
    try:
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            if response.code >= 500:
                raise HTTPException(503, "Upstream service unavailable")
            return response.code, json.load(response)
    except (URLError, OSError, ValueError) as exc:
        raise HTTPException(503, "Upstream service unavailable or returned invalid JSON") from exc


def result_or_error(status: int, payload):
    return JSONResponse(status_code=status, content=payload) if status >= 400 else payload


def booking_result(status: int, payload):
    if status >= 400:
        return result_or_error(status, payload)
    payload["id"] = str(payload["id"])
    for step in payload["steps"]:
        if step.get("serviceBookingId") is not None:
            step["serviceBookingId"] = str(step["serviceBookingId"])
    return payload


@app.get("/api/tickets/cities", response_model=list[str])
def ticket_cities(query: CityQuery = None):
    return result_or_error(*forward(AVIA, "/cities", query={"query": query} if query is not None else None))


@app.get("/api/tickets")
def tickets(origin: Annotated[str, Query(alias="from", min_length=1, max_length=100)],
            destination: Annotated[str, Query(alias="to", min_length=1, max_length=100)]):
    return result_or_error(*forward(AVIA, "/tickets", query={"from": origin, "to": destination}))


@app.get("/api/hotels/cities", response_model=list[str])
def hotel_cities(query: CityQuery = None):
    return result_or_error(*forward(HOTEL, "/cities", query={"query": query} if query is not None else None))


@app.get("/api/hotels")
def hotels(city: Annotated[str, Query(min_length=1, max_length=100)]):
    return result_or_error(*forward(HOTEL, "/hotels", query={"city": city}))


@app.get("/api/hotels/{hotel_id}/rooms")
def rooms(hotel_id: Annotated[int, Path(gt=0, le=2**31 - 1)],
          arrivalDate: AwareDatetime, departureDate: AwareDatetime,
          guestsCount: Annotated[int, Query(ge=1)] = 1):
    return result_or_error(*forward(HOTEL, f"/hotels/{hotel_id}/rooms", query={
        "arrivalDate": arrivalDate.isoformat(), "departureDate": departureDate.isoformat(),
        "guestsCount": guestsCount,
    }))


@app.get("/api/hotels/{hotel_id}/availability", response_model=list[date])
def hotel_availability(
    hotel_id: Annotated[int, Path(gt=0, le=2**31 - 1)],
    startDate: date,
    endDate: date,
    guestsCount: Annotated[int, Query(ge=1)] = 1,
    timezoneName: Annotated[str, Query(max_length=100)] = "UTC",
    arrivalDate: date | None = None,
):
    query = {"startDate": startDate, "endDate": endDate, "guestsCount": guestsCount,
             "timezoneName": timezoneName}
    if arrivalDate is not None:
        query["arrivalDate"] = arrivalDate
    return result_or_error(*forward(HOTEL, f"/hotels/{hotel_id}/availability", query=query))


@app.post("/api/transfers/quote")
def quote(route: TransferRoute):
    return result_or_error(*forward(TRANSFER, "/transfers/quote", body=route.model_dump(mode="json"), post=True))


@app.post("/api/composite-bookings", status_code=202, response_model=TravelBooking,
          response_model_exclude_none=True)
def create(booking: CompositeBookingRequest, response: Response,
           key: Annotated[UUID, Header(alias="Idempotency-Key")]):
    result = booking_result(*forward(ORCH, "/composite-bookings",
                                     body=booking.model_dump(mode="json", exclude_none=True), post=True, key=key))
    if not isinstance(result, Response):
        response.headers["Location"] = f"/api/composite-bookings/{result['id']}"
    return result


@app.get("/api/composite-bookings/{id}", response_model=TravelBooking, response_model_exclude_none=True)
def status(id: BookingId):
    return booking_result(*forward(ORCH, f"/composite-bookings/{id}"))


@app.post("/api/composite-bookings/{id}/cancellation", status_code=202,
          response_model=TravelBooking, response_model_exclude_none=True)
def cancel(id: BookingId):
    return booking_result(*forward(ORCH, f"/composite-bookings/{id}/cancellation", post=True))
