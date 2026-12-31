from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin


# -------------------- Jobs & Recruitment --------------------


class JobDetails(Base, TimestampMixin):
    __tablename__ = "job_details"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), primary_key=True
    )
    company_name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    department: Mapped[str | None] = mapped_column(String(100), nullable=True)
    employment_type: Mapped[str] = mapped_column(
        String(30), default="full_time", nullable=False, index=True
    )  # full_time | part_time | internship | freelance | temporary | contract
    remote_mode: Mapped[str] = mapped_column(
        String(20), default="onsite", nullable=False, index=True
    )  # onsite | remote | hybrid
    salary_min_bdt: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True, index=True)
    salary_max_bdt: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True, index=True)
    experience_years_min: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    education_req: Mapped[str | None] = mapped_column(String(200), nullable=True)
    skills: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    responsibilities: Mapped[str | None] = mapped_column(Text, nullable=True)
    application_deadline: Mapped[str | None] = mapped_column(String(30), nullable=True)  # ISO date
    application_method: Mapped[str] = mapped_column(
        String(30), default="in_app", nullable=False
    )  # in_app | email | external_url


class CandidateProfile(Base, TimestampMixin):
    __tablename__ = "candidate_profiles"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    headline: Mapped[str | None] = mapped_column(String(180), nullable=True)
    experience_years: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    education: Mapped[str | None] = mapped_column(String(240), nullable=True)
    skills: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # Protected private CV reference — NEVER exposed publicly
    resume_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    expected_salary_bdt: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)


class JobApplication(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "job_applications"
    __table_args__ = (
        UniqueConstraint("listing_id", "applicant_id", name="uq_job_app_listing_applicant"),
    )

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    applicant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cover_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resume_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="submitted", nullable=False, index=True
    )  # submitted | shortlisted | interview | offered | rejected | withdrawn
    interview_at: Mapped[str | None] = mapped_column(String(40), nullable=True)


# -------------------- Property Marketplace --------------------


class PropertyDetails(Base, TimestampMixin):
    __tablename__ = "property_details"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), primary_key=True
    )
    listing_intent: Mapped[str] = mapped_column(
        String(20), default="sale", nullable=False, index=True
    )  # sale | rent
    property_type: Mapped[str] = mapped_column(
        String(30), default="apartment", nullable=False, index=True
    )  # apartment | house | land | commercial | room | office | shop | warehouse
    size_sqft: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    bedrooms: Mapped[int] = mapped_column(Integer, default=0, nullable=False, index=True)
    bathrooms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    floor_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parking_available: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    furnishing: Mapped[str] = mapped_column(
        String(20), default="unfurnished", nullable=False, index=True
    )  # unfurnished | semi_furnished | furnished
    security_deposit_bdt: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    available_from: Mapped[str | None] = mapped_column(String(30), nullable=True)
    amenities: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    ownership_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    floor_plan_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    virtual_tour_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    agent_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class PropertyVisitRequest(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "property_visit_requests"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requester_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    preferred_date: Mapped[str] = mapped_column(String(30), nullable=False)
    preferred_time: Mapped[str | None] = mapped_column(String(30), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False
    )  # pending | confirmed | completed | cancelled


# -------------------- Vehicle Marketplace --------------------


class VehicleDetails(Base, TimestampMixin):
    __tablename__ = "vehicle_details"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), primary_key=True
    )
    vehicle_type: Mapped[str] = mapped_column(
        String(30), default="car", nullable=False, index=True
    )  # car | motorcycle | commercial | bicycle | truck | bus | boat
    model_year: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    mileage_km: Mapped[int] = mapped_column(Integer, default=0, nullable=False, index=True)
    fuel_type: Mapped[str] = mapped_column(
        String(20), default="petrol", nullable=False, index=True
    )  # petrol | octane | diesel | cng | hybrid | electric
    transmission: Mapped[str] = mapped_column(
        String(20), default="automatic", nullable=False, index=True
    )  # automatic | manual
    engine_cc: Mapped[int | None] = mapped_column(Integer, nullable=True)
    registration_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    registration_location: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ownership_type: Mapped[str] = mapped_column(
        String(30), default="first_owner", nullable=False
    )  # first_owner | second_owner | reconditioned | dealer
    documents_status: Mapped[str] = mapped_column(
        String(30), default="up_to_date", nullable=False
    )  # up_to_date | pending_renewal | incomplete
    color: Mapped[str | None] = mapped_column(String(40), nullable=True)


class VehicleInspectionRequest(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "vehicle_inspection_requests"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seller_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requester_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    preferred_date: Mapped[str] = mapped_column(String(30), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False
    )  # pending | confirmed | completed | cancelled


# -------------------- Service Marketplace --------------------


class ServiceDetails(Base, TimestampMixin):
    __tablename__ = "service_details"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), primary_key=True
    )
    service_name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    service_area: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    starting_price_bdt: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True, index=True)
    experience_years: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    availability_schedule: Mapped[str | None] = mapped_column(String(200), nullable=True)
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    portfolio_urls: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    packages: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)


class ServiceAppointment(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "service_appointments"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    preferred_date: Mapped[str] = mapped_column(String(30), nullable=False)
    preferred_time: Mapped[str | None] = mapped_column(String(30), nullable=True)
    package_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False
    )  # pending | confirmed | completed | cancelled
