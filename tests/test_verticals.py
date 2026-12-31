from httpx import AsyncClient

from tests.conftest import register_and_get_headers


async def _create_listing(
    client: AsyncClient,
    headers: dict[str, str],
    category_id: str,
    area_id: str,
    *,
    title: str,
    condition: str = "new",
    price_bdt: float | None = 50000,
) -> dict:
    resp = await client.post(
        "/api/v1/listings",
        headers=headers,
        json={
            "category_id": category_id,
            "title": title,
            "description": f"Synthetic listing for {title} in Dhaka.",
            "price_bdt": price_bdt,
            "price_type": "negotiable" if price_bdt else "contact",
            "condition": condition,
            "area_id": area_id,
            "submit_for_review": True,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]


async def test_jobs_vertical_lifecycle_and_cv_idor_protection(client: AsyncClient) -> None:
    emp_h, _ = await register_and_get_headers(client, email="emp@example.com", phone="01766660001")
    cand_h, _ = await register_and_get_headers(client, email="cand@example.com", phone="01766660002")
    other_h, _ = await register_and_get_headers(client, email="otherj@example.com", phone="01766660003")

    cats = (await client.get("/api/v1/categories")).json()["data"]
    jobs_cat = next(c for c in cats if c["slug"] == "jobs")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]

    job_listing = await _create_listing(
        client, emp_h, jobs_cat["id"], area["id"], title="Senior Python FastAPI Engineer", price_bdt=None
    )

    # Reject invalid salary range
    bad = await client.put(
        f"/api/v1/jobs/{job_listing['id']}/details",
        headers=emp_h,
        json={"company_name": "AponTech BD", "salary_min_bdt": 120000, "salary_max_bdt": 80000},
    )
    assert bad.status_code == 422

    # Valid job details
    det = await client.put(
        f"/api/v1/jobs/{job_listing['id']}/details",
        headers=emp_h,
        json={
            "company_name": "AponTech BD",
            "employment_type": "full_time",
            "remote_mode": "remote",
            "salary_min_bdt": 80000,
            "salary_max_bdt": 130000,
            "skills": ["Python", "FastAPI", "PostgreSQL"],
        },
    )
    assert det.status_code == 200

    # Filtered job search
    found = (await client.get("/api/v1/jobs?remote_mode=remote&min_salary=100000")).json()["data"]
    assert len(found) == 1
    assert found[0]["job"]["company_name"] == "AponTech BD"

    # Candidate profile + apply + duplicate blocked + self-apply blocked
    cp = await client.put(
        "/api/v1/jobs/candidate-profile",
        headers=cand_h,
        json={"headline": "Backend Developer", "experience_years": 4, "resume_url": "https://cdn.example/cv.pdf"},
    )
    assert cp.status_code == 200

    assert (await client.post(f"/api/v1/jobs/{job_listing['id']}/apply", headers=emp_h, json={})).status_code == 409
    app_resp = await client.post(
        f"/api/v1/jobs/{job_listing['id']}/apply",
        headers=cand_h,
        json={"cover_note": "Strong FastAPI and pgvector experience."},
    )
    assert app_resp.status_code == 201
    app_id = app_resp.json()["data"]["id"]
    assert (await client.post(f"/api/v1/jobs/{job_listing['id']}/apply", headers=cand_h, json={})).status_code == 409

    # Strict IDOR protection on CV / applications list
    assert (await client.get(f"/api/v1/jobs/{job_listing['id']}/applications", headers=other_h)).status_code == 403
    assert (await client.get(f"/api/v1/jobs/{job_listing['id']}/applications", headers=cand_h)).status_code == 403

    apps = (await client.get(f"/api/v1/jobs/{job_listing['id']}/applications", headers=emp_h)).json()["data"]
    assert len(apps) == 1
    assert apps[0]["resume_url"] == "https://cdn.example/cv.pdf"

    # Employer shortlists, applicant cannot shortlist
    assert (
        await client.patch(f"/api/v1/jobs/applications/{app_id}", headers=cand_h, json={"status": "shortlisted"})
    ).status_code == 403
    upd = await client.patch(
        f"/api/v1/jobs/applications/{app_id}",
        headers=emp_h,
        json={"status": "interview", "interview_at": "2027-01-05T11:00:00Z"},
    )
    assert upd.status_code == 200 and upd.json()["data"]["status"] == "interview"


async def test_property_vehicle_and_service_verticals(client: AsyncClient) -> None:
    owner_h, _ = await register_and_get_headers(client, email="ownv@example.com", phone="01766660004")
    buyer_h, _ = await register_and_get_headers(client, email="buyv@example.com", phone="01766660005")

    cats = (await client.get("/api/v1/categories")).json()["data"]
    prop_cat = next(c for c in cats if c["slug"] == "property")
    veh_cat = next(c for c in cats if c["slug"] == "vehicles")
    svc_cat = next(c for c in cats if c["slug"] == "services")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]

    # Property
    prop_ad = await _create_listing(client, owner_h, prop_cat["id"], area["id"], title="3 Bed Flat in Mirpur", price_bdt=32000)
    p_det = await client.put(
        f"/api/v1/properties/{prop_ad['id']}/details",
        headers=owner_h,
        json={
            "listing_intent": "rent",
            "property_type": "apartment",
            "size_sqft": 1350,
            "bedrooms": 3,
            "bathrooms": 3,
            "parking_available": True,
            "furnishing": "semi_furnished",
        },
    )
    assert p_det.status_code == 200
    p_list = (await client.get("/api/v1/properties?listing_intent=rent&min_bedrooms=3")).json()["data"]
    assert len(p_list) == 1

    visit = (
        await client.post(
            f"/api/v1/properties/{prop_ad['id']}/visits",
            headers=buyer_h,
            json={"preferred_date": "2027-01-04", "preferred_time": "16:00"},
        )
    ).json()["data"]
    assert (
        await client.patch(f"/api/v1/properties/visits/{visit['id']}", headers=buyer_h, json={"status": "confirmed"})
    ).status_code == 403
    conf = await client.patch(f"/api/v1/properties/visits/{visit['id']}", headers=owner_h, json={"status": "confirmed"})
    assert conf.status_code == 200 and conf.json()["data"]["status"] == "confirmed"

    # EMI Calculator
    emi = await client.post(
        "/api/v1/properties/emi-calculator",
        json={"principal_bdt": 5000000, "down_payment_bdt": 1000000, "annual_interest_rate_pct": 10.5, "tenure_months": 120},
    )
    assert emi.status_code == 200
    assert emi.json()["data"]["loan_amount_bdt"] == 4000000
    assert emi.json()["data"]["monthly_emi_bdt"] > 50000
    assert "informational" in emi.json()["data"]["disclaimer"].lower()

    # Vehicles + Compare + Inspection
    v1 = await _create_listing(client, owner_h, veh_cat["id"], area["id"], title="Toyota Prius 2019", condition="used", price_bdt=2400000)
    v2 = await _create_listing(client, owner_h, veh_cat["id"], area["id"], title="Honda Grace 2020", condition="used", price_bdt=2150000)
    await client.put(
        f"/api/v1/vehicles/{v1['id']}/details",
        headers=owner_h,
        json={"vehicle_type": "car", "model_year": 2019, "mileage_km": 42000, "fuel_type": "hybrid", "transmission": "automatic"},
    )
    await client.put(
        f"/api/v1/vehicles/{v2['id']}/details",
        headers=owner_h,
        json={"vehicle_type": "car", "model_year": 2020, "mileage_km": 31000, "fuel_type": "hybrid", "transmission": "automatic"},
    )
    hybrids = (await client.get("/api/v1/vehicles?fuel_type=hybrid&max_mileage_km=40000")).json()["data"]
    assert len(hybrids) == 1 and hybrids[0]["id"] == v2["id"]
    cmp_res = (await client.post("/api/v1/vehicles/compare", json={"listing_ids": [v1["id"], v2["id"]]})).json()["data"]
    assert len(cmp_res) == 2
    insp = await client.post(
        f"/api/v1/vehicles/{v1['id']}/inspections",
        headers=buyer_h,
        json={"preferred_date": "2027-01-06"},
    )
    assert insp.status_code == 201

    # Services + Appointment
    svc = await _create_listing(client, owner_h, svc_cat["id"], area["id"], title="AC Repair & Servicing Dhaka", price_bdt=800)
    await client.put(
        f"/api/v1/services/{svc['id']}/details",
        headers=owner_h,
        json={
            "service_name": "AC Master Servicing",
            "service_area": "Mirpur, Uttara, Dhanmondi",
            "starting_price_bdt": 800,
            "experience_years": 6,
            "packages": [{"name": "Basic Clean", "price_bdt": 800}],
        },
    )
    svcs = (await client.get("/api/v1/services?service_area=Mirpur&max_starting_price=1000")).json()["data"]
    assert len(svcs) == 1
    appt = (
        await client.post(
            f"/api/v1/services/{svc['id']}/appointments",
            headers=buyer_h,
            json={"preferred_date": "2027-01-03", "package_name": "Basic Clean"},
        )
    ).json()["data"]
    appt_ok = await client.patch(
        f"/api/v1/services/appointments/{appt['id']}",
        headers=owner_h,
        json={"status": "confirmed"},
    )
    assert appt_ok.status_code == 200 and appt_ok.json()["data"]["status"] == "confirmed"
