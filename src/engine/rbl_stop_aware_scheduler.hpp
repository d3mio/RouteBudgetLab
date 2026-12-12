#pragma once
// RouteBudget Lab - Interruption-Aware Adaptive Resumption (IAR) Scheduler
//
// Features:
// 1. Reliable 6-way classification of suspended checkpoints (progressing, timer-progressing,
//    deterministic unchanged expansion stall, timer single-agent stall, invalidated, low budget).
// 2. Conditional deterministic repeat detection: identifies when retrying an unfinished agent
//    under identical constraints, RNG seed, and expansion cap is guaranteed to repeat the same failure.
// 3. Bounded deferral with cooldown & aging/starvation protection: defers stalled checkpoints
//    so fresh repairs can run and mutate the incumbent, naturally exercising Stage 2 Selective
//    Constraint Validation in live single-threaded planning.
// 4. Optional interruption-aware adaptive neighborhood sizing (k in {8, 4, 2}) and fair
//    ablation baselines (FIFO_ORIGINAL, STALL_ONLY, STOP_AWARE, STOP_AWARE_DISCARD_ON_CHANGE).

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <vector>

#include "rbl_checkpoint.hpp"
#include "rbl_constraint_validator.hpp"
#include "rbl_resumable_engine.hpp"
#include "rbl_search_budget.hpp"

namespace rbl {

enum class CheckpointProgressClass {
    PROGRESSING_NORMAL = 0,
    TIMER_INTERRUPTED_PROGRESSING = 1,
    REPEATED_UNCHANGED_DETERMINISTIC = 2,
    REPEATED_UNCHANGED_TIMER = 3,
    INVALIDATED_BY_CHANGE = 4,
    INSUFFICIENT_BUDGET = 5
};

inline const char* toString(CheckpointProgressClass c) {
    switch (c) {
        case CheckpointProgressClass::PROGRESSING_NORMAL: return "PROGRESSING_NORMAL";
        case CheckpointProgressClass::TIMER_INTERRUPTED_PROGRESSING: return "TIMER_INTERRUPTED_PROGRESSING";
        case CheckpointProgressClass::REPEATED_UNCHANGED_DETERMINISTIC: return "REPEATED_UNCHANGED_DETERMINISTIC";
        case CheckpointProgressClass::REPEATED_UNCHANGED_TIMER: return "REPEATED_UNCHANGED_TIMER";
        case CheckpointProgressClass::INVALIDATED_BY_CHANGE: return "INVALIDATED_BY_CHANGE";
        case CheckpointProgressClass::INSUFFICIENT_BUDGET: return "INSUFFICIENT_BUDGET";
        default: return "UNKNOWN";
    }
}

enum class SchedulerMode {
    FIFO_ORIGINAL = 0,
    STALL_ONLY = 1,
    STOP_AWARE = 2,
    STOP_AWARE_DISCARD_ON_CHANGE = 3,
    REASON_BLIND_DEFER = 4
};

inline const char* toString(SchedulerMode m) {
    switch (m) {
        case SchedulerMode::FIFO_ORIGINAL: return "FIFO_ORIGINAL";
        case SchedulerMode::STALL_ONLY: return "STALL_ONLY";
        case SchedulerMode::STOP_AWARE: return "STOP_AWARE";
        case SchedulerMode::STOP_AWARE_DISCARD_ON_CHANGE: return "STOP_AWARE_DISCARD_ON_CHANGE";
        case SchedulerMode::REASON_BLIND_DEFER: return "REASON_BLIND_DEFER";
        default: return "UNKNOWN";
    }
}

struct StopAwareConfig {
    SchedulerMode mode = SchedulerMode::FIFO_ORIGINAL;
    int max_stagnant_attempts = 2;       // FIFO default = 2; STALL_ONLY default = 1
    int cooldown_iterations = 3;         // Bounded deferral window before re-evaluating stalled checkpoint
    int max_deferrals = 2;               // Max times a checkpoint may be deferred (starvation/aging cap)
    int max_age_iterations = 12;         // Hard age limit in iterations before stale eviction
    bool skip_empty_prefix_save = false; // Skip storing empty r_done == 0 checkpoints
    bool enable_deadline_guard = true;   // Near deadline, avoid retrying stalled checkpoints
    double deadline_guard_multiplier = 1.5;

    // Optional Feature 4: Adaptive Neighborhood Size (k in {8, 4, 2})
    bool enable_adaptive_k = false;
    bool adaptive_k_uses_stop_reason = true; // false => ADAPTIVE_K_ONLY ablation
    int initial_k = 8;
    int k_shrink_stall_threshold = 3;
    int k_grow_success_threshold = 3;
};

struct StopAwareTelemetry {
    int adaptive_decisions = 0;
    int checkpoints_deferred = 0;
    int avoided_deterministic_retries = 0;
    int avoided_timer_stall_retries = 0;
    int empty_prefix_skips = 0;
    int starvation_retries = 0;
    int aging_evictions = 0;
    int deadline_guard_skips = 0;
    int successful_deferrals = 0;
    int unsuccessful_deferrals = 0;

    // Live Stage 1 / Stage 2 compatibility validation counters
    int stage1_validations = 0;
    int stage2_validations = 0;
    int stage2_compatible_retained = 0;
    int stage2_retained_resumed = 0;
    int stage2_retained_completed = 0;
    int stage2_retained_committed = 0;
    int64_t stage2_retained_cost_saved = 0;
    int stage2_rejected_mutated = 0;
    int stage2_rejected_vertex = 0;
    int stage2_rejected_edge_swap = 0;
    int stage2_rejected_stay_at_goal = 0;
    int stage2_rejected_cost_bound = 0;
    int discard_on_change_discards = 0;

    // Exact reason-awareness isolation counter:
    // Counts decisions where STOP_AWARE diverged from matched REASON_BLIND_DEFER
    // solely by inspecting StopReason (deterministic expansion eviction at cooldown expiry).
    int reason_aware_divergent_decisions = 0;

    // Stall & retry counters
    int stagnation_evictions = 0;
    int incompatible_evictions = 0;
    int repeated_unchanged_failures = 0;
    double time_spent_unsuccessful_retries_s = 0.0;
    double scheduling_overhead_us = 0.0;

    // Adaptive k counters
    int adaptive_k_changes = 0;
    int k_shrinks = 0;
    int k_grows = 0;
};

class StopAwareScheduler {
public:
    explicit StopAwareScheduler(const StopAwareConfig& cfg, int num_agents)
        : config(cfg), num_agents(num_agents) {
        buildKSchedule();
    }

    const StopAwareConfig& getConfig() const { return config; }
    const StopAwareTelemetry& getTelemetry() const { return stats; }
    int getActiveK() const { return active_k; }

    RetentionPolicy getRetentionPolicy() const {
        if (config.mode == SchedulerMode::STOP_AWARE_DISCARD_ON_CHANGE) {
            return RetentionPolicy::DISCARD_ON_CHANGE;
        }
        return RetentionPolicy::WHOLE_CHECKPOINT_SELECTIVE;
    }

    // Classify a suspended checkpoint without mutating engine state.
    CheckpointProgressClass classifyCheckpoint(
        const MacroPrefixCheckpoint& cp,
        uint64_t current_incumbent_version,
        uint64_t next_expansion_cap,
        double remaining_global_s,
        double slice_s) const {

        const bool unchanged_constraints =
            (cp.last_failed_incumbent_version == current_incumbent_version);
        const bool no_progress_last = !cp.progressed_last_slice;

        if (config.enable_deadline_guard && no_progress_last &&
            remaining_global_s < config.deadline_guard_multiplier * slice_s) {
            return CheckpointProgressClass::INSUFFICIENT_BUDGET;
        }

        if (no_progress_last && unchanged_constraints) {
            if ((cp.last_stop_reason == StopReason::EXPANSION_LIMIT ||
                 cp.last_stop_reason == StopReason::BOTH_LIMITS_REACHED) &&
                next_expansion_cap <= cp.last_failed_expansion_cap) {
                return CheckpointProgressClass::REPEATED_UNCHANGED_DETERMINISTIC;
            }
            if (cp.last_stop_reason == StopReason::WALL_CLOCK_LIMIT) {
                return CheckpointProgressClass::REPEATED_UNCHANGED_TIMER;
            }
        }

        if (cp.last_stop_reason == StopReason::WALL_CLOCK_LIMIT) {
            return CheckpointProgressClass::TIMER_INTERRUPTED_PROGRESSING;
        }
        return CheckpointProgressClass::PROGRESSING_NORMAL;
    }

    // Select a compatible suspended slot to resume, or -1 to run a fresh repair.
    // Charges scheduling overhead into stats.scheduling_overhead_us (and monotonic budget).
    int selectSlot(ResumableRepairEngine& engine,
                   bool resumption_enabled,
                   int current_iter,
                   uint64_t next_expansion_cap,
                   double remaining_global_s,
                   double slice_s) {
        if (!resumption_enabled) return -1;

        const auto t_sched0 = std::chrono::steady_clock::now();
        auto finish = [&](int slot) {
            const auto t_sched1 = std::chrono::steady_clock::now();
            stats.scheduling_overhead_us +=
                std::chrono::duration<double, std::micro>(t_sched1 - t_sched0).count();
            return slot;
        };

        auto& store = engine.getCheckpointStore();
        const int cap = store.getCapacity();
        const RetentionPolicy ret_policy = getRetentionPolicy();
        const uint64_t cur_ver = engine.getIncumbentVersion();

        // 1. Original FIFO & STALL_ONLY modes (exact legacy FIFO selection with configurable stall limit)
        if (config.mode == SchedulerMode::FIFO_ORIGINAL || config.mode == SchedulerMode::STALL_ONLY) {
            int best_slot = -1;
            uint64_t oldest_id = std::numeric_limits<uint64_t>::max();
            for (int s = 0; s < cap; ++s) {
                const auto* cp = store.getCheckpoint(s);
                if (!cp) continue;

                if (cp->consecutive_stagnant_attempts >= config.max_stagnant_attempts) {
                    store.markDiscarded(s, CheckpointRemoval::Stagnation);
                    stats.stagnation_evictions++;
                    continue;
                }

                CompatibilityReport rep = engine.validateCheckpoint(s, ret_policy);
                recordValidationStats(rep);
                if (!rep.isCompatible()) {
                    store.markDiscarded(s, CheckpointRemoval::Invalid);
                    stats.incompatible_evictions++;
                    continue;
                }

                if (cp->checkpoint_id < oldest_id) {
                    oldest_id = cp->checkpoint_id;
                    best_slot = s;
                }
            }
            return finish(best_slot);
        }

        // 2. STOP_AWARE and STOP_AWARE_DISCARD_ON_CHANGE modes
        int best_ready_slot = -1;
        uint64_t best_ready_id = std::numeric_limits<uint64_t>::max();
        int best_ready_rem = std::numeric_limits<int>::max();

        for (int s = 0; s < cap; ++s) {
            MacroPrefixCheckpoint* cp = store.getCheckpoint(s);
            if (!cp) continue;

            // Step A: Aging cap prevents unbounded stale slot hoarding
            if (cp->created_at_iteration > 0 &&
                (current_iter - cp->created_at_iteration) > config.max_age_iterations) {
                if (cp->ever_deferred) stats.unsuccessful_deferrals++;
                store.markDiscarded(s, CheckpointRemoval::Stagnation);
                stats.aging_evictions++;
                stats.adaptive_decisions++;
                continue;
            }

            // Step B: If checkpoint is currently deferred, wake up early if incumbent mutated!
            bool already_validated = false;
            bool granted_starvation_retry = false;
            if (cp->is_deferred) {
                const bool incumbent_changed = (cur_ver != cp->last_failed_incumbent_version);
                if (!incumbent_changed && current_iter < cp->defer_until_iteration) {
                    // Still inside bounded cooldown with unchanged constraints -> skip so fresh repair runs
                    continue;
                }

                if (incumbent_changed) {
                    // Incumbent changed while deferred -> run Stage 2 Selective Validation (or Discard-on-Change)!
                    CompatibilityReport rep = engine.validateCheckpoint(s, ret_policy);
                    recordValidationStats(rep);
                    already_validated = true;
                    stats.adaptive_decisions++;
                    if (!rep.isCompatible()) {
                        if (cp->ever_deferred) stats.unsuccessful_deferrals++;
                        store.markDiscarded(s, CheckpointRemoval::Invalid);
                        stats.incompatible_evictions++;
                        continue;
                    }
                    // Compatible under new incumbent! Wake up and reset stall counter because search constraints changed.
                    cp->is_deferred = false;
                    cp->stage2_retained = (rep.stage_reached == 2 && rep.isCompatible());
                    cp->consecutive_stagnant_attempts = 0;
                    cp->progressed_last_slice = true;
                } else {
                    // Cooldown expired without incumbent change
                    auto cls = classifyCheckpoint(*cp, cur_ver, next_expansion_cap, remaining_global_s, slice_s);
                    stats.adaptive_decisions++;
                    if (cls == CheckpointProgressClass::INSUFFICIENT_BUDGET) {
                        if (cp->ever_deferred) stats.unsuccessful_deferrals++;
                        store.markDiscarded(s, CheckpointRemoval::Stagnation);
                        stats.deadline_guard_skips++;
                        continue;
                    }
                    if (config.mode != SchedulerMode::REASON_BLIND_DEFER &&
                        cls == CheckpointProgressClass::REPEATED_UNCHANGED_DETERMINISTIC) {
                        // Provably identical deterministic repeat under same (constraints, rng_seed, E_max)
                        if (cp->deferred_count < config.max_deferrals) {
                            // Matched REASON_BLIND_DEFER would have granted an aging retry here.
                            stats.reason_aware_divergent_decisions++;
                        }
                        if (cp->ever_deferred) stats.unsuccessful_deferrals++;
                        store.markDiscarded(s, CheckpointRemoval::Stagnation);
                        stats.avoided_deterministic_retries++;
                        stats.stagnation_evictions++;
                        continue;
                    }
                    // Non-deterministic timer stall (or reason-blind deferral): allow bounded aging retry if within deferral cap
                    if (cp->deferred_count >= config.max_deferrals) {
                        if (cp->ever_deferred) stats.unsuccessful_deferrals++;
                        store.markDiscarded(s, CheckpointRemoval::Stagnation);
                        if (cls == CheckpointProgressClass::REPEATED_UNCHANGED_DETERMINISTIC) {
                            stats.avoided_deterministic_retries++;
                        } else {
                            stats.avoided_timer_stall_retries++;
                        }
                        stats.stagnation_evictions++;
                        continue;
                    }
                    cp->is_deferred = false;
                    granted_starvation_retry = true;
                    stats.starvation_retries++;
                }
            }

            // Step C: Non-deferred checkpoint -> validate compatibility first (skip if just validated on wake-up)
            if (!already_validated) {
                CompatibilityReport rep = engine.validateCheckpoint(s, ret_policy);
                recordValidationStats(rep);
                if (!rep.isCompatible()) {
                    if (cp->ever_deferred) stats.unsuccessful_deferrals++;
                    store.markDiscarded(s, CheckpointRemoval::Invalid);
                    stats.incompatible_evictions++;
                    continue;
                }
            }

            // Step D: Classify progress & interruption cause (skip re-deferral if just granted a starvation retry)
            if (!granted_starvation_retry) {
                auto cls = classifyCheckpoint(*cp, cur_ver, next_expansion_cap, remaining_global_s, slice_s);

                if (cls == CheckpointProgressClass::INSUFFICIENT_BUDGET) {
                    if (cp->ever_deferred) stats.unsuccessful_deferrals++;
                    store.markDiscarded(s, CheckpointRemoval::Stagnation);
                    stats.deadline_guard_skips++;
                    stats.adaptive_decisions++;
                    continue;
                }

                if (cls == CheckpointProgressClass::REPEATED_UNCHANGED_DETERMINISTIC ||
                    cls == CheckpointProgressClass::REPEATED_UNCHANGED_TIMER) {
                    stats.adaptive_decisions++;
                    // If cooldown == 0 (STOP_AWARE_NO_COOLDOWN ablation) or deferral limit exhausted -> evict immediately
                    if (config.cooldown_iterations <= 0 || cp->deferred_count >= config.max_deferrals || cp->r_done == 0) {
                        if (cp->ever_deferred) stats.unsuccessful_deferrals++;
                        store.markDiscarded(s, CheckpointRemoval::Stagnation);
                        if (cls == CheckpointProgressClass::REPEATED_UNCHANGED_DETERMINISTIC) {
                            stats.avoided_deterministic_retries++;
                        } else {
                            stats.avoided_timer_stall_retries++;
                        }
                        stats.stagnation_evictions++;
                        continue;
                    }
                    // Defer this stalled checkpoint (keeping its valid prefix in bounded store K=2)
                    // so another repair can run and potentially change the incumbent constraints!
                    cp->is_deferred = true;
                    cp->ever_deferred = true;
                    cp->deferred_count++;
                    cp->defer_until_iteration = current_iter + config.cooldown_iterations;
                    stats.checkpoints_deferred++;
                    continue;
                }
            }

            // Step E: Ready progressing checkpoint! Prefer near-completion when deadline is tight, else oldest FIFO.
            int rem_agents = std::max(0, static_cast<int>(cp->priority_order.size()) - cp->r_done);
            bool near_deadline = config.enable_deadline_guard &&
                                 (remaining_global_s < 4.0 * slice_s);
            if (best_ready_slot < 0 ||
                (near_deadline && rem_agents < best_ready_rem) ||
                (!near_deadline && cp->checkpoint_id < best_ready_id)) {
                best_ready_slot = s;
                best_ready_id = cp->checkpoint_id;
                best_ready_rem = rem_agents;
            }
        }

        return finish(best_ready_slot);
    }

    // Record post-action outcome telemetry and update adaptive neighborhood size if enabled.
    void onActionOutcome(ResumableRepairEngine& engine,
                         const RepairOutcome& outcome,
                         bool was_resumed,
                         bool resumed_was_ever_deferred,
                         int current_iter,
                         bool resumed_was_stage2_retained = false) {
        // Track creation iteration on newly saved fresh checkpoint
        if (!was_resumed && outcome.type == RepairOutcomeType::INTERRUPTED_SLICE) {
            if (outcome.interruption.saved_slot >= 0) {
                if (auto* cp = engine.getCheckpointStore().getCheckpoint(outcome.interruption.saved_slot)) {
                    if (cp->created_at_iteration == 0) {
                        cp->created_at_iteration = current_iter;
                    }
                    cp->last_attempted_iteration = current_iter;
                }
            } else if (outcome.interruption.completed_prefix_len == 0 && config.skip_empty_prefix_save) {
                stats.empty_prefix_skips++;
            }
        }

        if (was_resumed) {
            if (resumed_was_stage2_retained) {
                stats.stage2_retained_resumed++;
            }
            if (outcome.type == RepairOutcomeType::INTERRUPTED_SLICE) {
                if (!outcome.interruption.useful_progress) {
                    stats.repeated_unchanged_failures++;
                    stats.time_spent_unsuccessful_retries_s += outcome.duration_s;
                }
                if (outcome.interruption.saved_slot >= 0) {
                    if (auto* cp = engine.getCheckpointStore().getCheckpoint(outcome.interruption.saved_slot)) {
                        cp->last_attempted_iteration = current_iter;
                        if (resumed_was_stage2_retained) {
                            cp->stage2_retained = true;
                        }
                    }
                }
            } else if (outcome.type == RepairOutcomeType::COMPLETED_ACCEPTED ||
                       outcome.type == RepairOutcomeType::COMPLETED_NOT_IMPROVING) {
                if (resumed_was_ever_deferred) {
                    stats.successful_deferrals++;
                }
                if (resumed_was_stage2_retained) {
                    stats.stage2_retained_completed++;
                    if (outcome.type == RepairOutcomeType::COMPLETED_ACCEPTED) {
                        stats.stage2_retained_committed++;
                        if (outcome.cost_delta < 0) {
                            stats.stage2_retained_cost_saved += (-outcome.cost_delta);
                        }
                    }
                }
            } else if (outcome.type == RepairOutcomeType::FAILED_NO_PATH ||
                       outcome.type == RepairOutcomeType::DISCARDED_INCOMPATIBLE ||
                       outcome.type == RepairOutcomeType::STOPPED_DEADLINE) {
                if (resumed_was_ever_deferred) {
                    stats.unsuccessful_deferrals++;
                }
            }
        }

        // Feature 4: Optional Adaptive Neighborhood Size (k in {8, 4, 2})
        if (config.enable_adaptive_k && k_schedule.size() > 1) {
            bool is_stall_event = false;
            bool is_clean_completion = (outcome.type == RepairOutcomeType::COMPLETED_ACCEPTED ||
                                        outcome.type == RepairOutcomeType::COMPLETED_NOT_IMPROVING);
            if (outcome.type == RepairOutcomeType::INTERRUPTED_SLICE) {
                if (config.adaptive_k_uses_stop_reason) {
                    // Only shrink on actual zero-progress stalls under expansion/clock limits
                    is_stall_event = !outcome.interruption.useful_progress &&
                                     (outcome.stop_reason == StopReason::EXPANSION_LIMIT ||
                                      outcome.stop_reason == StopReason::BOTH_LIMITS_REACHED ||
                                      outcome.stop_reason == StopReason::WALL_CLOCK_LIMIT);
                } else {
                    // Simple ADAPTIVE_K_ONLY ablation: counts any slice interruption
                    is_stall_event = true;
                }
            }

            if (is_stall_event) {
                consecutive_k_stalls++;
                consecutive_k_completions = 0;
                if (consecutive_k_stalls >= config.k_shrink_stall_threshold &&
                    k_index + 1 < k_schedule.size()) {
                    k_index++;
                    active_k = k_schedule[k_index];
                    consecutive_k_stalls = 0;
                    stats.adaptive_k_changes++;
                    stats.k_shrinks++;
                }
            } else if (is_clean_completion) {
                consecutive_k_completions++;
                consecutive_k_stalls = 0;
                if (consecutive_k_completions >= config.k_grow_success_threshold &&
                    k_index > 0) {
                    k_index--;
                    active_k = k_schedule[k_index];
                    consecutive_k_completions = 0;
                    stats.adaptive_k_changes++;
                    stats.k_grows++;
                }
            }
        }
    }

    // Account for any deferred checkpoints still sitting in store at deadline as unsuccessful deferrals.
    void finalizeAtDeadline(const ResumableRepairEngine& engine) {
        const auto& store = engine.getCheckpointStore();
        for (int s = 0; s < store.getCapacity(); ++s) {
            const auto* cp = store.getCheckpoint(s);
            if (cp && cp->ever_deferred) {
                stats.unsuccessful_deferrals++;
            }
        }
    }

private:
    StopAwareConfig config;
    int num_agents = 0;
    StopAwareTelemetry stats;
    std::vector<int> k_schedule;
    size_t k_index = 0;
    int active_k = 8;
    int consecutive_k_stalls = 0;
    int consecutive_k_completions = 0;

    void buildKSchedule() {
        k_schedule.clear();
        int start_k = std::min(config.initial_k, num_agents);
        if (start_k < 2) start_k = std::max(1, num_agents);
        for (int cand : {8, 4, 2}) {
            if (cand <= start_k) k_schedule.push_back(cand);
        }
        if (k_schedule.empty() || k_schedule.front() != start_k) {
            k_schedule.insert(k_schedule.begin(), start_k);
        }
        k_index = 0;
        active_k = k_schedule[0];
    }

    void recordValidationStats(const CompatibilityReport& rep) {
        if (rep.stage_reached == 0) {
            if (rep.verdict == CompatibilityVerdict::DISCARD_POLICY_DISABLED) {
                stats.discard_on_change_discards++;
            } else {
                stats.stage1_validations++;
            }
        } else if (rep.stage_reached == 1) {
            stats.stage1_validations++;
        } else if (rep.stage_reached == 2) {
            stats.stage2_validations++;
            switch (rep.verdict) {
                case CompatibilityVerdict::COMPATIBLE_PREFIX_VALID:
                case CompatibilityVerdict::COMPATIBLE_PARTIAL_PREFIX:
                    stats.stage2_compatible_retained++;
                    break;
                case CompatibilityVerdict::DISCARD_NEIGHBORHOOD_MUTATED:
                    stats.stage2_rejected_mutated++;
                    break;
                case CompatibilityVerdict::DISCARD_VERTEX_CONFLICT:
                    stats.stage2_rejected_vertex++;
                    break;
                case CompatibilityVerdict::DISCARD_EDGE_SWAP:
                    stats.stage2_rejected_edge_swap++;
                    break;
                case CompatibilityVerdict::DISCARD_STAY_AT_GOAL:
                    stats.stage2_rejected_stay_at_goal++;
                    break;
                case CompatibilityVerdict::DISCARD_COST_BOUND_EXCEEDED:
                    stats.stage2_rejected_cost_bound++;
                    break;
                default:
                    break;
            }
        }
    }
};

} // namespace rbl
