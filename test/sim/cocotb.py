import inspect
import re
import os
from typing import Any, Optional
from collections.abc import Callable, Coroutine
from pathlib import Path
import shutil
from filelock import FileLock
import subprocess
import tempfile
import xml.etree.ElementTree as eT
import argparse
import logging

import cocotb
import cocotb.logging
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, SimTimeoutError
from cocotb.handle import LogicObject, LogicArrayObject
from cocotb.triggers import Event, with_timeout
from cocotb.utils import get_sim_time
from cocotb_tools.runner import VerilatorControlFile, Verilog

from .memory import *
from .memory_emulation import CoreMemoryEmulation
from .common import SimulationBackend, SimulationExecutionResult
from .verilog import BUILD_ROOT, CORE_V, CORE_V_JSON, CORE_V_VLT, REPO_ROOT, ensure_core_verilog_generated
from .cocotb_runner import VerilatorManualPublic

from transactron.evlog import EventLog, GeneratedEvLogSampler, SignalHandle, SignalReader
from transactron.profiler import CycleProfile, MethodSamples, Profile, ProfileSamples, TransactionSamples
from transactron.utils.gen import GenerationInfo


TEST_ROOT = Path(__file__).resolve().parent / "cocotb"
COCOTB_BUILD_ROOT = BUILD_ROOT / "cocotb"


class WishboneBus:
    cyc: LogicObject
    stb: LogicObject
    we: LogicObject
    adr: LogicArrayObject
    dat_r: LogicArrayObject
    dat_w: LogicArrayObject
    ack: LogicObject
    sel: LogicObject | None
    err: LogicObject | None
    rty: LogicObject | None

    def __init__(self, entity, name):
        self.cyc = entity[f"{name}__cyc"]
        self.stb = entity[f"{name}__stb"]
        self.we = entity[f"{name}__we"]
        self.adr = entity[f"{name}__adr"]
        self.dat_r = entity[f"{name}__dat_r"]
        self.dat_w = entity[f"{name}__dat_w"]
        self.ack = entity[f"{name}__ack"]
        self.sel = getattr(entity, f"{name}__sel", None)
        self.err = getattr(entity, f"{name}__err", None)
        self.rty = getattr(entity, f"{name}__rty", None)


class WishboneSlave:
    def __init__(
        self,
        entity,
        name: str,
        clock: LogicObject,
        memory: CoreMemoryEmulation,
        is_instr_bus: bool,
        word_bits: int = 2,
        delay: int = 0,
    ):
        self.entity = entity
        self.name = name
        self.clock = clock
        self.memory = memory
        self.is_instr_bus = is_instr_bus
        self.word_size = 2**word_bits
        self.word_bits = word_bits
        self.delay = delay
        self.bus = WishboneBus(entity, name)

    async def start(self):
        clock_edge_event = self.clock.falling_edge

        while True:
            while not (self.bus.stb.value and self.bus.cyc.value):
                await clock_edge_event  # type: ignore

            addr = int(self.bus.adr.value) << self.word_bits

            if self.bus.we.value:
                resp = self.memory.write(
                    WriteRequest(
                        addr=addr,
                        data=int(self.bus.dat_w.value),
                        byte_count=self.word_size,
                        byte_sel=int(self.bus.sel.value) if self.bus.sel is not None else ~0,
                    )
                )
            else:
                resp = self.memory.read(
                    ReadRequest(
                        addr=addr,
                        byte_count=self.word_size,
                        byte_sel=int(self.bus.sel.value) if self.bus.sel is not None else ~0,
                        exec=self.is_instr_bus,
                    )
                )

            for _ in range(self.delay):
                await clock_edge_event  # type: ignore

            match resp.status:
                case ReplyStatus.OK:
                    self.bus.ack.value = 1
                case ReplyStatus.ERROR:
                    if self.bus.err is None:
                        raise ValueError("Bus doesn't support err")
                    self.bus.err.value = 1
                case ReplyStatus.RETRY:
                    if self.bus.rty is None:
                        raise ValueError("Bus doesn't support rty")
                    self.bus.rty.value = 1

            if isinstance(resp, ReadReply):
                self.bus.dat_r.value = resp.data

            await clock_edge_event  # type: ignore

            self.bus.ack.value = 0
            if self.bus.err is not None:
                self.bus.err.value = 0
            if self.bus.rty is not None:
                self.bus.rty.value = 0


class CocotbSimulation(SimulationBackend):
    def __init__(self, dut):
        self.dut = dut
        self.finish_event = Event()

        try:
            gen_info_path = os.environ["_COREBLOCKS_GEN_INFO"]
        except KeyError:
            raise RuntimeError("No core generation info provided")

        self.gen_info = GenerationInfo.decode(gen_info_path)

        self.log_level = os.environ["__TRANSACTRON_LOG_LEVEL"]
        self.log_filter = os.environ["__TRANSACTRON_LOG_FILTER"]

        cocotb.log.setLevel(self.log_level)
        logging.getLogger().setLevel(self.log_level)

    def get_cocotb_handle(self, path_components: list[str]) -> LogicObject:
        obj = self.dut
        # Skip the first component, as it is already referenced in "self.dut"
        for component in path_components[1:]:
            try:
                # As the component may start with '_' character, we need to use '[...]'
                # function instead of 'getattr' - this is required by cocotb.
                obj = obj[component]
            except KeyError:
                # Try with escaped or unescaped name
                if component[0] != "\\" and component[-1] != " ":
                    obj = obj[rf"\{component} "]
                elif component[0] == "\\":
                    obj = obj[component[1:]]
                else:
                    raise

        return obj

    async def profile_handler(self, clock: LogicObject, profile: Profile):
        transaction_handles = {}
        method_handles = {}
        for transaction_id, location in self.gen_info.transaction_signals_location.items():
            request_val = self.get_cocotb_handle(location.ready)
            runnable_val = self.get_cocotb_handle(location.runnable)
            grant_val = self.get_cocotb_handle(location.run)
            transaction_handles[transaction_id] = (request_val, runnable_val, grant_val)

        for method_id, location in self.gen_info.method_signals_location.items():
            run_val = self.get_cocotb_handle(location.run)
            method_handles[method_id] = run_val

        while True:
            await ReadOnly()
            samples = ProfileSamples()

            for transaction_id, (req, runnable, grant) in transaction_handles.items():
                samples.transactions[transaction_id] = TransactionSamples(
                    bool(req.value), bool(runnable.value), bool(grant.value)
                )

            for method_id, run_val in method_handles.items():
                samples.methods[method_id] = MethodSamples(bool(run_val.value))

            cprof = CycleProfile.make(samples, self.gen_info.profile_data)
            profile.cycles.append(cprof)

            await clock.rising_edge

    async def evlog_handler(self, clock: LogicObject, evlog: EventLog):
        generated = self.gen_info.evlog
        if not generated.schema.sites:
            return

        def resolve(location: SignalHandle) -> SignalReader:
            handle = self.get_cocotb_handle(location)
            return lambda: int(handle.value)

        sampler = GeneratedEvLogSampler(generated, resolve)

        cycle = 0

        while True:
            await ReadOnly()
            sampler.sample(cycle, evlog)
            cycle += 1
            await clock.falling_edge

    async def logging_handler(self, clock: LogicObject):
        log_level = cocotb.log.level

        logs = [
            (
                rec,
                self.get_cocotb_handle(rec.trigger_location),
                [self.get_cocotb_handle(field) for field in rec.fields_location],
                logging.getLogger(f"{rec.logger_name}.0x{0:x}"),
            )
            for rec in self.gen_info.logs
            if rec.level >= log_level and re.search(self.log_filter, rec.logger_name)
        ]

        while True:
            await ReadOnly()
            for rec, trigger_handle, field_handles, logger in logs:
                if not trigger_handle.value:
                    continue

                formatted_msg = rec.format(*(int(field.value) for field in field_handles))

                logger.log(
                    rec.level,
                    "[%s:%d] %s",
                    rec.location[0],
                    rec.location[1],
                    formatted_msg,
                )

                if rec.level >= logging.ERROR:
                    assert False, f"Assertion failed at {rec.location[0], rec.location[1]}: {formatted_msg}"

            await clock.falling_edge

    async def run(
        self,
        mem_model: CoreMemoryModel,
        timeout_cycles: int = 5000,
        get_interrupt_value: Optional[Callable[[], int]] = None,
    ) -> SimulationExecutionResult:
        Clock(self.dut.clk, 1, "ns").start()

        start_time = get_sim_time("ns")

        # Release the reset on a falling edge: released together with a rising
        # edge, the first cycle would be registered without being sampled.
        self.dut.rst.value = 1
        await self.dut.clk.rising_edge
        await self.dut.clk.falling_edge
        self.dut.rst.value = 0

        memory = CoreMemoryEmulation(mem_model)

        instr_wb = WishboneSlave(self.dut, "wb_instr", self.dut.clk, memory, is_instr_bus=True)
        cocotb.start_soon(instr_wb.start())

        data_wb = WishboneSlave(self.dut, "wb_data", self.dut.clk, memory, is_instr_bus=False)
        cocotb.start_soon(data_wb.start())

        if get_interrupt_value is not None:

            async def interrupt_generator_process():
                while True:
                    self.dut.interrupts.value = get_interrupt_value()
                    await self.dut.clk.rising_edge

            cocotb.start_soon(interrupt_generator_process())

        profile = None
        if "__TRANSACTRON_PROFILE" in os.environ:
            profile = Profile()
            profile.transactions_and_methods = self.gen_info.profile_data.transactions_and_methods
            cocotb.start_soon(self.profile_handler(self.dut.clk, profile))

        evlog = None
        if "__TRANSACTRON_EVLOG" in os.environ and self.gen_info.evlog.schema.sites:
            evlog = EventLog(self.gen_info.evlog.schema)
            cocotb.start_soon(self.evlog_handler(self.dut.clk, evlog))

        cocotb.start_soon(self.logging_handler(self.dut.clk))

        success = True
        try:
            await with_timeout(self.finish_event.wait(), timeout_cycles, "ns")
        except SimTimeoutError:
            success = False

        result = SimulationExecutionResult(success)

        result.profile = profile
        result.evlog = evlog
        result.simulated_cycles = int(get_sim_time("ns") - start_time)

        for metric_name, metric_loc in self.gen_info.metrics_location.items():
            result.metric_values[metric_name] = {}
            for reg_name, reg_loc in metric_loc.regs.items():
                value = int(self.get_cocotb_handle(reg_loc).value)
                result.metric_values[metric_name][reg_name] = value
                cocotb.log.info(f"Metric {metric_name}/{reg_name}={value}")

        return result

    def stop(self):
        self.finish_event.set()


def _create_test(function, name, mod, *args, **kwargs):
    async def _my_test(dut):
        await function(dut, *args, **kwargs)

    _my_test.__name__ = name
    _my_test.__qualname__ = name
    _my_test.__module__ = mod.__name__

    return cocotb.test()(_my_test)  # type: ignore


def generate_tests(test_function: Callable[[Any, Any], Coroutine[Any, Any, None]], test_names: list[str]):
    frm = inspect.stack()[1]
    mod = inspect.getmodule(frm[0])

    for test_name in test_names:
        setattr(mod, test_name, _create_test(test_function, test_name, mod, test_name))


def get_cocotb_build_dir(traces: bool) -> Path:
    sim = os.environ.get("SIM", "verilator")
    return COCOTB_BUILD_ROOT / f"{sim}{'-trace' if traces else ''}"


def _extend_env_path_like(value: str, to_add: str) -> str:
    if value:
        return to_add + os.pathsep + value
    else:
        return to_add


VERILATOR_WARNING_FLAGS = [
    "-Wno-CASEINCOMPLETE",
    "-Wno-CASEOVERLAP",
    "-Wno-WIDTHEXPAND",
    "-Wno-WIDTHTRUNC",
    "-Wno-UNSIGNED",
    "-Wno-CMPCONST",
    "-Wno-LITENDIAN",
    "-Wno-UNOPTFLAT",
    "-Wno-LATCH",
]


def _verilator_version() -> tuple[int, ...]:
    output = subprocess.run(["verilator", "--version"], check=True, capture_output=True, text=True).stdout
    return tuple(int(part) for part in output.split()[1].split("."))


def run_cocotb_entrypoint(
    entrypoint_module_name: str,
    traces: bool,
    testcases: list[str] | None = None,
    additional_args: list[str] | None = None,
    additional_env: dict[str, str] | None = None,
) -> bool:
    runner = ensure_cocotb_built(traces)

    arglist = []
    if additional_args is not None:
        arglist += additional_args

    env = os.environ.copy()
    env["PATH"] = _extend_env_path_like(env.get("PATH", ""), str(TEST_ROOT.resolve()))
    env["PYTHONPATH"] = _extend_env_path_like(env.get("PYTHONPATH", ""), str(REPO_ROOT.resolve()))
    env["_COREBLOCKS_GEN_INFO"] = str(CORE_V_JSON.resolve())
    if additional_env is not None:
        env.update(additional_env)

    with tempfile.NamedTemporaryFile("r") as tmp_result_file:
        result = runner.test(
            test_module=entrypoint_module_name,
            hdl_toplevel="top",
            hdl_toplevel_lang="verilog",
            build_dir=get_cocotb_build_dir(traces),
            waves=traces,
            test_args=arglist,
            extra_env=env,
            results_xml=tmp_result_file.name,
            testcase=testcases,
            test_dir=TEST_ROOT,
        )

        tree = eT.parse(result)
        return len(list(tree.iter("failure"))) == 0


def clean_cocotb_build():
    for traces in [False, True]:
        path = get_cocotb_build_dir(traces)
        path.parent.mkdir(parents=True, exist_ok=True)

        with FileLock(path.with_suffix(".lock")):
            path.with_suffix(".stamp").unlink(missing_ok=True)
            shutil.rmtree(path, ignore_errors=True)


def ensure_cocotb_built(traces: bool) -> VerilatorManualPublic:
    ensure_core_verilog_generated()

    path = get_cocotb_build_dir(traces)
    lock = path.with_suffix(".lock")
    stamp = path.with_suffix(".stamp")

    path.mkdir(parents=True, exist_ok=True)

    def do_build(skip_build):
        runner = VerilatorManualPublic(skip_build)

        args = []
        args += VERILATOR_WARNING_FLAGS
        if _verilator_version() >= (5, 40):
            args += ["-Wno-ALWNEVER"]

        runner.build(
            sources=[
                Verilog(CORE_V),
                VerilatorControlFile(CORE_V_VLT),
            ],
            build_dir=path,
            waves=traces,
            build_args=args,
            hdl_toplevel="top",
        )

        return runner

    if stamp.exists():
        return do_build(True)

    with FileLock(lock):
        if not stamp.exists():
            runner = do_build(False)
            stamp.touch()
            return runner

    return do_build(True)


def main():
    parser = argparse.ArgumentParser(description="Prebuild cocotb testbench for coreblocks")
    parser.add_argument("--traces", action="store_true", help="Enable cocotb trace generation")
    args = parser.parse_args()

    ensure_cocotb_built(traces=args.traces)


if __name__ == "__main__":
    main()
