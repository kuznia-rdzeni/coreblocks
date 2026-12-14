from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Concatenate

from transactron.utils import MethodStruct
from transactron.lib.dependencies import SimpleKey, UnifierKey, ListKey
from transactron.lib.transformers import MethodProduct
from transactron.lib import RequestResponseInterface
from transactron import Method, TModule
from coreblocks.peripherals.bus_adapter import BusMasterInterface
from coreblocks.func_blocks.csr.csr_protocol import RegisteredCSRProtocol
from amaranth import Signal

if TYPE_CHECKING:
    from coreblocks.priv.csr.csr_instances import CSRInstances  # noqa: F401
    from coreblocks.priv.vmem.iface import TLBBackingDevice  # noqa: F401
    from coreblocks.telemetry.rvvi import RVVIHartCollector  # noqa: F401

__all__ = [
    "CommonBusDataKey",
    "SideFxGuardKey",
    "BranchResolveKey",
    "BranchRedirectKey",
    "PredictedJumpTargetKey",
    "UnsafeInstructionResolvedKey",
    "ExceptionReportKey",
    "CSRInstancesKey",
    "AsyncInterruptInsertSignalKey",
    "WaitForInterruptResumeKey",
    "MretKey",
    "SretKey",
    "CoreStateKey",
    "CSRListKey",
    "FlushICacheKey",
    "SFenceVMAKey",
    "InstructionAddressTranslatorBackingDeviceKey",
    "DataAddressTranslatorBackingDeviceKey",
    "FTQCommitKey",
    "RollbackKey",
    "InstructionTaggedCounterKey",
    "ActiveTagsKey",
    "RVVIHartCollectorKey",
]


@dataclass(frozen=True)
class CommonBusDataKey(SimpleKey[BusMasterInterface]):
    pass


@dataclass(frozen=True)
class SideFxGuardKey(SimpleKey[Method]):
    pass


@dataclass(frozen=True)
class BranchResolveKey(SimpleKey[Method]):
    """Report an executed control-flow instruction for predictor training."""


@dataclass(frozen=True)
class BranchRedirectKey(SimpleKey[Method]):
    """Redirect fetch after a misprediction."""


@dataclass(frozen=True)
class PredictedJumpTargetKey(SimpleKey[RequestResponseInterface]):
    pass


@dataclass(frozen=True)
class UnsafeInstructionResolvedKey(SimpleKey[Method]):
    """
    Represents a method that is called by functional units when
    an unsafe instruction is executed and the core should be resumed.
    """

    pass


@dataclass(frozen=True)
class ExceptionReportKey(SimpleKey[Callable[[], Callable[Concatenate[TModule, ...], MethodStruct]]]):
    """
    Used to report exception details to the `ExceptionInformationRegister`.
    Needs to be called once in the component's constructor. The callable
    returned acts like a method call and can be used multiple times
    in `elaborate`.
    """

    pass


@dataclass(frozen=True)
class CSRInstancesKey(SimpleKey["CSRInstances"]):
    pass


@dataclass(frozen=True)
class AsyncInterruptInsertSignalKey(SimpleKey[Signal]):
    pass


@dataclass(frozen=True)
class WaitForInterruptResumeKey(SimpleKey[Signal]):
    pass


@dataclass(frozen=True)
class MretKey(SimpleKey[Method]):
    pass


@dataclass(frozen=True)
class SretKey(SimpleKey[Method]):
    pass


@dataclass(frozen=True)
class CoreStateKey(SimpleKey[Method]):
    pass


@dataclass(frozen=True)
class CSRListKey(ListKey[tuple[int, RegisteredCSRProtocol]]):
    """DependencyManager key collecting CSR registers globally as a list.
    Requires tuple of architectural CSR number to register and the register itself."""

    pass


@dataclass(frozen=True)
class FlushICacheKey(SimpleKey[Method]):
    pass


@dataclass(frozen=True)
class SFenceVMAKey(UnifierKey, unifier=MethodProduct.create):
    """
    Collects SFENCE.VMA handlers to invalidate translation caches.
    Expected layout is `AddressTranslationLayouts.sfence_vma`.
    """

    pass


@dataclass(frozen=True)
class InstructionAddressTranslatorBackingDeviceKey(SimpleKey[Callable[[], "TLBBackingDevice"]]):
    pass


@dataclass(frozen=True)
class DataAddressTranslatorBackingDeviceKey(SimpleKey[Callable[[], "TLBBackingDevice"]]):
    pass


@dataclass(frozen=True)
class FTQCommitKey(SimpleKey[Method]):
    """Method called when the retirement unit commits an instruction."""


@dataclass(frozen=True)
class RollbackKey(UnifierKey, unifier=MethodProduct.create):
    """Notify rollback listeners which checkpoint tag to restore."""


@dataclass(frozen=True)
class InstructionTaggedCounterKey(ListKey[tuple[str, Method]]):
    """
    Collects methods called on instruction issue, paired with FU name.
    The method must have a tag argument, which will be passed to a `TaggedCounter`.
    A separate counter will be created for different tag types.
    """

    pass


@dataclass(frozen=True)
class ActiveTagsKey(SimpleKey[Method]):
    """
    Provides `CRAT.get_active_tags` method, to check if instruction is on active speculation path or if its
    effects should be ignored.
    """

    pass


@dataclass(frozen=True)
class RVVIHartCollectorKey(SimpleKey["RVVIHartCollector"]):
    pass
