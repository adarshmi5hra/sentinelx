
from datetime import timedelta

from sqlalchemy.orm import Session

from app.models import Anomaly, Incident, IncidentEvent

CORRELATION_WINDOW_MINUTES = 10

SEVERITY_RANK = {
    "LOW": 1,
    "MEDIUM": 2,
    "HIGH": 3,
    "CRITICAL": 4,
}


def describe_anomaly(metric: str) -> str:
    """
    Generate a cautious explanation for an anomaly.
    These are investigation hints, not confirmed root causes.
    """

    descriptions = {
        "sentinelx_request_latency_average_ms":
            "Elevated request latency detected. Investigate "
            "request load, CPU contention, and downstream dependencies.",

        "sentinelx_cpu_work_duration_ms":
            "Configured CPU work duration changed. Investigate "
            "workload intensity and actual CPU utilization.",

        "sentinelx_memory_allocation_mb":
            "Configured memory allocation changed. Investigate "
            "application memory behavior and resource pressure.",
    }

    return descriptions.get(
        metric,
        f"Abnormal behavior detected in metric: {metric}. "
        "Further investigation is required.",
    )


def correlate_anomaly(
    db: Session,
    anomaly: Anomaly,
) -> Incident:
    """
    Attach an anomaly to an existing open incident for the same
    service within the correlation window, or create a new incident.
    """

    # Prevent the same anomaly from being attached twice.
    existing_event = (
        db.query(IncidentEvent)
        .filter(
            IncidentEvent.event_type == "ANOMALY_DETECTED",
            IncidentEvent.evidence["anomaly_id"].astext
            == str(anomaly.id),
        )
        .first()
    )

    if existing_event:
        return db.query(Incident).filter(
            Incident.id == existing_event.incident_id
        ).first()

    window_start = (
        anomaly.timestamp
        - timedelta(minutes=CORRELATION_WINDOW_MINUTES)
    )

    # Find a recent open incident for this service.
    incident = (
    db.query(Incident)
    .join(
        IncidentEvent,
        IncidentEvent.incident_id == Incident.id,
    )
    .filter(
        Incident.service_id == anomaly.service_id,
        Incident.status.in_(["OPEN", "ACKNOWLEDGED"]),
        IncidentEvent.timestamp >= window_start,
    )
    .order_by(IncidentEvent.timestamp.desc())
    .first()
    )

    cause = describe_anomaly(anomaly.metric)

    if incident is None:
        incident = Incident(
            service_id=anomaly.service_id,
            severity=anomaly.severity,
            status="OPEN",
            probable_cause=cause,
        )

        db.add(incident)
        db.flush()

    else:
        # Keep the highest severity among contributing anomalies.
        current_rank = SEVERITY_RANK.get(incident.severity, 0)
        new_rank = SEVERITY_RANK.get(anomaly.severity, 0)

        if new_rank > current_rank:
            incident.severity = anomaly.severity

        # Preserve distinct investigation hints.
        existing_causes = (
            incident.probable_cause.split(" | ")
            if incident.probable_cause
            else []
        )

        if cause not in existing_causes:
            existing_causes.append(cause)

        incident.probable_cause = " | ".join(existing_causes)

    # Save the contributing anomaly as incident evidence.
    event = IncidentEvent(
        incident_id=incident.id,
        event_type="ANOMALY_DETECTED",
        evidence={
            "anomaly_id": anomaly.id,
            "service_id": anomaly.service_id,
            "metric": anomaly.metric,
            "score": anomaly.score,
            "severity": anomaly.severity,
            "timestamp": anomaly.timestamp.isoformat(),
        },
        timestamp=anomaly.timestamp,
    )

    db.add(event)
    db.commit()
    db.refresh(incident)

    return incident
