
#include <arpa/inet.h>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstring>
#include <iostream>
#include <mutex>
#include <netinet/in.h>
#include <sstream>
#include <string>
#include <sys/socket.h>
#include <thread>
#include <unistd.h>
#include <vector>
#include <algorithm>

constexpr int PORT = 8080;

std::atomic<long> total_requests{0};
std::atomic<long> work_requests{0};
std::atomic<long> error_requests{0};
std::atomic<long long> total_latency_ms{0};

std::atomic<int> cpu_work_ms{200};
std::atomic<int> memory_mb{0};
std::atomic<bool> failure_enabled{false};

std::vector<char> memory_buffer;
std::mutex memory_mutex;

std::string response(
    const std::string& body,
    const std::string& type = "application/json",
    const std::string& status = "200 OK"
) {
    std::ostringstream out;
    out << "HTTP/1.1 " << status << "\r\n"
        << "Content-Type: " << type << "\r\n"
        << "Content-Length: " << body.size() << "\r\n"
        << "Connection: close\r\n\r\n"
        << body;

    return out.str();
}

std::string get_body(const std::string& request) {
    auto pos = request.find("\r\n\r\n");
    if (pos == std::string::npos) return "";
    return request.substr(pos + 4);
}

int get_parameter(const std::string& body,
                  const std::string& key,
                  int fallback) {
    auto pos = body.find(key + "=");
    if (pos == std::string::npos) return fallback;

    try {
        return std::stoi(body.substr(pos + key.size() + 1));
    } catch (...) {
        return fallback;
    }
}

void handle_client(int client) {
    auto start = std::chrono::steady_clock::now();

    char buffer[8192] = {};
    int bytes = recv(client, buffer, sizeof(buffer) - 1, 0);

    if (bytes <= 0) {
        close(client);
        return;
    }

    std::string request(buffer, bytes);
    std::string body = get_body(request);

    total_requests++;

    std::string result;

    if (request.find("GET /health ") == 0) {
        result = response(
            R"({"status":"healthy","service":"sentinelx-cpp"})"
        );
    }
    else if (request.find("GET /api/work ") == 0) {
        work_requests++;

        if (failure_enabled.load()) {
            error_requests++;
            result = response(
                R"({"error":"simulated failure"})",
                "application/json",
                "503 Service Unavailable"
            );
        } else {
            volatile double value = 0.0;
            auto work_start = std::chrono::steady_clock::now();

            while (std::chrono::steady_clock::now() - work_start <
                   std::chrono::milliseconds(cpu_work_ms.load())) {
                for (int i = 1; i < 1000; ++i) {
                    value += std::sin(i) * std::cos(i);
                }
            }

            result = response(
                R"({"status":"completed","message":"work finished"})"
            );
        }
    }
    else if (request.find("POST /admin/load ") == 0) {
        int cpu = get_parameter(body, "cpu_ms", cpu_work_ms.load());
        int memory = get_parameter(body, "memory_mb", memory_mb.load());

        cpu = std::clamp(cpu, 0, 5000);
        memory = std::clamp(memory, 0, 256);

        {
            std::lock_guard<std::mutex> lock(memory_mutex);
            memory_buffer.resize(static_cast<size_t>(memory) * 1024 * 1024);
        }

        cpu_work_ms = cpu;
        memory_mb = memory;

        result = response(
            R"({"status":"updated","message":"workload configuration changed"})"
        );
    }
    else if (request.find("POST /admin/failure ") == 0) {
        bool enabled = body.find("enabled=true") != std::string::npos;
        failure_enabled = enabled;

        result = response(
            enabled
                ? R"({"status":"failure_enabled"})"
                : R"({"status":"failure_disabled"})"
        );
    }
    else if (request.find("GET /metrics ") == 0) {
        long count = total_requests.load();
        long long latency = total_latency_ms.load();

        std::ostringstream metrics;

        metrics << "# HELP sentinelx_http_requests_total Total HTTP requests\n"
                << "# TYPE sentinelx_http_requests_total counter\n"
                << "sentinelx_http_requests_total " << count << "\n"

                << "# HELP sentinelx_work_requests_total Work requests\n"
                << "# TYPE sentinelx_work_requests_total counter\n"
                << "sentinelx_work_requests_total " << work_requests.load() << "\n"

                << "# HELP sentinelx_http_errors_total Failed requests\n"
                << "# TYPE sentinelx_http_errors_total counter\n"
                << "sentinelx_http_errors_total " << error_requests.load() << "\n"

                << "# HELP sentinelx_request_latency_average_ms Average request latency\n"
                << "# TYPE sentinelx_request_latency_average_ms gauge\n"
                << "sentinelx_request_latency_average_ms "
                << (count > 0 ? static_cast<double>(latency) / count : 0) << "\n"

                << "# HELP sentinelx_cpu_work_duration_ms Configured CPU work duration\n"
                << "# TYPE sentinelx_cpu_work_duration_ms gauge\n"
                << "sentinelx_cpu_work_duration_ms " << cpu_work_ms.load() << "\n"

                << "# HELP sentinelx_memory_allocation_mb Configured memory allocation\n"
                << "# TYPE sentinelx_memory_allocation_mb gauge\n"
                << "sentinelx_memory_allocation_mb " << memory_mb.load() << "\n";

        result = response(metrics.str(), "text/plain; version=0.0.4");
    }
    else {
        error_requests++;
        result = response(
            R"({"error":"not found"})",
            "application/json",
            "404 Not Found"
        );
    }

    auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - start
    ).count();

    if (request.find("GET /metrics ") != 0) {
        total_latency_ms += elapsed;
    }

    send(client, result.c_str(), result.size(), 0);
    close(client);
}

int main() {
    int server = socket(AF_INET, SOCK_STREAM, 0);

    if (server < 0) {
        std::cerr << "Socket creation failed\n";
        return 1;
    }

    int opt = 1;
    setsockopt(server, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));

    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = INADDR_ANY;
    address.sin_port = htons(PORT);

    if (bind(server, reinterpret_cast<sockaddr*>(&address),
             sizeof(address)) < 0) {
        std::cerr << "Port binding failed\n";
        close(server);
        return 1;
    }

    if (listen(server, 128) < 0) {
        std::cerr << "Listen failed\n";
        close(server);
        return 1;
    }

    std::cout << "SentinelX service running on port "
              << PORT << std::endl;

    while (true) {
        int client = accept(server, nullptr, nullptr);

        if (client >= 0) {
            std::thread(handle_client, client).detach();
        }
    }

    close(server);
    return 0;
}

