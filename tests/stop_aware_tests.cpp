// RouteBudget Lab - Comprehensive Unit & Integration Tests for Interruption-Aware Resumption (IAR)
// Tests: timer interruption, expansion interruption, simultaneous stop conditions,
// deterministic unchanged failure detection, changed constraints waking deferred checkpoints
// for live Stage 2 validation, invalid checkpoint rejection, cooldown/aging/starvation,
// full checkpoint store eviction, deadline guard, late publication rollback, and adaptive k.

#include <chrono>
#include <iostream>
#include <string>
#include <thread>
#include <vector>

#include "Instance.h"
#include "SpaceTimeAStar.h"
#include "rbl_resumable_engine.hpp"
#include "rbl_stop_aware_scheduler.hpp"

using namespace rbl;

#define REQUIRE(cond, msg)                                                     \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::cerr << "FAIL [" << __LINE__ << "]: " << (msg) << std::endl; \
            std::exit(1);                                                      \
        }                                                                      \
    } while (0)

static std::vector<::Path> buildValidInit(const Instance& inst, int n) {
    std::vector<::Path> paths(n);
    ConstraintTable ct(inst.num_of_cols, inst.map_size);
    for (int i = 0; i < n; ++i) {
        SpaceTimeAStar solver(inst, i);
        paths[i] = solver.findPath(ct);
        REQUIRE(!paths[i].empty(), "Initial path failed");
        ct.insert2CT(paths[i]);
    }
    return paths;
}

int main(int argc, char* argv[]) {
    if (argc < 3) {
        std::cerr << "Usage: rbl_stop_aware_tests <map> <scen>" << std::endl;
        return 2;
    }
    Instance inst(argv[1], argv[2], 12);
    auto init_paths = buildValidInit(inst, 12);

    // 1. Expansion-limit interruption
    {
        SearchBudget b(5, 10.0);
        for (int i = 0; i < 5; ++i) REQUIRE(b.checkNodeExpansion(), "Should allow first 5 expansions");
        REQUIRE(!b.checkNodeExpansion(), "6th expansion should stop");
        REQUIRE(b.stop_reason == StopReason::EXPANSION_LIMIT, "Expected EXPANSION_LIMIT");
    }

    // 2. Wall-clock timer interruption
    {
        SearchBudget b(UINT64_MAX, 0.0001); // 0.1 ms
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
        REQUIRE(!b.checkAgentBoundary(0), "Wall-clock slice should expire");
        REQUIRE(b.stop_reason == StopReason::WALL_CLOCK_LIMIT, "Expected WALL_CLOCK_LIMIT");
    }

    // 3. Simultaneous stopping conditions (BOTH_LIMITS_REACHED)
    {
        SearchBudget b(10, 0.0001);
        b.current_expansions = 10;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
        REQUIRE(!b.checkAgentBoundary(0), "Both limits should trigger");
        REQUIRE(b.stop_reason == StopReason::BOTH_LIMITS_REACHED, "Expected BOTH_LIMITS_REACHED");
    }

    // 4. Deterministic repeated unchanged expansion failure detection & deferral -> cooldown eviction
    {
        ResumableRepairEngine engine(inst, false, 2);
        engine.setInitialSolution(init_paths);
        engine.setSkipEmptyPrefixSave(true);

        // Save a checkpoint with r_done=2 that stalled on agent 2 under EXPANSION_LIMIT
        MacroPrefixCheckpoint cp;
        cp.checkpoint_id = 1;
        cp.neighborhood_agents = {0, 1, 2, 3};
        cp.priority_order = {0, 1, 2, 3};
        cp.r_done = 2;
        cp.prefix_paths = {init_paths[0], init_paths[1]};
        cp.old_paths = {init_paths[0], init_paths[1], init_paths[2], init_paths[3]};
        cp.old_neighborhood_cost = 10000;
        cp.prefix_accumulated_cost = 10;
        cp.incumbent_version = engine.getIncumbentVersion();
        cp.agent_versions_at_save = engine.getAgentVersions();
        cp.last_stop_reason = StopReason::EXPANSION_LIMIT;
        cp.last_failed_agent_id = 2;
        cp.last_failed_r_done = 2;
        cp.last_failed_incumbent_version = engine.getIncumbentVersion();
        cp.last_failed_expansion_cap = 500;
        cp.progressed_last_slice = false;
        cp.created_at_iteration = 1;
        engine.getCheckpointStore().saveCheckpoint(cp);

        StopAwareConfig cfg;
        cfg.mode = SchedulerMode::STOP_AWARE;
        cfg.cooldown_iterations = 2;
        cfg.max_deferrals = 2;
        StopAwareScheduler sched(cfg, 12);

        // Iteration 2: stalled deterministic checkpoint should be DEFERRED -> selectSlot returns -1
        int slot_t2 = sched.selectSlot(engine, true, 2, 500, 1.0, 0.005);
        REQUIRE(slot_t2 == -1, "Expected deterministic stall to be deferred");
        REQUIRE(sched.getTelemetry().checkpoints_deferred == 1, "Expected 1 deferral");

        // Iteration 3: still within cooldown (defer_until = 4) -> still skipped
        int slot_t3 = sched.selectSlot(engine, true, 3, 500, 1.0, 0.005);
        REQUIRE(slot_t3 == -1, "Expected deferred checkpoint to stay deferred during cooldown");

        // Iteration 4: cooldown expired with unchanged incumbent_version -> evict instead of deterministic repeat!
        int slot_t4 = sched.selectSlot(engine, true, 4, 500, 1.0, 0.005);
        REQUIRE(slot_t4 == -1, "Expected deterministic repeat to be avoided after cooldown");
        REQUIRE(sched.getTelemetry().avoided_deterministic_retries == 1, "Expected 1 avoided deterministic retry");
        REQUIRE(engine.getCheckpointStore().getNumSuspended() == 0, "Stalled deterministic checkpoint should be evicted");
    }

    // 5. Changed external constraint wakes deferred checkpoint & exercises LIVE Stage 2 Selective Validation vs Discard-on-Change
    {
        for (bool selective : {true, false}) {
            ResumableRepairEngine engine(inst, false, 2);
            engine.setInitialSolution(init_paths);

            MacroPrefixCheckpoint cp;
            cp.checkpoint_id = 1;
            cp.neighborhood_agents = {0, 1, 2, 3};
            cp.priority_order = {0, 1, 2, 3};
            cp.r_done = 2;
            cp.prefix_paths = {init_paths[0], init_paths[1]};
            cp.old_paths = {init_paths[0], init_paths[1], init_paths[2], init_paths[3]};
            cp.old_neighborhood_cost = 10000;
            cp.prefix_accumulated_cost = 10;
            cp.incumbent_version = engine.getIncumbentVersion();
            cp.agent_versions_at_save = engine.getAgentVersions();
            cp.last_stop_reason = StopReason::EXPANSION_LIMIT;
            cp.last_failed_agent_id = 2;
            cp.last_failed_r_done = 2;
            cp.last_failed_incumbent_version = engine.getIncumbentVersion();
            cp.last_failed_expansion_cap = 500;
            cp.progressed_last_slice = false;
            cp.created_at_iteration = 1;
            engine.getCheckpointStore().saveCheckpoint(cp);

            StopAwareConfig cfg;
            cfg.mode = selective ? SchedulerMode::STOP_AWARE : SchedulerMode::STOP_AWARE_DISCARD_ON_CHANGE;
            cfg.cooldown_iterations = 5;
            StopAwareScheduler sched(cfg, 12);

            // Defer at iter 2
            REQUIRE(sched.selectSlot(engine, true, 2, 500, 1.0, 0.005) == -1, "Should defer at iter 2");

            // Simulate harmless external change on agent 11 (same collision-free path -> version increments!)
            engine.setIncumbentPathForTest(11, init_paths[11]);

            // At iter 3 (BEFORE cooldown ends!), incumbent changed -> wakes up for Stage 2 validation!
            int slot_t3 = sched.selectSlot(engine, true, 3, 500, 1.0, 0.005);
            if (selective) {
                REQUIRE(slot_t3 == 0, "Stage 2 selective validation should wake & retain compatible deferred checkpoint");
                REQUIRE(sched.getTelemetry().stage2_validations == 1, "Expected 1 Stage 2 validation");
                REQUIRE(sched.getTelemetry().stage2_compatible_retained == 1, "Expected 1 Stage 2 compatible retention");
            } else {
                REQUIRE(slot_t3 == -1, "Discard-on-Change should discard checkpoint when incumbent changes");
                REQUIRE(sched.getTelemetry().discard_on_change_discards == 1, "Expected 1 discard-on-change discard");
            }
        }
    }

    // 6. Conflicting external mutation safely rejected by Stage 2
    {
        ResumableRepairEngine engine(inst, false, 2);
        engine.setInitialSolution(init_paths);

        MacroPrefixCheckpoint cp;
        cp.checkpoint_id = 1;
        cp.neighborhood_agents = {0, 1, 2, 3};
        cp.priority_order = {0, 1, 2, 3};
        cp.r_done = 1;
        cp.prefix_paths = {init_paths[0]};
        cp.old_paths = {init_paths[0], init_paths[1], init_paths[2], init_paths[3]};
        cp.old_neighborhood_cost = 10000;
        cp.prefix_accumulated_cost = 5;
        cp.incumbent_version = engine.getIncumbentVersion();
        cp.agent_versions_at_save = engine.getAgentVersions();
        cp.last_stop_reason = StopReason::WALL_CLOCK_LIMIT;
        cp.last_failed_incumbent_version = engine.getIncumbentVersion();
        cp.progressed_last_slice = false;
        cp.created_at_iteration = 1;
        engine.getCheckpointStore().saveCheckpoint(cp);

        StopAwareConfig cfg;
        cfg.mode = SchedulerMode::STOP_AWARE;
        cfg.cooldown_iterations = 4;
        StopAwareScheduler sched(cfg, 12);
        REQUIRE(sched.selectSlot(engine, true, 2, UINT64_MAX, 1.0, 0.005) == -1, "Defer first");

        // Force external agent 10 to collide with agent 0 at t=0..end
        engine.setIncumbentPathForTest(10, init_paths[0]);
        int slot_t3 = sched.selectSlot(engine, true, 3, UINT64_MAX, 1.0, 0.005);
        REQUIRE(slot_t3 == -1, "Conflicting deferred checkpoint must be rejected");
        REQUIRE(sched.getTelemetry().stage2_rejected_vertex == 1, "Expected Stage 2 vertex conflict rejection");
    }

    // 7. Timer stall aging / starvation prevention + full store deferred-first eviction
    {
        ResumableRepairEngine engine(inst, false, 2);
        engine.setInitialSolution(init_paths);

        MacroPrefixCheckpoint cp1;
        cp1.checkpoint_id = 10;
        cp1.neighborhood_agents = {0, 1, 2, 3};
        cp1.priority_order = {0, 1, 2, 3};
        cp1.r_done = 2;
        cp1.prefix_paths = {init_paths[0], init_paths[1]};
        cp1.old_paths = {init_paths[0], init_paths[1], init_paths[2], init_paths[3]};
        cp1.old_neighborhood_cost = 10000;
        cp1.prefix_accumulated_cost = 10;
        cp1.incumbent_version = engine.getIncumbentVersion();
        cp1.agent_versions_at_save = engine.getAgentVersions();
        cp1.last_stop_reason = StopReason::WALL_CLOCK_LIMIT;
        cp1.last_failed_incumbent_version = engine.getIncumbentVersion();
        cp1.progressed_last_slice = false;
        cp1.created_at_iteration = 1;
        engine.getCheckpointStore().saveCheckpoint(cp1);

        StopAwareConfig cfg;
        cfg.mode = SchedulerMode::STOP_AWARE;
        cfg.cooldown_iterations = 2;
        cfg.max_deferrals = 2;
        StopAwareScheduler sched(cfg, 12);

        REQUIRE(sched.selectSlot(engine, true, 2, UINT64_MAX, 1.0, 0.005) == -1, "Defer timer stall");
        // After cooldown expires (iter 4), timer stall gets 1 starvation-prevention retry!
        int retry_slot = sched.selectSlot(engine, true, 4, UINT64_MAX, 1.0, 0.005);
        REQUIRE(retry_slot == 0, "Expected starvation-prevention retry after cooldown for timer stall");
        REQUIRE(sched.getTelemetry().starvation_retries == 1, "Expected 1 starvation retry");

        // Test deferred-first eviction when K=2 store is full
        engine.getCheckpointStore().getCheckpoint(0)->is_deferred = true;
        MacroPrefixCheckpoint cp2 = cp1;
        cp2.checkpoint_id = 11;
        cp2.is_deferred = false;
        cp2.progressed_last_slice = true;
        engine.getCheckpointStore().saveCheckpoint(cp2);
        REQUIRE(engine.getCheckpointStore().findEvictionVictimSlot() == 0, "Deferred slot 0 should be victim before progressing slot 1");
    }

    // 8. Near-deadline guard skips stalled checkpoint
    {
        ResumableRepairEngine engine(inst, false, 2);
        engine.setInitialSolution(init_paths);
        MacroPrefixCheckpoint cp;
        cp.checkpoint_id = 1;
        cp.neighborhood_agents = {0, 1, 2, 3};
        cp.priority_order = {0, 1, 2, 3};
        cp.r_done = 1;
        cp.prefix_paths = {init_paths[0]};
        cp.old_paths = {init_paths[0], init_paths[1], init_paths[2], init_paths[3]};
        cp.old_neighborhood_cost = 10000;
        cp.prefix_accumulated_cost = 5;
        cp.incumbent_version = engine.getIncumbentVersion();
        cp.agent_versions_at_save = engine.getAgentVersions();
        cp.last_stop_reason = StopReason::WALL_CLOCK_LIMIT;
        cp.last_failed_incumbent_version = engine.getIncumbentVersion();
        cp.progressed_last_slice = false;
        cp.created_at_iteration = 1;
        engine.getCheckpointStore().saveCheckpoint(cp);

        StopAwareConfig cfg;
        cfg.mode = SchedulerMode::STOP_AWARE;
        cfg.enable_deadline_guard = true;
        cfg.deadline_guard_multiplier = 1.5;
        StopAwareScheduler sched(cfg, 12);

        // Remaining budget 0.004 < 1.5 * 0.005 (0.0075) -> deadline guard skips stalled checkpoint
        REQUIRE(sched.selectSlot(engine, true, 2, UINT64_MAX, 0.004, 0.005) == -1, "Deadline guard should skip stalled checkpoint");
        REQUIRE(sched.getTelemetry().deadline_guard_skips == 1, "Expected 1 deadline guard skip");
    }

    // 9. Adaptive neighborhood size shrink & grow (8 -> 4 -> 2 -> 4)
    {
        ResumableRepairEngine engine(inst, false, 2);
        engine.setInitialSolution(init_paths);
        StopAwareConfig cfg;
        cfg.mode = SchedulerMode::STOP_AWARE;
        cfg.enable_adaptive_k = true;
        cfg.initial_k = 8;
        cfg.k_shrink_stall_threshold = 2;
        cfg.k_grow_success_threshold = 2;
        StopAwareScheduler sched(cfg, 12);
        REQUIRE(sched.getActiveK() == 8, "Initial k should be 8");

        RepairOutcome stall;
        stall.type = RepairOutcomeType::INTERRUPTED_SLICE;
        stall.stop_reason = StopReason::EXPANSION_LIMIT;
        stall.interruption.useful_progress = false;
        sched.onActionOutcome(engine, stall, true, false, 1);
        sched.onActionOutcome(engine, stall, true, false, 2);
        REQUIRE(sched.getActiveK() == 4, "k should shrink 8 -> 4 after 2 stalls");

        sched.onActionOutcome(engine, stall, true, false, 3);
        sched.onActionOutcome(engine, stall, true, false, 4);
        REQUIRE(sched.getActiveK() == 2, "k should shrink 4 -> 2 after 2 more stalls");

        RepairOutcome ok;
        ok.type = RepairOutcomeType::COMPLETED_ACCEPTED;
        sched.onActionOutcome(engine, ok, false, false, 5);
        sched.onActionOutcome(engine, ok, false, false, 6);
        REQUIRE(sched.getActiveK() == 4, "k should grow 2 -> 4 after 2 clean completions");
        REQUIRE(sched.getTelemetry().adaptive_k_changes == 3, "Expected 3 k changes");
    }

    // 10. Late publication rollback preserves pre-transaction incumbent
    {
        ResumableRepairEngine engine(inst, false, 2);
        engine.setInitialSolution(init_paths);
        auto orig_cost = engine.getIncumbentCost();
        auto orig_ver = engine.getIncumbentVersion();
        engine.setPublicationFailureStageForTest(5); // AfterPublication rollback
        SearchBudget b(100000, 1.0);
        engine.attemptFreshRepair({0, 1, 2, 3, 4, 5, 6, 7}, b, 42);
        REQUIRE(engine.getIncumbentCost() == orig_cost, "Late publication rollback must preserve original cost");
        REQUIRE(engine.getIncumbentVersion() == orig_ver, "Late publication rollback must preserve original version");
        std::string err;
        REQUIRE(engine.validateIncumbent(err), "Incumbent must remain valid after rollback");
    }

    std::cout << "ALL 10 INTERRUPTION-AWARE RESUMPTION (IAR) UNIT & INTEGRATION TESTS PASSED!" << std::endl;
    return 0;
}
