CXX ?= g++
CXXFLAGS ?= -O2
CPPFLAGS += -Isrc -pthread
WARN = -std=c++17 -Wall -Wextra -Wpedantic -Wshadow -Wconversion
LDLIBS += -lcrypto -pthread
PYTHON ?= python3
SOURCES = src/main.cpp src/help.cpp src/format.cpp src/scan.cpp src/report.cpp src/compare.cpp \
    src/output.cpp src/watch.cpp src/delta.cpp src/chain.cpp src/stream_chain.cpp src/recording.cpp \
    src/reader.cpp src/history.cpp src/inventory.cpp src/links.cpp src/duplicates.cpp src/profile.cpp \
    src/explain.cpp src/growth.cpp src/chunks.cpp src/runs.cpp src/move_index.cpp src/chunk_check.cpp \
    src/compose.cpp
OBJECTS = $(patsubst src/%.cpp,build/%.o,$(SOURCES))
HEADERS = $(wildcard src/*.hpp)

all: pathquill

pathquill: $(OBJECTS)
	$(CXX) $(LDFLAGS) $^ $(LDLIBS) -o $@

build/%.o: src/%.cpp tools/native.mk | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(WARN) -MMD -MP -c $< -o $@

build:
	mkdir -p $@

build/%_test: tests/%_test.cpp $(HEADERS) tools/native.mk | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(WARN) $< $(LDFLAGS) $(LDLIBS) -o $@

SUMMARY_OBJECTS = build/report.o build/move_index.o build/runs.o build/output.o build/reader.o build/scan.o build/format.o
build/watch_summary_test build/kind_events_test: build/%_test: tests/%_test.cpp $(SUMMARY_OBJECTS) $(HEADERS) tools/native.mk | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(WARN) $< $(SUMMARY_OBJECTS) $(LDFLAGS) $(LDLIBS) -o $@

build/reader_probe: tests/reader_probe.cpp build/reader.o build/format.o $(HEADERS) tools/native.mk | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(WARN) $< build/reader.o build/format.o $(LDFLAGS) $(LDLIBS) -o $@

DUPLICATE_OBJECTS = build/chain.o build/stream_chain.o build/delta.o build/recording.o \
                    build/duplicates.o build/inventory.o build/reader.o build/format.o build/runs.o build/output.o build/scan.o
build/duplicate_blocks: tests/duplicate_blocks.cpp $(DUPLICATE_OBJECTS) $(HEADERS) tools/native.mk | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(WARN) $< $(DUPLICATE_OBJECTS) $(LDFLAGS) $(LDLIBS) -o $@

# The read simulator is linked only into the generated-fixture test CLI.
build/busy_fixture: tests/busy_fixture.cpp $(OBJECTS) tools/native.mk | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(WARN) $< $(OBJECTS) $(LDFLAGS) -Wl,--wrap=read $(LDLIBS) -o $@

# Inject controlled descriptor rewind errors only in this test executable.
build/rewind_fixture: tests/rewind_fixture.cpp $(OBJECTS) tools/native.mk | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(WARN) $< $(OBJECTS) $(LDFLAGS) -Wl,--wrap=lseek $(LDLIBS) -o $@
