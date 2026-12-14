
import asyncio
import logging
import statistics
from datetime import datetime, timedelta, timezone

from app.database import SessionLocal
from app.models import Metric, Prediction, Service

logger = logging.getLogger(__name__)

PREDICTION_INTERVAL = 60
EVALUATION_INTERVAL = 15
HORIZONS = ["5m", "15m", "30m"]

COUNTER_METRIC = "sentinelx_http_requests_total"
PREDICTION_METRIC = "sentinelx_http_requests_per_second"

# Maximum distance allowed between target time and observed samples.
SAMPLE_TOLERANCE_SECONDS = 30


def calculate_request_rates(
    db,
    service_id: int,
) -> list[float]:
    """Convert cumulative HTTP counter samples into request rates."""

    rows = (
        db.query(Metric.timestamp, Metric.value)
        .filter(
            Metric.service_id == service_id,
            Metric.metric == COUNTER_METRIC,
        )
        .order_by(Metric.timestamp.desc())
        .limit(61)
        .all()
    )

    rows.reverse()
    rates = []

    for previous, current in zip(rows, rows[1:]):
        previous_time, previous_value = previous
        current_time, current_value = current

        elapsed = (current_time - previous_time).total_seconds()
        delta = current_value - previous_value

        if elapsed <= 0 or delta < 0:
            continue

        rates.append(delta / elapsed)

    return rates


def generate_predictions(db, service: Service) -> int:
    rates = calculate_request_rates(db, service.id)

    if len(rates) < 5:
        logger.info(
            "Insufficient request-rate history for %s",
            service.name,
        )
        return 0

    forecast = statistics.mean(rates[-12:])
    created_at = datetime.now(timezone.utc)

    for horizon in HORIZONS:
        minutes = int(horizon[:-1])

        prediction = Prediction(
            service_id=service.id,
            metric=PREDICTION_METRIC,
            horizon=horizon,
            predicted_value=forecast,
            model="rolling_mean_v1",
            created_at=created_at,
            target_at=created_at + timedelta(minutes=minutes),
        )

        db.add(prediction)

    return len(HORIZONS)


def calculate_actual_rate(
    db,
    service_id: int,
    target_at: datetime,
):
    """
    Calculate request rate using counter samples immediately
    before and after the forecast target time.
    """

    tolerance = timedelta(seconds=SAMPLE_TOLERANCE_SECONDS)

    before = (
        db.query(Metric.timestamp, Metric.value)
        .filter(
            Metric.service_id == service_id,
            Metric.metric == COUNTER_METRIC,
            Metric.timestamp < target_at,
            Metric.timestamp >= target_at - tolerance,
        )
        .order_by(Metric.timestamp.desc())
        .first()
    )

    after = (
        db.query(Metric.timestamp, Metric.value)
        .filter(
            Metric.service_id == service_id,
            Metric.metric == COUNTER_METRIC,
            Metric.timestamp >= target_at,
            Metric.timestamp <= target_at + tolerance,
        )
        .order_by(Metric.timestamp.asc())
        .first()
    )

    if before is None or after is None:
        return None

    before_time, before_value = before
    after_time, after_value = after

    elapsed = (after_time - before_time).total_seconds()
    delta = after_value - before_value

    # Do not evaluate invalid intervals or counter resets.
    if elapsed <= 0 or delta < 0:
        return None

    return delta / elapsed


def evaluate_pending_predictions(db) -> int:
    """Evaluate forecasts whose target times have passed."""

    now = datetime.now(timezone.utc)
    tolerance = timedelta(seconds=SAMPLE_TOLERANCE_SECONDS)

    pending = (
        db.query(Prediction)
        .filter(
            Prediction.evaluated_at.is_(None),
            Prediction.target_at.isnot(None),
            Prediction.target_at <= now - tolerance,
        )
        .order_by(Prediction.target_at.asc())
        .limit(200)
        .all()
    )

    evaluated_count = 0

    for prediction in pending:
        actual = calculate_actual_rate(
            db,
            prediction.service_id,
            prediction.target_at,
        )

        if actual is None:
            # Leave pending; the required samples may arrive later.
            continue

        prediction.actual_value = actual
        prediction.absolute_error = abs(
            prediction.predicted_value - actual
        )
        prediction.evaluated_at = now

        evaluated_count += 1

        logger.info(
            "FORECAST EVALUATED: prediction_id=%s "
            "horizon=%s predicted=%.5f actual=%.5f error=%.5f",
            prediction.id,
            prediction.horizon,
            prediction.predicted_value,
            actual,
            prediction.absolute_error,
        )

    db.commit()
    return evaluated_count


async def run_prediction_loop():
    while True:
        db = SessionLocal()

        try:
            services = db.query(Service).all()
            total_predictions = 0

            for service in services:
                total_predictions += generate_predictions(
                    db,
                    service,
                )

            db.commit()

            logger.info(
                "Prediction cycle completed: %s predictions saved",
                total_predictions,
            )

        except Exception:
            db.rollback()
            logger.exception("Prediction cycle failed")

        finally:
            db.close()

        await asyncio.sleep(PREDICTION_INTERVAL)


async def run_evaluation_loop():
    while True:
        db = SessionLocal()

        try:
            evaluated = evaluate_pending_predictions(db)

            if evaluated:
                logger.info(
                    "Forecast evaluation cycle: %s evaluated",
                    evaluated,
                )

        except Exception:
            db.rollback()
            logger.exception("Forecast evaluation failed")

        finally:
            db.close()

        await asyncio.sleep(EVALUATION_INTERVAL)
