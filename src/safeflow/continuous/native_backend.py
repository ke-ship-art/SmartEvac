"""Owned C API handles for the hash-verified JuPedSim 1.4.2 sync build."""

import ctypes as c
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sys

DIRECTORY = Path(__file__).with_name("native")
P, I, Z, D = c.c_void_p, c.c_uint64, c.c_size_t, c.c_double
E = c.POINTER(P)


@dataclass(frozen=True)
class NativeBuild:
    path: Path
    sha256: str
    revision: str


def verify_library(directory):
    directory = Path(directory).resolve()
    try:
        manifest = json.loads((directory / "library.json").read_text(encoding="utf-8"))
        if manifest["abi_version"] != 1 or manifest["upstream_version"] != "1.4.2":
            raise ValueError("unsupported native ABI")
        path = directory / "smartevac_jupedsim.dll"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != manifest["sha256"]:
            raise ValueError("native library checksum mismatch")
        return NativeBuild(path, digest, manifest["revision"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise RuntimeError(f"原生运行库校验失败，请使用完整交付包：{error}") from error


@lru_cache(maxsize=1)
def native_build():
    return verify_library(DIRECTORY)


def build_dependency():
    build = native_build()
    return "jupedsim-sync", f"{build.revision}:{build.sha256}"


class Point(c.Structure):
    _fields_ = [("x", D), ("y", D)]


class Parameters(c.Structure):
    _fields_ = [("position", Point), ("journey", I), ("stage", I), ("time_gap", D),
               ("v0", D), ("radius", D), ("neighbor_strength", D), ("neighbor_range", D),
               ("wall_strength", D), ("wall_range", D)]


class NativeAPI:
    def __init__(self):
        if sys.platform != "win32" or c.sizeof(P) != 8:
            raise RuntimeError("当前连续运行库面向 Windows x64，请使用对应交付环境")
        self.build = native_build()
        try:
            self.dll = c.CDLL(str(self.build.path))
            signatures = {
                "JPS_ErrorMessage_GetMessage": (c.c_char_p, [P]), "JPS_ErrorMessage_Free": (None, [P]),
                "JPS_CollisionFreeSpeedModelV2Builder_Create": (P, []),
                "JPS_CollisionFreeSpeedModelV2Builder_Build": (P, [P, E]),
                "JPS_CollisionFreeSpeedModelV2Builder_Free": (None, [P]),
                "JPS_OperationalModel_Free": (None, [P]),
                "JPS_GeometryBuilder_Create": (P, []), "JPS_GeometryBuilder_Build": (P, [P, E]),
                "JPS_GeometryBuilder_Free": (None, [P]), "JPS_Geometry_Free": (None, [P]),
                "JPS_GeometryBuilder_AddAccessibleArea": (None, [P, c.POINTER(Point), Z]),
                "JPS_GeometryBuilder_ExcludeFromAccessibleArea": (None, [P, c.POINTER(Point), Z]),
                "JPS_Simulation_Create": (P, [P, P, D, E]), "JPS_Simulation_Free": (None, [P]),
                "JPS_Simulation_AddStageDirectSteering": (I, [P, E]),
                "JPS_JourneyDescription_Create": (P, []), "JPS_JourneyDescription_AddStage": (None, [P, I]),
                "JPS_JourneyDescription_Free": (None, [P]), "JPS_Simulation_AddJourney": (I, [P, P, E]),
                "JPS_Simulation_AddCollisionFreeSpeedModelV2Agent": (I, [P, Parameters, E]),
                "JPS_Simulation_GetAgent": (P, [P, I, E]), "JPS_Agent_GetPosition": (Point, [P]),
                "JPS_Agent_GetOrientation": (Point, [P]), "JPS_Agent_GetTarget": (Point, [P]),
                "JPS_Agent_SetTarget": (c.c_bool, [P, Point, E]),
                "JPS_Agent_GetCollisionFreeSpeedModelV2State": (P, [P, E]),
                "JPS_CollisionFreeSpeedModelV2State_GetV0": (D, [P]),
                "JPS_CollisionFreeSpeedModelV2State_SetV0": (None, [P, D]),
                "JPS_Simulation_Iterate": (c.c_bool, [P, E]),
                "JPS_Simulation_MarkAgentForRemoval": (c.c_bool, [P, I, E]),
                "SF_SyncPositions": (c.c_bool, [P, c.POINTER(I), c.POINTER(Point), Z, c.c_bool, E]),
            }
            for name, (result, arguments) in signatures.items():
                function = getattr(self.dll, name)
                function.restype, function.argtypes = result, arguments
                setattr(self, name, function)
        except (OSError, AttributeError) as error:
            raise RuntimeError(f"无法加载原生同步运行库：{error}") from error

    def checked(self, name, *arguments):
        error = P()
        value = getattr(self, name)(*arguments, c.byref(error))
        if error.value:
            try:
                message = self.JPS_ErrorMessage_GetMessage(error).decode("utf-8", errors="replace")
            finally:
                self.JPS_ErrorMessage_Free(error)
            raise RuntimeError(message)
        if not value:
            raise RuntimeError(f"{name} failed without error details")
        return value


@lru_cache(maxsize=1)
def native_api():
    return NativeAPI()


def runtime_info():
    api = native_api()
    get_name = c.WinDLL("kernel32", use_last_error=True).GetModuleFileNameW
    get_name.argtypes, get_name.restype = [P, c.c_wchar_p, c.c_uint32], c.c_uint32
    buffer = c.create_unicode_buffer(32768)
    length = get_name(api.dll._handle, buffer, len(buffer))
    if not length or length >= len(buffer):
        raise RuntimeError("无法核对原生运行库的实际加载位置")
    actual = Path(buffer.value).resolve()
    if os.path.normcase(str(actual)) != os.path.normcase(str(api.build.path)):
        raise RuntimeError("原生运行库未从交付目录加载")
    return {"path": str(actual), "sha256": api.build.sha256, "revision": api.build.revision}


class Model:
    def __init__(self, agent):
        self.agent = agent

    def state(self):
        return self.agent.sim.api.checked("JPS_Agent_GetCollisionFreeSpeedModelV2State", self.agent.handle())

    @property
    def desired_speed(self):
        return self.agent.sim.api.JPS_CollisionFreeSpeedModelV2State_GetV0(self.state())

    @desired_speed.setter
    def desired_speed(self, value):
        self.agent.sim.api.JPS_CollisionFreeSpeedModelV2State_SetV0(self.state(), value)


class Agent:
    def __init__(self, simulation, agent_id):
        self.sim, self.id = simulation, agent_id

    def handle(self):
        return self.sim.api.checked("JPS_Simulation_GetAgent", self.sim.handle, self.id)

    @property
    def position(self):
        p = self.sim.api.JPS_Agent_GetPosition(self.handle())
        return p.x, p.y

    @property
    def orientation(self):
        p = self.sim.api.JPS_Agent_GetOrientation(self.handle())
        return p.x, p.y

    @property
    def target(self):
        p = self.sim.api.JPS_Agent_GetTarget(self.handle())
        return p.x, p.y

    @target.setter
    def target(self, point):
        self.sim.api.checked("JPS_Agent_SetTarget", self.handle(), Point(*point))

    @property
    def model(self):
        return Model(self)


class NativeSimulation:
    """One owned CFSM-v2 simulation; agent views always resolve ids afresh."""
    def __init__(self, geometry, dt):
        self.api = native_api()
        self._handle = None
        self.stage = None
        self.added_count = self.sync_count = 0
        api = self.api
        builder = model = geo_builder = native_geo = None
        try:
            builder = api.JPS_CollisionFreeSpeedModelV2Builder_Create()
            model = api.checked("JPS_CollisionFreeSpeedModelV2Builder_Build", builder)
            geo_builder = api.JPS_GeometryBuilder_Create()
            exterior = geometry.exterior.coords[:-1]
            api.JPS_GeometryBuilder_AddAccessibleArea(geo_builder, self.points(exterior), len(exterior))
            for ring in geometry.interiors:
                coords = ring.coords[:-1]
                api.JPS_GeometryBuilder_ExcludeFromAccessibleArea(geo_builder, self.points(coords), len(coords))
            native_geo = api.checked("JPS_GeometryBuilder_Build", geo_builder)
            self._handle = api.checked("JPS_Simulation_Create", model, native_geo, dt)
        finally:
            if native_geo: api.JPS_Geometry_Free(native_geo)
            if geo_builder: api.JPS_GeometryBuilder_Free(geo_builder)
            if model: api.JPS_OperationalModel_Free(model)
            if builder: api.JPS_CollisionFreeSpeedModelV2Builder_Free(builder)

    @staticmethod
    def points(points):
        return (Point * len(points))(*(Point(*p) for p in points))

    @property
    def handle(self):
        if self._handle is None:
            raise RuntimeError("原生仿真实例已关闭")
        return self._handle

    def close(self):
        if self._handle is not None:
            self.api.JPS_Simulation_Free(self._handle)
            self._handle = None

    def __del__(self):
        if getattr(self, "_handle", None) is not None:
            self.close()

    def add_direct_steering_stage(self):
        self.stage = self.api.checked("JPS_Simulation_AddStageDirectSteering", self.handle)
        return self.stage

    def add_direct_journey(self, stage):
        if stage != self.stage:
            raise ValueError("旅程必须使用当前实例的直接转向阶段")
        description = self.api.JPS_JourneyDescription_Create()
        try:
            self.api.JPS_JourneyDescription_AddStage(description, stage)
            return self.api.checked("JPS_Simulation_AddJourney", self.handle, description)
        finally:
            self.api.JPS_JourneyDescription_Free(description)

    def add_agent(self, p):
        params = Parameters(Point(*p.position), p.journey_id, p.stage_id, p.time_gap, p.desired_speed, p.radius,
                            p.strength_neighbor_repulsion, p.range_neighbor_repulsion,
                            p.strength_geometry_repulsion, p.range_geometry_repulsion)
        result = self.api.checked("JPS_Simulation_AddCollisionFreeSpeedModelV2Agent", self.handle, params)
        self.added_count += 1
        return result

    def agent(self, agent_id):
        return Agent(self, agent_id)

    def iterate(self):
        self.api.checked("JPS_Simulation_Iterate", self.handle)

    def mark_agent_for_removal(self, agent_id):
        return self.api.checked("JPS_Simulation_MarkAgentForRemoval", self.handle, agent_id)

    def sync(self, ids, positions):
        if len(ids) != len(positions):
            raise ValueError("同步人员与坐标数量不一致")
        # Trusted internal call after swept-disc constraints. Resetting direction
        # preserves continuous-v3's previous recreation semantics.
        self.api.checked("SF_SyncPositions", self.handle, (I * len(ids))(*ids), self.points(positions), len(ids), True)
        self.sync_count += 1
