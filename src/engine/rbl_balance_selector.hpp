#pragma once
// RouteBudget Lab - Upstream BALANCE Bi-Level Thompson-Sampling Destroy Selector Adapter
//
// Attribution:
//   Implements the bi-level Thompson-Sampling adaptive neighborhood selection mechanism
//   from BALANCE (Phan et al., AAAI 2024: "Adaptive Anytime Multi-Agent Path Finding
//   using Bandit-Based Large Neighborhood Search"), directly utilizing the vendored
//   third_party/anytime-mapf types (Instance, PathTable, SpaceTimeAStar) and the exact
//   Normal-Gamma conjugate Thompson-Sampling equations from third_party/anytime-mapf/src/BasicLNS.cpp
//   and destroy heuristics (RANDOMWALK, INTERSECTION, RANDOMAGENTS) from LNS.cpp.
//
//   Adapter changes documented explicitly for fair comparison:
//   1. Uses a seeded local std::mt19937 rather than global rand() for strict per-seed determinism.
//   2. Reads the immutable committed incumbent paths and PathTable from ResumableRepairEngine.
//   3. Supports both fixed-k BALANCE destroy-heuristic selection (balance) and full bi-level
//      destroy-heuristic + neighborhood-size selection (balance_bilevel, k in {2,4,8,16}).
//   4. Updates bandit posteriors when a repair finishes or is discarded/evicted, keeping
//      reward definition identical to upstream BALANCE: (old_cost - new_cost) / |N| on improvement.

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <queue>
#include <random>
#include <set>
#include <string>
#include <vector>

#include "Instance.h"
#include "PathTable.h"
#include "SpaceTimeAStar.h"

namespace rbl {

enum class BalanceDestroyArm {
    RANDOMWALK = 0,
    INTERSECTION = 1,
    RANDOMAGENTS = 2
};

struct BalanceSelectorTelemetry {
    int total_selections = 0;
    int bandit_updates = 0;
    int positive_reward_updates = 0;
    std::array<int, 3> destroy_arm_pulls = {0, 0, 0}; // RandomWalk, Intersection, RandomAgents
    std::array<int, 4> size_arm_pulls = {0, 0, 0, 0}; // k in {2, 4, 8, 16}
    int randomwalk_fallbacks = 0;
    int intersection_fallbacks = 0;
};

class BalanceNeighborhoodSelector {
public:
    // Fixed-k mode: bilevel_size = false (selects among 3 destroy heuristics with fixed neighbor_size)
    // Bi-level mode: bilevel_size = true (selects destroy heuristic + k in {2, 4, 8, 16})
    BalanceNeighborhoodSelector(const Instance& inst,
                                int num_agents,
                                int default_k,
                                unsigned int seed,
                                bool bilevel_size = false)
        : instance(inst),
          num_agents(num_agents),
          fixed_k(std::max(1, std::min(default_k, num_agents))),
          use_bilevel_size(bilevel_size),
          rng(seed ^ 0x9E3779B9u) {
        // Precompute exact single-agent shortest-path heuristics (matches LNS.cpp SpaceTimeAStar my_heuristic)
        min_distances.resize(num_agents, 0);
        agent_heuristics.resize(num_agents);
        for (int i = 0; i < num_agents; ++i) {
            SpaceTimeAStar planner(instance, i);
            agent_heuristics[i] = planner.my_heuristic;
            min_distances[i] = planner.my_heuristic[planner.start_location];
        }
        // Precompute map intersection cells (degree > 2, matches LNS::generateNeighborByIntersection)
        for (int loc = 0; loc < instance.map_size; ++loc) {
            if (!instance.isObstacle(loc) && instance.getDegree(loc) > 2) {
                intersections.push_back(loc);
            }
        }
        // Initialize Normal-Gamma Thompson-Sampling statistics (exact BasicLNS.cpp defaults)
        heuristic_stats.init(3);
        if (use_bilevel_size) {
            size_candidates.clear();
            for (int cand : {2, 4, 8, 16}) {
                if (cand <= num_agents) size_candidates.push_back(cand);
            }
            if (size_candidates.empty()) size_candidates.push_back(fixed_k);
            size_stats.resize(3);
            for (int h = 0; h < 3; ++h) {
                size_stats[h].init(static_cast<int>(size_candidates.size()));
            }
        }
    }

    struct Selection {
        std::vector<int> agents;
        int destroy_arm = 2;
        int size_arm = -1;
        int target_k = 8;
    };

    Selection selectNeighborhood(const std::vector<::Path>& incumbent_paths,
                                 const PathTable& path_table,
                                 int override_k = -1) {
        Selection sel;
        sel.destroy_arm = sampleThompson(heuristic_stats);
        if (use_bilevel_size && !size_candidates.empty()) {
            sel.size_arm = sampleThompson(size_stats[sel.destroy_arm]);
            sel.target_k = size_candidates[sel.size_arm];
            if (sel.size_arm >= 0 && sel.size_arm < 4) {
                telemetry.size_arm_pulls[sel.size_arm]++;
            }
        } else {
            sel.target_k = (override_k > 0) ? std::min(override_k, num_agents) : fixed_k;
        }
        telemetry.total_selections++;
        telemetry.destroy_arm_pulls[sel.destroy_arm]++;

        bool ok = false;
        if (sel.destroy_arm == static_cast<int>(BalanceDestroyArm::RANDOMWALK)) {
            ok = generateRandomWalk(incumbent_paths, path_table, sel.target_k, sel.agents);
            if (!ok) telemetry.randomwalk_fallbacks++;
        } else if (sel.destroy_arm == static_cast<int>(BalanceDestroyArm::INTERSECTION)) {
            ok = generateIntersection(path_table, sel.target_k, sel.agents);
            if (!ok) telemetry.intersection_fallbacks++;
        }
        if (!ok || sel.agents.empty()) {
            generateRandomAgents(sel.target_k, sel.agents);
        }
        return sel;
    }

    // Exact upstream BALANCE reward update (LNS.cpp lines 177-186, BasicLNS.cpp lines 23-47)
    void recordReward(int destroy_arm, int size_arm, int64_t cost_reduction, int neighborhood_size) {
        if (destroy_arm < 0 || destroy_arm >= 3) return;
        const bool improved = (cost_reduction > 0);
        const double value = (improved && neighborhood_size > 0)
                                 ? static_cast<double>(cost_reduction) / static_cast<double>(neighborhood_size)
                                 : 0.0;
        updateStats(heuristic_stats, destroy_arm, value, improved);
        if (use_bilevel_size && size_arm >= 0 &&
            size_arm < static_cast<int>(size_stats[destroy_arm].counts.size())) {
            updateStats(size_stats[destroy_arm], size_arm, value, improved);
        }
        telemetry.bandit_updates++;
        if (improved) telemetry.positive_reward_updates++;
    }

    const BalanceSelectorTelemetry& getTelemetry() const { return telemetry; }

private:
    struct BanditArmStats {
        std::vector<double> weights;
        std::vector<double> weights_sq;
        std::vector<double> counts;
        void init(int arms) {
            weights.assign(arms, 1.0);
            weights_sq.assign(arms, 1.0);
            counts.assign(arms, 0.0);
        }
    };

    // Exact Normal-Gamma prior hyperparameters from third_party/anytime-mapf/inc/BasicLNS.h
    static constexpr double mu0 = 0.0;
    static constexpr double lambda0 = 1.0;
    static constexpr double alpha0 = 1.0;
    static constexpr double beta0 = 1.0;

    const Instance& instance;
    int num_agents = 0;
    int fixed_k = 8;
    bool use_bilevel_size = false;
    std::mt19937 rng;

    std::vector<int> min_distances;
    std::vector<std::vector<int>> agent_heuristics;
    std::vector<int> intersections;
    std::set<int> tabu_list;

    BanditArmStats heuristic_stats;
    std::vector<int> size_candidates;
    std::vector<BanditArmStats> size_stats;
    BalanceSelectorTelemetry telemetry;

    int sampleThompson(const BanditArmStats& st) {
        const int arms = static_cast<int>(st.weights.size());
        int best_arm = 0;
        double max_val = -std::numeric_limits<double>::max();
        for (int idx = 0; idx < arms; ++idx) {
            double n = st.counts[idx];
            double cur_val = 0.0;
            if (std::abs(n) < 1e-5) {
                cur_val = std::numeric_limits<double>::infinity();
            } else {
                double mean = st.weights[idx] / n;
                double mean_sq = st.weights_sq[idx] / n;
                double var = std::max(0.0, mean_sq - mean * mean);
                const double delta = mean - mu0;
                const double lambda1 = lambda0 + n;
                const double mu1 = (lambda0 * mu0 + n * mean) / lambda1;
                const double alpha1 = alpha0 + n / 2.0;
                const double beta1 = std::max(1e-9, beta0 + 0.5 * (n * var + (lambda0 * n * delta * delta) / lambda1));
                std::gamma_distribution<double> gd(alpha1, 1.0 / beta1);
                double gamma_var = std::max(1e-12, gd(rng));
                double norm_var = 1.0 / (lambda1 * gamma_var);
                std::normal_distribution<double> nd(mu1, std::sqrt(norm_var));
                cur_val = nd(rng);
            }
            if (cur_val > max_val) {
                max_val = cur_val;
                best_arm = idx;
            }
        }
        return best_arm;
    }

    static void updateStats(BanditArmStats& st, int arm, double value, bool improved) {
        st.counts[arm] += 1.0;
        if (improved) {
            st.weights[arm] += value;
            st.weights_sq[arm] += value * value;
        }
    }

    void generateRandomAgents(int target_k, std::vector<int>& out) {
        out.resize(num_agents);
        for (int i = 0; i < num_agents; ++i) out[i] = i;
        std::shuffle(out.begin(), out.end(), rng);
        if (static_cast<int>(out.size()) > target_k) out.resize(target_k);
    }

    int findMostDelayedAgent(const std::vector<::Path>& incumbent_paths) {
        int best_a = -1;
        int max_delay = -1;
        for (int i = 0; i < num_agents; ++i) {
            if (tabu_list.count(i)) continue;
            int len = std::max(0, static_cast<int>(incumbent_paths[i].size()) - 1);
            int delay = std::max(0, len - min_distances[i]);
            if (delay > max_delay) {
                max_delay = delay;
                best_a = i;
            }
        }
        if (max_delay <= 0) {
            tabu_list.clear();
            return -1;
        }
        tabu_list.insert(best_a);
        if (static_cast<int>(tabu_list.size()) == num_agents) tabu_list.clear();
        return best_a;
    }

    void randomWalkCollect(int agent_id,
                           int start_loc,
                           int start_t,
                           const PathTable& path_table,
                           std::set<int>& conflicting,
                           int target_k,
                           int upperbound) {
        int loc = start_loc;
        const auto& hvec = agent_heuristics[agent_id];
        for (int t = start_t; t < upperbound; ++t) {
            auto next_locs = instance.getNeighbors(loc);
            next_locs.push_back(loc);
            while (!next_locs.empty()) {
                size_t step = rng() % next_locs.size();
                auto it = next_locs.begin();
                std::advance(it, step);
                int next_loc = *it;
                if (next_loc >= 0 && next_loc < static_cast<int>(hvec.size()) &&
                    t + 1 + hvec[next_loc] < upperbound) {
                    path_table.getConflictingAgents(agent_id, conflicting, loc, next_loc, t + 1);
                    loc = next_loc;
                    break;
                }
                next_locs.erase(it);
            }
            if (next_locs.empty() || static_cast<int>(conflicting.size()) >= target_k) break;
        }
    }

    bool generateRandomWalk(const std::vector<::Path>& incumbent_paths,
                            const PathTable& path_table,
                            int target_k,
                            std::vector<int>& out) {
        if (target_k >= num_agents) {
            generateRandomAgents(num_agents, out);
            return true;
        }
        int a = findMostDelayedAgent(incumbent_paths);
        if (a < 0) return false;
        std::set<int> nbrs;
        nbrs.insert(a);
        if (!incumbent_paths[a].empty()) {
            randomWalkCollect(a, incumbent_paths[a][0].location, 0, path_table, nbrs, target_k,
                              static_cast<int>(incumbent_paths[a].size()) - 1);
        }
        int tries = 0;
        while (static_cast<int>(nbrs.size()) < target_k && tries < 10) {
            if (!incumbent_paths[a].empty()) {
                int t = static_cast<int>(rng() % incumbent_paths[a].size());
                randomWalkCollect(a, incumbent_paths[a][t].location, t, path_table, nbrs, target_k,
                                  static_cast<int>(incumbent_paths[a].size()) - 1);
            }
            tries++;
            size_t idx = rng() % nbrs.size();
            auto it = nbrs.begin();
            std::advance(it, idx);
            a = *it;
        }
        if (nbrs.size() < 2) return false;
        out.assign(nbrs.begin(), nbrs.end());
        if (static_cast<int>(out.size()) > target_k) {
            std::shuffle(out.begin(), out.end(), rng);
            out.resize(target_k);
        }
        return true;
    }

    bool generateIntersection(const PathTable& path_table,
                              int target_k,
                              std::vector<int>& out) {
        if (intersections.empty()) return false;
        std::set<int> nbrs;
        int location = intersections[rng() % intersections.size()];
        path_table.get_agents(nbrs, target_k, location);
        if (static_cast<int>(nbrs.size()) < target_k) {
            std::set<int> closed;
            closed.insert(location);
            std::queue<int> open;
            open.push(location);
            while (!open.empty() && static_cast<int>(nbrs.size()) < target_k) {
                int curr = open.front();
                open.pop();
                for (auto next : instance.getNeighbors(curr)) {
                    if (closed.count(next)) continue;
                    open.push(next);
                    closed.insert(next);
                    if (instance.getDegree(next) >= 3) {
                        path_table.get_agents(nbrs, target_k, next);
                        if (static_cast<int>(nbrs.size()) >= target_k) break;
                    }
                }
            }
        }
        if (nbrs.size() < 2) return false;
        out.assign(nbrs.begin(), nbrs.end());
        if (static_cast<int>(out.size()) > target_k) {
            std::shuffle(out.begin(), out.end(), rng);
            out.resize(target_k);
        }
        return true;
    }
};

} // namespace rbl
