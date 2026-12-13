from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
import httpx
import os
import asyncio
from contextlib import asynccontextmanager
from app.collector import collect_metrics
from app.database import get_db
from app.models import Service, Anomaly

@asynccontextmanager
async def lifespan(app: FastAPI):
    collector_task = asyncio.create_task(collect_metrics())
    yield
    collector_task.cancel()
    try:
        await collector_task
    except asyncio.CancelledError:
        pass

app = FastAPI(
    title="SentinelX API",
    description="Autonomous Kubernetes Incident Prevention Platform",
    lifespan=lifespan,
)

CPP_SERVICE_URL = os.getenv(
    "CPP_SERVICE_URL",
    "http://localhost:8080",
)


class ServiceCreate(BaseModel):
    name: str
    namespace: str | None = None
    deployment: str | None = None
    owner: str | None = None


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "service": "sentinelx-api",
    }


@app.get("/services")
def list_services(db: Session = Depends(get_db)):
    return db.query(Service).all()


@app.post("/services", status_code=201)
def create_service(
    payload: ServiceCreate,
    db: Session = Depends(get_db),
):
    existing = db.query(Service).filter(
        Service.name == payload.name
    ).first()

    if existing:
        raise HTTPException(
            status_code=409,
            detail="Service already exists",
        )

    service = Service(**payload.model_dump())
    db.add(service)
    db.commit()
    db.refresh(service)

    return service


@app.get("/services/{service_id}")
def get_service(
    service_id: int,
    db: Session = Depends(get_db),
):
    service = db.query(Service).filter(
        Service.id == service_id
    ).first()

    if not service:
        raise HTTPException(
            status_code=404,
            detail="Service not found",
        )

    return service


@app.get("/services/cpp/health")
async def cpp_health():
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(
                f"{CPP_SERVICE_URL}/health"
            )
            response.raise_for_status()
            return response.json()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/services/cpp/metrics")
async def cpp_metrics():
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(
                f"{CPP_SERVICE_URL}/metrics"
            )
            response.raise_for_status()

            return {
                "service": "sentinelx-cpp",
                "metrics": response.text,
            }
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

@app.get("/anomalies")
def list_anomalies(db: Session = Depends(get_db)):
    results = (
        db.query(Anomaly, Service.name)
        .outerjoin(Service, Anomaly.service_id == Service.id)
        .order_by(Anomaly.timestamp.desc())
        .all()
    )

    return [
        {
            "id": anomaly.id,
            "service_id": anomaly.service_id,
            "service_name": service_name,
            "metric": anomaly.metric,
            "score": anomaly.score,
            "severity": anomaly.severity,
            "timestamp": anomaly.timestamp,
        }
        for anomaly, service_name in results
    ]


@app.get("/anomalies/{anomaly_id}")
def get_anomaly(
    anomaly_id: int,
    db: Session = Depends(get_db),
):
    result = (
        db.query(Anomaly, Service.name)
        .outerjoin(Service, Anomaly.service_id == Service.id)
        .filter(Anomaly.id == anomaly_id)
        .first()
    )

    if not result:
        raise HTTPException(
            status_code=404,
            detail="Anomaly not found",
        )

    anomaly, service_name = result

    return {
        "id": anomaly.id,
        "service_id": anomaly.service_id,
        "service_name": service_name,
        "metric": anomaly.metric,
        "score": anomaly.score,
        "severity": anomaly.severity,
        "timestamp": anomaly.timestamp,
    }
