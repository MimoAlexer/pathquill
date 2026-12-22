# Keep the executable build independent of edits to examples and test recipes.
include tools/native.mk

# Preserve the literal user-supplied paths, including Make metacharacters.
# Pass them through the environment so the shell only sees quoted values.
ifneq ($(filter install,$(MAKECMDGOALS)),)
override PREFIX := $(value PREFIX)
override DESTDIR := $(value DESTDIR)
export PREFIX DESTDIR
endif

.PHONY: install
install: pathquill
	$(PYTHON) -I -S -B tools/install.py --prefix "$$PREFIX" --destdir "$${DESTDIR:-/}"

DEMOS := demo demo-moves demo-external-moves demo-summary demo-resume demo-delta demo-history \
    demo-history-steps demo-history-by-step demo-history-window demo-history-filter \
    demo-history-transitions demo-history-rank demo-transition-order demo-stream-steps \
    demo-stream-squash demo-squash-window demo-stream-history demo-inspect demo-footprint demo-digest demo-saved-queries \
    demo-select demo-limits demo-capture demo-profiles demo-events demo-kind-events demo-squash demo-links \
    demo-link-trace demo-duplicates demo-external-duplicates demo-watch-report demo-watch-summary \
    demo-watch-bounds demo-wait-settled demo-watch-capacity demo-debounce-stats demo-retries demo-explain demo-budget demo-growth demo-external-growth \
    demo-watch-delta demo-watch-record demo-recording demo-recorded-queries demo-recorded-diff \
    demo-recorded-storage demo-seal demo-through-scan demo-live-recording demo-compare \
    demo-compare-chunks demo-steps demo-report-file demo-compose demo-chunks demo-chunk-live

BENCHMARKS := bench bench-watch bench-watch-summary bench-watch-capacity bench-watch-record bench-recording \
    bench-recorded-queries bench-recorded-diff bench-recorded-storage bench-seal bench-through-scan \
    bench-live-recording bench-compare bench-compare-chunks bench-large bench-saved-queries \
    bench-footprint bench-digest bench-link-trace bench-jobs bench-moves bench-external-moves bench-chain bench-duplicates \
    bench-external-duplicates bench-growth bench-external-growth bench-steps bench-history-steps \
    bench-history-by-step bench-history-window bench-history-filter bench-history-transitions \
    bench-history-rank bench-transition-order bench-stream-steps bench-stream-squash \
    bench-squash-window bench-stream-history bench-dense bench-compose bench-chunks bench-chunk-live

.PHONY: all test walkthrough demos benchmarks $(DEMOS) $(BENCHMARKS) bench-busy dist clean

test: pathquill build/rewind_fixture build/watch_summary_test build/kind_events_test build/watch_bounds_test build/wait_settled_test build/debounce_limits_test build/debounce_stats_test build/net_watch_test build/budget_test build/retry_test build/busy_fixture build/duplicate_blocks build/reader_probe build/glob_test build/descendant_test build/model_test build/latency_test build/workers_test
	./build/glob_test
	./build/descendant_test
	./build/model_test
	./build/latency_test
	./build/workers_test
	./build/budget_test
	./build/net_watch_test
	./build/watch_summary_test
	./build/kind_events_test
	./build/watch_bounds_test
	./build/wait_settled_test
	./build/debounce_limits_test
	./build/debounce_stats_test
	./build/duplicate_blocks
	./build/retry_test
	$(PYTHON) tests/busy_watch.py ./pathquill ./build/busy_fixture -v
	$(PYTHON) tests/oracle.py ./pathquill
	$(PYTHON) tests/release.py ./pathquill
	$(PYTHON) tests/scan_limits.py ./pathquill -v
	$(PYTHON) -B tests/compose.py ./pathquill -v
	$(PYTHON) -B tests/compose_edges.py ./pathquill ./build/busy_fixture ./build/rewind_fixture -v
	$(PYTHON) -B examples/compose_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/chunks.py ./pathquill -v
	$(PYTHON) -B tests/chunk_live.py ./pathquill -v
	$(PYTHON) -B tests/chunk_failures.py ./pathquill ./build/busy_fixture ./build/rewind_fixture -v
	$(PYTHON) -B tests/chunk_live_failures.py ./pathquill ./build/busy_fixture ./build/rewind_fixture -v
	$(PYTHON) -B examples/chunk_bench.py ./pathquill --rows 1500 --chunk-entries 47 --limit-mib 0
	$(PYTHON) -B examples/chunk_live_bench.py ./pathquill --rows 1500 --chunk-entries 47 --limit-mib 0
	$(PYTHON) tests/redirection.py ./pathquill -v
	$(PYTHON) tests/dest_diagnostics.py ./pathquill -v
	$(PYTHON) tests/watch_backpressure.py ./pathquill -v
	$(PYTHON) tests/header_edge.py ./pathquill -v
	$(PYTHON) tests/integration.py ./pathquill
	$(PYTHON) -B tests/compare.py ./pathquill -v
	$(PYTHON) -B tests/compare_chunks.py ./pathquill -v
	$(PYTHON) -B tests/compare_chunk_faults.py ./pathquill ./build/busy_fixture ./build/rewind_fixture -v
	$(PYTHON) -B examples/compare_chunks_bench.py ./pathquill --rows 1500 --chunk-entries 47 --limit-mib 0 --also-summary
	$(PYTHON) -B tests/compare_faults.py ./pathquill ./build/busy_fixture -v
	$(PYTHON) -B examples/compare_bench.py ./pathquill --rows 150 --rounds 1
	$(PYTHON) tests/moves.py ./pathquill
	$(PYTHON) tests/atomic_output.py ./pathquill
	$(PYTHON) -B tests/report_file.py ./pathquill -v
	$(PYTHON) -B tests/rewind.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/dense_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) tests/resume.py ./pathquill -v
	$(PYTHON) tests/cache.py ./pathquill
	$(PYTHON) tests/delta.py ./pathquill -v
	$(PYTHON) tests/chain.py ./pathquill -v
	$(PYTHON) -B tests/stream_steps.py ./pathquill -v
	$(PYTHON) -B tests/stream_squash.py ./pathquill -v
	$(PYTHON) -B tests/squash_window.py ./pathquill -v
	$(PYTHON) -B tests/squash_window_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/squash_window_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B examples/stream_squash_bench.py ./pathquill --rows 1100 --limit-mib 0
	$(PYTHON) -B tests/stream_step_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/stream_steps_bench.py ./pathquill --rows 1100 --limit-mib 0
	$(PYTHON) tests/squash.py ./pathquill -v
	$(PYTHON) examples/chain_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) tests/hierarchy.py ./pathquill -v
	$(PYTHON) tests/history.py ./pathquill -v
	$(PYTHON) -B tests/history_steps.py ./pathquill -v
	$(PYTHON) -B tests/history_by_step.py ./pathquill -v
	$(PYTHON) -B tests/history_by_step_edges.py ./pathquill -v
	$(PYTHON) -B examples/history_by_step_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/stream_history.py ./pathquill -v
	$(PYTHON) -B examples/stream_history_bench.py ./pathquill --rows 1100 --limit-mib 0
	$(PYTHON) -B tests/history_passes.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/history_steps_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) tests/jobs.py ./pathquill $(if $(findstring -fsanitize=,$(CPPFLAGS) $(CXXFLAGS) $(LDFLAGS)),--instrumented)
	$(PYTHON) tests/inventory.py ./pathquill -v
	$(PYTHON) -B tests/saved_queries.py ./pathquill -v
	$(PYTHON) -B tests/recorded_queries.py ./pathquill -v
	$(PYTHON) -B tests/recorded_diff.py ./pathquill -v
	$(PYTHON) -B tests/footprint.py ./pathquill -v
	$(PYTHON) -B examples/footprint_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/digest.py ./pathquill -v
	$(PYTHON) -B tests/digest_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/digest_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/recorded_storage.py ./pathquill -v
	$(PYTHON) -B examples/recorded_storage_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B examples/recorded_diff_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/recorded_query_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B tests/history_filter.py ./pathquill -v
	$(PYTHON) -B tests/history_rank.py ./pathquill -v
	$(PYTHON) -B tests/history_rank_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/history_rank_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/transition_order.py ./pathquill -v
	$(PYTHON) -B tests/transition_order_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/transition_order_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/history_transitions.py ./pathquill -v
	$(PYTHON) -B examples/history_transitions_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/history_filter_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/history_filter_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/history_window.py ./pathquill -v
	$(PYTHON) -B tests/history_window_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/history_window_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B examples/recorded_queries_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/saved_query_faults.py ./pathquill -v
	$(PYTHON) -B examples/saved_queries_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) tests/links.py ./pathquill -v
	$(PYTHON) -B tests/link_trace.py ./pathquill -v
	$(PYTHON) -B tests/link_outcomes.py ./pathquill -v
	$(PYTHON) -B examples/link_trace_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) tests/duplicates.py ./pathquill -v
	$(PYTHON) -B tests/external_duplicates.py ./pathquill -v
	$(PYTHON) -B tests/external_duplicate_faults.py ./pathquill ./build/busy_fixture ./build/rewind_fixture -v
	$(PYTHON) -B examples/external_duplicates_bench.py ./pathquill --rows 1500 --chunk-entries 47 --limit-mib 0 --also-summary --also-ordinary
	$(PYTHON) tests/growth.py ./pathquill -v
	$(PYTHON) -B tests/external_growth.py ./pathquill -v
	$(PYTHON) -B tests/ordered_reports.py ./pathquill ./build/busy_fixture ./build/rewind_fixture -v
	$(PYTHON) -B examples/external_growth_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) examples/growth_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) examples/duplicates_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/install.py ./pathquill -v
	$(PYTHON) -B tests/install_faults.py ./pathquill -v
	$(PYTHON) tests/packaging.py
	$(PYTHON) tests/selection.py ./pathquill -v
	$(PYTHON) tests/watch_limits.py ./pathquill -v
	$(PYTHON) -B tests/debounce_stats.py ./pathquill -v
	$(PYTHON) -B tests/debounce_stats_faults.py ./pathquill ./build/busy_fixture -v
	$(PYTHON) -B tests/watch_capacity.py ./pathquill -v
	$(PYTHON) -B tests/watch_capacity_faults.py ./pathquill ./build/busy_fixture -v
	$(PYTHON) -B examples/watch_capacity_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) -B tests/kind_events.py ./pathquill -v
	$(PYTHON) -B tests/wait_settled.py ./pathquill -v
	$(PYTHON) -B tests/wait_settled_faults.py ./pathquill ./build/busy_fixture -v
	$(PYTHON) -B tests/watch_bounds.py ./pathquill -v
	$(PYTHON) -B tests/watch_bounds_faults.py ./pathquill ./build/busy_fixture -v
	$(PYTHON) tests/watch_report.py ./pathquill -v
	$(PYTHON) -B tests/watch_summary.py ./pathquill -v
	$(PYTHON) -B tests/watch_summary_edges.py ./pathquill -v
	$(PYTHON) -B examples/watch_summary_bench.py ./pathquill --rows 10 --rounds 1
	$(PYTHON) -B examples/watch_summary_bench.py ./pathquill --rows 12 --rounds 1 --debounce-stats
	$(PYTHON) tests/watch_delta.py ./pathquill -v
	$(PYTHON) -B tests/watch_record.py ./pathquill -v
	$(PYTHON) -B tests/watch_record_faults.py ./pathquill -v
	$(PYTHON) -B tests/recording.py ./pathquill -v
	$(PYTHON) -B tests/seal.py ./pathquill -v
	$(PYTHON) -B tests/seal_edges.py ./pathquill -v
	$(PYTHON) -B examples/seal_bench.py ./pathquill --steps 50 --rounds 1
	$(PYTHON) -B tests/through_scan.py ./pathquill -v
	$(PYTHON) -B tests/through_scan_live.py ./pathquill -v
	$(PYTHON) -B examples/through_scan_bench.py ./pathquill --steps 50
	$(PYTHON) -B tests/live_recording.py ./pathquill -v
	$(PYTHON) -B tests/live_recording_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/live_recording_bench.py ./pathquill --rows 1100 --limit-mib 0
	$(PYTHON) -B tests/recording_faults.py ./pathquill ./build/rewind_fixture -v
	$(PYTHON) -B examples/recording_bench.py ./pathquill --steps 40
	$(PYTHON) -B examples/watch_record_bench.py ./pathquill --rows 150 --rounds 1
	$(PYTHON) tests/watch_net.py ./pathquill -v
	$(PYTHON) -B tests/step_live.py ./pathquill -v
	$(PYTHON) -B examples/step_bench.py ./pathquill --rows 700 --runs 1
	$(PYTHON) tests/capture_check.py ./pathquill -v
	$(PYTHON) tests/profiles.py ./pathquill -v
	$(PYTHON) tests/explain.py ./pathquill -v
	$(PYTHON) tests/unicode_profiles.py ./pathquill
	$(PYTHON) tests/events.py ./pathquill -v
	$(PYTHON) tests/command_help.py ./pathquill
	$(PYTHON) -B tests/documentation.py -v
	$(PYTHON) -B tests/walkthrough.py ./pathquill -v
	$(PYTHON) tests/stream_moves.py ./pathquill
	$(PYTHON) -B tests/external_moves.py ./pathquill -v
	$(PYTHON) -B tests/external_move_faults.py ./pathquill ./build/busy_fixture ./build/rewind_fixture -v
	$(PYTHON) -B examples/external_moves_bench.py ./pathquill --rows 1500 --chunk-entries 47 --limit-mib 0 --also-summary
	$(PYTHON) tests/second_pass.py ./build/reader_probe
	$(PYTHON) examples/move_bench.py ./pathquill --rows 1500 --limit-mib 0
	$(PYTHON) examples/large.py ./pathquill --rows 2500 --limit-mib 0

walkthrough: pathquill
	$(PYTHON) -B tests/documentation.py -v
	$(PYTHON) -B tests/walkthrough.py ./pathquill -v

demos: $(DEMOS)

benchmarks: $(BENCHMARKS)

demo: pathquill
	$(PYTHON) examples/demo.py ./pathquill

demo-external-moves: pathquill
	$(PYTHON) -B examples/external_moves.py ./pathquill

bench-external-moves: pathquill
	$(PYTHON) -B examples/external_moves_bench.py ./pathquill

demo-moves: pathquill
	$(PYTHON) examples/demo.py ./pathquill moves

demo-summary: pathquill
	$(PYTHON) examples/demo.py ./pathquill summary

demo-resume: pathquill
	$(PYTHON) examples/resume.py ./pathquill

demo-delta: pathquill
	$(PYTHON) examples/delta.py ./pathquill

demo-stream-history: pathquill
	$(PYTHON) -B examples/stream_history.py ./pathquill

bench-stream-history: pathquill
	$(PYTHON) -B examples/stream_history_bench.py ./pathquill

demo-squash-window: pathquill
	$(PYTHON) -B examples/squash_window.py ./pathquill

bench-squash-window: pathquill
	$(PYTHON) -B examples/squash_window_bench.py ./pathquill

demo-stream-squash: pathquill
	$(PYTHON) -B examples/stream_squash.py ./pathquill

bench-stream-squash: pathquill
	$(PYTHON) -B examples/stream_squash_bench.py ./pathquill

demo-stream-steps: pathquill
	$(PYTHON) -B examples/stream_steps.py ./pathquill

bench-stream-steps: pathquill
	$(PYTHON) -B examples/stream_steps_bench.py ./pathquill

demo-transition-order: pathquill
	$(PYTHON) -B examples/transition_order.py ./pathquill

bench-transition-order: pathquill
	$(PYTHON) -B examples/transition_order_bench.py ./pathquill

demo-history-rank: pathquill
	$(PYTHON) -B examples/history_rank.py ./pathquill

bench-history-rank: pathquill
	$(PYTHON) -B examples/history_rank_bench.py ./pathquill

demo-history-transitions: pathquill
	$(PYTHON) -B examples/history_transitions.py ./pathquill

bench-history-transitions: pathquill
	$(PYTHON) -B examples/history_transitions_bench.py ./pathquill

demo-history-filter: pathquill
	$(PYTHON) -B examples/history_filter.py ./pathquill

bench-history-filter: pathquill
	$(PYTHON) -B examples/history_filter_bench.py ./pathquill

demo-history-window: pathquill
	$(PYTHON) -B examples/history_window.py ./pathquill

bench-history-window: pathquill
	$(PYTHON) -B examples/history_window_bench.py ./pathquill

demo-history-by-step: pathquill
	$(PYTHON) -B examples/history_by_step.py ./pathquill

bench-history-by-step: pathquill
	$(PYTHON) -B examples/history_by_step_bench.py ./pathquill

demo-history-steps: pathquill
	$(PYTHON) -B examples/history_steps.py ./pathquill

bench-history-steps: pathquill
	$(PYTHON) -B examples/history_steps_bench.py ./pathquill

demo-history: pathquill
	$(PYTHON) examples/history.py ./pathquill

demo-saved-queries: pathquill
	$(PYTHON) -B examples/saved_queries.py ./pathquill

bench-saved-queries: pathquill
	$(PYTHON) -B examples/saved_queries_bench.py ./pathquill

demo-footprint: pathquill
	$(PYTHON) -B examples/footprint.py ./pathquill

bench-footprint: pathquill
	$(PYTHON) -B examples/footprint_bench.py ./pathquill

demo-digest: pathquill
	$(PYTHON) -B examples/digest.py ./pathquill

bench-digest: pathquill
	$(PYTHON) -B examples/digest_bench.py ./pathquill

demo-inspect: pathquill
	$(PYTHON) examples/inventory.py ./pathquill

demo-select: pathquill
	$(PYTHON) examples/selection.py ./pathquill

demo-limits: pathquill
	$(PYTHON) examples/limits.py ./pathquill

demo-capture: pathquill
	$(PYTHON) examples/capture.py ./pathquill

demo-profiles: pathquill
	$(PYTHON) examples/profiles.py ./pathquill

demo-events: pathquill
	$(PYTHON) examples/events.py ./pathquill

demo-squash: pathquill
	$(PYTHON) examples/squash.py ./pathquill

demo-link-trace: pathquill
	$(PYTHON) -B examples/link_trace.py ./pathquill

bench-link-trace: pathquill
	$(PYTHON) -B examples/link_trace_bench.py ./pathquill

demo-links: pathquill
	$(PYTHON) examples/links.py ./pathquill

demo-external-duplicates: pathquill
	$(PYTHON) -B examples/external_duplicates.py ./pathquill

bench-external-duplicates: pathquill
	$(PYTHON) -B examples/external_duplicates_bench.py ./pathquill

demo-duplicates: pathquill
	$(PYTHON) examples/duplicates.py ./pathquill

bench-watch-capacity: pathquill
	$(PYTHON) -B examples/watch_capacity_bench.py ./pathquill

demo-debounce-stats: pathquill
	$(PYTHON) -B examples/debounce_stats.py ./pathquill

demo-watch-capacity: pathquill
	$(PYTHON) -B examples/watch_capacity.py ./pathquill

demo-kind-events: pathquill
	$(PYTHON) -B examples/kind_events.py ./pathquill

demo-wait-settled: pathquill
	$(PYTHON) -B examples/wait_settled.py ./pathquill

demo-watch-bounds: pathquill
	$(PYTHON) -B examples/watch_bounds.py ./pathquill

demo-watch-summary: pathquill
	$(PYTHON) -B examples/watch_summary.py ./pathquill

bench-watch-summary: pathquill
	$(PYTHON) -B examples/watch_summary_bench.py ./pathquill

demo-watch-report: pathquill
	$(PYTHON) examples/watch_report.py ./pathquill

demo-retries: pathquill build/busy_fixture
	$(PYTHON) examples/retries.py ./pathquill ./build/busy_fixture

demo-explain: pathquill
	$(PYTHON) examples/explain.py ./pathquill

demo-budget: pathquill
	$(PYTHON) examples/budget.py ./pathquill

demo-chunk-live: pathquill
	$(PYTHON) -B examples/chunk_live.py ./pathquill

demo-compose: pathquill
	$(PYTHON) -B examples/compose.py ./pathquill

bench-compose: pathquill
	$(PYTHON) -B examples/compose_bench.py ./pathquill

demo-chunks: pathquill
	$(PYTHON) examples/chunks.py ./pathquill

demo-report-file: pathquill
	$(PYTHON) examples/report_file.py ./pathquill

demo-steps: pathquill
	$(PYTHON) examples/steps.py ./pathquill

demo-compare-chunks: pathquill
	$(PYTHON) -B examples/compare_chunks.py ./pathquill

bench-compare-chunks: pathquill
	$(PYTHON) -B examples/compare_chunks_bench.py ./pathquill

demo-compare: pathquill
	$(PYTHON) -B examples/compare.py ./pathquill

bench-compare: pathquill
	$(PYTHON) -B examples/compare_bench.py ./pathquill

demo-live-recording: pathquill
	$(PYTHON) -B examples/live_recording.py ./pathquill

bench-live-recording: pathquill
	$(PYTHON) -B examples/live_recording_bench.py ./pathquill

demo-seal: pathquill
	$(PYTHON) -B examples/seal.py ./pathquill

bench-seal: pathquill
	$(PYTHON) -B examples/seal_bench.py ./pathquill

demo-through-scan: pathquill
	$(PYTHON) -B examples/through_scan.py ./pathquill

bench-through-scan: pathquill
	$(PYTHON) -B examples/through_scan_bench.py ./pathquill

demo-recorded-storage: pathquill
	$(PYTHON) -B examples/recorded_storage.py ./pathquill

bench-recorded-storage: pathquill
	$(PYTHON) -B examples/recorded_storage_bench.py ./pathquill

demo-recorded-diff: pathquill
	$(PYTHON) -B examples/recorded_diff.py ./pathquill

bench-recorded-diff: pathquill
	$(PYTHON) -B examples/recorded_diff_bench.py ./pathquill

demo-recorded-queries: pathquill
	$(PYTHON) -B examples/recorded_queries.py ./pathquill

bench-recorded-queries: pathquill
	$(PYTHON) -B examples/recorded_queries_bench.py ./pathquill

demo-recording: pathquill
	$(PYTHON) -B examples/recording.py ./pathquill

bench-recording: pathquill
	$(PYTHON) -B examples/recording_bench.py ./pathquill

demo-watch-record: pathquill
	$(PYTHON) -B examples/watch_record.py ./pathquill

bench-watch-record: pathquill
	$(PYTHON) -B examples/watch_record_bench.py ./pathquill

demo-watch-delta: pathquill
	$(PYTHON) examples/watch_delta.py ./pathquill

demo-external-growth: pathquill
	$(PYTHON) -B examples/external_growth.py ./pathquill

bench-external-growth: pathquill
	$(PYTHON) -B examples/external_growth_bench.py ./pathquill

demo-growth: pathquill
	$(PYTHON) examples/growth.py ./pathquill

bench-chunk-live: pathquill
	$(PYTHON) -B examples/chunk_live_bench.py ./pathquill

bench-chunks: pathquill
	$(PYTHON) -B examples/chunk_bench.py ./pathquill

bench-dense: pathquill
	$(PYTHON) examples/dense_bench.py ./pathquill

bench-steps: pathquill
	$(PYTHON) -B examples/step_bench.py ./pathquill

bench-growth: pathquill
	$(PYTHON) examples/growth_bench.py ./pathquill

bench: pathquill
	$(PYTHON) examples/bench.py ./pathquill

bench-watch: pathquill
	$(PYTHON) examples/watch_bench.py ./pathquill

bench-large: pathquill
	$(PYTHON) examples/large.py ./pathquill

bench-jobs: pathquill
	$(PYTHON) examples/jobs_bench.py ./pathquill

bench-moves: pathquill
	$(PYTHON) examples/move_bench.py ./pathquill

bench-chain: pathquill
	$(PYTHON) examples/chain_bench.py ./pathquill

bench-busy: pathquill
	$(PYTHON) examples/busy_bench.py ./pathquill

bench-duplicates: pathquill
	$(PYTHON) examples/duplicates_bench.py ./pathquill

dist:
	$(PYTHON) tools/release.py --verify

clean:
	$(RM) $(OBJECTS) $(OBJECTS:.o=.d) build/rewind_fixture build/watch_summary_test build/kind_events_test build/watch_bounds_test build/wait_settled_test build/debounce_limits_test build/debounce_stats_test build/net_watch_test build/budget_test build/busy_fixture build/retry_test build/duplicate_blocks build/reader_probe build/glob_test build/descendant_test build/model_test build/latency_test build/workers_test pathquill

-include $(OBJECTS:.o=.d)
