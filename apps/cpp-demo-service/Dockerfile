
# Stage 1: Build
FROM gcc:14-bookworm AS builder

RUN apt-get update && apt-get install -y cmake \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY CMakeLists.txt .
COPY src/ ./src/
COPY include/ ./include/

RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
    && cmake --build build -j$(nproc)

# Stage 2: Runtime
# Use the same base to ensure compatible C++ runtime libraries.
FROM gcc:14-bookworm AS runtime

RUN useradd --system --uid 10001 sentinelx

WORKDIR /app

COPY --from=builder /app/build/cpp-demo-service /app/cpp-demo-service

USER 10001

EXPOSE 8080

CMD ["./cpp-demo-service"]

