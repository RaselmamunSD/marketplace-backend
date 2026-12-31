from pydantic import BaseModel, Field


# -------------------- Jobs --------------------


class JobDetailsUpsert(BaseModel):
    company_name: str = Field(min_length=2, max_length=160)
    department: str | None = Field(default=None, max_length=100)
    employment_type: str = Field(
        default="full_time",
        pattern="^(full_time|part_time|internship|freelance|temporary|contract)$",
    )
    remote_mode: str = Field(default="onsite", pattern="^(onsite|remote|hybrid)$")
    salary_min_bdt: float | None = Field(default=None, ge=0)
    salary_max_bdt: float | None = Field(default=None, ge=0)
    experience_years_min: int = Field(default=0, ge=0, le=50)
    education_req: str | None = Field(default=None, max_length=200)
    skills: list[str] = Field(default_factory=list, max_length=30)
    responsibilities: str | None = Field(default=None, max_length=4000)
    application_deadline: str | None = Field(default=None, max_length=30)
    application_method: str = Field(default="in_app", pattern="^(in_app|email|external_url)$")


class CandidateProfileUpsert(BaseModel):
    headline: str | None = Field(default=None, max_length=180)
    experience_years: int = Field(default=0, ge=0, le=60)
    education: str | None = Field(default=None, max_length=240)
    skills: list[str] = Field(default_factory=list, max_length=30)
    resume_url: str | None = Field(default=None, max_length=500)
    expected_salary_bdt: float | None = Field(default=None, ge=0)


class JobApplicationCreate(BaseModel):
    cover_note: str | None = Field(default=None, max_length=2000)
    resume_url: str | None = Field(default=None, max_length=500)


class JobApplicationStatusUpdate(BaseModel):
    status: str = Field(
        pattern="^(submitted|shortlisted|interview|offered|rejected|withdrawn)$"
    )
    interview_at: str | None = Field(default=None, max_length=40)


# -------------------- Property --------------------


class PropertyDetailsUpsert(BaseModel):
    listing_intent: str = Field(default="sale", pattern="^(sale|rent)$")
    property_type: str = Field(
        default="apartment",
        pattern="^(apartment|house|land|commercial|room|office|shop|warehouse)$",
    )
    size_sqft: float | None = Field(default=None, gt=0)
    bedrooms: int = Field(default=0, ge=0, le=30)
    bathrooms: int = Field(default=0, ge=0, le=30)
    floor_number: int | None = Field(default=None, ge=-5, le=150)
    parking_available: bool = False
    furnishing: str = Field(
        default="unfurnished", pattern="^(unfurnished|semi_furnished|furnished)$"
    )
    security_deposit_bdt: float | None = Field(default=None, ge=0)
    available_from: str | None = Field(default=None, max_length=30)
    amenities: list[str] = Field(default_factory=list, max_length=30)
    ownership_type: str | None = Field(default=None, max_length=40)
    floor_plan_url: str | None = Field(default=None, max_length=500)
    virtual_tour_url: str | None = Field(default=None, max_length=500)


class VisitRequestCreate(BaseModel):
    preferred_date: str = Field(min_length=4, max_length=30)
    preferred_time: str | None = Field(default=None, max_length=30)
    note: str | None = Field(default=None, max_length=500)


class RequestStatusUpdate(BaseModel):
    status: str = Field(pattern="^(pending|confirmed|completed|cancelled)$")


class EMICalculatorRequest(BaseModel):
    principal_bdt: float = Field(gt=0, le=1_000_000_000)
    down_payment_bdt: float = Field(default=0, ge=0)
    annual_interest_rate_pct: float = Field(ge=0, le=50)
    tenure_months: int = Field(ge=1, le=480)


# -------------------- Vehicles --------------------


class VehicleDetailsUpsert(BaseModel):
    vehicle_type: str = Field(
        default="car",
        pattern="^(car|motorcycle|commercial|bicycle|truck|bus|boat)$",
    )
    model_year: int = Field(ge=1950, le=2035)
    mileage_km: int = Field(default=0, ge=0, le=2_000_000)
    fuel_type: str = Field(
        default="petrol", pattern="^(petrol|octane|diesel|cng|hybrid|electric)$"
    )
    transmission: str = Field(default="automatic", pattern="^(automatic|manual)$")
    engine_cc: int | None = Field(default=None, ge=0, le=20000)
    registration_year: int | None = Field(default=None, ge=1950, le=2035)
    registration_location: str | None = Field(default=None, max_length=100)
    ownership_type: str = Field(
        default="first_owner",
        pattern="^(first_owner|second_owner|reconditioned|dealer)$",
    )
    documents_status: str = Field(
        default="up_to_date", pattern="^(up_to_date|pending_renewal|incomplete)$"
    )
    color: str | None = Field(default=None, max_length=40)


class VehicleCompareRequest(BaseModel):
    listing_ids: list[str] = Field(min_length=2, max_length=4)


class InspectionRequestCreate(BaseModel):
    preferred_date: str = Field(min_length=4, max_length=30)
    note: str | None = Field(default=None, max_length=500)


# -------------------- Services --------------------


class ServicePackage(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    price_bdt: float = Field(ge=0)
    description: str | None = Field(default=None, max_length=500)


class ServiceDetailsUpsert(BaseModel):
    service_name: str = Field(min_length=2, max_length=160)
    service_area: str = Field(min_length=2, max_length=160)
    starting_price_bdt: float | None = Field(default=None, ge=0)
    experience_years: int = Field(default=0, ge=0, le=60)
    availability_schedule: str | None = Field(default=None, max_length=200)
    duration_minutes: int | None = Field(default=None, ge=5, le=10080)
    portfolio_urls: list[str] = Field(default_factory=list, max_length=20)
    packages: list[ServicePackage] = Field(default_factory=list, max_length=10)


class ServiceAppointmentCreate(BaseModel):
    preferred_date: str = Field(min_length=4, max_length=30)
    preferred_time: str | None = Field(default=None, max_length=30)
    package_name: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)
