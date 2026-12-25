from abc import ABC, abstractmethod
from dataclasses import dataclass

from amaranth import Cat, Mux, Value
from amaranth.lib.enum import EnumView
from amaranth_types import ValueLike

from coreblocks.arch import CfiType

__all__ = ["HistoryEvent", "HistoryEncoding", "TakenBranchHistory", "ControlFlowHistory"]


@dataclass(frozen=True)
class HistoryEvent:
    """A predicted or resolved block exit. A stalled block has no exit to encode yet."""

    cfi_type: EnumView[CfiType]
    taken: ValueLike
    target: ValueLike


class HistoryEncoding(ABC):
    """Every fetch block contributes the same number of bits, including fallthroughs."""

    width: int

    @abstractmethod
    def encode(self, event: HistoryEvent) -> Value:
        raise NotImplementedError()


@dataclass(frozen=True)
class TakenBranchHistory(HistoryEncoding):
    width = 1

    def encode(self, event: HistoryEvent) -> Value:
        return Value.cast(event.taken).bool() & (event.cfi_type == CfiType.BRANCH)


@dataclass(frozen=True)
class ControlFlowHistory(HistoryEncoding):
    """Encode fallthrough, taken branch, JAL and JALR as 00, 01, 10 and 11."""

    width = 2

    def encode(self, event: HistoryEvent) -> Value:
        kind = event.cfi_type
        indirect = kind == CfiType.JALR
        code = Cat((kind == CfiType.BRANCH) | indirect, (kind == CfiType.JAL) | indirect)
        return Mux(event.taken, code, 0)
