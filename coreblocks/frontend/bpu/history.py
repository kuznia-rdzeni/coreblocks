from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass

from amaranth import C, Cat, Value
from amaranth.lib import data

__all__ = ["FoldedHistoryConfig", "BranchHistory", "RawHistory", "CachedHistory", "folded_history_fields"]


def _fold(bits: Value, width: int) -> Value:
    if len(bits) <= width:
        return Cat(bits, C(0, width - len(bits)))
    return Cat(bits[i::width].xor() for i in range(width))


@dataclass(frozen=True)
class FoldedHistoryConfig:
    """History length is measured in bits, so a wider encoding covers fewer blocks."""

    history_length: int
    fold_width: int

    def __post_init__(self):
        if self.history_length < 1 or self.fold_width < 1:
            raise ValueError("History length and fold width must be positive")

    def fold(self, history: Value) -> Value:
        return _fold(history[: self.history_length], self.fold_width)

    def advance(self, folded: Value, incoming: Value, outgoing: Value) -> Value:
        """Outgoing bits retain their order in the old window.

        After the shift, the youngest outgoing bit has age history_length.
        Its contribution therefore starts at history_length modulo fold_width.
        """
        k = len(incoming)
        if k >= self.history_length:
            return self.fold(incoming)
        assert len(outgoing) == k and len(folded) == self.fold_width
        expired = _fold(outgoing, self.fold_width).rotate_left(self.history_length)
        return folded.rotate_left(k) ^ expired ^ _fold(incoming, self.fold_width)


def folded_history_fields(configs: Sequence[FoldedHistoryConfig]) -> list[tuple[str, int]]:
    return [(f"folded_{i}", config.fold_width) for i, config in enumerate(configs)]


class BranchHistory(ABC):
    """The caller owns the state. Bit zero is newest and all zeros represent empty history.

    A checkpoint precedes its block so a redirect can replay the corrected outcome.
    """

    def __init__(self, configs: Sequence[FoldedHistoryConfig], update_width: int):
        if not configs or update_width < 1:
            raise ValueError("History requires at least one fold and a positive update width")
        self.configs = tuple(dict.fromkeys(configs))
        self.update_width = update_width
        self.length = max(config.history_length for config in self.configs)
        self.checkpoint_layout = data.StructLayout({"outcomes": self.length})
        self.state_layout: data.StructLayout

    def checkpoint(self, state: data.View) -> data.View:
        return self.checkpoint_layout(state.outcomes)

    def _shift(self, state: data.View, incoming: Value) -> Value:
        if len(incoming) != self.update_width:
            raise ValueError(f"Expected {self.update_width} history bits per block")
        return Cat(incoming, state.outcomes)[: self.length]

    @abstractmethod
    def folds(self, state: data.View) -> dict[FoldedHistoryConfig, Value]:
        """Return one value per distinct request for this lookup."""
        raise NotImplementedError()

    @abstractmethod
    def advance(self, state: data.View, incoming: Value) -> data.View:
        raise NotImplementedError()

    @abstractmethod
    def restore(self, checkpoint: data.View) -> data.View:
        raise NotImplementedError()


class RawHistory(BranchHistory):
    """Compute folds at lookup."""

    def __init__(self, configs: Sequence[FoldedHistoryConfig], update_width: int):
        super().__init__(configs, update_width)
        self.state_layout = self.checkpoint_layout

    def folds(self, state: data.View) -> dict[FoldedHistoryConfig, Value]:
        return {config: config.fold(state.outcomes) for config in self.configs}

    def advance(self, state: data.View, incoming: Value) -> data.View:
        return self.state_layout(self._shift(state, incoming))

    def restore(self, checkpoint: data.View) -> data.View:
        return checkpoint


class CachedHistory(BranchHistory):
    """Cache compressed folds in live state and rebuild them on recovery."""

    def __init__(self, configs: Sequence[FoldedHistoryConfig], update_width: int):
        super().__init__(configs, update_width)
        self.cached = {
            config: f"folded_{config.history_length}_{config.fold_width}"
            for config in self.configs
            if config.fold_width < config.history_length
        }
        self.state_layout = data.StructLayout(
            {"outcomes": self.length, **{name: config.fold_width for config, name in self.cached.items()}}
        )

    def folds(self, state: data.View) -> dict[FoldedHistoryConfig, Value]:
        return {
            config: state[self.cached[config]] if config in self.cached else config.fold(state.outcomes)
            for config in self.configs
        }

    def advance(self, state: data.View, incoming: Value) -> data.View:
        outcomes = self._shift(state, incoming)
        updated = []
        for config, name in self.cached.items():
            end = config.history_length
            outgoing = state.outcomes[max(0, end - self.update_width) : end]
            updated.append(config.advance(state[name], incoming, outgoing))
        return self.state_layout(Cat(outcomes, *updated))

    def restore(self, checkpoint: data.View) -> data.View:
        outcomes = checkpoint.outcomes
        return self.state_layout(Cat(outcomes, *(config.fold(outcomes) for config in self.cached)))
