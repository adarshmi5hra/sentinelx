from fastapi import FastAPI, HTTPException
import httpx
import os

app = FastAPI(
    title="SentinelX API",
    description="Autonomous Kubernetes Incident Prevention Platform",
    version="0.1.0",
)

CPP_SERVICE_URL = os.getenv(
    "CPP_SERVICE_URL",
    "http://localhost:8080"
)


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "service": "sentinelx-api"
    }


@app.get("/services")
def list_services():
    return {
        "services": [
            {
                "name": "sentinelx-cpp",
                "type": "workload-generator",
                "status": "registered"
            }
        ]
    }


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
        raise HTTPException(
            status_code=503,
            detail=f"C++ service unavailable: {exc}"
        )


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
                "metrics": response.text
            }

    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Metrics unavailable: {exc}"
        )
