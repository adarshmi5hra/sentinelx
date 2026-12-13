cmake_minimum_required(VERSION 3.16)

project(sentinelx_cpp_service LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable(cpp-demo-service src/main.cpp)

target_compile_options(cpp-demo-service PRIVATE
    -Wall
    -Wextra
    -O2
)
