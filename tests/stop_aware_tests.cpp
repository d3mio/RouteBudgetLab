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
#include "rbl_balance_selector.hpp"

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

        // Force external agent 10 to collide with agent 0 at t=0 (while keeping distinct goal cell)
        ::Path vertex_collide_path = init_paths[10];
        vertex_collide_path[0] = init_paths[0][0];
        engine.setIncumbentPathForTest(10, vertex_collide_path);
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

    // 11. Independent brute-force compatibility oracle vs Stage 2 ConservativeConstraintValidator
    // Covers: harmless outside change, simultaneous outside changes, inside-group mutation,
    // vertex conflict, edge swap, stay-at-goal conflict, exact cost-bound equality, stale slot.
    {
        auto bruteForceOracleCompatible = [](const MacroPrefixCheckpoint& cp,
                                             const std::vector<::Path>& current_inc,
                                             const std::vector<uint64_t>& cur_vers) -> bool {
            // 1. Inside-group mutation check
            for (int a : cp.neighborhood_agents) {
                if (cur_vers[a] != cp.agent_versions_at_save[a]) return false;
            }
            // 2. Cost bound check (strict inequality required for improvement)
            int64_t cur_nb_cost = 0;
            for (int a : cp.neighborhood_agents) {
                cur_nb_cost += std::max(0, static_cast<int>(current_inc[a].size()) - 1);
            }
            if (cp.prefix_accumulated_cost >= cur_nb_cost) return false;
            // 3. Full brute-force check of every prefix path against EVERY external agent (not just changed ones)
            for (int k = 0; k < cp.r_done; ++k) {
                const auto& pk = cp.prefix_paths[k];
                for (int ext = 0; ext < static_cast<int>(current_inc.size()); ++ext) {
                    if (std::find(cp.neighborhood_agents.begin(), cp.neighborhood_agents.end(), ext) != cp.neighborhood_agents.end()) {
                        continue;
                    }
                    const auto& pe = current_inc[ext];
                    int max_t = std::max(static_cast<int>(pk.size()), static_cast<int>(pe.size()));
                    for (int t = 0; t < max_t; ++t) {
                        int lk = (t < static_cast<int>(pk.size())) ? pk[t].location : pk.back().location;
                        int le = (t < static_cast<int>(pe.size())) ? pe[t].location : pe.back().location;
                        if (lk == le) return false; // vertex or stay-at-goal
                        if (t + 1 < max_t) {
                            int nk = (t + 1 < static_cast<int>(pk.size())) ? pk[t + 1].location : pk.back().location;
                            int ne = (t + 1 < static_cast<int>(pe.size())) ? pe[t + 1].location : pe.back().location;
                            if (lk == ne && nk == le && lk != nk) return false; // edge swap
                        }
                    }
                }
            }
            return true;
        };

        // Helper to build a baseline checkpoint for agents {0, 1, 2, 3} with r_done=2
        auto makeBaseCp = [&](const ResumableRepairEngine& eng) {
            MacroPrefixCheckpoint cp;
            cp.checkpoint_id = 100;
            cp.neighborhood_agents = {0, 1, 2, 3};
            cp.priority_order = {0, 1, 2, 3};
            cp.r_done = 2;
            cp.prefix_paths = {init_paths[0], init_paths[1]};
            cp.old_paths = {init_paths[0], init_paths[1], init_paths[2], init_paths[3]};
            int64_t nb_cost = 0;
            for (int a : cp.neighborhood_agents) nb_cost += std::max(0, static_cast<int>(init_paths[a].size()) - 1);
            cp.old_neighborhood_cost = nb_cost;
            cp.prefix_accumulated_cost =
                std::max(0, static_cast<int>(init_paths[0].size()) - 1) +
                std::max(0, static_cast<int>(init_paths[1].size()) - 1);
            cp.incumbent_version = eng.getIncumbentVersion();
            cp.agent_versions_at_save = eng.getAgentVersions();
            return cp;
        };

        // 11a: Simultaneous harmless external changes on agents 10 and 11
        {
            ResumableRepairEngine eng(inst, false, 2);
            eng.setInitialSolution(init_paths);
            auto cp = makeBaseCp(eng);
            eng.setIncumbentPathForTest(10, init_paths[10]);
            eng.setIncumbentPathForTest(11, init_paths[11]);
            auto rep = ConservativeConstraintValidator::validate(cp, eng.getIncumbentPaths(), eng.getAgentVersions(), eng.getIncumbentVersion(), RetentionPolicy::WHOLE_CHECKPOINT_SELECTIVE);
            bool oracle_ok = bruteForceOracleCompatible(cp, eng.getIncumbentPaths(), eng.getAgentVersions());
            REQUIRE(rep.isCompatible() == oracle_ok && oracle_ok, "11a: Harmless simultaneous outside changes must match oracle (compatible)");
            REQUIRE(rep.modified_external_agents == 2, "11a: Expected 2 modified external agents");
        }
        // 11b: Inside-group mutation (agent 2 changed)
        {
            ResumableRepairEngine eng(inst, false, 2);
            eng.setInitialSolution(init_paths);
            auto cp = makeBaseCp(eng);
            eng.setIncumbentPathForTest(2, init_paths[2]);
            auto rep = ConservativeConstraintValidator::validate(cp, eng.getIncumbentPaths(), eng.getAgentVersions(), eng.getIncumbentVersion(), RetentionPolicy::WHOLE_CHECKPOINT_SELECTIVE);
            bool oracle_ok = bruteForceOracleCompatible(cp, eng.getIncumbentPaths(), eng.getAgentVersions());
            REQUIRE(rep.isCompatible() == oracle_ok && !oracle_ok, "11b: Inside-group mutation must be rejected");
            REQUIRE(rep.verdict == CompatibilityVerdict::DISCARD_NEIGHBORHOOD_MUTATED, "11b: Expected DISCARD_NEIGHBORHOOD_MUTATED");
        }
        // 11c: Exact cost-bound equality (prefix_accumulated_cost == current_neighborhood_cost)
        {
            ResumableRepairEngine eng(inst, false, 2);
            eng.setInitialSolution(init_paths);
            auto cp = makeBaseCp(eng);
            cp.prefix_accumulated_cost = cp.old_neighborhood_cost; // exact equality!
            eng.setIncumbentPathForTest(11, init_paths[11]);
            auto rep = ConservativeConstraintValidator::validate(cp, eng.getIncumbentPaths(), eng.getAgentVersions(), eng.getIncumbentVersion(), RetentionPolicy::WHOLE_CHECKPOINT_SELECTIVE);
            bool oracle_ok = bruteForceOracleCompatible(cp, eng.getIncumbentPaths(), eng.getAgentVersions());
            REQUIRE(rep.isCompatible() == oracle_ok && !oracle_ok, "11c: Exact cost-bound equality must be rejected");
            REQUIRE(rep.verdict == CompatibilityVerdict::DISCARD_COST_BOUND_EXCEEDED, "11c: Expected DISCARD_COST_BOUND_EXCEEDED");
        }
        // 11d: Edge swap conflict with modified external agent
        {
            ResumableRepairEngine eng(inst, false, 2);
            eng.setInitialSolution(init_paths);
            auto cp = makeBaseCp(eng);
            // Construct external path on agent 10 that performs exact edge swap with agent 0 at t=0->1
            REQUIRE(init_paths[0].size() >= 2 && init_paths[0][0].location != init_paths[0][1].location, "Agent 0 must move at t=0->1");
            ::Path swap_path;
            swap_path.push_back(init_paths[0][1]);
            swap_path.push_back(init_paths[0][0]);
            eng.setIncumbentPathForTest(10, swap_path);
            auto rep = ConservativeConstraintValidator::validate(cp, eng.getIncumbentPaths(), eng.getAgentVersions(), eng.getIncumbentVersion(), RetentionPolicy::WHOLE_CHECKPOINT_SELECTIVE);
            bool oracle_ok = bruteForceOracleCompatible(cp, eng.getIncumbentPaths(), eng.getAgentVersions());
            REQUIRE(rep.isCompatible() == oracle_ok && !oracle_ok, "11d: Edge swap must be rejected");
            REQUIRE(rep.verdict == CompatibilityVerdict::DISCARD_EDGE_SWAP, "11d: Expected DISCARD_EDGE_SWAP");
        }
        // 11e: Stay-at-goal conflict (parked external agent occupies intermediate cell traversed later by agent 0)
        {
            ResumableRepairEngine eng(inst, false, 2);
            eng.setInitialSolution(init_paths);
            auto cp = makeBaseCp(eng);
            // External agent 10 starts and stays permanently at an intermediate cell of agent 0 (distinct from all goals)
            std::set<int> existing_goals;
            for (const auto& p : init_paths) existing_goals.insert(p.back().location);
            int mid_loc = -1;
            for (size_t t = 1; t + 1 < init_paths[0].size(); ++t) {
                if (!existing_goals.count(init_paths[0][t].location)) {
                    mid_loc = init_paths[0][t].location;
                    break;
                }
            }
            REQUIRE(mid_loc >= 0, "11e: Expected at least one non-goal intermediate cell on agent 0's path");
            ::Path parked_path;
            parked_path.push_back(PathEntry(mid_loc));
            eng.setIncumbentPathForTest(10, parked_path);
            auto rep = ConservativeConstraintValidator::validate(cp, eng.getIncumbentPaths(), eng.getAgentVersions(), eng.getIncumbentVersion(), RetentionPolicy::WHOLE_CHECKPOINT_SELECTIVE);
            bool oracle_ok = bruteForceOracleCompatible(cp, eng.getIncumbentPaths(), eng.getAgentVersions());
            REQUIRE(rep.isCompatible() == oracle_ok && !oracle_ok, "11e: Stay-at-goal conflict must be rejected");
            REQUIRE(rep.verdict == CompatibilityVerdict::DISCARD_STAY_AT_GOAL, "11e: Expected DISCARD_STAY_AT_GOAL");
        }
    }

    // 12. Controlled identical-state stop-reason divergence test (STOP_AWARE vs REASON_BLIND_DEFER)
    // Both policies see identical planning state; ONLY StopReason changes.
    {
        for (StopReason reason : {StopReason::EXPANSION_LIMIT, StopReason::WALL_CLOCK_LIMIT}) {
            ResumableRepairEngine eng_iar(inst, false, 2);
            ResumableRepairEngine eng_rb(inst, false, 2);
            eng_iar.setInitialSolution(init_paths);
            eng_rb.setInitialSolution(init_paths);

            MacroPrefixCheckpoint cp;
            cp.checkpoint_id = 1;
            cp.neighborhood_agents = {0, 1, 2, 3};
            cp.priority_order = {0, 1, 2, 3};
            cp.r_done = 2;
            cp.prefix_paths = {init_paths[0], init_paths[1]};
            cp.old_paths = {init_paths[0], init_paths[1], init_paths[2], init_paths[3]};
            cp.old_neighborhood_cost = 10000;
            cp.prefix_accumulated_cost = 10;
            cp.incumbent_version = eng_iar.getIncumbentVersion();
            cp.agent_versions_at_save = eng_iar.getAgentVersions();
            cp.last_stop_reason = reason;
            cp.last_failed_agent_id = 2;
            cp.last_failed_r_done = 2;
            cp.last_failed_incumbent_version = eng_iar.getIncumbentVersion();
            cp.last_failed_expansion_cap = 500;
            cp.progressed_last_slice = false;
            cp.created_at_iteration = 1;
            eng_iar.getCheckpointStore().saveCheckpoint(cp);
            eng_rb.getCheckpointStore().saveCheckpoint(cp);

            StopAwareConfig cfg_iar;
            cfg_iar.mode = SchedulerMode::STOP_AWARE;
            cfg_iar.cooldown_iterations = 2;
            cfg_iar.max_deferrals = 2;
            StopAwareConfig cfg_rb = cfg_iar;
            cfg_rb.mode = SchedulerMode::REASON_BLIND_DEFER;

            StopAwareScheduler sched_iar(cfg_iar, 12);
            StopAwareScheduler sched_rb(cfg_rb, 12);

            // Iter 2: both defer
            REQUIRE(sched_iar.selectSlot(eng_iar, true, 2, 500, 1.0, 0.005) == -1, "12: IAR defers");
            REQUIRE(sched_rb.selectSlot(eng_rb, true, 2, 500, 1.0, 0.005) == -1, "12: RB defers");
            // Iter 4: cooldown expires with unchanged incumbent
            int slot_iar = sched_iar.selectSlot(eng_iar, true, 4, 500, 1.0, 0.005);
            int slot_rb = sched_rb.selectSlot(eng_rb, true, 4, 500, 1.0, 0.005);
            if (reason == StopReason::EXPANSION_LIMIT) {
                REQUIRE(slot_iar == -1, "12: IAR must deterministically evict unchanged EXPANSION_LIMIT stall");
                REQUIRE(slot_rb == 0, "12: REASON_BLIND_DEFER must grant aging retry without stop-reason knowledge");
                REQUIRE(sched_iar.getTelemetry().reason_aware_divergent_decisions == 1, "12: Expected exactly 1 reason-aware divergence");
            } else {
                REQUIRE(slot_iar == 0 && slot_rb == 0, "12: Both policies grant bounded aging retry on WALL_CLOCK_LIMIT");
                REQUIRE(sched_iar.getTelemetry().reason_aware_divergent_decisions == 0, "12: No divergence on WALL_CLOCK_LIMIT");
            }
        }
    }

    // 13. Stage 2 end-to-end lifecycle tracking (retained -> resumed -> completed -> committed)
    {
        ResumableRepairEngine eng(inst, false, 2);
        eng.setInitialSolution(init_paths);
        MacroPrefixCheckpoint cp;
        cp.checkpoint_id = 7;
        cp.neighborhood_agents = {0, 1, 2, 3};
        cp.priority_order = {0, 1, 2, 3};
        cp.r_done = 2;
        cp.prefix_paths = {init_paths[0], init_paths[1]};
        cp.old_paths = {init_paths[0], init_paths[1], init_paths[2], init_paths[3]};
        cp.old_neighborhood_cost = 10000;
        cp.prefix_accumulated_cost = 10;
        cp.incumbent_version = eng.getIncumbentVersion();
        cp.agent_versions_at_save = eng.getAgentVersions();
        cp.last_stop_reason = StopReason::EXPANSION_LIMIT;
        cp.last_failed_incumbent_version = eng.getIncumbentVersion();
        cp.last_failed_expansion_cap = 500;
        cp.progressed_last_slice = false;
        cp.created_at_iteration = 1;
        eng.getCheckpointStore().saveCheckpoint(cp);

        StopAwareConfig cfg;
        cfg.mode = SchedulerMode::STOP_AWARE;
        cfg.cooldown_iterations = 5;
        StopAwareScheduler sched(cfg, 12);
        REQUIRE(sched.selectSlot(eng, true, 2, 500, 1.0, 0.005) == -1, "13: Defer first");
        eng.setIncumbentPathForTest(11, init_paths[11]); // harmless external mutation
        int s = sched.selectSlot(eng, true, 3, 500, 1.0, 0.005);
        REQUIRE(s == 0, "13: Stage 2 retains compatible slot");
        REQUIRE(eng.getCheckpointStore().getCheckpoint(0)->stage2_retained, "13: stage2_retained flag must be set");

        RepairOutcome acc;
        acc.type = RepairOutcomeType::COMPLETED_ACCEPTED;
        acc.cost_delta = -7;
        sched.onActionOutcome(eng, acc, true, true, 3, true);
        const auto& st = sched.getTelemetry();
        REQUIRE(st.stage2_compatible_retained == 1, "13: Expected 1 stage2_compatible_retained");
        REQUIRE(st.stage2_retained_resumed == 1, "13: Expected 1 stage2_retained_resumed");
        REQUIRE(st.stage2_retained_completed == 1, "13: Expected 1 stage2_retained_completed");
        REQUIRE(st.stage2_retained_committed == 1, "13: Expected 1 stage2_retained_committed");
        REQUIRE(st.stage2_retained_cost_saved == 7, "13: Expected stage2_retained_cost_saved == 7");
    }

    // 14. Upstream BALANCE Thompson-Sampling destroy selector test (fixed-k and bi-level)
    {
        ResumableRepairEngine eng(inst, false, 2);
        eng.setInitialSolution(init_paths);
        BalanceNeighborhoodSelector sel_fixed(inst, 12, 4, 123, false);
        for (int iter = 0; iter < 12; ++iter) {
            auto s = sel_fixed.selectNeighborhood(eng.getIncumbentPaths(), eng.getPathTable(), 4);
            REQUIRE(!s.agents.empty() && static_cast<int>(s.agents.size()) <= 4, "14: Fixed-k BALANCE neighborhood size valid");
            std::set<int> uniq(s.agents.begin(), s.agents.end());
            REQUIRE(uniq.size() == s.agents.size(), "14: BALANCE neighborhood agents must be unique");
            sel_fixed.recordReward(s.destroy_arm, s.size_arm, (iter % 3 == 0) ? 4 : 0, static_cast<int>(s.agents.size()));
        }
        const auto& bt = sel_fixed.getTelemetry();
        REQUIRE(bt.total_selections == 12 && bt.bandit_updates == 12, "14: Expected 12 BALANCE selections and updates");
        REQUIRE(bt.destroy_arm_pulls[0] > 0 && bt.destroy_arm_pulls[1] > 0 && bt.destroy_arm_pulls[2] > 0,
                "14: Thompson sampling must explore all 3 destroy arms initially");

        BalanceNeighborhoodSelector sel_bi(inst, 12, 8, 123, true);
        for (int iter = 0; iter < 15; ++iter) {
            auto s = sel_bi.selectNeighborhood(eng.getIncumbentPaths(), eng.getPathTable());
            REQUIRE(!s.agents.empty() && static_cast<int>(s.agents.size()) <= 12, "14: Bi-level BALANCE size valid");
            sel_bi.recordReward(s.destroy_arm, s.size_arm, (s.target_k == 4) ? 6 : 0, static_cast<int>(s.agents.size()));
        }
        REQUIRE(sel_bi.getTelemetry().bandit_updates == 15, "14: Expected 15 bi-level BALANCE updates");
    }

    std::cout << "ALL 14 INTERRUPTION-AWARE RESUMPTION (IAR), ORACLE & BALANCE TESTS PASSED!" << std::endl;
    return 0;
}
