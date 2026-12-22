#include "watch.hpp"
#include "watch_bounds.hpp"

#include "format.hpp"
#include "output.hpp"
#include "net_watch.hpp"
#include "scan.hpp"

#include <thread>

namespace pq {
namespace {

void emit_debounce(std::ostream& err, uint64_t scan, const DebounceStats& counts,
                   uint64_t selected) {
    using std::to_string;
    auto row = "{\"schema\":\"pathquill.debounce.v1\",\"scan\":" + to_string(scan) +
               ",\"started\":" + to_string(counts.started) +
               ",\"updated\":" + to_string(counts.updated) +
               ",\"canceled\":" + to_string(counts.canceled) +
               ",\"pending\":" + to_string(counts.pending) +
               ",\"settled\":" + to_string(counts.settled) +
               ",\"forced\":" + to_string(counts.forced) +
               ",\"selected\":" + to_string(selected) + "}\n";
    err << row << std::flush;
    if (!err) throw Error("cannot write debounce statistics");
}

} // namespace

bool watch(const Roots& roots, Policy policy, const WatchOptions& options,
           const Selection& selection, const ReportOptions& report,
           std::ostream& out, std::ostream& err) {
    using Clock = Debouncer::Clock;
    using Ms = Debouncer::Delay;

    const bool resume = !options.from.empty();
    WatchNet net;
    std::string base_digest;
    Entries previous;
    if (resume) {
        if (!policy.include.empty() || !policy.exclude.empty())
            throw Error("resuming restores saved filters, omit --include and --exclude");
        auto saved = read_baseline(Manifest(options.from, options.source),
                                   manifests(options.steps, options.source),
                                   options.save_delta ? &base_digest : nullptr);
        if (saved.policy.roots != policy.roots)
            throw Error("provide exactly the saved root labels when resuming");
        policy = std::move(saved.policy);
        previous = std::move(saved.entries);
    }

    const Selector selected(selection, policy);
    std::optional<WatchSummary> summaries;
    if (report.summary && resume) summaries.emplace(selected, report, previous);
    Scanner scanner(roots, policy, options.hash_cache, options.jobs, options.limits);
    std::optional<Destination> recording;
    if (!options.record_steps.empty()) {
        scanner.pin_roots();
        recording.emplace(options.record_steps + "/base.pq", &scanner);
        if (options.source) recording->require_distinct_directory(options.source->descriptor());
        recording->require_empty_directory();
    }
    auto first = scanner.scan(false, options.unstable_retries);
    const auto first_observed = Clock::now();
    if (report.summary && !resume) summaries.emplace(selected, report, first);
    std::optional<Destination> checkpoint;
    if (!options.checkpoint.empty()) {
        checkpoint.emplace(options.checkpoint, &scanner);
        if (options.source) checkpoint->require_distinct_directory(options.source->descriptor());
    }
    // The source is verified through startup. Later polls observe only
    // the explicitly bound live roots and use the in-memory baseline.
    if (options.source) options.source->validate();
    auto announce = [&] {
        if (options.stats) scanner.stats().emit(err, 1);
        if (options.debounce_stats) {
            // A resumed first scan is classified below like any other poll.
            if (!resume) emit_debounce(err, 1, {}, 0);
        } else if (!options.stats) {
            err << "pathquill: ready\n" << std::flush;
            if (!err) throw Error("cannot write watch readiness message");
        }
    };
    auto& initial = resume ? previous : first;
    if (recording) {
        recording->require_empty_directory();
        recording->write([&](std::ostream& sink) {
            base_digest = write_snapshot(sink, policy, initial);
        }, announce);
    } else {
        announce();
    }
    Debouncer state(std::move(initial), Ms(options.debounce), Ms(options.max_delay), options.capacity);
    WatchBounds bounds(first_observed, options.duration,
                       options.until_change ? 1 : options.max_events, options.wait_settled);
    auto idle_since = first_observed;
    bool emitted = false;
    auto observe = [&](const Entries& current, uint64_t number, Clock::time_point now) {
        const bool had_pending = state.pending_count() != 0;
        const bool recovered = scanner.stats().retries > quick_retries;
        DebounceStats counts;
        auto ready = state.observe(current, now, recovered, options.debounce_stats ? &counts : nullptr);
        if (options.debounce_stats) {
            // Determine eligibility before printing or saving any edits.
            // This extra selection pass is only needed for the opt-in row.
            uint64_t visible = 0;
            for (const auto& [key, change] : ready)
                if (selected.matches(key) && report.accepts(change)) ++visible;
            emit_debounce(err, number, counts, visible);
        }
        // Canceling a pending burst is itself a new observation. Start a
        // fresh idle interval on that poll, even when nothing was published.
        if (recovered || had_pending || state.pending_count() || !ready.empty()) idle_since = now;
        // Selection is a view of settled state. Even hidden mode changes
        // and edits under other labels become part of the next baseline.
        if (options.save_delta || recording)
            for (const auto& [key, change] : ready) net.observe(key, change);
        uint64_t matched = 0;
        auto publish = [&] {
            if (summaries) {
                matched = summaries->publish(out, ready, number);
            } else {
                for (const auto& [key, change] : ready) {
                    if (!selected.matches(key) || !report.accepts(change)) continue;
                    out << change_json(key, change, number) << '\n';
                    ++matched;
                }
            }
            out.flush(); // A failed pipe must prevent publication of this step.
        };

        // Only a fully settled state is necessarily a coherent inventory.
        // A canceled pending edit can unlock a previous batch even if no
        // new changes become ready on this particular poll.
        if (recording && !state.pending_count() && !net.originals().empty()) {
            auto digits = std::to_string(number);
            recording->select_leaf("step-" + std::string(20 - digits.size(), '0') + digits + ".delta");
            std::string next_digest;
            recording->write([&](std::ostream& sink) {
                next_digest = net.write(sink, base_digest, policy, current);
            }, publish);
            base_digest = std::move(next_digest);
            net = WatchNet{};
        } else {
            if (recording) recording->validate_directory();
            publish();
        }
        emitted = emitted || matched != 0;
        return bounds.account(matched, state.pending_count() != 0) ||
               (options.idle && now - idle_since >= Ms(options.idle));
    };

    const bool finished_on_resume = resume && observe(first, 1, first_observed);
    first.clear();

    for (uint64_t n = 1; !finished_on_resume && !stop_requested &&
                         (!options.scans || n < options.scans); ++n) {
        const auto next = bounds.wake_at(Clock::now() + Ms(options.interval));
        while (!stop_requested && Clock::now() < next)
            std::this_thread::sleep_until(std::min(next, Clock::now() + Ms(50)));
        if (stop_requested || bounds.expired(Clock::now())) break;
        if (recording) recording->validate_directory();
        // Recheck after directory validation. Once a scan starts it must
        // finish normally, including retries and the full event batch.
        if (stop_requested || bounds.expired(Clock::now())) break;
        Entries current;
        try {
            const bool full_read = options.hash_cache && n % options.rehash_every == 0;
            current = scanner.scan(full_read, options.unstable_retries);
        } catch (const Interrupted& signal) {
            // A failed poll followed by an interrupted recovery cannot
            // certify a new checkpoint, even when the old state was quiet.
            if (signal.recovering) throw;
            // Ignore an interrupted walk, retaining only complete observations.
            break;
        }
        // Keep publication outside the interrupted-scan handler. An
        // interrupted save must never look like a successful observation.
        const auto observed = Clock::now();
        if (recording) recording->validate_directory();
        if (options.stats) scanner.stats().emit(err, n + 1);
        if (observe(current, n + 1, observed)) break;
    }

    if (recording) {
        recording->validate_directory();
        if (state.pending_count())
            throw Error(std::to_string(state.pending_count()) +
                        " unsettled path(s), recording ends at the last complete state");
    }
    if (checkpoint) {
        // A mix of independently settled parent and child changes is not
        // necessarily a coherent tree. Never checkpoint while any path is
        // pending, or a future resume might skip an unpublished change.
        if (state.pending_count())
            throw Error(std::to_string(state.pending_count()) +
                        " unsettled path(s), checkpoint not written");
        out.flush();
        stop_requested = 0; // A second interrupt cancels the final save.
        Snapshot final_state{std::move(policy), std::move(state).release_settled()};
        checkpoint->write([&](std::ostream& sink) {
            if (options.save_delta) net.write(sink, base_digest, final_state.policy, final_state.entries);
            else write_snapshot(sink, final_state);
        });
    }
    return emitted;
}

} // namespace pq
