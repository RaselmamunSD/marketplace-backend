from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationAppError,
)
from app.modules.auth.models import User
from app.modules.auth.service import user_permission_codes
from app.modules.listings.models import Listing
from app.modules.listings.service import serialize_listing
from app.modules.verticals.models import (
    CandidateProfile,
    JobApplication,
    JobDetails,
    PropertyDetails,
    PropertyVisitRequest,
    ServiceAppointment,
    ServiceDetails,
    VehicleDetails,
    VehicleInspectionRequest,
)


async def _get_owned_listing(db: AsyncSession, listing_id: str, user: User) -> Listing:
    listing = await db.scalar(
        select(Listing).where(Listing.id == listing_id, Listing.deleted_at.is_(None))
    )
    if listing is None:
        raise NotFoundError("LISTING_NOT_FOUND", "Listing not found.")
    is_mod = "moderation:approve" in user_permission_codes(user)
    if listing.seller_id != user.id and not is_mod:
        raise ForbiddenError("PERMISSION_DENIED", "You do not own this listing.")
    return listing


async def _get_public_listing(db: AsyncSession, listing_id: str) -> Listing:
    listing = await db.scalar(
        select(Listing).where(
            Listing.id == listing_id,
            Listing.deleted_at.is_(None),
            Listing.status.in_(("active", "reserved")),
        )
    )
    if listing is None:
        raise NotFoundError("LISTING_NOT_FOUND", "Active listing not found.")
    return listing


def _ser_job(row: JobDetails) -> dict[str, Any]:
    return {
        "listing_id": row.listing_id,
        "company_name": row.company_name,
        "department": row.department,
        "employment_type": row.employment_type,
        "remote_mode": row.remote_mode,
        "salary_min_bdt": float(row.salary_min_bdt) if row.salary_min_bdt is not None else None,
        "salary_max_bdt": float(row.salary_max_bdt) if row.salary_max_bdt is not None else None,
        "experience_years_min": row.experience_years_min,
        "education_req": row.education_req,
        "skills": row.skills,
        "responsibilities": row.responsibilities,
        "application_deadline": row.application_deadline,
        "application_method": row.application_method,
    }


def _ser_property(row: PropertyDetails) -> dict[str, Any]:
    return {
        "listing_id": row.listing_id,
        "listing_intent": row.listing_intent,
        "property_type": row.property_type,
        "size_sqft": row.size_sqft,
        "bedrooms": row.bedrooms,
        "bathrooms": row.bathrooms,
        "floor_number": row.floor_number,
        "parking_available": row.parking_available,
        "furnishing": row.furnishing,
        "security_deposit_bdt": (
            float(row.security_deposit_bdt) if row.security_deposit_bdt is not None else None
        ),
        "available_from": row.available_from,
        "amenities": row.amenities,
        "ownership_type": row.ownership_type,
        "floor_plan_url": row.floor_plan_url,
        "virtual_tour_url": row.virtual_tour_url,
        "agent_verified": row.agent_verified,
    }


def _ser_vehicle(row: VehicleDetails) -> dict[str, Any]:
    return {
        "listing_id": row.listing_id,
        "vehicle_type": row.vehicle_type,
        "model_year": row.model_year,
        "mileage_km": row.mileage_km,
        "fuel_type": row.fuel_type,
        "transmission": row.transmission,
        "engine_cc": row.engine_cc,
        "registration_year": row.registration_year,
        "registration_location": row.registration_location,
        "ownership_type": row.ownership_type,
        "documents_status": row.documents_status,
        "color": row.color,
    }


def _ser_service(row: ServiceDetails) -> dict[str, Any]:
    return {
        "listing_id": row.listing_id,
        "service_name": row.service_name,
        "service_area": row.service_area,
        "starting_price_bdt": (
            float(row.starting_price_bdt) if row.starting_price_bdt is not None else None
        ),
        "experience_years": row.experience_years,
        "availability_schedule": row.availability_schedule,
        "duration_minutes": row.duration_minutes,
        "portfolio_urls": row.portfolio_urls,
        "packages": row.packages,
    }


# -------------------- Jobs --------------------


async def upsert_job_details(
    db: AsyncSession, listing_id: str, user: User, payload: dict[str, Any]
) -> dict[str, Any]:
    await _get_owned_listing(db, listing_id, user)
    if (
        payload.get("salary_min_bdt") is not None
        and payload.get("salary_max_bdt") is not None
        and payload["salary_min_bdt"] > payload["salary_max_bdt"]
    ):
        raise ValidationAppError("INVALID_SALARY_RANGE", "Minimum salary cannot exceed maximum salary.")

    row = await db.get(JobDetails, listing_id)
    if row is None:
        row = JobDetails(listing_id=listing_id, **payload)
        db.add(row)
    else:
        for k, v in payload.items():
            setattr(row, k, v)
    await db.commit()
    await db.refresh(row)
    return _ser_job(row)


async def list_jobs(
    db: AsyncSession,
    *,
    employment_type: str | None = None,
    remote_mode: str | None = None,
    min_salary: float | None = None,
    max_salary: float | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    stmt = (
        select(Listing, JobDetails)
        .join(JobDetails, JobDetails.listing_id == Listing.id)
        .where(Listing.deleted_at.is_(None), Listing.status == "active")
    )
    if employment_type:
        stmt = stmt.where(JobDetails.employment_type == employment_type)
    if remote_mode:
        stmt = stmt.where(JobDetails.remote_mode == remote_mode)
    if min_salary is not None:
        stmt = stmt.where(JobDetails.salary_max_bdt >= min_salary)
    if max_salary is not None:
        stmt = stmt.where(JobDetails.salary_min_bdt <= max_salary)
    rows = (await db.execute(stmt.order_by(Listing.created_at.desc()).limit(limit))).all()
    return [{**serialize_listing(l), "job": _ser_job(j)} for l, j in rows]


async def upsert_candidate_profile(
    db: AsyncSession, user: User, payload: dict[str, Any]
) -> dict[str, Any]:
    row = await db.get(CandidateProfile, user.id)
    if row is None:
        row = CandidateProfile(user_id=user.id, **payload)
        db.add(row)
    else:
        for k, v in payload.items():
            setattr(row, k, v)
    await db.commit()
    await db.refresh(row)
    return {
        "user_id": row.user_id,
        "headline": row.headline,
        "experience_years": row.experience_years,
        "education": row.education,
        "skills": row.skills,
        "resume_url": row.resume_url,
        "expected_salary_bdt": (
            float(row.expected_salary_bdt) if row.expected_salary_bdt is not None else None
        ),
    }


async def apply_for_job(
    db: AsyncSession, listing_id: str, applicant: User, payload: dict[str, Any]
) -> dict[str, Any]:
    listing = await _get_public_listing(db, listing_id)
    job = await db.get(JobDetails, listing_id)
    if job is None:
        raise NotFoundError("JOB_NOT_FOUND", "Job details not found for this listing.")
    if listing.seller_id == applicant.id:
        raise ConflictError("SELF_APPLICATION", "Cannot apply to your own job listing.")
    existing = await db.scalar(
        select(JobApplication).where(
            JobApplication.listing_id == listing_id,
            JobApplication.applicant_id == applicant.id,
        )
    )
    if existing is not None:
        raise ConflictError("ALREADY_APPLIED", "You have already applied to this job.")

    resume_url = payload.get("resume_url")
    if not resume_url:
        profile = await db.get(CandidateProfile, applicant.id)
        if profile:
            resume_url = profile.resume_url

    app_row = JobApplication(
        listing_id=listing_id,
        employer_id=listing.seller_id,
        applicant_id=applicant.id,
        cover_note=payload.get("cover_note"),
        resume_url=resume_url,
        status="submitted",
    )
    db.add(app_row)
    await db.commit()
    await db.refresh(app_row)
    return {
        "id": app_row.id,
        "listing_id": app_row.listing_id,
        "applicant_id": app_row.applicant_id,
        "status": app_row.status,
        "created_at": app_row.created_at.isoformat(),
    }


async def list_job_applications(
    db: AsyncSession, listing_id: str, actor: User
) -> list[dict[str, Any]]:
    """Strict authorization: ONLY the employer owning the job or moderators may inspect CVs."""
    await _get_owned_listing(db, listing_id, actor)
    rows = (
        await db.scalars(
            select(JobApplication)
            .where(JobApplication.listing_id == listing_id)
            .order_by(JobApplication.created_at.desc())
        )
    ).all()
    return [
        {
            "id": r.id,
            "listing_id": r.listing_id,
            "applicant_id": r.applicant_id,
            "cover_note": r.cover_note,
            "resume_url": r.resume_url,
            "status": r.status,
            "interview_at": r.interview_at,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


async def update_application_status(
    db: AsyncSession, application_id: str, actor: User, status: str, interview_at: str | None
) -> dict[str, Any]:
    app_row = await db.get(JobApplication, application_id)
    if app_row is None:
        raise NotFoundError("APPLICATION_NOT_FOUND", "Job application not found.")

    if status == "withdrawn":
        if app_row.applicant_id != actor.id:
            raise ForbiddenError("PERMISSION_DENIED", "Only the applicant can withdraw.")
    elif app_row.employer_id != actor.id and "moderation:approve" not in user_permission_codes(actor):
        raise ForbiddenError("PERMISSION_DENIED", "Only the employer can update application status.")

    app_row.status = status
    if interview_at is not None:
        app_row.interview_at = interview_at
    await db.commit()
    await db.refresh(app_row)
    return {
        "id": app_row.id,
        "status": app_row.status,
        "interview_at": app_row.interview_at,
    }


# -------------------- Property --------------------


def calculate_emi(
    *,
    principal_bdt: float,
    down_payment_bdt: float,
    annual_interest_rate_pct: float,
    tenure_months: int,
) -> dict[str, Any]:
    """Informational EMI estimator (NOT a binding bank/financial offer)."""
    if down_payment_bdt >= principal_bdt:
        raise ValidationAppError("INVALID_DOWN_PAYMENT", "Down payment must be less than principal.")
    loan_amount = principal_bdt - down_payment_bdt
    monthly_rate = (annual_interest_rate_pct / 100.0) / 12.0
    if monthly_rate == 0.0:
        emi = loan_amount / tenure_months
    else:
        factor = (1.0 + monthly_rate) ** tenure_months
        emi = loan_amount * monthly_rate * factor / (factor - 1.0)
    total_payable = emi * tenure_months
    total_interest = total_payable - loan_amount
    return {
        "loan_amount_bdt": round(loan_amount, 2),
        "monthly_emi_bdt": round(emi, 2),
        "total_interest_bdt": round(total_interest, 2),
        "total_payable_bdt": round(total_payable, 2),
        "tenure_months": tenure_months,
        "disclaimer": "Informational estimate only; verify final terms with a licensed lender.",
    }


async def upsert_property_details(
    db: AsyncSession, listing_id: str, user: User, payload: dict[str, Any]
) -> dict[str, Any]:
    await _get_owned_listing(db, listing_id, user)
    row = await db.get(PropertyDetails, listing_id)
    if row is None:
        row = PropertyDetails(listing_id=listing_id, **payload)
        db.add(row)
    else:
        for k, v in payload.items():
            setattr(row, k, v)
    await db.commit()
    await db.refresh(row)
    return _ser_property(row)


async def list_properties(
    db: AsyncSession,
    *,
    listing_intent: str | None = None,
    property_type: str | None = None,
    min_bedrooms: int | None = None,
    furnishing: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    stmt = (
        select(Listing, PropertyDetails)
        .join(PropertyDetails, PropertyDetails.listing_id == Listing.id)
        .where(Listing.deleted_at.is_(None), Listing.status == "active")
    )
    if listing_intent:
        stmt = stmt.where(PropertyDetails.listing_intent == listing_intent)
    if property_type:
        stmt = stmt.where(PropertyDetails.property_type == property_type)
    if min_bedrooms is not None:
        stmt = stmt.where(PropertyDetails.bedrooms >= min_bedrooms)
    if furnishing:
        stmt = stmt.where(PropertyDetails.furnishing == furnishing)
    rows = (await db.execute(stmt.order_by(Listing.created_at.desc()).limit(limit))).all()
    return [{**serialize_listing(l), "property": _ser_property(p)} for l, p in rows]


async def create_visit_request(
    db: AsyncSession, listing_id: str, requester: User, payload: dict[str, Any]
) -> dict[str, Any]:
    listing = await _get_public_listing(db, listing_id)
    if await db.get(PropertyDetails, listing_id) is None:
        raise NotFoundError("PROPERTY_NOT_FOUND", "Property details not found for this listing.")
    if listing.seller_id == requester.id:
        raise ConflictError("SELF_REQUEST", "Cannot request a visit to your own property.")
    row = PropertyVisitRequest(
        listing_id=listing_id,
        owner_id=listing.seller_id,
        requester_id=requester.id,
        preferred_date=payload["preferred_date"],
        preferred_time=payload.get("preferred_time"),
        note=payload.get("note"),
        status="pending",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id,
        "listing_id": row.listing_id,
        "preferred_date": row.preferred_date,
        "status": row.status,
    }


async def update_visit_request_status(
    db: AsyncSession, req_id: str, actor: User, status: str
) -> dict[str, Any]:
    row = await db.get(PropertyVisitRequest, req_id)
    if row is None:
        raise NotFoundError("VISIT_NOT_FOUND", "Visit request not found.")
    if actor.id not in (row.owner_id, row.requester_id):
        raise ForbiddenError("PERMISSION_DENIED", "Not authorized to update this visit request.")
    if status != "cancelled" and actor.id != row.owner_id:
        raise ForbiddenError("PERMISSION_DENIED", "Only the property owner can confirm visits.")
    row.status = status
    await db.commit()
    return {"id": row.id, "status": row.status}


# -------------------- Vehicles --------------------


async def upsert_vehicle_details(
    db: AsyncSession, listing_id: str, user: User, payload: dict[str, Any]
) -> dict[str, Any]:
    await _get_owned_listing(db, listing_id, user)
    row = await db.get(VehicleDetails, listing_id)
    if row is None:
        row = VehicleDetails(listing_id=listing_id, **payload)
        db.add(row)
    else:
        for k, v in payload.items():
            setattr(row, k, v)
    await db.commit()
    await db.refresh(row)
    return _ser_vehicle(row)


async def list_vehicles(
    db: AsyncSession,
    *,
    vehicle_type: str | None = None,
    fuel_type: str | None = None,
    transmission: str | None = None,
    min_year: int | None = None,
    max_mileage_km: int | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    stmt = (
        select(Listing, VehicleDetails)
        .join(VehicleDetails, VehicleDetails.listing_id == Listing.id)
        .where(Listing.deleted_at.is_(None), Listing.status == "active")
    )
    if vehicle_type:
        stmt = stmt.where(VehicleDetails.vehicle_type == vehicle_type)
    if fuel_type:
        stmt = stmt.where(VehicleDetails.fuel_type == fuel_type)
    if transmission:
        stmt = stmt.where(VehicleDetails.transmission == transmission)
    if min_year is not None:
        stmt = stmt.where(VehicleDetails.model_year >= min_year)
    if max_mileage_km is not None:
        stmt = stmt.where(VehicleDetails.mileage_km <= max_mileage_km)
    rows = (await db.execute(stmt.order_by(Listing.created_at.desc()).limit(limit))).all()
    return [{**serialize_listing(l), "vehicle": _ser_vehicle(v)} for l, v in rows]


async def compare_vehicles(db: AsyncSession, listing_ids: list[str]) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(Listing, VehicleDetails)
            .join(VehicleDetails, VehicleDetails.listing_id == Listing.id)
            .where(
                Listing.id.in_(listing_ids),
                Listing.deleted_at.is_(None),
                Listing.status.in_(("active", "reserved")),
            )
        )
    ).all()
    by_id = {l.id: {**serialize_listing(l), "vehicle": _ser_vehicle(v)} for l, v in rows}
    return [by_id[lid] for lid in listing_ids if lid in by_id]


async def create_inspection_request(
    db: AsyncSession, listing_id: str, requester: User, payload: dict[str, Any]
) -> dict[str, Any]:
    listing = await _get_public_listing(db, listing_id)
    if await db.get(VehicleDetails, listing_id) is None:
        raise NotFoundError("VEHICLE_NOT_FOUND", "Vehicle details not found for this listing.")
    if listing.seller_id == requester.id:
        raise ConflictError("SELF_REQUEST", "Cannot request inspection on your own vehicle.")
    row = VehicleInspectionRequest(
        listing_id=listing_id,
        seller_id=listing.seller_id,
        requester_id=requester.id,
        preferred_date=payload["preferred_date"],
        note=payload.get("note"),
        status="pending",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id,
        "listing_id": row.listing_id,
        "preferred_date": row.preferred_date,
        "status": row.status,
    }


# -------------------- Services --------------------


async def upsert_service_details(
    db: AsyncSession, listing_id: str, user: User, payload: dict[str, Any]
) -> dict[str, Any]:
    await _get_owned_listing(db, listing_id, user)
    row = await db.get(ServiceDetails, listing_id)
    if row is None:
        row = ServiceDetails(listing_id=listing_id, **payload)
        db.add(row)
    else:
        for k, v in payload.items():
            setattr(row, k, v)
    await db.commit()
    await db.refresh(row)
    return _ser_service(row)


async def list_services(
    db: AsyncSession,
    *,
    service_area: str | None = None,
    max_starting_price: float | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    stmt = (
        select(Listing, ServiceDetails)
        .join(ServiceDetails, ServiceDetails.listing_id == Listing.id)
        .where(Listing.deleted_at.is_(None), Listing.status == "active")
    )
    if service_area:
        stmt = stmt.where(ServiceDetails.service_area.ilike(f"%{service_area.strip()}%"))
    if max_starting_price is not None:
        stmt = stmt.where(ServiceDetails.starting_price_bdt <= max_starting_price)
    rows = (await db.execute(stmt.order_by(Listing.created_at.desc()).limit(limit))).all()
    return [{**serialize_listing(l), "service": _ser_service(s)} for l, s in rows]


async def create_service_appointment(
    db: AsyncSession, listing_id: str, customer: User, payload: dict[str, Any]
) -> dict[str, Any]:
    listing = await _get_public_listing(db, listing_id)
    if await db.get(ServiceDetails, listing_id) is None:
        raise NotFoundError("SERVICE_NOT_FOUND", "Service details not found for this listing.")
    if listing.seller_id == customer.id:
        raise ConflictError("SELF_REQUEST", "Cannot book an appointment for your own service.")
    row = ServiceAppointment(
        listing_id=listing_id,
        provider_id=listing.seller_id,
        customer_id=customer.id,
        preferred_date=payload["preferred_date"],
        preferred_time=payload.get("preferred_time"),
        package_name=payload.get("package_name"),
        note=payload.get("note"),
        status="pending",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id,
        "listing_id": row.listing_id,
        "preferred_date": row.preferred_date,
        "package_name": row.package_name,
        "status": row.status,
    }


async def update_appointment_status(
    db: AsyncSession, appointment_id: str, actor: User, status: str
) -> dict[str, Any]:
    row = await db.get(ServiceAppointment, appointment_id)
    if row is None:
        raise NotFoundError("APPOINTMENT_NOT_FOUND", "Appointment not found.")
    if actor.id not in (row.provider_id, row.customer_id):
        raise ForbiddenError("PERMISSION_DENIED", "Not authorized to update this appointment.")
    if status != "cancelled" and actor.id != row.provider_id:
        raise ForbiddenError("PERMISSION_DENIED", "Only the service provider can confirm appointments.")
    row.status = status
    await db.commit()
    return {"id": row.id, "status": row.status}
