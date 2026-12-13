
import statistics
from collections import defaultdict

WINDOW_SIZE = 20
MIN_HISTORY = 10
Z_SCORE_THRESHOLD = 3.0

# Require two consecutive anomalous samples.
_anomaly_streaks = defaultdict(int)

# Start with gauges only. Cumulative counters need rate/delta processing.
GAUGE_METRICS = {
    "sentinelx_cpu_work_duration_ms",
    "sentinelx_memory_allocation_mb",
    "sentinelx_request_latency_average_ms",
}


def evaluate_anomaly(history: list[float], current_value: float):
    """
    Compare the current sample against historical samples.
    Returns (is_anomaly, score, severity).
    """

    if len(history) < MIN_HISTORY:
        return False, 0.0, None

    mean = statistics.mean(history)
    std_dev = statistics.pstdev(history)

    q1, q3 = statistics.quantiles(
        history,
        n=4,
        method="inclusive",
    )[0], statistics.quantiles(
        history,
        n=4,
        method="inclusive",
    )[2]

    iqr = q3 - q1

    z_score = (
        abs(current_value - mean) / std_dev
        if std_dev > 0
        else 0.0
    )

    lower_bound = q1 - 1.5 * iqr
    upper_bound = q3 + 1.5 * iqr

    z_anomaly = z_score >= Z_SCORE_THRESHOLD
    iqr_anomaly = (
        current_value < lower_bound
        or current_value > upper_bound
    )

    if not (z_anomaly or iqr_anomaly):
        return False, 0.0, None

    # A constant historical baseline has zero standard deviation.
    # In that case, use a fixed score for a detected IQR outlier.
    score = max(z_score, 4.0 if iqr_anomaly and std_dev == 0 else 0.0)

    severity = "HIGH" if score >= 4.0 else "MEDIUM"

    return True, score, severity


def update_anomaly_streak(
    service_id: int,
    metric_name: str,
    is_anomaly: bool,
) -> bool:
    """
    Returns True only when the second consecutive anomalous
    sample is observed.
    """

    key = (service_id, metric_name)

    if is_anomaly:
        _anomaly_streaks[key] += 1
    else:
        _anomaly_streaks[key] = 0

    return _anomaly_streaks[key] == 2
