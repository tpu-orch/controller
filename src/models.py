from datetime import UTC
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


Id = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
Latitude = Annotated[float, Field(strict=True, ge=-90, le=90)]
Longitude = Annotated[float, Field(strict=True, ge=-180, le=180)]
Service = Literal["ticket", "hotel", "transfer"]


class Error(BaseModel):
    code: str
    message: str


class BookingStatus(StrEnum):
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    COMPENSATING = "COMPENSATING"
    FAILED = "FAILED"
    PARTIALLY_COMPENSATED = "PARTIALLY_COMPENSATED"
    CANCELLATION_IN_PROGRESS = "CANCELLATION_IN_PROGRESS"
    CANCELLED = "CANCELLED"


class OperationStatus(StrEnum):
    NOT_STARTED = "NOT_STARTED"
    IN_PROGRESS = "IN_PROGRESS"
    RESERVED = "RESERVED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    CANCELLATION_IN_PROGRESS = "CANCELLATION_IN_PROGRESS"
    CANCELLED = "CANCELLED"
    CANCELLATION_FAILED = "CANCELLATION_FAILED"


class HotelSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roomId: Id
    arrivalDate: AwareDatetime
    departureDate: AwareDatetime

    @model_validator(mode="after")
    def check_dates(self):
        self.arrivalDate = self.arrivalDate.astimezone(UTC)
        self.departureDate = self.departureDate.astimezone(UTC)
        if self.departureDate <= self.arrivalDate:
            raise ValueError("departureDate must be later than arrivalDate")
        return self


class TransferRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_datetime: AwareDatetime
    start_latitude: Latitude
    start_longitude: Longitude
    end_latitude: Latitude
    end_longitude: Longitude

    @model_validator(mode="after")
    def normalize_date(self):
        self.start_datetime = self.start_datetime.astimezone(UTC)
        return self


class TransferSelection(TransferRoute):
    tariff_id: Id


class CompositeBookingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticketId: Id | None = None
    hotel: HotelSelection | None = None
    transfer: TransferSelection | None = None

    @model_validator(mode="after")
    def check_components(self):
        if self.ticketId is None and self.hotel is None and self.transfer is None:
            raise ValueError("at least one component is required")
        return self
