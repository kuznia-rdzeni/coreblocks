from collections.abc import Collection, Sequence

import dataclasses
from dataclasses import dataclass, field

from typing import Self
from transactron.utils.typing import type_self_kwargs_as
from amaranth_types.memory import AbstractMemoryConstructor
from amaranth.lib.memory import Memory

from coreblocks.arch.isa import Extension
from coreblocks.params.fu_params import BlockComponentParams, FuncUnitGroup

from coreblocks.func_blocks.fu.common.rs_func_block import RSBlockComponent
from coreblocks.func_blocks.fu.common.fifo_rs import FifoRS
from coreblocks.func_blocks.fu.alu import ALUComponent
from coreblocks.func_blocks.fu.shift_unit import ShiftUnitComponent
from coreblocks.func_blocks.fu.jumpbranch import JumpComponent
from coreblocks.func_blocks.fu.mul_unit import MulComponent, MulType
from coreblocks.func_blocks.fu.div_unit import DivComponent
from coreblocks.func_blocks.fu.exception import ExceptionUnitComponent
from coreblocks.func_blocks.fu.priv import PrivilegedUnitComponent
from coreblocks.func_blocks.fu.lsu.dummy_lsu import LSUComponent
from coreblocks.func_blocks.fu.lsu.pma import PMARegion
from coreblocks.func_blocks.csr.csr_unit import CSRBlockComponent
from coreblocks.arch.isa_consts import SatpMode
from coreblocks.params.vmem_params import TLBCacheConfiguration
from coreblocks.params.bpu_params import BranchPredictionConfig

__all__ = [
    "CoreConfiguration",
]

basic_configuration: tuple[BlockComponentParams, ...] = (
    RSBlockComponent(
        [
            FuncUnitGroup(
                ALUComponent(),
                ShiftUnitComponent(),
            )
        ],
        rs_entries=4,
    ),
    RSBlockComponent(
        [
            JumpComponent(),
            ExceptionUnitComponent(),
            PrivilegedUnitComponent(supervisor_enable=True),
            MulComponent(mul_unit_type=MulType.PIPELINED_MUL),
            DivComponent(),
        ],
        rs_entries=2,
    ),
    RSBlockComponent([LSUComponent()], rs_entries=2, rs_type=FifoRS),
    CSRBlockComponent(),
)


@dataclass(kw_only=True)
class _CoreConfigurationDataClass:
    """
    Core configuration parameters.

    Parameters
    ----------
    xlen: int
        Bit width of Core.
    func_units_config: Collection[BlockComponentParams]
        Configuration of Functional Units and Reservation Stations.
        Example: [RSBlockComponent([ALUComponent()], rs_entries=4), LSUBlockComponent()]
    announcement_config: Sequence[Collection[int]] | None
        Assignment of functional blocks to announcement ports. The n-th element is the collection of
        indices (into func_units_config) of the blocks whose results can be announced through the n-th
        port. The number of elements must equal announcement_superscalarity, and every block must be
        assigned to at least one port. If not set, every block is connected to every port.
        Example: [[0], [1], [2, 3, 4]]
    compressed: bool
        Enables 16-bit Compressed instructions. Enables Zca, Zcf, and Zcd extensions as permitted by the ISA.
    zcb: bool
        Enables the Zcb compressed code-size reduction extension.
    embedded: bool
        Enables Reduced Integer (E) extension.
    marchid: int
        The value of the MARCHID CSR.
    mimpid: int
        The value of the MIMPID CSR.
    debug_signals: bool
        Enable debug signals (for example hardware metrics etc). If disabled, none of them will be synthesized.
    with_rvvi: bool
        Enable RVVI-TRACE interface.
    phys_regs_bits: int
        Size of the Physical Register File is 2**phys_regs_bits.
    rob_entries_bits: int
        Size of the Reorder Buffer is 2**rob_entries_bits.
    start_pc: int
        Initial Program Counter value.
    checkpoint_count: int
        Size of active checkpoints storage. This is a maximum speculation depth. It doesn't include current state.
    tag_bits: int
        Numer of tags is 2**tag_bits. Tag space fits unique monotonic checkpoint ids of all instructions
        currently in core, including instructions from already rolled-back checkpoints, that didn't leave the
        pipeline yet. Tag space size must be greater that checkpoint count.
    icache_enable: bool
        Enable instruction cache. If disabled, requests are bypassed directly to the bus.
    icache_ways: int
        Associativity of the instruction cache.
    icache_sets_bits: int
        Log of the number of sets of the instruction cache.
    icache_line_bytes_log: int
        Log of the cache line size (in bytes).
    fetch_block_bytes_log: int
        Log of the size of the fetch block (in bytes).
    ftq_size_log: int
        Log of the number of entries in the Fetch Target Queue
    bpu_config: BranchPredictionConfig
        Configuration of the branch prediction unit and its sub-predictors (e.g. their sizes).
    instr_buffer_size: int
        Size of the instruction buffer.
    interrupt_custom_count: int
        Number of custom/local async interrupts to support. First interrupt will be registered at id 16.
    interrupt_custom_edge_trig_mask: int
        Bit mask specifying if interrupt should be edge or level triggered. If nth bit is set to 1, interrupt
        with id 16+n will be considered as edge triggered and clearable via `mip`. In other case bit `mip` is
        read-only and directly connected to input signal (implementation must provide clearing method)
    interrupt_all_interrupts_delegable: bool
        Allow delegation of M-mode interrupts to S-mode.
    user_mode: bool
        Enable User Mode.
    supervisor_mode: bool
        Enable Supervisor Mode.
    sstc: bool
        Enable Supervisor Mode Timer Counter (SSTC) extension. (only apllicable if supervisor_mode is enabled)
    asidlen: int
        Number of writable ASID bits in SATP.
    supported_vm_schemes: Collection[SatpMode]
        SATP MODE values accepted by this core.
    phys_addr_bits: int | None
        Width of physical addresses in bits. If not set, defaults to 34 for RV32 if supported_vm_schemes has
        SV32 enabled, 32 for RV32 with only BARE mode and 56 for RV64.
    hpm_counters_count: int
        Number of implemented HPM counters (mhpmcounter3..mhpmcounter31).
    tlb_config: TLBCacheConfiguration
        Grouped TLB configuration for L1I TLB, L1D TLB, and shared L2 TLB - only applicable when SV* modes
        are supported.
    pmp_register_count: int
        Number of Physical Memory Protection CSR entries. Valid values are: 0, 16, and 64.
    pmp_grain_log: int
        Log of the PMP grain size (in bytes).
        Must be >= 2 if PMP registers are enabled.
        When PMP and icache are both enabled, must be >= icache_line_bytes_log.
    allow_partial_extensions: bool
        Allow partial support of extensions.
    extra_verification: bool
        Enables generation of additional hardware checks (asserts via logging system). Defaults to True.
    multiport_memory_type: AbstractMemoryConstructor
        The type of multiport synchronous memory to be used in the core, e.g. in superscalar structures.
    _implied_extensions: Extension
        Bit flag specifying enabled extensions that are not specified by func_units_config. Used in internal tests.
    _generate_test_hardware: bool
        Enables generation of additional hardware used for use in internal unit tests.
    pma : list[PMARegion]
        Definitions of PMAs per contiguous segments of memory.
    """

    def __post_init__(self):
        self.func_units_config = [
            dataclasses.replace(conf, rs_number=k) if hasattr(conf, "rs_number") else conf
            for k, conf in enumerate(self.func_units_config)
        ]

    xlen: int = 32
    func_units_config: Sequence[BlockComponentParams] = basic_configuration
    announcement_config: Sequence[Collection[int]] | None = None

    compressed: bool = False
    zcb: bool = False
    embedded: bool = False

    marchid: int = 44
    mimpid: int = 0

    debug_signals: bool = True
    with_rvvi: bool = False

    phys_regs_bits: int = 6
    rob_entries_bits: int = 7
    start_pc: int = 0

    frontend_superscalarity: int = 1
    announcement_superscalarity: int = 1
    retirement_superscalarity: int = 1

    checkpoint_count: int = 16
    tag_bits: int = 5

    icache_enable: bool = True
    icache_ways: int = 2
    icache_sets_bits: int = 7
    icache_line_bytes_log: int = 5

    fetch_block_bytes_log: int = 2
    ftq_size_log: int = 4

    bpu_config: BranchPredictionConfig = BranchPredictionConfig()

    instr_buffer_size: int = 4

    interrupt_custom_count: int = 16
    interrupt_custom_edge_trig_mask: int = 0
    interrupt_all_interrupts_delegable: bool = False

    user_mode: bool = True
    supervisor_mode: bool = True

    sstc: bool = True

    asidlen: int | None = None
    supported_vm_schemes: Collection[SatpMode] = (SatpMode.BARE, SatpMode.SV32)
    phys_addr_bits: int | None = None

    hpm_counters_count: int = 0

    tlb_config: TLBCacheConfiguration = TLBCacheConfiguration()

    pmp_register_count: int = 0
    pmp_grain_log: int = 5

    allow_partial_extensions: bool = False

    extra_verification: bool = True

    multiport_memory_type: AbstractMemoryConstructor = Memory

    _implied_extensions: Extension = Extension(0)
    _generate_test_hardware: bool = False

    pma: list[PMARegion] = field(
        default_factory=lambda: [PMARegion(0xE0000000, 0xFFFFFFFF, mmio=True)]
    )  # default I/O region used in LiteX coreblocks


class CoreConfiguration(_CoreConfigurationDataClass):
    @type_self_kwargs_as(_CoreConfigurationDataClass.__init__)
    def replace(self, **kwargs) -> Self:
        return dataclasses.replace(self, **kwargs)
