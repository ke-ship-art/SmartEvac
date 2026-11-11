"""JuPedSim 1.4.2 CFSM-v2 integration, with our own lifecycle and metrics."""

import jupedsim as jps
import numpy as np
from shapely.geometry import Point

from .contact import constrain_motion
from .navigation import yield_point


class Backend:
    def __init__(self, geometry, agents, config, time_s):
        self.geometry, self.config = geometry, config
        self.last_corrections = 0
        self.last_yields = 0
        self.simulations = []
        self.handles = {}
        self.parameters = {}
        walkable = geometry.walkable
        components = [walkable] if walkable.geom_type == "Polygon" else list(walkable.geoms)
        for component in components:
            occupants = [a for a in agents if component.covers(Point(a.position))]
            if not occupants:
                continue
            simulation = jps.Simulation(model=jps.CollisionFreeSpeedModelV2(), geometry=component, dt=config.dt_s)
            stage = simulation.add_direct_steering_stage()
            journey = simulation.add_journey(jps.JourneyDescription([stage]))
            self._add_agents(simulation, occupants, stage, journey, time_s)
            self.simulations.append((component, simulation, stage, journey))
        if len(self.handles) != len(agents):
            raise ValueError("连续后端未能接收全部人员，几何或初始位置无效")

    def _add_agents(self, simulation, agents, stage, journey, time_s, positions=None):
        config = self.config
        for agent in agents:
            speed = agent.init.desired_speed_m_s if time_s >= agent.init.reaction_time_s and agent.target else 0.0
            key = agent.init.agent_id
            if key not in self.parameters:
                self.parameters[key] = jps.CollisionFreeSpeedModelV2AgentParameters(
                    radius=agent.init.radius_m, time_gap=config.time_gap_s,
                    journey_id=journey, stage_id=stage,
                    strength_neighbor_repulsion=config.neighbor_repulsion_strength,
                    range_neighbor_repulsion=config.neighbor_repulsion_range_m,
                    strength_geometry_repulsion=config.wall_repulsion_strength,
                    range_geometry_repulsion=config.wall_repulsion_range_m,
                )
            parameters = self.parameters[key]
            position = agent.position if positions is None else positions[key]
            parameters.position, parameters.desired_speed = tuple(position), speed
            native_id = simulation.add_agent(parameters)
            self.handles[agent.init.agent_id] = (simulation, native_id)
            simulation.agent(native_id).target = tuple(agent.waypoint if agent.waypoint is not None else position)

    def _update_waypoint(self, agent, agents, time_s):
        waypoint, distance = self.geometry.route(agent.position, agent.init.radius_m + 1e-6, agent.target)
        agent.waypoint = waypoint
        if waypoint is None or agent.init.desired_speed_m_s == 0:
            return
        if agent.yield_waypoint is not None:
            if time_s < agent.yield_until_s and np.linalg.norm(agent.yield_waypoint - agent.position) > 0.05:
                agent.waypoint = agent.yield_waypoint
                return
            agent.yield_waypoint = None
            agent.best_remaining_m = distance
            agent.progress_time_s = time_s
        improvement = min(0.1, agent.init.desired_speed_m_s * 2.0)
        if distance < agent.best_remaining_m - improvement:
            agent.best_remaining_m = distance
            agent.progress_time_s = time_s
        delay = 8.0 + (sum(agent.init.agent_id.encode("utf-8")) % 10) * 0.2
        if time_s - agent.progress_time_s >= delay:
            agent.progress_time_s = time_s
            candidate = yield_point(self.geometry, agent, agents, waypoint)
            if candidate is not None:
                agent.yield_waypoint = candidate
                duration = 1.5 * np.linalg.norm(candidate - agent.position) / agent.init.desired_speed_m_s
                agent.yield_until_s = time_s + max(2.0, float(duration))
                agent.waypoint = candidate
                self.last_yields += 1

    def step(self, agents, time_s):
        self.last_yields = 0
        interval = max(1, round(self.config.tactical_interval_s / self.config.dt_s))
        scheduled_refresh = round(time_s / self.config.dt_s) % interval == 0
        for agent in agents:
            simulation, native_id = self.handles[agent.init.agent_id]
            active = time_s + 1e-9 >= agent.init.reaction_time_s and agent.target is not None
            distance = None if agent.waypoint is None else float(np.linalg.norm(agent.waypoint - agent.position))
            refresh_route = scheduled_refresh or distance is None or distance < 0.08
            if active and refresh_route:
                self._update_waypoint(agent, agents, time_s)
                distance = None
            waypoint = agent.waypoint if agent.waypoint is not None else agent.position
            native = simulation.agent(native_id)
            native.target = tuple(waypoint)
            if distance is None:
                distance = float(np.linalg.norm(waypoint - agent.position))
            speed = min(agent.init.desired_speed_m_s, distance / self.config.dt_s)
            native.model.desired_speed = speed if active else 0.0
        for _, simulation, _, _ in self.simulations:
            simulation.iterate()
        proposed = {
            agent.init.agent_id: np.array(self.handles[agent.init.agent_id][0].agent(
                self.handles[agent.init.agent_id][1]).position, dtype=float)
            for agent in agents
        }
        limits = np.array([
            agent.init.desired_speed_m_s * self.config.dt_s
            if time_s + 1e-9 >= agent.init.reaction_time_s and agent.target is not None else 0.0
            for agent in agents
        ])
        accepted, corrections = constrain_motion(self.geometry, agents, proposed, limits)
        if corrections:
            positions = {agent.init.agent_id: position for agent, position in zip(agents, accepted)}
            # Swept-disc constraints keep a body in its original connected
            # component. Reuse that membership instead of rebuilding dataclasses
            # and repeating point-in-polygon queries for every corrected step.
            groups = {simulation: [] for _, simulation, _, _ in self.simulations}
            for agent in agents:
                groups[self.handles[agent.init.agent_id][0]].append(agent)
            for simulation, native_id in self.handles.values():
                simulation.mark_agent_for_removal(native_id)
            self.handles.clear()
            for component, simulation, stage, journey in self.simulations:
                # Flush removals with no agents present. The native counter is
                # internal. Logical time is owned by ContinuousEngine.
                simulation.iterate()
                self._add_agents(simulation, groups[simulation], stage, journey, time_s + self.config.dt_s, positions)
        self.last_corrections = corrections
        return {agent.init.agent_id: position for agent, position in zip(agents, accepted)}

    def remove(self, agent_id):
        simulation, native_id = self.handles.pop(agent_id)
        simulation.mark_agent_for_removal(native_id)
        self.parameters.pop(agent_id)
