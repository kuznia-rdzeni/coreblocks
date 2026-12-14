from amaranth import *
from amaranth.lib.data import Layout
import amaranth.lib.memory as memory
from transactron import *
from transactron.evlog import EventSource
from transactron.utils import extend_layout, make_layout, one_hot_mux, DependencyContext
from transactron.utils import logging
from transactron.lib.metrics import *
from transactron.lib.storage import MemoryBank
from transactron.lib import PureRequestResponseInterface, RequestResponseInterface

from coreblocks.params import GenParams
from coreblocks.arch import *
from coreblocks.interface.layouts import (
    CommonLayoutFields,
    FetchLayouts,
    JumpBranchLayouts,
    BranchPredictionLayouts,
    FTQPtr,
    FetchTargetQueueLayouts,
)
from coreblocks.interface.keys import PredictedJumpTargetKey, BranchResolveKey, FTQCommitKey, CSRInstancesKey
from coreblocks.frontend.fetch_addr_unit import FetchAddressUnit
from coreblocks.frontend.bpu.ras import RAS
from coreblocks.telemetry import FetchRequest, FTQAlloc, FTQCommit, FTQRollback


log = logging.HardwareLogger("frontend.ftq")
evlog = EventSource("frontend.ftq")


class FTQReadQueue(Elaboratable):
    """
    A memory indexed by FTQ pointer, with random-access writes and an internal read pointer
    that pops entries in FTQ order.
    """

    def __init__(self, gen_params: GenParams, layout: Layout, rollback_ports: int = 0):
        self.gen_params = gen_params
        self.layout = layout

        fields = self.gen_params.get(CommonLayoutFields)

        self.write_layout = make_layout(fields.ftq_ptr, ("data", self.layout))

        self.read_ptr = FTQPtr(gen_params=self.gen_params)

        self.read = Method(o=make_layout(("data", self.layout)))
        self.write = Method(i=self.write_layout)
        self.rollback = Methods(rollback_ports, i=make_layout(fields.ftq_ptr))

    def elaborate(self, platform):
        m = TModule()

        m.submodules.mem = mem = memory.Memory(shape=self.layout.as_shape(), depth=self.gen_params.ftq_size, init=[])
        wrport = mem.write_port()
        rdport = mem.read_port(transparent_for=[wrport])

        read_ptr_next = FTQPtr(gen_params=self.gen_params)
        m.d.comb += read_ptr_next.eq(self.read_ptr)
        m.d.sync += self.read_ptr.eq(read_ptr_next)
        m.d.comb += rdport.addr.eq(read_ptr_next.ptr)

        @def_method(m, self.read)
        def _():
            m.d.comb += read_ptr_next.eq(self.read_ptr + 1)
            return {"data": self.layout(rdport.data)}

        @def_method(m, self.write)
        def _(ftq_ptr, data):
            m.d.comb += wrport.addr.eq(ftq_ptr.ptr)
            m.d.comb += wrport.data.eq(data)
            m.d.comb += wrport.en.eq(1)

        # Higher-indexed rollback ports override lower-indexed ones
        @def_methods(m, self.rollback, single_caller=True)
        def _(_, ftq_ptr):
            m.d.comb += read_ptr_next.eq(ftq_ptr)

        return m


class FetchTargetQueue(Elaboratable):
    """
    Tracks speculative fetch targets in a circular buffer indexed by FTQ pointer.
    Each entry represents one fetch block: the FTQ allocates an entry per fetch, sends the PC to
    both the IFU and BPU, and advances the fetch pointer. Entries are freed once the training
    stream has consumed them; the buffer stalls allocation when full.
    """

    stall_guard: Required[Method]
    """Blocks only while the pipeline is stalled (e.g. during a flush)."""
    ifu_request: Required[Method]
    """Issue a fetch request to the instruction fetch unit for the given PC and FTQ pointer."""
    bpu_request: Required[Method]
    """Request a branch prediction for the given PC and FTQ pointer."""
    bpu_update: Required[Method]
    """Train the branch predictor with a resolved branch."""
    bpu_recover: Required[Method]
    """Flush pending branch prediction requests and get the context for the redirect PC (called on any redirect)."""

    ifu_writeback: Provided[Method]
    """
    Handle an IFU-detected misprediction/unsafe instruction: flush the BPU and either
    redirect fetch to a new PC or invalidate the fetch PC, which stalls fetching until the
    backend resumes it.
    """
    check_stale: Provided[Methods]
    """
    Tell whether a fetch request (identified by its FTQ pointer and generation) is stale, i.e.
    was invalidated by a redirect after it was issued.
    """
    bpu_fetch_target: Provided[Method]
    """Pass an FTQ entry's next fetch target to the FAU."""
    bpu_correct_fetch_target: Provided[Method]
    """
    Replace an FTQ entry's next fetch target with a later BPU stage's prediction, squashing
    the younger entries allocated from the replaced one.
    """
    bpu_prediction_details: Provided[Method]
    """Store an FTQ entry's prediction, predictor metadata, and lookup PC."""
    read_prediction: Provided[Method]
    """Return the branch prediction stored for a given FTQ entry (read by the fetch unit)."""

    ras_peek: Provided[Method]
    """Read the address on top of the return address stack."""
    ras_predict: Provided[Method]
    """Apply a fetch block's speculative effect on the return address stack and checkpoint it."""

    jump_target: Provided[RequestResponseInterface]
    """Request and return the predicted jump target for a given FTQ entry (stub)."""
    commit: Provided[Method]
    """Retire an FTQ entry, advancing the commit pointer and freeing the slot."""
    resolve: Provided[Method]
    """Record branch resolution information for a committed FTQ entry (stub)."""
    backend_redirect: Provided[Method]
    """Rewind to the entry after the redirecting block and resume at the supplied PC."""

    def __init__(
        self,
        gen_params: GenParams,
    ) -> None:
        self.gen_params = gen_params

        self.dep_manager = DependencyContext.get()

        self.stall_guard = Method()

        fetch_layouts = self.gen_params.get(FetchLayouts)
        self.ifu_request = Method(i=fetch_layouts.fetch_request)
        self.ifu_writeback = Method(i=fetch_layouts.fetch_writeback)

        bpu_layouts = self.gen_params.get(BranchPredictionLayouts)
        self.bpu_request = Method(i=bpu_layouts.request, o=bpu_layouts.checkpoint_layout)
        self.bpu_fetch_target = Method(i=bpu_layouts.fetch_target)
        self.bpu_correct_fetch_target = Method(i=bpu_layouts.fetch_target)
        self.bpu_prediction_details = Method(i=bpu_layouts.prediction_details)
        self.check_stale = Methods(2, i=fetch_layouts.check_stale_req, o=fetch_layouts.check_stale_resp)
        self.bpu_update = Method(i=bpu_layouts.update)
        self.bpu_recover = Method(i=bpu_layouts.recover, o=bpu_layouts.recovery_result)
        self.read_prediction = Method(i=fetch_layouts.read_prediction_req, o=fetch_layouts.bpu_prediction)

        self.ras_peek = Method(o=fetch_layouts.ras_top)
        self.ras_predict = Method(i=fetch_layouts.ras_predict)

        jb_layouts = self.gen_params.get(JumpBranchLayouts)
        self.jump_target = PureRequestResponseInterface(
            jb_layouts.predicted_jump_target_req, jb_layouts.predicted_jump_target_resp
        )
        self.dep_manager.add_dependency(PredictedJumpTargetKey(), self.jump_target)

        ftq_layouts = self.gen_params.get(FetchTargetQueueLayouts)
        self.commit = Method(i=ftq_layouts.commit)
        self.resolve = Method(i=ftq_layouts.branch_resolve)
        self.backend_redirect = Method(i=fetch_layouts.branch_redirect)

        self.dep_manager.add_dependency(BranchResolveKey(), self.resolve)
        self.dep_manager.add_dependency(FTQCommitKey(), self.commit)

        self.perf_mispredictions = TaggedCounter(
            "frontend.ftq.mispredictions", "Number of committed branch mispredictions", tags=CfiType
        )

    def elaborate(self, platform):
        m = TModule()

        m.submodules += [self.perf_mispredictions]

        fields = self.gen_params.get(CommonLayoutFields)
        fetch_layouts = self.gen_params.get(FetchLayouts)
        bpu_layouts = self.gen_params.get(BranchPredictionLayouts)

        m_csr = self.dep_manager.get_dependency(CSRInstancesKey()).m_mode

        m.submodules.fetch_address_unit = fetch_address_unit = FetchAddressUnit(self.gen_params)

        m.submodules.pc_mem = pc_mem = FTQReadQueue(
            gen_params=self.gen_params, layout=make_layout(fields.pc), rollback_ports=2
        )
        m.submodules.jb_unit_prediction_mem = jb_unit_prediction_mem = MemoryBank(
            shape=self.jump_target.response.data_out.shape(), depth=self.gen_params.ftq_size
        )
        m.submodules.prediction_mem = prediction_mem = FTQReadQueue(
            gen_params=self.gen_params, layout=fetch_layouts.bpu_prediction, rollback_ports=2
        )

        # Store BPU training targets in memory and per-entry status in registers.
        train_layout = make_layout(fields.cfi_target, fields.cfi_type, ("taken", 1))
        m.submodules.train_mem = train_mem = FTQReadQueue(gen_params=self.gen_params, layout=train_layout)
        # Keep metadata with its lookup PC so training selects the same predictor entries.
        # A CFI spanning a fetch block boundary belongs to the next FTQ entry, but its
        # address lies in the previous block and would select a different predictor set.
        m.submodules.bpd_meta_mem = bpd_meta_mem = FTQReadQueue(
            gen_params=self.gen_params, layout=make_layout(fields.pc, bpu_layouts.meta)
        )
        train_status_layout = make_layout(
            ("valid", 1), fields.cfi_idx, ("mispredict", 1), ("branch_mask", self.gen_params.fetch_width)
        )
        train_status = Array(
            Signal(train_status_layout, name=f"train_status_{i}") for i in range(self.gen_params.ftq_size)
        )
        checkpoint_mem = None
        if bpu_layouts.checkpoint_layout.size:
            m.submodules.checkpoint_mem = checkpoint_mem = memory.Memory(
                shape=bpu_layouts.checkpoint_layout,
                depth=self.gen_params.ftq_size,
                init=[],
            )

        m.submodules.ras = ras = RAS(self.gen_params, self.gen_params.bpu_config.ras)
        m.submodules.ras_checkpoint = ras_checkpoint = MemoryBank(
            shape=ras.state_layout, depth=self.gen_params.ftq_size
        )

        # Three pointers in the queue.
        alloc_ptr = FTQPtr(gen_params=self.gen_params)
        fetch_ptr = pc_mem.read_ptr
        commit_ptr = FTQPtr(gen_params=self.gen_params)

        entry_gen = Array(
            Signal(make_layout(fields.fetch_gen).size, name=f"entry_gen_{i}") for i in range(self.gen_params.ftq_size)
        )

        @def_method(m, self.bpu_correct_fetch_target)
        def _(pc, ftq_ptr, context):
            fetch_address_unit.bpu_redirect(m, pc=pc, context=context)

            corrected_ptr = FTQPtr(ftq_ptr, gen_params=self.gen_params)
            younger_ptr = FTQPtr(gen_params=self.gen_params)
            m.d.av_comb += younger_ptr.eq(corrected_ptr + 1)

            m.d.sync += alloc_ptr.eq(younger_ptr)
            # Discard only the entries after the corrected one. Rewind a read pointer that is
            # already past them; one that hasn't reached them yet stays where it is.
            with m.If(younger_ptr <= fetch_ptr):
                pc_mem.rollback[0](m, ftq_ptr=younger_ptr)
            with m.If(younger_ptr <= prediction_mem.read_ptr):
                prediction_mem.rollback[0](m, ftq_ptr=younger_ptr)
            evlog.emit(m, FTQRollback.hw(ftq_ptr=younger_ptr, cause="bpu_correction"))

        # FTQ_Alloc takes the next speculative PC, allocates an FTQ entry, and sends
        # a request back to BPU
        alloc_fetch_bypass = Signal(make_layout(fields.pc))
        # An entry can be reused once training has passed it. Allocation also waits out the
        # cycle of a BPU correction, which sets alloc_ptr itself. Not a conflict, as that would
        # block allocation whenever the correcting BPU stage runs.
        with Transaction(name="FTQ_Alloc").body(
            m, ready=~FTQPtr.queue_full(alloc_ptr, train_mem.read_ptr) & ~self.bpu_correct_fetch_target.run
        ) as ftq_alloc_transaction:
            self.stall_guard(m)

            ret = fetch_address_unit.read(m)

            checkpoint = self.bpu_request(m, pc=ret.pc, ftq_ptr=alloc_ptr, context=ret.context)
            pc_mem.write(m, ftq_ptr=alloc_ptr, data=ret.pc)
            if checkpoint_mem is not None:
                write = checkpoint_mem.write_port()
                m.d.av_comb += [write.addr.eq(alloc_ptr.ptr), write.data.eq(checkpoint)]
                m.d.comb += write.en.eq(1)
            m.d.sync += [
                train_status[alloc_ptr.ptr].valid.eq(0),
                train_status[alloc_ptr.ptr].branch_mask.eq(0),
            ]

            evlog.emit(m, FTQAlloc.hw(ftq_ptr=alloc_ptr, pc=ret.pc))

            m.d.av_comb += alloc_fetch_bypass.eq(ret.pc)
            m.d.sync += alloc_ptr.eq(alloc_ptr + 1)

        # FTQ_Alloc's readiness depends on the correction running
        self.bpu_correct_fetch_target.schedule_before(ftq_alloc_transaction)

        # FTQ_Send_Fetch_Requests follows fetch_ptr and sends requests to IFU. It has its data
        # bypassed from FTQ_Alloc.
        early_fetch = Signal()
        m.d.comb += early_fetch.eq((fetch_ptr == alloc_ptr) & ftq_alloc_transaction.run)
        with Transaction(name="FTQ_Send_Fetch_Requests").body(
            m, ready=early_fetch | (fetch_ptr < alloc_ptr)
        ) as send_fetch_req_transaction:
            self.stall_guard(m)

            fetch_pc = Signal(self.gen_params.isa.xlen)
            m.d.av_comb += fetch_pc.eq(Mux(early_fetch, alloc_fetch_bypass, pc_mem.read(m).data))

            new_gen = entry_gen[fetch_ptr.ptr] + 1
            m.d.sync += entry_gen[fetch_ptr.ptr].eq(new_gen)

            self.ifu_request(m, ftq_ptr=fetch_ptr, pc=fetch_pc, fetch_gen=new_gen)

            evlog.emit(m, FetchRequest.hw(ftq_ptr=fetch_ptr, pc=fetch_pc))

        ftq_alloc_transaction.schedule_before(send_fetch_req_transaction)

        @def_method(m, self.bpu_fetch_target)
        def _(pc, ftq_ptr, context):
            fetch_address_unit.write(m, pc=pc, context=context)

        @def_method(m, self.bpu_prediction_details)
        def _(ftq_ptr, pc, prediction, meta):
            prediction_mem.write(m, ftq_ptr=ftq_ptr, data=prediction)
            bpd_meta_mem.write(m, ftq_ptr=ftq_ptr, data={"pc": pc, "meta": meta})

        @def_method(m, self.ras_peek, nonexclusive=True)
        def _():
            return ras.peek(m)

        @def_method(m, self.ras_predict)
        def _(ftq_ptr, ras_action, addr):
            log.assertion(
                m, ~ras_checkpoint.read[0].response.ready, "RAS prediction before checkpoint recovery completed"
            )
            new_state = ras.update(m, push=RasAction.has_push(ras_action), pop=RasAction.has_pop(ras_action), addr=addr)
            ras_checkpoint.write(m, addr=FTQPtr(ftq_ptr, gen_params=self.gen_params).ptr, data=new_state)

        @def_method(m, self.read_prediction)
        def _(ftq_ptr):
            log.assertion(
                m,
                FTQPtr(ftq_ptr, gen_params=self.gen_params) == prediction_mem.read_ptr,
                "predictions read out of FTQ order: requested {}, expected {}",
                FTQPtr(ftq_ptr, gen_params=self.gen_params),
                prediction_mem.read_ptr,
            )
            return prediction_mem.read(m).data

        # A request is stale iff any of:
        #  - its entry was re-issued since (generation mismatch),
        #  - its entry sits at or past the fetch pointer: a redirect rewound fetch over it and
        #    it was not re-issued yet,
        #  - the FTQ is stalled (pointers not rewound until the backend resumes).
        @def_methods(m, self.check_stale)
        def _(_, ftq_ptr, fetch_gen):
            p = FTQPtr(ftq_ptr, gen_params=self.gen_params)
            return {"stale": (entry_gen[p.ptr] != fetch_gen) | (p >= fetch_ptr) | (~self.stall_guard.ready)}

        redirect_layout = extend_layout(fetch_layouts.branch_redirect, ("stall", 1), ("backend", 1))
        redirect_and_rollback = Method(i=redirect_layout)

        # The IFU and the backend can redirect in the same cycle. The backend's redirect is older, so it wins.
        def prefer_backend(m, args, runs):
            backend_calls = [(run & arg.backend, arg) for run, arg in zip(runs, args)]
            all_calls = list(zip(runs, args))
            return one_hot_mux(backend_calls + all_calls, priority=True)

        @def_method(m, redirect_and_rollback, nonexclusive=True, combiner=prefer_backend)
        def _(arg):
            checkpoint = {}
            if checkpoint_mem is not None:
                # The read is asynchronous on purpose: a redirect needs the checkpoint in the same cycle.
                read = checkpoint_mem.read_port(domain="comb")
                m.d.av_comb += read.addr.eq(arg.ftq_ptr.ptr)
                checkpoint = read.data

            recovered = self.bpu_recover(
                m, checkpoint=checkpoint, cfi_type=arg.cfi_type, cfi_target=arg.pc, taken=arg.taken, stall=arg.stall
            )
            fetch_address_unit.redirect(m, pc=arg.pc, context=recovered.context, pc_valid=~arg.stall)

            next_ptr = FTQPtr(gen_params=self.gen_params)
            m.d.av_comb += next_ptr.eq(FTQPtr(arg.ftq_ptr, gen_params=self.gen_params) + 1)
            m.d.sync += alloc_ptr.eq(next_ptr)
            pc_mem.rollback[1](m, ftq_ptr=next_ptr)
            prediction_mem.rollback[1](m, ftq_ptr=next_ptr)
            log.assertion(m, ~FTQPtr.queue_empty(next_ptr, commit_ptr), "FTQ recovery emptied the queue")

            with m.If(arg.backend):
                evlog.emit(m, FTQRollback.hw(ftq_ptr=next_ptr, cause="backend_redirect"))
            with m.Else():
                evlog.emit(m, FTQRollback.hw(ftq_ptr=next_ptr, cause="ifu_writeback"))

        @def_method(m, self.ifu_writeback)
        def _(ftq_ptr, redirect, stall, cfi_idx, cfi_type, cfi_target):
            # The record is valid only if fetch followed a taken CFI in this block. On a stall
            # (JALR with unknown target or fault/unsafe) no CFI was followed - the jump-branch
            # unit will detect the mispredict and the backend will redirect. A fall-through
            # resteer has cfi_type INVALID, so it never marks the record valid.
            jb_unit_prediction_mem.write(
                m,
                addr=ftq_ptr.ptr,
                data={
                    "valid": (cfi_type != CfiType.INVALID) & ~stall,
                    "cfi_idx": cfi_idx,
                    "cfi_target": cfi_target,
                },
            )

            with m.If(redirect | stall):
                redirect_and_rollback(
                    m,
                    ftq_ptr=ftq_ptr,
                    pc=cfi_target,
                    cfi_type=cfi_type,
                    taken=1,
                    stall=stall,
                    backend=0,
                )

        # Commits arrive in order, so training simply walks the queue behind the commit
        # pointer. An entry is trained once commit moves past it, i.e. once all of its
        # instructions have retired, so partially retired blocks never train
        with Transaction(name="FTQ_Train").body(m, ready=train_mem.read_ptr < commit_ptr):
            record = train_mem.read(m).data
            prediction = bpd_meta_mem.read(m).data
            status = train_status[train_mem.read_ptr.ptr]
            with m.If(status.valid):
                executed_mask = Signal(self.gen_params.fetch_width)
                m.d.av_comb += executed_mask.eq(status.branch_mask & ((2 << status.cfi_idx) - 1))
                # At most one CFI per block mispredicts and `resolve` keeps the oldest one,
                # so each committed misprediction is counted once.
                with m.If(status.mispredict):
                    self.perf_mispredictions.incr(m, record.cfi_type)
                    m_csr.hpm_event_report(m, events=1 << HPMEvent.BRANCH_MISPREDICTION)

                self.bpu_update(
                    m,
                    pc=prediction.pc,
                    branch_mask=executed_mask,
                    cfi_target=record.cfi_target,
                    cfi_idx=status.cfi_idx,
                    cfi_type=record.cfi_type,
                    taken=record.taken,
                    mispredict=status.mispredict,
                    meta=prediction.meta,
                )

        @def_method(m, self.commit)
        def _(ftq_ptr):
            ftq_ptr_casted = FTQPtr(ftq_ptr, gen_params=self.gen_params)
            # With superscalar retirement, multiple FTQ entries can be committed per cycle,
            # so only check that commit advances monotonically
            log.assertion(
                m,
                commit_ptr <= ftq_ptr_casted,
                "FTQ entry was retired out-of-order",
            )

            evlog.emit(m, FTQCommit.hw(ftq_ptr=ftq_ptr))

            m.d.sync += commit_ptr.eq(ftq_ptr)

        @def_method(m, self.backend_redirect)
        def _(ftq_ptr, pc, cfi_type, taken):
            log.debug(m, True, "Backend redirected to pc=0x{:x}", pc)

            redirect_and_rollback(m, ftq_ptr=ftq_ptr, pc=pc, cfi_type=cfi_type, taken=taken, stall=0, backend=1)

            ras_checkpoint.read[0].request(m, addr=FTQPtr(ftq_ptr, gen_params=self.gen_params).ptr)

        with Transaction(name="FTQ_RAS_Recover").body(m):
            redirect_checkpoint = ras_checkpoint.read[0].response(m).data
            ras.recover(m, sp=redirect_checkpoint.sp, count=redirect_checkpoint.count, top=redirect_checkpoint.top)

        @def_method(m, self.jump_target.request)
        def _(ftq_ptr):
            jb_unit_prediction_mem.read[0].request(m, addr=ftq_ptr.ptr)

        @def_method(m, self.jump_target.response)
        def _():
            return jb_unit_prediction_mem.read[0].response(m).data

        @def_method(m, self.resolve)
        def _(ftq_ptr, misprediction, taken, cfi_idx, cfi_type, cfi_target):
            status = train_status[FTQPtr(ftq_ptr, gen_params=self.gen_params).ptr]
            with m.If(cfi_type == CfiType.BRANCH):
                m.d.sync += status.branch_mask.eq(status.branch_mask | (1 << cfi_idx))
            # CFIs of one block may resolve out of order, and after a misprediction even
            # wrong-path CFIs of the same block can still resolve. Keep the oldest
            # mispredicting CFI if there is one; otherwise keep the furthest CFI, which is the one that ended the block
            keep_new = Signal()
            m.d.av_comb += keep_new.eq(
                ~status.valid
                | Mux(
                    misprediction,
                    ~status.mispredict | (cfi_idx < status.cfi_idx),
                    ~status.mispredict & (cfi_idx > status.cfi_idx),
                )
            )
            with m.If(keep_new):
                m.d.sync += [
                    status.valid.eq(1),
                    status.cfi_idx.eq(cfi_idx),
                    status.mispredict.eq(misprediction),
                ]
                train_mem.write(
                    m,
                    ftq_ptr=ftq_ptr,
                    data={
                        "cfi_target": cfi_target,
                        "cfi_type": cfi_type,
                        "taken": taken,
                    },
                )

        return m
