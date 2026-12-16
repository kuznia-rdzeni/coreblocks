from collections.abc import Sequence

from amaranth import *

from transactron.core import *
from transactron.lib import BasicFifo, Connect, Pipe
from transactron.utils import assign, logging, popcount, MethodStruct, OneHotMux
from transactron.utils.assign import AssignArg
from transactron.utils.dependencies import DependencyContext

from coreblocks.interface.layouts import ExceptionInformationRegisterLayouts
from coreblocks.arch import CfiType
from coreblocks.params.genparams import GenParams
from coreblocks.frontend.ftq import FetchTargetQueue
from coreblocks.frontend.decoder.decode_stage import DecodeStage
from coreblocks.frontend.fetch.fetch import FetchUnit
from coreblocks.frontend.stall_controller import StallController
from coreblocks.frontend.bpu.bpu import BranchPredictionUnit
from coreblocks.cache.icache import ICache, ICacheBypass
from coreblocks.cache.refiller import SimpleCommonBusCacheRefiller
from coreblocks.cache.iface import CacheInterface, CacheRefillerInterface
from coreblocks.interface.layouts import *
from coreblocks.interface.keys import (
    BranchRedirectKey,
    CoreStateKey,
    FlushICacheKey,
    RollbackKey,
    UnsafeInstructionResolvedKey,
)
from coreblocks.peripherals.bus_adapter import BusMasterInterface, PureBusMasterInterface

log = logging.HardwareLogger("frontend")


class RollbackTagger(Elaboratable):
    """
    Provides `rollback_tag` field for instructions leaving the `Frontend` and decides on which instructions
    a checkpoint should be created.

    `rollback_tag` is used to identify new instructions fetched after each rollback.
    Instructions from previous rollback are flushed internally in `Frontend` (and this module),
    but this is needed to differentiate from instructions that left `Frontend` earlier.

    Requires `get_instr` and `push_instr` methods
    """

    get_instr: Required[Method]
    push_instr: Required[Method]
    rollback: Provided[Method]

    def __init__(self, gen_params: GenParams) -> None:
        self.gen_params = gen_params
        self.dm = DependencyContext.get()

        self.get_instr = Method(o=gen_params.get(DecodeLayouts).decode_result)
        self.push_instr = Method(i=gen_params.get(DecodeLayouts).tagged_decode_result)

        self.rollback = Method(i=gen_params.get(RATLayouts).rollback_in)
        self.dm.add_dependency(RollbackKey(), self.rollback)

    def elaborate(self, platform):
        m = TModule()

        rollback_tag = Signal(self.gen_params.tag_bits)
        rollback_tag_v = Signal()

        with Transaction().body(m):
            instrs = self.get_instr(m)

            out = Signal(self.gen_params.get(DecodeLayouts).tagged_decode_result)
            m.d.av_comb += assign(out, instrs)
            # TODO: as the checkpointing insn is always the last one, these should be per group
            for i in range(self.gen_params.frontend_superscalarity):
                m.d.av_comb += out.data[i].rollback_tag.eq(rollback_tag)
                m.d.av_comb += out.data[i].rollback_tag_v.eq(rollback_tag_v)

            m.d.sync += rollback_tag_v.eq(0)

            self.push_instr(m, out)

        @def_method(m, self.rollback)
        def _(tag):
            m.d.sync += rollback_tag.eq(tag)
            m.d.sync += rollback_tag_v.eq(1)

        with Transaction().always_body(m):
            # Rollback state is be cancelled only on a core flush
            core_state = self.dm.get_dependency(CoreStateKey())(m)
            with m.If(core_state.flushing):
                m.d.sync += rollback_tag_v.eq(0)

        return m


class CoreFrontend(Elaboratable):
    """Frontend of the core."""

    consume_instr: Provided[Method]
    """Consume a single decoded instruction."""

    redirect: Provided[Method]
    """Redirect the frontend to a new PC."""

    get_exception_information: Required[Method]

    instr_bus: Required[BusMasterInterface]
    """Instruction bus master."""

    def __init__(self, *, gen_params: GenParams):
        self.gen_params = gen_params
        self.instr_bus = PureBusMasterInterface(gen_params.wb_params)
        self.connections = DependencyContext.get()

        layouts = self.gen_params.get(FetchLayouts)

        self.instr_buffer = BasicFifo(layouts.fetch_result, self.gen_params.instr_buffer_size)

        if gen_params.icache_params.enable:
            self.icache_refiller = SimpleCommonBusCacheRefiller(self.gen_params)
            provide[BusMasterInterface](self.icache_refiller.bus_master, self.instr_bus)
            self.icache = ICache(self.gen_params)
            provide[CacheRefillerInterface](self.icache.refiller, self.icache_refiller)
        else:
            self.icache = ICacheBypass(self.gen_params)
            provide[BusMasterInterface](self.icache.bus_master, self.instr_bus)

        self.connections.add_dependency(FlushICacheKey(), self.icache.flush)

        self.stall_ctrl = StallController(self.gen_params)

        self.fetch = FetchUnit(self.gen_params)
        provide[CacheInterface](self.fetch.icache, self.icache)

        # TODO: change back to Pipe after Scheduler made superscalar
        self.output_pipe = Pipe(self.gen_params.get(SchedulerLayouts).scheduler_in)
        self.decode_buff = Connect(self.gen_params.get(DecodeLayouts).decode_result)

        self.bpu = BranchPredictionUnit(self.gen_params)
        self.ftq = FetchTargetQueue(self.gen_params)

        self.rollback_tagger = RollbackTagger(self.gen_params)

        self.consume_instr = Method(o=self.gen_params.get(SchedulerLayouts).scheduler_in)
        self.redirect = Method(i=layouts.backend_redirect)

        self._redirect_branch = Method(i=layouts.branch_redirect)
        self.connections.add_dependency(BranchRedirectKey(), self._redirect_branch)

        self._resume_from_unsafe = Method(i=layouts.backend_redirect)
        self.connections.add_dependency(UnsafeInstructionResolvedKey(), self._resume_from_unsafe)

        self.get_exception_information = Method(o=gen_params.get(ExceptionInformationRegisterLayouts).get)

    def elaborate(self, platform):
        m = TModule()

        flush = Method()
        self.stall_ctrl.frontend_flush.provide(flush)

        if self.gen_params.icache_params.enable:
            m.submodules.icache_refiller = self.icache_refiller
        m.submodules.icache = self.icache

        m.submodules.fetch = self.fetch
        self.fetch.cont.provide(self.instr_buffer.write)
        m.submodules.instr_buffer = self.instr_buffer

        m.submodules.ftq = self.ftq
        m.submodules.bpu = self.bpu

        self.ftq.bpu_request.provide(self.bpu.request)
        self.ftq.bpu_flush.provide(self.bpu.flush)
        self.ftq.bpu_update.provide(self.bpu.update)
        self.ftq.stall_guard.provide(self.stall_ctrl.stall_guard)
        self.bpu.write_fetch_target.provide(self.ftq.bpu_fetch_target)
        self.bpu.correct_fetch_target.provide(self.ftq.bpu_correct_fetch_target)
        self.bpu.write_prediction_details.provide(self.ftq.bpu_prediction_details)

        self.ftq.ifu_request.provide(self.fetch.fetch_request)
        self.fetch.fetch_writeback.provide(self.ftq.ifu_writeback)
        self.fetch.check_stale.provide(self.ftq.check_stale)
        self.fetch.read_prediction.provide(self.ftq.read_prediction)
        self.fetch.ras_peek.provide(self.ftq.ras_peek)
        self.fetch.ras_predict.provide(self.ftq.ras_predict)

        m.submodules.decode = decode = DecodeStage(gen_params=self.gen_params)
        decode.get_raw.provide(self.instr_buffer.read)
        decode.push_decoded.provide(self.decode_buff.write)

        m.submodules.decode_buff = self.decode_buff

        m.submodules.rollback_tagger = rollback_tagger = self.rollback_tagger
        rollback_tagger.get_instr.provide(self.decode_buff.read)
        rollback_tagger.push_instr.provide(self.output_pipe.write)
        self.consume_instr.provide(self.output_pipe.read)

        m.submodules.output_pipe = self.output_pipe

        m.submodules.stall_ctrl = self.stall_ctrl
        self.stall_ctrl.get_exception_information.provide(self.get_exception_information)

        @def_method(m, self.redirect)
        def _(ftq_ptr, pc):
            flush(m)
            self.ftq.backend_redirect(m, ftq_ptr=ftq_ptr, pc=pc, cfi_type=CfiType.INVALID, taken=0)

        @def_method(m, self._redirect_branch)
        def _(arg):
            flush(m)
            self.ftq.backend_redirect(m, arg)

        def resume_combiner(m: Module, args: Sequence[MethodStruct], runs: Value) -> AssignArg:
            # Make sure that there is at most one caller - there can be only one unsafe instruction
            log.assertion(m, popcount(runs) <= 1)
            return OneHotMux.create(m, [(runs[i], args[i]) for i in range(len(args))])

        @def_method(m, self._resume_from_unsafe, nonexclusive=True, combiner=resume_combiner)
        def _(ftq_ptr, pc):
            log.info(m, True, "Unsafe instruction resolved to pc=0x{:x}", pc)

            self.redirect(m, ftq_ptr=ftq_ptr, pc=pc)

        @def_method(m, flush, nonexclusive=True)
        def _():
            self.fetch.flush(m)
            self.instr_buffer.clear(m)
            self.output_pipe.clear(m)

        return m
