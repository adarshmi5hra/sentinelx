
import asyncio
import logging
import os
from datetime import datetime, timezone
from app.correlator import correlate_anomaly
import httpx

from app.database import SessionLocal
from app.models import Anomaly, Metric, Service
from app.detector import (
    GAUGE_METRICS,
    evaluate_anomaly,
    update_anomaly_streak,
)

logger = logging.getLogger(__name__)

PROMETHEUS_URL = os.getenv(
    "PROMETHEUS_URL",
    "http://prometheus:9090",
)

COLLECTION_INTERVAL = 5

METRICS = [
    "sentinelx_http_requests_total",
    "sentinelx_work_requests_total",
    "sentinelx_http_errors_total",
    "sentinelx_request_latency_average_ms",
    "sentinelx_cpu_work_duration_ms",
    "sentinelx_memory_allocation_mb",
]


def process_sample(db, service, metric_name, value, timestamp):
    sample = Metric(
        service_id=service.id,
        metric=metric_name,
        value=value,
        timestamp=timestamp,
    )

    db.add(sample)
    db.commit()
    db.refresh(sample)

    if metric_name not in GAUGE_METRICS:
        return

    history_rows = (
        db.query(Metric.value)
        .filter(
            Metric.service_id == service.id,
            Metric.metric == metric_name,
            Metric.id != sample.id,
        )
        .order_by(Metric.timestamp.desc())
        .limit(20)
        .all()
    )

    history = [row[0] for row in reversed(history_rows)]

    is_anomaly, score, severity = evaluate_anomaly(
        history,
        value,
    )

    confirmed = update_anomaly_streak(
        service.id,
        metric_name,
        is_anomaly,
    )

    if confirmed:
    	anomaly = Anomaly(
        	service_id=service.id,
        	metric=metric_name,
        	score=score,
        	severity=severity,
        	timestamp=timestamp,
    	)

    # Save anomaly first
    	db.add(anomaly)
    	db.commit()
    	db.refresh(anomaly)

    # Correlate anomaly with an existing or new incident
    	incident = correlate_anomaly(db, anomaly)

    	logger.warning(
        	"ANOMALY DETECTED: service=%s metric=%s "
        	"value=%s score=%.2f severity=%s",
        	service.name,
        	metric_name,
        	value,
        	score,
        	severity,
    	)

    	logger.warning(
        	"ANOMALY CORRELATED: anomaly_id=%s incident_id=%s",
        	anomaly.id,
        	incident.id,
    	)

async def collect_metrics():
    async with httpx.AsyncClient(timeout=10.0) as client:
        while True:
            try:
                for metric_name in METRICS:
                    response = await client.get(
                        f"{PROMETHEUS_URL}/api/v1/query",
                        params={"query": metric_name},
                    )
                    response.raise_for_status()

                    payload = response.json()

                    if payload.get("status") != "success":
                        logger.warning(
                            "Prometheus query failed: %s",
                            metric_name,
                        )
                        continue

                    results = payload["data"]["result"]

                    for result in results:
                        labels = result.get("metric", {})
                        service_name = labels.get("service")

                        if not service_name:
                            continue

                        timestamp, value = result["value"]

                        db = SessionLocal()

                        try:
                            service = (
                                db.query(Service)
                                .filter(
                                    Service.name == service_name
                                )
                                .first()
                            )

                            if service is None:
                                logger.warning(
                                    "Unknown service: %s",
                                    service_name,
                                )
                                continue

                            process_sample(
                                db=db,
                                service=service,
                                metric_name=metric_name,
                                value=float(value),
                                timestamp=datetime.fromtimestamp(
                                    float(timestamp),
                                    tz=timezone.utc,
                                ),
                            )

                        except Exception:
                            db.rollback()
                            logger.exception(
                                "Failed to process metric %s",
                                metric_name,
                            )
                        finally:
                            db.close()

            except httpx.HTTPError:
                logger.exception(
                    "Prometheus connection failed"
                )
            except Exception:
                logger.exception(
                    "Metrics collection failed"
                )

            await asyncio.sleep(COLLECTION_INTERVAL)
