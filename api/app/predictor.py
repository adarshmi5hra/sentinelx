
import asyncio
import logging
import statistics
from datetime import datetime, timedelta, timezone
from prophet import Prophet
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
MAX_RATE_INTERVAL_SECONDS = 30
PROPHET_MIN_OBSERVATIONS = 60
PROPHET_MAX_OBSERVATIONS = 500

def calculate_request_rate_points(
    db,
    service_id: int,
) -> list[tuple[datetime, float]]:
    """Convert cumulative counter samples into timestamped request rates."""

    rows = (
        db.query(Metric.timestamp, Metric.value)
        .filter(
            Metric.service_id == service_id,
            Metric.metric == COUNTER_METRIC,
        )
        .order_by(Metric.timestamp.desc())
        .limit(PROPHET_MAX_OBSERVATIONS + 1)
        .all()
    )

    rows.reverse()
    rate_points = []


    for previous, current in zip(rows, rows[1:]):
        previous_time, previous_value = previous
        current_time, current_value = current

        elapsed = (current_time - previous_time).total_seconds()
        delta = current_value - previous_value

        if (
            elapsed <= 0
            or elapsed > MAX_RATE_INTERVAL_SECONDS
            or delta < 0
        ):
            continue

        rate_points.append((current_time, delta / elapsed))

    return rate_points

def calculate_request_rates(
    db,
    service_id: int,
) -> list[float]:
    """Return request rates without timestamps for compatibility."""

    return [
        rate
        for _, rate in calculate_request_rate_points(db, service_id)
    ]


def calculate_linear_trend_forecast(
    rate_points: list[tuple[datetime, float]],
    horizon_minutes: int,
) -> float:
    """Forecast request rate using timestamp-aware linear regression."""

    recent_points = rate_points[-12:]

    if len(recent_points) < 5:
        raise ValueError("At least 5 observations are required")

    first_time = recent_points[0][0]

    # Express timestamps as elapsed minutes from the first observation.
    x_values = [
        (timestamp - first_time).total_seconds() / 60.0
        for timestamp, _ in recent_points
    ]
    y_values = [rate for _, rate in recent_points]

    x_mean = statistics.mean(x_values)
    y_mean = statistics.mean(y_values)

    denominator = sum(
        (x - x_mean) ** 2 for x in x_values
    )

    if denominator == 0:
        return max(0.0, y_mean)

    slope = sum(
        (x - x_mean) * (y - y_mean)
        for x, y in zip(x_values, y_values)
    ) / denominator

    latest_x = x_values[-1]
    future_x = latest_x + horizon_minutes

    forecast = y_mean + slope * (future_x - x_mean)

    return max(0.0, forecast)



def calculate_prophet_forecasts(
    rate_points: list[tuple[datetime, float]],
) -> dict[str, float]:
    """Train Prophet once and forecast all configured horizons."""

    if len(rate_points) < PROPHET_MIN_OBSERVATIONS:
        raise ValueError(
            f"Prophet requires at least "
            f"{PROPHET_MIN_OBSERVATIONS} observations"
        )

    recent_points = rate_points[-PROPHET_MAX_OBSERVATIONS:]

    import pandas as pd

    training_data = pd.DataFrame(
        [
            {
                "ds": timestamp.replace(tzinfo=None),
                "y": rate,
            }
            for timestamp, rate in recent_points
        ]
    )

    model = Prophet(
        daily_seasonality=False,
        weekly_seasonality=False,
        yearly_seasonality=False,
        changepoint_prior_scale=0.05,
    )

    model.fit(training_data)

    last_timestamp = training_data["ds"].max()

    future = pd.DataFrame(
        {
            "ds": [
                last_timestamp + timedelta(minutes=int(horizon[:-1]))
                for horizon in HORIZONS
            ]
        }
    )

    forecast = model.predict(future)

    return {
        horizon: max(0.0, float(value))
        for horizon, value in zip(HORIZONS, forecast["yhat"])
    }



def generate_predictions(db, service: Service) -> int:
    rate_points = calculate_request_rate_points(db, service.id)

    if len(rate_points) < 5:
        logger.info(
            "Insufficient request-rate history for %s",
            service.name,
        )
        return 0

    rates = [rate for _, rate in rate_points]
    created_at = datetime.now(timezone.utc)

    # Train Prophet once per service per prediction cycle.
    prophet_forecasts = {}

    if len(rate_points) >= PROPHET_MIN_OBSERVATIONS:
        try:
            prophet_forecasts = calculate_prophet_forecasts(
                rate_points
            )
        except Exception:
            logger.exception(
                "Prophet forecasting failed for %s",
                service.name,
            )

    total_predictions = 0

    for horizon in HORIZONS:
        minutes = int(horizon[:-1])

        rolling_forecast = statistics.mean(rates[-12:])

        trend_forecast = calculate_linear_trend_forecast(
            rate_points,
            minutes,
        )

        models = [
            ("rolling_mean_v1", rolling_forecast),
            ("linear_trend_v1", trend_forecast),
        ]

        if horizon in prophet_forecasts:
            models.append(
                ("prophet_v1", prophet_forecasts[horizon])
            )

        for model_name, forecast in models:
            prediction = Prediction(
                service_id=service.id,
                metric=PREDICTION_METRIC,
                horizon=horizon,
                predicted_value=forecast,
                model=model_name,
                created_at=created_at,
                target_at=created_at + timedelta(minutes=minutes),
            )

            db.add(prediction)
            total_predictions += 1

    return total_predictions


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
