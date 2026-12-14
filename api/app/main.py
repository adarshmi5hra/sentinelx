from sqlalchemy import func
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel
from app.predictor import (
    run_prediction_loop,
    run_evaluation_loop,
    PREDICTION_METRIC,
)
from app.models import Prediction
from sqlalchemy.orm import Session
import httpx
from datetime import datetime, timezone
import os
import asyncio
from contextlib import asynccontextmanager
from app.collector import collect_metrics
from app.database import get_db
from app.models import (
    Service,
    Anomaly,
    Incident,
    IncidentEvent,
)

@asynccontextmanager
async def lifespan(app: FastAPI):
    collector_task = asyncio.create_task(collect_metrics())
    prediction_task = asyncio.create_task(run_prediction_loop())
    evaluation_task = asyncio.create_task(run_evaluation_loop())

    yield

    tasks = [
        collector_task,
        prediction_task,
        evaluation_task,
    ]

    for task in tasks:
        task.cancel()

    for task in tasks:
        try:
            await task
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


@app.get("/incidents")
def list_incidents(db: Session = Depends(get_db)):
    results = (
        db.query(Incident, Service.name)
        .outerjoin(Service, Incident.service_id == Service.id)
        .order_by(Incident.created_at.desc())
        .all()
    )

    response = []

    for incident, service_name in results:
        events = (
            db.query(IncidentEvent)
            .filter(IncidentEvent.incident_id == incident.id)
            .order_by(IncidentEvent.timestamp.asc())
            .all()
        )

        response.append({
            "id": incident.id,
            "service_id": incident.service_id,
            "service_name": service_name,
            "severity": incident.severity,
            "status": incident.status,
            "probable_cause": incident.probable_cause,
            "created_at": incident.created_at,
            "resolved_at": incident.resolved_at,
            "events": [
                {
                    "id": event.id,
                    "event_type": event.event_type,
                    "evidence": event.evidence,
                    "timestamp": event.timestamp,
                }
                for event in events
            ],
        })

    return response


@app.get("/incidents/{incident_id}")
def get_incident(
    incident_id: int,
    db: Session = Depends(get_db),
):
    result = (
        db.query(Incident, Service.name)
        .outerjoin(Service, Incident.service_id == Service.id)
        .filter(Incident.id == incident_id)
        .first()
    )

    if not result:
        raise HTTPException(
            status_code=404,
            detail="Incident not found",
        )

    incident, service_name = result

    events = (
        db.query(IncidentEvent)
        .filter(IncidentEvent.incident_id == incident.id)
        .order_by(IncidentEvent.timestamp.asc())
        .all()
    )

    return {
        "id": incident.id,
        "service_id": incident.service_id,
        "service_name": service_name,
        "severity": incident.severity,
        "status": incident.status,
        "probable_cause": incident.probable_cause,
        "created_at": incident.created_at,
        "resolved_at": incident.resolved_at,
        "events": [
            {
                "id": event.id,
                "event_type": event.event_type,
                "evidence": event.evidence,
                "timestamp": event.timestamp,
            }
            for event in events
        ],
    }


@app.post("/incidents/{incident_id}/ack")
def acknowledge_incident(
    incident_id: int,
    db: Session = Depends(get_db),
):
    incident = (
        db.query(Incident)
        .filter(Incident.id == incident_id)
        .first()
    )

    if incident is None:
        raise HTTPException(
            status_code=404,
            detail="Incident not found",
        )

    if incident.status == "RESOLVED":
        raise HTTPException(
            status_code=409,
            detail="Resolved incident cannot be acknowledged",
        )

    if incident.status == "ACKNOWLEDGED":
        return {
            "message": "Incident already acknowledged",
            "incident_id": incident.id,
            "status": incident.status,
        }

    incident.status = "ACKNOWLEDGED"

    event = IncidentEvent(
        incident_id=incident.id,
        event_type="INCIDENT_ACKNOWLEDGED",
        evidence={"status": "ACKNOWLEDGED"},
    )

    db.add(event)
    db.commit()
    db.refresh(incident)

    return {
        "message": "Incident acknowledged successfully",
        "incident_id": incident.id,
        "status": incident.status,
    }


@app.post("/incidents/{incident_id}/resolve")
def resolve_incident(
    incident_id: int,
    db: Session = Depends(get_db),
):
    incident = (
        db.query(Incident)
        .filter(Incident.id == incident_id)
        .first()
    )

    if incident is None:
        raise HTTPException(
            status_code=404,
            detail="Incident not found",
        )

    if incident.status == "RESOLVED":
        return {
            "message": "Incident already resolved",
            "incident_id": incident.id,
            "status": incident.status,
        }

    previous_status = incident.status
    incident.status = "RESOLVED"
    incident.resolved_at = datetime.now(timezone.utc)

    event = IncidentEvent(
        incident_id=incident.id,
        event_type="INCIDENT_RESOLVED",
        evidence={
            "previous_status": previous_status,
            "status": "RESOLVED",
        },
    )

    db.add(event)
    db.commit()
    db.refresh(incident)

    return {
        "message": "Incident resolved successfully",
        "incident_id": incident.id,
        "status": incident.status,
        "resolved_at": incident.resolved_at,
    }

@app.get("/predictions/{service_name}")
def get_predictions(
    service_name: str,
    db: Session = Depends(get_db),
):
    service = db.query(Service).filter(
        Service.name == service_name
    ).first()

    if service is None:
        raise HTTPException(
            status_code=404,
            detail="Service not found",
        )

    predictions = (
        db.query(Prediction)
        .filter(Prediction.service_id == service.id)
        .order_by(Prediction.created_at.desc())
        .limit(30)
        .all()
    )

    return [
        {
            "service": service.name,
            "metric": item.metric,
            "horizon": item.horizon,
            "predicted_value": item.predicted_value,
            "model": item.model,
            "created_at": item.created_at,
        }
        for item in predictions
    ]


@app.get("/predictions/{service_name}/mae")
def get_prediction_mae(
    service_name: str,
    db: Session = Depends(get_db),
):
    service = db.query(Service).filter(
        Service.name == service_name
    ).first()

    if service is None:
        raise HTTPException(
            status_code=404,
            detail="Service not found",
        )

    results = (
        db.query(
            Prediction.model,
            Prediction.horizon,
            func.avg(Prediction.absolute_error),
            func.count(Prediction.id),
        )
        .filter(
            Prediction.service_id == service.id,
            Prediction.actual_value.isnot(None),
            Prediction.absolute_error.isnot(None),
        )
        .group_by(
            Prediction.model,
            Prediction.horizon,
        )
        .order_by(
            Prediction.model,
            Prediction.horizon,
        )
        .all()
    )

    return {
        "service": service.name,
        "metric": PREDICTION_METRIC,
        "mae_by_model_and_horizon": [
            {
                "model": model,
                "horizon": horizon,
                "mae": float(mae),
                "evaluated_predictions": count,
            }
            for model, horizon, mae, count in results
        ],
    }
