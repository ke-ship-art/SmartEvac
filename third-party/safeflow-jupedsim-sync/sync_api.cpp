// SmartEvac feasibility extension to JuPedSim 1.4.2 (LGPL-3.0-or-later).
// Compile in the same library as Simulation, never cast handles from another DLL.
#include "jupedsim/simulation.h"
#include "Simulation.hpp"
#include "ErrorMessage.hpp"
#include <cmath>
#include <unordered_set>
#include <vector>

extern "C" JUPEDSIM_API bool SF_SyncPositions(
    JPS_Simulation handle, const uint64_t* ids, const JPS_Point* positions,
    size_t count, bool reset_orientation, JPS_ErrorMessage* error)
{
    try {
        if(!handle || (!ids && count) || (!positions && count))
            throw std::runtime_error("null synchronization input");
        auto& sim = *reinterpret_cast<Simulation*>(handle);
        if(sim.ModelType() != OperationalModelType::COLLISION_FREE_SPEED_V2)
            throw std::runtime_error("CFSM-v2 only");
        if(count != sim.AgentCount())
            throw std::runtime_error("synchronization must include every active agent");
        std::vector<GenericAgent*> agents;
        std::unordered_set<uint64_t> unique;
        agents.reserve(count);
        for(size_t i=0; i<count; ++i) {
            if(!ids[i] || !unique.insert(ids[i]).second ||
               !std::isfinite(positions[i].x) || !std::isfinite(positions[i].y))
                throw std::runtime_error("duplicate id or nonfinite position");
            agents.push_back(&sim.Agent(GenericAgent::ID(ids[i])));
        }
        // Caller has checked whole-step swept discs and body clearance before
        // this transaction. All lookups succeed before any position is written.
        // Simulation::Iterate rebuilds the neighbourhood index before using it.
        for(size_t i=0; i<count; ++i) {
            agents[i]->pos = Point(positions[i].x, positions[i].y);
            if(reset_orientation) agents[i]->orientation = Point{};
        }
        return true;
    } catch(const std::exception& ex) {
        if(error) *error = reinterpret_cast<JPS_ErrorMessage>(new JPS_ErrorMessage_t{ex.what()});
        return false;
    } catch(...) {
        if(error) *error = reinterpret_cast<JPS_ErrorMessage>(new JPS_ErrorMessage_t{"sync failure"});
        return false;
    }
}
