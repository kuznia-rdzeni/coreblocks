from amaranth import signed
from amaranth.lib.data import ArrayLayout
from amaranth.lib.enum import IntFlag, Enum, auto
from coreblocks.params import GenParams
from coreblocks.arch import *
from coreblocks.interface.views import CircularBufferPointer
from transactron.utils import LayoutList, LayoutListField, layout_subset
from transactron.utils.transactron_helpers import extend_layout, make_layout

__all__ = [
    "CommonLayoutFields",
    "AddressTranslationLayouts",
    "SchedulerLayouts",
    "ROBLayouts",
    "FetchLayouts",
    "DecodeLayouts",
    "FuncUnitLayouts",
    "RSInterfaceLayouts",
    "RetirementLayouts",
    "RSLayouts",
    "RFLayouts",
    "UnsignedMulUnitLayouts",
    "RATLayouts",
    "LSULayouts",
    "CSRRegisterLayouts",
    "CSRUnitLayouts",
    "ICacheLayouts",
    "JumpBranchLayouts",
    "PrivUnitLayouts",
    "FetchTargetQueueLayouts",
    "BranchPredictionLayouts",
    "ExceptionInformationRegisterLayouts",
    "RVVILayouts",
]


class FTQPtrLayout(CircularBufferPointer.Layout):
    def __init__(self, gen_params: GenParams):
        super().__init__(size_log=gen_params.ftq_size_log)


class FTQPtr(CircularBufferPointer):
    def __init__(self, target=None, *, gen_params: GenParams, **kwargs):
        super().__init__(layout=FTQPtrLayout(gen_params), target=target, **kwargs)


class CommonLayoutFields:
    """Commonly used layout fields."""

    def __init__(self, gen_params: GenParams):
        self.op_type: LayoutListField = ("op_type", OpType)
        """Decoded operation type."""

        self.funct3: LayoutListField = ("funct3", Funct3)
        """RISC V funct3 value."""

        self.funct7: LayoutListField = ("funct7", Funct7)
        """RISC V funct7 value."""

        self.rl_s1: LayoutListField = ("rl_s1", gen_params.isa.reg_cnt_log)
        """Logical register number of first source operand."""

        self.rl_s2: LayoutListField = ("rl_s2", gen_params.isa.reg_cnt_log)
        """Logical register number of second source operand."""

        self.rl_dst: LayoutListField = ("rl_dst", gen_params.isa.reg_cnt_log)
        """Logical register number of destination operand."""

        self.rp_s1: LayoutListField = ("rp_s1", gen_params.phys_regs_bits)
        """Physical register number of first source operand."""

        self.rp_s2: LayoutListField = ("rp_s2", gen_params.phys_regs_bits)
        """Physical register number of second source operand."""

        self.rp_dst: LayoutListField = ("rp_dst", gen_params.phys_regs_bits)
        """Physical register number of destination operand."""

        self.imm: LayoutListField = ("imm", gen_params.isa.xlen)
        """Immediate value."""

        self.csr: LayoutListField = ("csr", gen_params.isa.csr_alen)
        """CSR number."""

        self.pc: LayoutListField = ("pc", gen_params.isa.xlen)
        """Program counter value."""

        self.rob_id: LayoutListField = ("rob_id", gen_params.rob_entries_bits)
        """Reorder buffer entry identifier."""

        self.ftq_ptr: LayoutListField = ("ftq_ptr", FTQPtrLayout(gen_params))
        """A pointer into the Fetch Target Queue"""

        self.ftq_offset: LayoutListField = ("ftq_offset", gen_params.fetch_width_log)
        """Offset of an instruction (counted in number of instructions) within its FTQ entry (fetch block)"""

        self.fetch_gen: LayoutListField = ("fetch_gen", 2)
        """Generation counter of a fetch request, bumped each time its FTQ entry is (re)issued
        to the IFU. 2 bits suffice: we assume (and assert) that IFU admits at most 4 blocks, so
        at most 4 generations of one entry can coexist."""

        self.fb_addr: LayoutListField = ("fb_addr", gen_params.isa.xlen - gen_params.fetch_block_bytes_log)
        """Address of a fetch block"""

        self.fb_instr_idx: LayoutListField = ("fb_instr_idx", gen_params.fetch_width_log)
        """Offset of an instruction (counted in number of instructions) in a fetch block"""

        self.s1_val: LayoutListField = ("s1_val", gen_params.isa.xlen)
        """Value of first source operand."""

        self.s2_val: LayoutListField = ("s2_val", gen_params.isa.xlen)
        """Value of second source operand."""

        self.reg_val: LayoutListField = ("reg_val", gen_params.isa.xlen)
        """Value of some physical register."""

        self.addr: LayoutListField = ("addr", gen_params.isa.xlen)
        """Memory address."""

        self.vaddr: LayoutListField = ("vaddr", gen_params.isa.xlen)
        """Memory address - used when both virtual and physical addresses are present."""

        self.paddr: LayoutListField = ("paddr", gen_params.phys_addr_bits)
        """Physical memory address."""

        self.data: LayoutListField = ("data", gen_params.isa.xlen)
        """Piece of data."""

        self.instr: LayoutListField = ("instr", gen_params.isa.ilen)
        """RISC V instruction."""

        self.exec_fn_layout = make_layout(self.op_type, self.funct3, self.funct7)
        """Decoded instruction, in layout form."""

        self.exec_fn: LayoutListField = ("exec_fn", self.exec_fn_layout)
        """Decoded instruction."""

        self.regs_l: LayoutListField = ("regs_l", [self.rl_s1, self.rl_s2, self.rl_dst])
        """Logical register numbers - as described in the RISC V manual. They index the RATs."""

        self.regs_p: LayoutListField = ("regs_p", [self.rp_s1, self.rp_s2, self.rp_dst])
        """Physical register numbers. They index the register file."""

        self.reg_id: LayoutListField = ("reg_id", gen_params.phys_regs_bits)
        """Physical register ID."""

        self.exception: LayoutListField = ("exception", 1)
        """Exception is raised for this instruction."""

        self.cause: LayoutListField = ("cause", ExceptionCause)
        """Exception cause."""

        self.error: LayoutListField = ("error", 1)
        """Request ended with an error."""

        self.rvc: LayoutListField = ("rvc", 1)
        """Instruction is a compressed (two-byte) one."""

        self.cfi_idx: LayoutListField = ("cfi_idx", gen_params.fetch_width_log)
        """An index of a CFI instruction in a fetch block."""

        self.cfi_target: LayoutListField = ("cfi_target", gen_params.isa.xlen)
        """Target of a CFI instruction."""

        self.cfi_type: LayoutListField = ("cfi_type", CfiType)
        """Type of a CFI instruction"""

        self.ras_action: LayoutListField = ("ras_action", RasAction)
        """Effect a CFI instruction has on the return address stack."""

        self.branch_mask: LayoutListField = ("branch_mask", gen_params.fetch_width)
        """A mask denoting which instruction in a fetch blocks is a branch."""

        self.tag: LayoutListField = ("tag", gen_params.tag_bits)
        """Instruction tag. Identifies speculation path of the instruction."""

        self.rollback_tag: LayoutListField = ("rollback_tag", gen_params.tag_bits)
        """Target tag of last rollback that happened before instruction.
        For tracking rollbacks in scheduler/CRAT only."""

        self.rollback_tag_v: LayoutListField = ("rollback_tag_v", 1)
        """Valid bit for `rollback_tag`.
        It is set only for first instruction that exits fetch after rollback to `rollback_tag`."""

        self.tag_increment: LayoutListField = ("tag_increment", 1)
        """Compressed tag representation used in ROB.
        Instruction with this bit set has tag of previous instruction incremented by one."""

        self.commit_checkpoint: LayoutListField = ("commit_checkpoint", 1)
        """New checkpoint should be made for this instruction"""


class AddressTranslationLayouts:
    """Layouts used by virtual-to-physical address translation methods."""

    class TLBResult(Enum, shape=2):
        HIT = 0
        PAGE_FAULT = auto()
        ACCESS_FAULT = auto()

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.ppn = ("ppn", gen_params.phys_addr_bits - PAGE_SIZE_LOG)
        self.vpn = ("vpn", gen_params.vmem_params.max_tlb_vpn_bits)
        self.asid = ("asid", gen_params.vmem_params.asidlen)
        self.permissions = make_layout(
            ("r", 1),
            ("w", 1),
            ("x", 1),
            ("u", 1),
            ("d", 1),
            ("g", 1),
        )
        self.size_class = ("size_class", gen_params.vmem_params.tlb_size_class_bits)

        self.request = make_layout(
            fields.addr,
            ("is_store", 1),
        )
        self.response = make_layout(
            fields.vaddr,
            fields.paddr,
            ("page_fault", 1),
            ("access_fault", 1),
        )

        self.tlb_request = make_layout(
            self.vpn,
            ("is_store", 1),
        )
        self.tlb_response = make_layout(
            ("result", self.TLBResult),
            self.ppn,
            self.asid,
            ("permissions", self.permissions),
            self.size_class,
        )

        self.sfence_vma = make_layout(
            fields.vaddr,
            self.asid,
            ("all_vaddrs", 1),
            ("all_asids", 1),
        )


class SchedulerLayouts:
    """Layouts used in the scheduler."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.rs_selected: LayoutListField = ("rs_selected", gen_params.rs_number_bits)
        """Reservation Station number for the instruction."""

        self.rs_entry_id: LayoutListField = ("rs_entry_id", gen_params.max_rs_entries_bits)
        """Reservation station entry ID for the instruction."""

        self.regs_p_alloc_out: LayoutListField = ("regs_p", [fields.rp_dst])
        """Physical register number for the destination operand, after allocation."""

        self.regs_l_rob_in: LayoutListField = (
            "regs_l",
            [
                fields.rl_dst,
                ("rl_dst_v", 1),
            ],
        )
        """Logical register number for the destination operand, before ROB allocation."""

        self.reg_alloc_in_data = make_layout(
            fields.exec_fn,
            fields.regs_l,
            fields.imm,
            fields.csr,
            fields.pc,
            fields.rollback_tag,
            fields.rollback_tag_v,
            fields.commit_checkpoint,
            fields.ftq_ptr,
            fields.ftq_offset,
        )

        self.reg_alloc_in = self.scheduler_in = make_layout(
            ("count", range(gen_params.frontend_superscalarity + 1)),
            ("data", ArrayLayout(self.reg_alloc_in_data, gen_params.frontend_superscalarity)),
        )

        self.instr_tag_in_data = make_layout(
            fields.exec_fn,
            fields.regs_l,
            self.regs_p_alloc_out,
            fields.imm,
            fields.csr,
            fields.pc,
            fields.rollback_tag,
            fields.rollback_tag_v,
            fields.commit_checkpoint,
            fields.ftq_ptr,
            fields.ftq_offset,
        )

        self.reg_alloc_out = self.instr_tag_in = make_layout(
            ("count", range(gen_params.frontend_superscalarity + 1)),
            ("data", ArrayLayout(self.instr_tag_in_data, gen_params.frontend_superscalarity)),
        )

        self.renaming_in_data = make_layout(
            fields.exec_fn,
            fields.regs_l,
            self.regs_p_alloc_out,
            fields.imm,
            fields.csr,
            fields.pc,
            fields.tag,
            fields.tag_increment,
            fields.commit_checkpoint,
            fields.ftq_ptr,
            fields.ftq_offset,
        )

        self.renaming_in = self.instr_tag_out = make_layout(
            ("count", range(gen_params.frontend_superscalarity + 1)),
            ("data", ArrayLayout(self.renaming_in_data, gen_params.frontend_superscalarity)),
        )

        self.rob_allocate_in_data = make_layout(
            fields.exec_fn,
            self.regs_l_rob_in,
            fields.regs_p,
            fields.imm,
            fields.csr,
            fields.pc,
            fields.tag,
            fields.tag_increment,
            fields.ftq_ptr,
            fields.ftq_offset,
        )

        self.renaming_out = self.rob_allocate_in = make_layout(
            ("count", range(gen_params.frontend_superscalarity + 1)),
            ("data", ArrayLayout(self.rob_allocate_in_data, gen_params.frontend_superscalarity)),
        )

        self.rs_select_in_data = make_layout(
            fields.exec_fn,
            fields.regs_p,
            fields.rob_id,
            fields.imm,
            fields.csr,
            fields.pc,
            fields.tag,
            fields.ftq_ptr,
        )

        self.rob_allocate_out = self.rs_select_in = make_layout(
            ("count", range(gen_params.frontend_superscalarity + 1)),
            ("data", ArrayLayout(self.rs_select_in_data, gen_params.frontend_superscalarity)),
        )

        self.rs_insert_in_data = make_layout(
            fields.exec_fn,
            fields.regs_p,
            fields.rob_id,
            self.rs_selected,
            self.rs_entry_id,
            fields.imm,
            fields.csr,
            fields.pc,
            fields.tag,
            fields.ftq_ptr,
        )

        self.rs_insert_in = self.rs_select_out = make_layout(
            ("count", range(gen_params.frontend_superscalarity + 1)),
            ("data", ArrayLayout(self.rs_insert_in_data, gen_params.frontend_superscalarity)),
        )

        self.free_rf_layout = make_layout(("ident", gen_params.phys_regs_bits))


class RFLayouts:
    """Layouts used in the register file."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.valid: LayoutListField = ("valid", 1)
        """Physical register was assigned a value."""

        self.rf_read_in = make_layout(fields.reg_id)
        self.rf_free = make_layout(fields.reg_id)
        self.rf_read_out = make_layout(fields.reg_val, self.valid)
        self.rf_write = make_layout(fields.reg_id, fields.reg_val)


class RATLayouts:
    """Layouts used in the register alias tables."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.entries_shape = ArrayLayout(gen_params.phys_regs_bits, gen_params.isa.reg_cnt)
        """The RAT array shape."""

        self.entries: LayoutListField = ("entries", self.entries_shape)
        """The RAT entries."""

        self.old_rp_dst: LayoutListField = ("old_rp_dst", gen_params.phys_regs_bits)
        """Physical register previously associated with the given logical register in RRAT."""

        self.active_tags_bitmask: LayoutListField = ("active_tags", ArrayLayout(1, 2**gen_params.tag_bits))
        """Bitmask, when bit is set when corresponding tag is on the current speculation/execution
        path and reset when instruction was already rolled back (is not included in current FRAT)"""

        self.active_rename_layout = make_layout(("valid", 1), fields.rl_dst, fields.rp_dst)

        self.frat_rename_in = make_layout(
            fields.rl_s1,
            fields.rl_s2,
            fields.rl_dst,
            fields.rp_dst,
        )
        self.frat_rename_out = make_layout(fields.rp_s1, fields.rp_s2)

        self.rrat_commit_in = make_layout(fields.rl_dst, fields.rp_dst)
        self.rrat_commit_out = make_layout(self.old_rp_dst)

        self.rrat_peek_out = make_layout(self.entries)

        self.rollback_in = make_layout(fields.tag)
        self.get_active_tags_out = make_layout(self.active_tags_bitmask)

        self.crat_commit_checkpoint_in = make_layout(fields.tag, fields.commit_checkpoint)

        self.crat_rename_in = self.frat_rename_in
        self.crat_rename_out = self.frat_rename_out

        self.crat_tag_in = make_layout(fields.rollback_tag, fields.rollback_tag_v, fields.commit_checkpoint)
        self.crat_tag_out = make_layout(fields.tag, fields.tag_increment, fields.commit_checkpoint)

        self.crat_dealloc_tags_in = make_layout(("count", range(gen_params.retirement_superscalarity + 1)))

        self.crat_flush_restore_in = make_layout(self.entries)


class ROBLayouts:
    """Layouts used in the reorder buffer."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.data_layout = make_layout(
            fields.rl_dst,
            fields.rp_dst,
            fields.tag_increment,
            fields.ftq_ptr,
        )

        self.rob_data: LayoutListField = ("rob_data", self.data_layout)
        """Data stored in a reorder buffer entry."""

        self.done: LayoutListField = ("done", 1)
        """Instruction has executed, but is not committed yet."""

        self.pure: LayoutListField = ("pure", 1)
        """Instruction cannot raise an exception."""

        self.start: LayoutListField = ("start", gen_params.rob_entries_bits)
        """Index of the first (the earliest) entry in the reorder buffer."""

        self.end: LayoutListField = ("end", gen_params.rob_entries_bits)
        """Index of the entry following the last (the latest) entry in the reorder buffer."""

        self.put_count: LayoutListField = ("count", range(gen_params.frontend_superscalarity + 1))
        """Number of ROB entries to put into ROB."""

        self.retire_count: LayoutListField = ("count", range(gen_params.retirement_superscalarity + 1))
        """Number of ROB entries to retire."""

        self.peek_data = make_layout(
            self.rob_data,
            fields.rob_id,
            fields.exception,
            self.done,
            self.pure,
        )

        self.put_data = make_layout(
            self.rob_data,
            self.pure,
        )

        self.id_layout = make_layout(fields.rob_id)

        self.retire_layout = make_layout(self.retire_count)

        self.mark_done_layout = make_layout(
            fields.rob_id,
            fields.exception,
        )

        self.peek_layout = make_layout(
            self.retire_count,
            ("entries", ArrayLayout(self.peek_data, gen_params.retirement_superscalarity)),
        )

        self.put_layout = make_layout(
            self.put_count, ("entries", ArrayLayout(self.put_data, gen_params.frontend_superscalarity))
        )

        self.put_out_layout = make_layout(("entries", ArrayLayout(self.id_layout, gen_params.frontend_superscalarity)))

        self.get_indices = make_layout(self.start, self.end)


class RSLayoutFields:
    """Layout fields used in the reservation station."""

    def __init__(self, gen_params: GenParams, *, rs_entries: int, data_fields: set[str]):
        full_data = gen_params.get(RSFullDataLayout)

        self.data_layout = layout_subset(full_data.data_layout, fields=data_fields)

        self.rs_data: LayoutListField = ("rs_data", self.data_layout)
        """Data about an instruction stored in a reservation station (RS)."""

        self.rs_entry_id: LayoutListField = ("rs_entry_id", range(rs_entries))
        """Index in a reservation station (RS)."""


class RSFullDataLayout:
    """Full data layout for functional blocks. Blocks can use a subset."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.data_layout = make_layout(
            fields.rp_s1,
            fields.rp_s2,
            ("rp_s1_reg", gen_params.phys_regs_bits),
            ("rp_s2_reg", gen_params.phys_regs_bits),
            fields.rp_dst,
            fields.rob_id,
            fields.exec_fn,
            fields.s1_val,
            fields.s2_val,
            fields.imm,
            fields.csr,
            fields.pc,
            fields.tag,
            fields.ftq_ptr,
        )


class RSInterfaceLayouts:
    """Layouts used in functional blocks."""

    def __init__(self, gen_params: GenParams, *, rs_entries: int, data_fields: set[str]):
        fields = gen_params.get(CommonLayoutFields)
        rs_fields = gen_params.get(RSLayoutFields, rs_entries=rs_entries, data_fields=data_fields)

        self.data_layout = rs_fields.data_layout

        self.select_out = make_layout(rs_fields.rs_entry_id)

        self.insert_in = make_layout(rs_fields.rs_data, rs_fields.rs_entry_id)

        self.update_in = make_layout(fields.reg_id, fields.reg_val)


class RetirementLayouts:
    """Layouts used in the retirement module."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.require_done: LayoutListField = ("require_done", 1)
        """Don't run if there exist earlier not done instructions in ROB"""

        self.side_fx_guard_in = make_layout(fields.rob_id, fields.tag, self.require_done)

        self.flushing = ("flushing", 1)
        """ Core is currently flushed """

        self.core_state: LayoutList = [self.flushing]


class RSLayouts:
    """Layouts used in the reservation station."""

    def __init__(self, gen_params: GenParams, *, rs_entries: int):
        data_fields = {
            "rp_s1",
            "rp_s2",
            "rp_dst",
            "rob_id",
            "exec_fn",
            "s1_val",
            "s2_val",
            "imm",
            "pc",
            "tag",
            "ftq_ptr",
        }

        self.rs = gen_params.get(RSInterfaceLayouts, rs_entries=rs_entries, data_fields=data_fields)
        rs_fields = gen_params.get(RSLayoutFields, rs_entries=rs_entries, data_fields=data_fields)

        self.ready_list: LayoutListField = ("ready_list", rs_entries)
        """Bitmask of reservation station entries containing instructions which are ready to run."""

        self.take_in = make_layout(rs_fields.rs_entry_id)

        self.take_out = layout_subset(
            self.rs.data_layout,
            fields={
                "s1_val",
                "s2_val",
                "rp_dst",
                "rob_id",
                "exec_fn",
                "imm",
                "pc",
                "tag",
                "ftq_ptr",
            },
        )

        self.get_ready_list_out = make_layout(self.ready_list)


class ICacheLayouts:
    """Layouts used in the instruction cache."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.last: LayoutListField = ("last", 1)
        """This is the last cache refill result."""

        self.fetch_block: LayoutListField = ("fetch_block", gen_params.fetch_block_bytes * 8)
        """The block of data the fetch unit operates on."""

        self.request = make_layout(fields.paddr)

        self.response = make_layout(
            self.fetch_block,
            fields.error,
        )

        self.start_refill = make_layout(
            fields.paddr,
        )

        self.accept_refill = make_layout(
            fields.paddr,
            self.fetch_block,
            fields.error,
            self.last,
        )


class BranchPredictionLayouts:
    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)
        fetch_layouts = gen_params.get(FetchLayouts)

        history = gen_params.bpu_config.make_history()
        self.context_layout = history.state_layout if history else make_layout()
        self.context: LayoutListField = ("context", self.context_layout)
        """Opaque live prediction state accompanying the fetch PC."""

        self.checkpoint_layout = history.checkpoint_layout if history else make_layout()
        self.checkpoint: LayoutListField = ("checkpoint", self.checkpoint_layout)
        """Pre-block state saved in the FTQ for redirect recovery."""

        self.meta: LayoutListField = ("meta", gen_params.bpd_meta_width)
        """Per-block predictor metadata returned to the BPU for training."""

        self.fetch_address = make_layout(fields.pc, self.context)
        """Next fetch address, as held by the fetch address unit."""

        self.fetch_address_redirect = extend_layout(self.fetch_address, ("pc_valid", 1))
        """pc_valid low - invalidate the fetch address and wait for a later redirect."""

        self.request = make_layout(fields.pc, fields.ftq_ptr, self.context)

        self.fetch_target = make_layout(fields.pc, fields.ftq_ptr, self.context)
        """Next fetch PC, tagged with the FTQ entry it was predicted for."""

        self.prediction_details = make_layout(
            fields.ftq_ptr,
            fields.pc,
            ("prediction", fetch_layouts.bpu_prediction),
            self.meta,
        )
        """An FTQ entry's prediction, metadata, and lookup PC.

        Training must use this PC to select the predictor entries described by the metadata.
        """
        self._fields = fields
        self._fetch_width = gen_params.fetch_width

        self.update = self.update_with_meta(gen_params.bpd_meta_width)
        """Train one fetch block using its prediction's `pc` and `meta`.

        `cfi_idx` is the CFI's index within the fetch block.
        """

        self.recover = make_layout(self.checkpoint, fields.cfi_type, fields.cfi_target, ("taken", 1), ("stall", 1))
        self.recovery_result = make_layout(self.context)

    def update_with_meta(self, meta_width: int):
        return make_layout(
            self._fields.pc,
            ("branch_mask", self._fetch_width),
            self._fields.cfi_target,
            self._fields.cfi_idx,
            self._fields.cfi_type,
            ("taken", 1),
            ("mispredict", 1),
            ("meta", meta_width),
        )


class FetchTargetQueueLayouts:
    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.branch_resolve = make_layout(
            fields.ftq_ptr,
            ("misprediction", 1),
            ("taken", 1),
            fields.cfi_idx,
            fields.cfi_type,
            fields.cfi_target,
        )

        self.commit = make_layout(fields.ftq_ptr)


class FetchLayouts:
    """Layouts used in the fetcher."""

    class FaultFlag(IntFlag):
        # standard access fault when accessing instruction
        # from beginning (exception pc = instruction pc) (fault on full instruction or first half)
        ACCESS_FAULT = auto()
        # standard page fault when accessing instruction
        # from beginning (exception pc = instruction pc) (fault on full instruction or first half)
        PAGE_FAULT = auto()
        # with C extension (2-byte alignment enabled) fault condition
        # could only affect second half of 4-byte instruction.
        # Bit set if this is the case
        EXCEPTION_ON_SECOND_HALF = auto()

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.access_fault: LayoutListField = ("access_fault", FetchLayouts.FaultFlag)
        """Instruction fetch errors. See `FetchLayouts.FaultFlag` fields documentation"""

        self.raw_instr = make_layout(
            fields.instr,
            fields.pc,
            self.access_fault,
            fields.rvc,
            fields.commit_checkpoint,
            fields.ftq_ptr,
            fields.ftq_offset,
        )

        self.fetch_result = make_layout(
            ("count", range(gen_params.frontend_superscalarity + 1)),
            ("data", ArrayLayout(self.raw_instr, gen_params.frontend_superscalarity)),
        )

        self.fetch_request = make_layout(fields.pc, fields.ftq_ptr, fields.fetch_gen)
        self.fetch_writeback = make_layout(
            fields.ftq_ptr, ("redirect", 1), ("stall", 1), fields.cfi_idx, fields.cfi_type, fields.cfi_target
        )
        """redirect - steer fetch to cfi_target; stall - rewind, but wait for the backend
        to resume (fault or unsafe instruction). Both drop the FTQ entries after ftq_ptr."""
        # The ftq_ptr points to an FTQ entry such that no newer entries contain instructions that will be
        # (or have already been) committed before the instruction the core is being redirected to.
        self.backend_redirect = make_layout(fields.ftq_ptr, fields.pc)
        self.branch_redirect = make_layout(fields.ftq_ptr, fields.pc, fields.cfi_type, ("taken", 1))
        """The actual successor PC and outcome of the instruction that redirected fetch."""

        self.predecoded_instr = make_layout(
            fields.cfi_type, fields.ras_action, ("cfi_offset", signed(21)), ("unsafe", 1)
        )

        self.bpu_prediction = make_layout(
            fields.branch_mask, fields.cfi_idx, fields.cfi_type, fields.cfi_target, ("cfi_target_valid", 1)
        )

        self.check_stale_req = make_layout(fields.ftq_ptr, fields.fetch_gen)
        """Ask whether the fetch request identified by (ftq_ptr, fetch_gen) is stale."""

        self.check_stale_resp = make_layout(("stale", 1))
        """A stale fetch block must be dropped without side effects."""

        self.read_prediction_req = make_layout(fields.ftq_ptr)

        self.ras_top = make_layout(("valid", 1), ("addr", gen_params.isa.xlen))
        """The address on top of the return address stack, if the stack holds one."""

        self.ras_predict = make_layout(fields.ftq_ptr, fields.ras_action, ("addr", gen_params.isa.xlen))
        """Speculative update of the return address stack for the CFI a fetch block exits
        through."""

        self.pred_checker_i = make_layout(
            fields.fb_addr,
            ("starts_mid_instr", 1),
            ("instr_valid", gen_params.fetch_width),
            ("predecoded", ArrayLayout(self.predecoded_instr, gen_params.fetch_width)),
            ("prediction", self.bpu_prediction),
        )

        self.pred_checker_o = make_layout(
            ("mispredicted", 1),
            fields.cfi_idx,
            fields.cfi_type,
            fields.cfi_target,
        )
        """cfi_type - type of the CFI the frontend follows in this block (on a misprediction,
        the one causing the redirect). cfi_idx and cfi_target are meaningful only when cfi_type
        is valid."""


class DecodeLayouts:
    """Layouts used in the decoder."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.decoded_instr = make_layout(
            fields.exec_fn,
            fields.regs_l,
            fields.imm,
            fields.csr,
            fields.pc,
            fields.commit_checkpoint,
            fields.ftq_ptr,
            fields.ftq_offset,
        )

        self.decode_result = make_layout(
            ("count", range(gen_params.frontend_superscalarity + 1)),
            ("data", ArrayLayout(self.decoded_instr, gen_params.frontend_superscalarity)),
        )

        # TODO: move tag fields to tagged_decode_result
        self.tagged_decoded_instr = make_layout(
            fields.exec_fn,
            fields.regs_l,
            fields.imm,
            fields.csr,
            fields.pc,
            fields.rollback_tag,
            fields.rollback_tag_v,
            fields.commit_checkpoint,
            fields.ftq_ptr,
            fields.ftq_offset,
        )

        self.tagged_decode_result = make_layout(
            ("count", range(gen_params.frontend_superscalarity + 1)),
            ("data", ArrayLayout(self.tagged_decoded_instr, gen_params.frontend_superscalarity)),
        )


class FuncUnitLayouts:
    """Layouts used in functional units."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.result: LayoutListField = ("result", gen_params.isa.xlen)
        """The result value produced in a functional unit."""

        self.issue = make_layout(
            fields.s1_val,
            fields.s2_val,
            fields.rp_dst,
            fields.rob_id,
            fields.exec_fn,
            fields.imm,
            fields.pc,
            fields.tag,
            fields.ftq_ptr,
        )

        self.push_result = make_layout(
            fields.rob_id,
            self.result,
            fields.rp_dst,
            fields.exception,
        )


class UnsignedMulUnitLayouts:
    def __init__(self, gen_params: GenParams):
        self.issue = make_layout(
            ("i1", gen_params.isa.xlen),
            ("i2", gen_params.isa.xlen),
        )

        self.accept = make_layout(
            ("o", 2 * gen_params.isa.xlen),
        )


class DivUnitLayouts:
    def __init__(self, gen_params: GenParams):
        self.issue = make_layout(
            ("dividend", gen_params.isa.xlen),
            ("divisor", gen_params.isa.xlen),
        )

        self.accept = make_layout(
            ("quotient", gen_params.isa.xlen),
            ("remainder", gen_params.isa.xlen),
        )


class JumpBranchLayouts:
    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.predicted_jump_target_req = make_layout(fields.ftq_ptr)
        self.predicted_jump_target_resp = make_layout(("valid", 1), fields.cfi_idx, fields.cfi_target)

        self.funct7_info = make_layout(
            fields.rvc,
        )
        """Information passed from the frontend to the jumpbranch unit. Encoded in the funct7 field."""


class LSULayouts:
    """Layouts used in the load-store unit."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.store: LayoutListField = ("store", 1)

        self.issue = make_layout(fields.paddr, fields.vaddr, fields.data, fields.funct3, self.store)

        self.issue_out = make_layout(fields.exception, fields.cause)

        self.accept = make_layout(fields.data, fields.exception, fields.cause, fields.addr)


class CSRRegisterLayouts:
    """Layouts used in the control and status registers."""

    class WriteOpType(Enum, shape=2):
        CSR_WRITE = 0
        CSR_SET = auto()
        CSR_CLEAR = auto()

    def __init__(self, gen_params: GenParams, *, data_width: int):
        self.data: LayoutListField = ("data", data_width)

        self.read = make_layout(
            self.data,
            ("read", 1),
            ("written", 1),
        )

        self.write = make_layout(self.data)

        self.fu_read = make_layout(self.data)
        self.fu_write = make_layout(self.data, ("op_type", CSRRegisterLayouts.WriteOpType))
        self.fu_access_valid_i = make_layout(("priv_mode", PrivilegeLevel))
        self.fu_access_valid_o = make_layout(("valid", 1))


class CSRUnitLayouts:
    """Layouts used in the control and status functional unit."""

    def __init__(self, gen_params: GenParams):
        self.rs_entries = 0

        data_fields = {
            "rp_s1",
            "rp_s1_reg",
            "rp_dst",
            "rob_id",
            "exec_fn",
            "s1_val",
            "imm",
            "csr",
            "pc",
            "tag",
            "ftq_ptr",
        }

        self.rs = gen_params.get(RSInterfaceLayouts, rs_entries=self.rs_entries, data_fields=data_fields)

        self.data_layout = self.rs.data_layout

        self.imm_layout = make_layout(
            ("imm", 5),
            ("_1", gen_params.isa.xlen - 5 - 2 * gen_params.isa.reg_cnt_log),
            ("rd", gen_params.isa.reg_cnt_log),
            ("rs1", gen_params.isa.reg_cnt_log),
        )
        """Immediate layout used for CSR instructions.
        Needed for re-encoding the instruction for xtval, when access is illegal.
        """
        assert self.imm_layout.size == gen_params.isa.xlen


class ExceptionInformationRegisterLayouts:
    """Layouts used in the exception information register."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.mtval: LayoutListField = ("mtval", gen_params.isa.xlen)
        """ Value to set for mtval CSR register """

        self.valid: LayoutListField = ("valid", 1)
        """ Information about exception is stored for a current speculation path """

        self.data = make_layout(
            fields.cause,
            fields.rob_id,
            fields.tag,
            fields.pc,
            self.mtval,
        )

        self.report = self.data

        self.get = make_layout(("data", self.data), self.valid)


class InternalInterruptControllerLayouts:
    def __init__(self, gen_params: GenParams):
        self.cause: LayoutListField = ("cause", gen_params.isa.xlen)
        """ Async interrupt cause code """

        self.interrupt_cause = make_layout(self.cause)


class CoreInstructionCounterLayouts:
    def __init__(self, gen_params: GenParams):
        self.increment_in = [("count", range(gen_params.frontend_superscalarity + 1))]
        self.decrement_in = [("count", range(gen_params.retirement_superscalarity + 1))]
        self.decrement_out = [("empty", 1)]


class PrivUnitLayouts:
    """Layouts used in the control and status functional unit."""

    def __init__(self, gen_params: GenParams):
        self.sfencevma_imm_layout = make_layout(
            ("_1", gen_params.isa.xlen - 2 * gen_params.isa.reg_cnt_log),
            ("rs1", gen_params.isa.reg_cnt_log),
            ("rs2", gen_params.isa.reg_cnt_log),
        )
        """Immediate layout used for SFENCE.VMA instruction.
        Needed for re-encoding the instruction for xtval, when access is illegal.
        """
        assert self.sfencevma_imm_layout.size == gen_params.isa.xlen


class RVVILayouts:
    """Layouts used in the RVVI interface."""

    def __init__(self, gen_params: GenParams):
        fields = gen_params.get(CommonLayoutFields)

        self.instr_info = make_layout(
            fields.instr,
            fields.pc,
        )

        self.register_ftq = make_layout(
            fields.ftq_ptr,
            ("instrs", ArrayLayout(self.instr_info, gen_params.fetch_width)),
        )

        self.register_ftq_rob_assoc = make_layout(
            fields.ftq_ptr,
            fields.ftq_offset,
            fields.rob_id,
        )

        self.register_reg_write = make_layout(
            fields.reg_id,
            fields.reg_val,
        )

        self.finalize_retire = make_layout(
            fields.rob_id,
            fields.rl_dst,
            fields.rp_dst,
            ("trap", 1),
        )
