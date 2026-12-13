import random
from itertools import product

import pytest
from amaranth import Module, ResetInserter, Signal
from transactron.testing import TestbenchContext, TestCaseWithSimulator

from coreblocks.arch import CfiType
from coreblocks.frontend.bpu.history import CachedHistory, FoldedHistoryConfig as Fold, RawHistory
from coreblocks.frontend.bpu.history_encoding import ControlFlowHistory, HistoryEvent, TakenBranchHistory

FOLDS = (Fold(1, 2), Fold(2, 1), Fold(5, 3), Fold(5, 5), Fold(5, 8), Fold(7, 1), Fold(7, 3), Fold(5, 3))
TAGE_FOLDS = tuple(
    Fold(length, width)
    for length, tag in ((4, 8), (8, 8), (16, 9), (32, 9), (64, 10), (128, 10))
    for width in (8, tag, tag - 1)
)


def reference_fold(outcomes: int, config: Fold) -> int:
    result = 0
    for age in range(config.history_length):
        result ^= ((outcomes >> age) & 1) << (age % config.fold_width)
    return result


@pytest.mark.parametrize("storage", [RawHistory, CachedHistory])
def test_shared_folds(storage):
    history = storage(FOLDS, update_width=2)
    values = history.folds(Signal(history.state_layout))
    assert values.keys() == set(FOLDS)
    for config, value in values.items():
        assert len(value) == config.fold_width


class TestHistory(TestCaseWithSimulator):
    def test_fold_step_exhaustive(self):
        m = Module()
        history = Signal(6)
        incoming = Signal(3)
        checks = []
        for length, width, step in product(range(1, 7), range(1, 7), range(1, 4)):
            config = Fold(length, width)
            outgoing = history[max(0, length - step) : length]
            result = Signal(width)
            m.d.comb += result.eq(config.advance(config.fold(history), incoming[:step], outgoing))
            checks.append((config, step, result))

        async def proc(sim: TestbenchContext):
            for old, new in product(range(64), range(8)):
                sim.set(history, old)
                sim.set(incoming, new)
                for config, step, result in checks:
                    updated = (old << step) | (new & ((1 << step) - 1))
                    assert sim.get(result) == reference_fold(updated, config), (config, step, old, new)

        with self.run_simulation(m) as sim:
            sim.add_testbench(proc)

    def test_encodings(self):
        m = Module()
        cfi_type = Signal(CfiType)
        taken = Signal()
        event = HistoryEvent(cfi_type=cfi_type, taken=taken, target=0)
        branch = TakenBranchHistory().encode(event)
        control_flow = ControlFlowHistory().encode(event)
        assert len(branch) == 1 and len(control_flow) == 2

        async def proc(sim: TestbenchContext):
            for kind, code in ((CfiType.INVALID, 0), (CfiType.BRANCH, 1), (CfiType.JAL, 2), (CfiType.JALR, 3)):
                sim.set(cfi_type, kind)
                for follows_target in (0, 1):
                    sim.set(taken, follows_target)
                    assert sim.get(branch) == (kind == CfiType.BRANCH and follows_target)
                    assert sim.get(control_flow) == (code if follows_target else 0)

        with self.run_simulation(m) as sim:
            sim.add_testbench(proc)

    @pytest.mark.parametrize("width", [1, 2, 3, 4])
    @pytest.mark.parametrize("requests", [FOLDS, TAGE_FOLDS], ids=["edge-cases", "tage"])
    def test_advance_and_recover(self, width, requests):
        m = Module()
        reset = Signal()
        incoming = Signal(width)
        redirect = Signal()
        length = max(f.history_length for f in requests)
        saved = Signal(length)

        def observe(folds):
            signals = {config: Signal(config.fold_width) for config in folds}
            for config, value in folds.items():
                m.d.comb += signals[config].eq(value)
            return signals

        views = []
        for storage in (RawHistory, CachedHistory):
            history = storage(requests, width)
            state = Signal(history.state_layout)
            restored = history.restore(history.checkpoint_layout(saved))
            with m.If(redirect):
                m.d.sync += state.eq(history.advance(restored, incoming))
            with m.Else():
                m.d.sync += state.eq(history.advance(state, incoming))
            views.append(
                (history.checkpoint(state).as_value(), observe(history.folds(state)), observe(history.folds(restored)))
            )

        async def proc(sim: TestbenchContext):
            rng = random.Random(42)
            outcomes = 0
            checkpoints = []
            for cycle in range(4 * length + 64):
                for raw, folds, _ in views:
                    assert sim.get(raw) == outcomes
                    for config, value in folds.items():
                        assert sim.get(value) == reference_fold(outcomes, config)

                if cycle == 2 * length + 16:
                    sim.set(reset, 1)
                    await sim.tick()
                    sim.set(reset, 0)
                    outcomes = 0
                    checkpoints.clear()
                    continue

                recover = bool(checkpoints) and cycle > length and rng.randrange(6) == 0
                sim.set(redirect, recover)
                if recover:
                    index = rng.randrange(max(0, len(checkpoints) - 8), len(checkpoints))
                    outcomes = checkpoints[index]
                    del checkpoints[index:]
                    sim.set(saved, outcomes)
                    for _, _, restored in views:
                        for config, value in restored.items():
                            assert sim.get(value) == reference_fold(outcomes, config)

                checkpoints.append(outcomes)
                block = rng.getrandbits(width)
                sim.set(incoming, block)
                outcomes = ((outcomes << width) | block) & ((1 << length) - 1)
                await sim.tick()

        with self.run_simulation(ResetInserter(reset)(m)) as sim:
            sim.add_testbench(proc)
