from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.responses import envelope
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.verticals.schemas import (
    CandidateProfileUpsert,
    EMICalculatorRequest,
    InspectionRequestCreate,
    JobApplicationCreate,
    JobApplicationStatusUpdate,
    JobDetailsUpsert,
    PropertyDetailsUpsert,
    RequestStatusUpdate,
    ServiceAppointmentCreate,
    ServiceDetailsUpsert,
    VehicleCompareRequest,
    VehicleDetailsUpsert,
    VisitRequestCreate,
)
from app.modules.verticals.service import (
    apply_for_job,
    calculate_emi,
    compare_vehicles,
    create_inspection_request,
    create_service_appointment,
    create_visit_request,
    list_job_applications,
    list_jobs,
    list_properties,
    list_services,
    list_vehicles,
    update_application_status,
    update_appointment_status,
    update_visit_request_status,
    upsert_candidate_profile,
    upsert_job_details,
    upsert_property_details,
    upsert_service_details,
    upsert_vehicle_details,
)

router = APIRouter(tags=["Verticals (Jobs, Property, Vehicles, Services)"])


# -------------------- Jobs --------------------


@router.get("/jobs")
async def get_jobs(
    request: Request,
    employment_type: str | None = None,
    remote_mode: str | None = None,
    min_salary: float | None = Query(default=None, ge=0),
    max_salary: float | None = Query(default=None, ge=0),
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await list_jobs(
            db,
            employment_type=employment_type,
            remote_mode=remote_mode,
            min_salary=min_salary,
            max_salary=max_salary,
            limit=limit,
        ),
        request=request,
    )


@router.put("/jobs/{listing_id}/details")
async def put_job_details(
    listing_id: str,
    payload: JobDetailsUpsert,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await upsert_job_details(db, listing_id, user, payload.model_dump()),
        request=request,
    )


@router.put("/jobs/candidate-profile")
async def put_candidate_profile(
    payload: CandidateProfileUpsert,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await upsert_candidate_profile(db, user, payload.model_dump()),
        request=request,
    )


@router.post("/jobs/{listing_id}/apply", status_code=201)
async def apply_job(
    listing_id: str,
    payload: JobApplicationCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await apply_for_job(db, listing_id, user, payload.model_dump()),
        request=request,
    )


@router.get("/jobs/{listing_id}/applications")
async def get_job_applications(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_job_applications(db, listing_id, user), request=request)


@router.patch("/jobs/applications/{application_id}")
async def patch_job_application(
    application_id: str,
    payload: JobApplicationStatusUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await update_application_status(
            db, application_id, user, payload.status, payload.interview_at
        ),
        request=request,
    )


# -------------------- Property --------------------


@router.get("/properties")
async def get_properties(
    request: Request,
    listing_intent: str | None = None,
    property_type: str | None = None,
    min_bedrooms: int | None = Query(default=None, ge=0),
    furnishing: str | None = None,
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await list_properties(
            db,
            listing_intent=listing_intent,
            property_type=property_type,
            min_bedrooms=min_bedrooms,
            furnishing=furnishing,
            limit=limit,
        ),
        request=request,
    )


@router.put("/properties/{listing_id}/details")
async def put_property_details(
    listing_id: str,
    payload: PropertyDetailsUpsert,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await upsert_property_details(db, listing_id, user, payload.model_dump()),
        request=request,
    )


@router.post("/properties/{listing_id}/visits", status_code=201)
async def post_visit_request(
    listing_id: str,
    payload: VisitRequestCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await create_visit_request(db, listing_id, user, payload.model_dump()),
        request=request,
    )


@router.patch("/properties/visits/{req_id}")
async def patch_visit_request(
    req_id: str,
    payload: RequestStatusUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await update_visit_request_status(db, req_id, user, payload.status),
        request=request,
    )


@router.post("/properties/emi-calculator")
async def property_emi_calculator(payload: EMICalculatorRequest, request: Request) -> dict:
    return envelope(calculate_emi(**payload.model_dump()), request=request)


# -------------------- Vehicles --------------------


@router.get("/vehicles")
async def get_vehicles(
    request: Request,
    vehicle_type: str | None = None,
    fuel_type: str | None = None,
    transmission: str | None = None,
    min_year: int | None = Query(default=None, ge=1950),
    max_mileage_km: int | None = Query(default=None, ge=0),
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await list_vehicles(
            db,
            vehicle_type=vehicle_type,
            fuel_type=fuel_type,
            transmission=transmission,
            min_year=min_year,
            max_mileage_km=max_mileage_km,
            limit=limit,
        ),
        request=request,
    )


@router.put("/vehicles/{listing_id}/details")
async def put_vehicle_details(
    listing_id: str,
    payload: VehicleDetailsUpsert,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await upsert_vehicle_details(db, listing_id, user, payload.model_dump()),
        request=request,
    )


@router.post("/vehicles/compare")
async def post_vehicle_compare(
    payload: VehicleCompareRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await compare_vehicles(db, payload.listing_ids), request=request)


@router.post("/vehicles/{listing_id}/inspections", status_code=201)
async def post_inspection_request(
    listing_id: str,
    payload: InspectionRequestCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await create_inspection_request(db, listing_id, user, payload.model_dump()),
        request=request,
    )


@router.post("/vehicles/emi-calculator")
async def vehicle_emi_calculator(payload: EMICalculatorRequest, request: Request) -> dict:
    return envelope(calculate_emi(**payload.model_dump()), request=request)


# -------------------- Services --------------------


@router.get("/services")
async def get_services(
    request: Request,
    service_area: str | None = None,
    max_starting_price: float | None = Query(default=None, ge=0),
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await list_services(
            db,
            service_area=service_area,
            max_starting_price=max_starting_price,
            limit=limit,
        ),
        request=request,
    )


@router.put("/services/{listing_id}/details")
async def put_service_details(
    listing_id: str,
    payload: ServiceDetailsUpsert,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await upsert_service_details(db, listing_id, user, payload.model_dump()),
        request=request,
    )


@router.post("/services/{listing_id}/appointments", status_code=201)
async def post_service_appointment(
    listing_id: str,
    payload: ServiceAppointmentCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await create_service_appointment(db, listing_id, user, payload.model_dump()),
        request=request,
    )


@router.patch("/services/appointments/{appointment_id}")
async def patch_service_appointment(
    appointment_id: str,
    payload: RequestStatusUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await update_appointment_status(db, appointment_id, user, payload.status),
        request=request,
    )
