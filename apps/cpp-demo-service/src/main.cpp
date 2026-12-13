#include <arpa/inet.h>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstring>
#include <iostream>
#include <netinet/in.h>
#include <sstream>
#include <string>
#include <sys/socket.h>
#include <unistd.h>

constexpr int PORT = 8080;

std::atomic<long> total_requests{0};
std::atomic<long> work_requests{0};

std::string response(const std::string& body,
                     const std::string& type = "application/json",
                     const std::string& status = "200 OK") {
    std::ostringstream out;
    out << "HTTP/1.1 " << status << "\r\n"
        << "Content-Type: " << type << "\r\n"
        << "Content-Length: " << body.size() << "\r\n"
        << "Connection: close\r\n\r\n"
        << body;
    return out.str();
}

void handle_client(int client) {
    char buffer[4096] = {0};

    int bytes = recv(client, buffer, sizeof(buffer) - 1, 0);

    if (bytes <= 0) {
        close(client);
        return;
    }

    std::string request(buffer);
    total_requests++;

    std::string result;

    if (request.find("GET /health ") == 0) {
        result = response(R"({"status":"healthy","service":"sentinelx-cpp"})");
    }
    else if (request.find("GET /api/work ") == 0) {
        work_requests++;

        volatile double value = 0.0;
        auto start = std::chrono::steady_clock::now();

        while (std::chrono::steady_clock::now() - start <
               std::chrono::milliseconds(200)) {
            for (int i = 1; i < 1000; ++i) {
                value += std::sin(i) * std::cos(i);
            }
        }

        result = response(R"({"status":"completed","work_duration_ms":200})");
    }
    else if (request.find("GET /metrics ") == 0) {
        std::ostringstream metrics;

        metrics << "# HELP sentinelx_http_requests_total Total HTTP requests\n"
                << "# TYPE sentinelx_http_requests_total counter\n"
                << "sentinelx_http_requests_total " << total_requests.load() << "\n"
                << "# HELP sentinelx_work_requests_total Total work requests\n"
                << "# TYPE sentinelx_work_requests_total counter\n"
                << "sentinelx_work_requests_total " << work_requests.load() << "\n";

        result = response(metrics.str(), "text/plain; version=0.0.4");
    }
    else {
        result = response(
            R"({"error":"not found"})",
            "application/json",
            "404 Not Found"
        );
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

    if (listen(server, 10) < 0) {
        std::cerr << "Listen failed\n";
        close(server);
        return 1;
    }

    std::cout << "SentinelX C++ service running on port "
              << PORT << std::endl;

    while (true) {
        int client = accept(server, nullptr, nullptr);

        if (client >= 0) {
            handle_client(client);
        }
    }

    close(server);
    return 0;
}
