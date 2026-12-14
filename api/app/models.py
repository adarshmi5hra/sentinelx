from datetime import datetime
from sqlalchemy import Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import BigInteger, Column, DateTime, String, func
from sqlalchemy import Text
from sqlalchemy.dialects.postgresql import JSONB
from app.database import Base

from sqlalchemy import Float, ForeignKey

class Service(Base):
    __tablename__ = "services"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    name = Column(String(150), unique=True, nullable=False)
    namespace = Column(String(150))
    deployment = Column(String(150))
    owner = Column(String(150))
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

class Metric(Base):
    __tablename__ = "metrics"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    service_id = Column(
        BigInteger,
        ForeignKey("services.id"),
        nullable=True
    )
    metric = Column(String(150), nullable=False)
    value = Column(Float, nullable=False)
    timestamp = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )
class Anomaly(Base):
    __tablename__ = "anomalies"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    service_id = Column(
        BigInteger,
        ForeignKey("services.id"),
        nullable=True
    )
    metric = Column(String(150), nullable=False)
    score = Column(Float, nullable=False)
    severity = Column(String(30), nullable=False)
    timestamp = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )
class Incident(Base):
    __tablename__ = "incidents"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    service_id = Column(
        BigInteger,
        ForeignKey("services.id"),
        nullable=True
    )
    severity = Column(String(30), nullable=False)
    status = Column(
        String(30),
        server_default="OPEN"
    )
    probable_cause = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class IncidentEvent(Base):
    __tablename__ = "incident_events"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    incident_id = Column(
        BigInteger,
        ForeignKey("incidents.id"),
        nullable=True
    )
    event_type = Column(String(100), nullable=False)
    evidence = Column(
        JSONB,
        server_default="{}"
    )
    timestamp = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )
class Prediction(Base):
    __tablename__ = "predictions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)

    service_id = Column(
        BigInteger,
        ForeignKey("services.id"),
        nullable=True
    )

    metric = Column(String(150), nullable=False)
    horizon = Column(String(30), nullable=False)
    predicted_value = Column(Float, nullable=False)
    model = Column(String(100), nullable=True)

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    target_at = Column(DateTime(timezone=True), nullable=True)
    actual_value = Column(Float, nullable=True)
    absolute_error = Column(Float, nullable=True)
    evaluated_at = Column(DateTime(timezone=True), nullable=True)
